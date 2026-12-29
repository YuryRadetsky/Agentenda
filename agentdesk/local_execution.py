"""Owner-approved local text execution with leases, budgets and unverified drafts."""
from __future__ import annotations
import json
import hashlib
from pathlib import Path
import subprocess
import sys
import threading
import time
import uuid
from .local_inference import installed_model,MAX_TEXT,MAX_RESPONSE,NUM_CTX
from .handoff import CREDENTIAL

MAX_JOBS=12
MAX_CALLS=8
MAX_OUTPUT_RESERVED=4096
MAX_ATTEMPTS=2
TIMEOUTS=(30,60,90,120)
ACTIVE=('planned','queued','running')
SCHEMA="""
CREATE TABLE IF NOT EXISTS local_jobs(
 id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id), task_id TEXT NOT NULL REFERENCES tasks(id),
 task_epoch INTEGER NOT NULL, task_status TEXT NOT NULL, role TEXT NOT NULL, deliverable TEXT NOT NULL,
 model TEXT NOT NULL, digest TEXT NOT NULL, brief TEXT NOT NULL,
 max_tokens INTEGER NOT NULL CHECK(max_tokens BETWEEN 64 AND 512), timeout_seconds INTEGER NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('planned','queued','running','succeeded','failed','cancelled')),
 attempt INTEGER NOT NULL DEFAULT 0, fence TEXT NOT NULL DEFAULT '', lease_until REAL NOT NULL DEFAULT 0,
 cancel_requested INTEGER NOT NULL DEFAULT 0, result TEXT NOT NULL DEFAULT '', usage TEXT NOT NULL DEFAULT '{}',
 truncated INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS local_active_task ON local_jobs(task_id) WHERE status IN ('planned','queued','running');
CREATE INDEX IF NOT EXISTS local_queue ON local_jobs(status,created_at);
CREATE TABLE IF NOT EXISTS local_adoptions(
 id TEXT PRIMARY KEY,job_id TEXT NOT NULL UNIQUE REFERENCES local_jobs(id),
 task_id TEXT NOT NULL REFERENCES tasks(id),task_attempt INTEGER NOT NULL,
 accepted_sha256 TEXT NOT NULL,edited INTEGER NOT NULL,review_note TEXT NOT NULL,
 verdict TEXT NOT NULL,created_at TEXT NOT NULL
);
"""


def public(row,detail=False):
    fields=('id','run_id','task_id','task_epoch','task_status','role','model','max_tokens','timeout_seconds','status','attempt','cancel_requested','truncated','error','created_at','updated_at')
    result={k:row[k] for k in fields}
    result["adopted_at"]=row["adopted_at"] if "adopted_at" in row.keys() else None
    result.update(mode='local_ollama',usage=json.loads(row['usage']),has_draft=bool(row['result']),max_attempts=MAX_ATTEMPTS,output_is_verified=False)
    if detail:result.update(brief=row['brief'],deliverable=row['deliverable'],digest=row['digest'],draft=row['result'],dependencies=json.loads(row['dependencies']))
    return result


def budget(conn,run_id):
    row=conn.execute("""SELECT count(*) jobs,COALESCE(sum(attempt),0) calls,COALESCE(sum(attempt*max_tokens),0) output_reserved,
        COALESCE(sum(CASE WHEN status='queued' THEN 1 ELSE 0 END),0) queued_calls,
        COALESCE(sum(CASE WHEN status='queued' THEN max_tokens ELSE 0 END),0) queued_output
        FROM local_jobs WHERE run_id=?""",(run_id,)).fetchone()
    return {**dict(row),'max_jobs':MAX_JOBS,'max_calls':MAX_CALLS,'max_output_reserved':MAX_OUTPUT_RESERVED}


class LocalExecution:
    def __init__(self,store,clock=time.time,model_info=installed_model):
        self.store=store;self.clock=clock;self.model_info=model_info

    @staticmethod
    def row(conn,job_id):
        row=conn.execute('SELECT * FROM local_jobs WHERE id=?',(job_id,)).fetchone()
        if row is None:raise ValueError('Unknown local job')
        return row

    def event(self,conn,job,action,note=''):
        self.store.event(conn,job['run_id'],job['task_id'],'local_execution_'+action,{'job_id':job['id'],'attempt':job['attempt'],'note':note,'mode':'local_ollama','verified':False},actor='local-worker' if action in ('running','succeeded','failed') else 'local-owner')

    def current(self,conn,job):
        try:task,epoch=self.store._active_epoch(conn,job['task_id'])
        except ValueError:return False
        return epoch==job['task_epoch'] and task['status']==job['task_status']

    def plan(self,task_id,role,brief,max_tokens,timeout_seconds,include_dependencies=False):
        from .store import short,uid,now
        role=short(role,'Role',64);brief=short(brief,'Explicit local brief',MAX_TEXT)
        if type(include_dependencies) is not bool:raise ValueError("Invalid dependency selection")
        if CREDENTIAL.search(brief):raise ValueError('Possible credential in brief; remove it')
        if type(max_tokens) is not int or not 64<=max_tokens<=512 or type(timeout_seconds) is not int or timeout_seconds not in TIMEOUTS:raise ValueError('Invalid local execution limits')
        # Avoid even a local model-check for non-eligible tasks.
        with self.store.connection() as conn:self.eligible(conn,task_id,role)
        model=self.model_info()
        with self.store.connection(True) as conn:
            return self.plan_in(conn,task_id,role,brief,max_tokens,timeout_seconds,include_dependencies,model)

    def plan_in(self,conn,task_id,role,brief,max_tokens,timeout_seconds,include_dependencies,model,strict_dependencies=False):
        from .store import uid,now
        task,epoch,spec=self.eligible(conn,task_id,role)
        from .provider_execution import active_for
        if active_for(conn,task_id):raise ValueError("Task already has an active provider plan")
        if budget(conn,task['run_id'])['jobs']>=MAX_JOBS:raise ValueError('Local job plan limit reached')
        if conn.execute("SELECT 1 FROM local_jobs WHERE task_id=? AND status IN ('planned','queued','running')",(task_id,)).fetchone():raise ValueError('Task already has an active local plan')
        if conn.execute("SELECT 1 FROM execution_jobs WHERE task_id=? AND status IN ('planned','queued','running')",(task_id,)).fetchone():raise ValueError('Task has an active simulation')
        deps=[];remaining=1800
        if include_dependencies:
            for d in conn.execute('SELECT step_key,status,result FROM tasks WHERE run_id=? ORDER BY ordinal',(task['run_id'],)):
                if d['step_key'] not in spec['dependencies']:continue
                result=d['result'];reason=None
                if CREDENTIAL.search(result):result=None;reason='possible_credential'
                elif len(result)>min(1200,remaining):result=None;reason='budget'
                else:remaining-=len(result)
                deps.append({'step':d['step_key'],'status':d['status'],'reported_result':result,'omission_reason':reason})
                if len(deps)>=8:break
        if strict_dependencies and (len(deps)!=len(spec['dependencies']) or any(d['reported_result'] is None or not d['reported_result'].strip() for d in deps)):
            raise ValueError('Dependency report missing, sensitive or exceeds handoff budget; owner review required')
        job_id=uid();created=now()
        conn.execute("""INSERT INTO local_jobs(id,run_id,task_id,task_epoch,task_status,role,deliverable,model,digest,brief,max_tokens,timeout_seconds,status,created_at,updated_at,dependencies)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'planned',?,?,?)""",(job_id,task['run_id'],task_id,epoch,task['status'],role,spec['deliverable'][:600],model['model'],model['digest'],brief,max_tokens,timeout_seconds,created,created,json.dumps(deps,ensure_ascii=False)))
        job=self.row(conn,job_id);self.event(conn,job,'planned','Explicit local text only; run authorization covers this plan' if strict_dependencies else 'Explicit local text only; separate approval required')
        return public(job,True)
    def eligible(self,conn,task_id,role):
        task,epoch=self.store._active_epoch(conn,task_id);spec=json.loads(task['spec'])
        if spec.get('adaptive') or conn.execute('SELECT 1 FROM adaptive_routes WHERE run_id=?',(task['run_id'],)).fetchone():raise ValueError('Use the approved adaptive route controls')
        project=conn.execute('SELECT p.path FROM runs r JOIN projects p ON p.id=r.project_id WHERE r.id=?',(task['run_id'],)).fetchone()
        if project['path'] is not None:raise ValueError('Local text execution currently supports virtual projects only')
        if role in ('owner','main-session') or role not in spec['roles']:raise ValueError('Choose the assigned specialist')
        if CREDENTIAL.search(spec['deliverable']):raise ValueError('Possible credential in task metadata')
        return task,epoch,spec

    def detail(self,job_id):
        with self.store.connection() as conn:
            job=self.row(conn,job_id)
            adoption=conn.execute('SELECT id,task_attempt,edited,review_note,verdict,created_at FROM local_adoptions WHERE job_id=?',(job_id,)).fetchone()
            task=conn.execute('SELECT attempt,spec FROM tasks WHERE id=?',(job['task_id'],)).fetchone()
            spec=json.loads(task['spec']);return public(job,True)|{"task_current":self.current(conn,job),"task_attempt":task['attempt'],"quality_gate":spec.get('quality_gate',False),"approval_required":bool(spec.get('approval') and not spec.get('quality_gate')),"adoption":dict(adoption) if adoption else None}

    def adopt(self,job_id,report,review_note,verdict,expected_attempt,approve_step=False):
        """Owner-reviewed transfer. Original draft remains immutable; no model decides acceptance."""
        from .store import short,uid,now
        report=short(report,'Reviewed report',4000);review_note=short(review_note,'Owner review note',1000)
        if CREDENTIAL.search(report) or CREDENTIAL.search(review_note):raise ValueError('Possible credential in report or review note')
        with self.store.connection(True) as conn:
            job=self.row(conn,job_id)
            if job['status']!='succeeded' or not job['result']:raise ValueError('Only a successful local draft can be adopted')
            if conn.execute('SELECT 1 FROM local_adoptions WHERE job_id=?',(job_id,)).fetchone():raise ValueError('Draft already transferred')
            if not self.current(conn,job):raise ValueError('Draft belongs to an outdated task state; create a new draft')
            from .provider_execution import active_for
            if active_for(conn,job['task_id']):raise ValueError('Cancel the active provider call before adopting')
            if conn.execute("SELECT 1 FROM local_jobs WHERE task_id=? AND status IN ('planned','queued','running')",(job['task_id'],)).fetchone() or conn.execute("SELECT 1 FROM execution_jobs WHERE task_id=? AND status IN ('planned','queued','running')",(job['task_id'],)).fetchone():raise ValueError('Cancel other active calls for this task before adopting the draft')
            task=conn.execute('SELECT * FROM tasks WHERE id=?',(job['task_id'],)).fetchone()
            if type(expected_attempt) is not int or expected_attempt!=task['attempt']:raise ValueError('Task attempt changed; reopen the draft')
            spec=json.loads(task['spec'])
            if spec.get('quality_gate') and verdict not in ('pass','changes_required'):raise ValueError('Owner must select a quality verdict')
            if not spec.get('quality_gate') and verdict:raise ValueError('Verdict applies only to a quality gate')
            if type(approve_step) is not bool or approve_step and (not spec.get('approval') or spec.get('quality_gate') or spec.get('roles')==['owner']):raise ValueError('Explicit approval is only valid for a specialist step requiring owner review')
            if task['status']=='pending':
                self.store.transition_in(conn,job['task_id'],'start',expected_attempt=expected_attempt);expected_attempt+=1
            status=self.store.transition_in(conn,job['task_id'],'submit',report,verdict=verdict,expected_attempt=expected_attempt)
            if approve_step:
                if status!='awaiting_approval':raise ValueError('Step is not awaiting owner approval')
                status=self.store.transition_in(conn,job['task_id'],'approve',expected_attempt=expected_attempt)
            aid=uid();sha=hashlib.sha256(report.encode()).hexdigest();edited=report!=job['result']
            conn.execute('INSERT INTO local_adoptions VALUES(?,?,?,?,?,?,?,?,?)',(aid,job_id,job['task_id'],expected_attempt,sha,int(edited),review_note,verdict,now()))
            self.store.event(conn,job['run_id'],job['task_id'],'local_draft_adopted',{'job_id':job_id,'adoption_id':aid,'attempt':expected_attempt,'edited':edited,'note':review_note,'verdict':verdict,'verified':False,'reviewed_by_owner':True,'owner_approved_step':approve_step})
            return {'adoption_id':aid,'task_status':status,'edited':edited}

    def action(self,job_id,action):
        from .store import now
        with self.store.connection(True) as conn:
            job=self.row(conn,job_id)
            if (action=='approve' and job['status']=='planned') or (action=='retry' and job['status']=='failed' and job['attempt']<MAX_ATTEMPTS):
                self.queue_in(conn,job,'Owner approved one bounded local call')
            elif action=='cancel' and job['status'] in ACTIVE:self.cancel(conn,job,'Owner requested cancellation')
            else:raise ValueError('Local execution transition not allowed')
            return public(self.row(conn,job_id))

    def queue_in(self,conn,job,note):
        from .store import now
        task_id=job['id']
        if not self.current(conn,job):raise ValueError('Task changed; prepare a new plan')
        from .provider_execution import active_for
        if active_for(conn,job["task_id"]):raise ValueError("Task already has an active provider plan")
        b=budget(conn,job['run_id'])
        if b['calls']+b['queued_calls']>=MAX_CALLS or b['output_reserved']+b['queued_output']+job['max_tokens']>MAX_OUTPUT_RESERVED:raise ValueError('Local run budget exhausted')
        if conn.execute("SELECT 1 FROM local_jobs WHERE task_id=? AND id!=? AND status IN ('planned','queued','running')",(job['task_id'],task_id)).fetchone() or conn.execute("SELECT 1 FROM execution_jobs WHERE task_id=? AND status IN ('planned','queued','running')",(job['task_id'],)).fetchone():raise ValueError('Task already has an active execution')
        conn.execute("UPDATE local_jobs SET status='queued',cancel_requested=0,error='',updated_at=? WHERE id=?",(now(),task_id));self.event(conn,job,'queued',note)
    def cancel(self,conn,job,reason):
        from .store import now
        if job['status']=='running':
            if job['cancel_requested']:return
            conn.execute("UPDATE local_jobs SET cancel_requested=1,error=?,updated_at=? WHERE id=?",(reason,now(),job['id']))
            self.event(conn,job,'cancel_requested',reason)
        else:
            conn.execute("UPDATE local_jobs SET status='cancelled',error=?,updated_at=? WHERE id=?",(reason,now(),job['id']));self.event(conn,job,'cancelled',reason)

    def invalidate_task(self,conn,task_id):
        for job in conn.execute("SELECT * FROM local_jobs WHERE task_id=? AND status IN ('planned','queued','running')",(task_id,)).fetchall():self.cancel(conn,job,'Task state changed; local plan invalidated')

    def claim(self):
        from .store import now
        with self.store.connection(True) as conn:
            stamp=self.clock()
            for job in conn.execute("SELECT * FROM local_jobs WHERE status='running' AND lease_until<=?",(stamp,)).fetchall():
                status='cancelled' if job['cancel_requested'] else 'failed'
                conn.execute("UPDATE local_jobs SET status=?,error=?,fence='',lease_until=0,updated_at=? WHERE id=?",(status,'Worker lease expired; no automatic retry',now(),job['id']));self.event(conn,job,status,'Worker lease expired; outcome unknown')
            if conn.execute("SELECT 1 FROM local_jobs WHERE status='running'").fetchone():return None
            for job in conn.execute("SELECT * FROM local_jobs WHERE status='queued' ORDER BY created_at,id").fetchall():
                if not self.current(conn,job):self.cancel(conn,job,'Task changed before execution');continue
                fence=uuid.uuid4().hex
                conn.execute("UPDATE local_jobs SET status='running',attempt=attempt+1,fence=?,lease_until=?,updated_at=? WHERE id=?",(fence,stamp+job['timeout_seconds']+10,now(),job['id']))
                claimed=self.row(conn,job['id']);self.event(conn,claimed,'running','Local text-only worker claimed a lease');return dict(claimed)
        return None

    def should_stop(self,job):
        with self.store.connection() as conn:
            current=self.row(conn,job['id'])
            return current['status']!='running' or current['fence']!=job['fence'] or bool(current['cancel_requested']) or not self.current(conn,current) or current['lease_until']<=self.clock()

    def finish(self,job_id,fence,outcome,error='',cancelled=False):
        from .store import now
        with self.store.connection(True) as conn:
            job=self.row(conn,job_id)
            if job['status']!='running' or job['fence']!=fence or job['lease_until']<=self.clock():return False
            cancelled=cancelled or bool(job['cancel_requested']) or not self.current(conn,job)
            result='';usage={};truncated=False
            if cancelled:status='cancelled';error='Local request closed; draft discarded. Ollama may take time to stop.'
            elif isinstance(outcome,dict):
                result=outcome.get('draft','');usage=outcome.get('usage',{});truncated=outcome.get('truncated',False)
                if not isinstance(result,str) or not result.strip() or len(result)>MAX_RESPONSE or CREDENTIAL.search(result) or not isinstance(usage,dict) or any(type(v) is not int and v is not None or type(v) is int and not 0<=v<=1_000_000 for v in usage.values()) or set(usage)!={'input_tokens','output_tokens'} or type(truncated) is not bool or (usage.get('output_tokens') is not None and usage['output_tokens']>job['max_tokens']) or (usage.get('input_tokens') is not None and usage['input_tokens']>NUM_CTX):
                    status='failed';error='Invalid worker result';result='';usage={};truncated=False
                else:status='succeeded';error=''
            else:status='failed';error=(error or 'Local call failed; no draft stored')[:240]
            conn.execute("UPDATE local_jobs SET status=?,result=?,usage=?,truncated=?,error=?,fence='',lease_until=0,updated_at=? WHERE id=?",(status,result,json.dumps(usage),int(truncated),error,now(),job_id));self.event(conn,job,status,error or 'Unverified draft available for owner review');return True


def run_child(execution,job,stop):
    payload={k:job[k] for k in ('model','digest','brief','max_tokens','role','deliverable')}
    payload['dependencies']=json.loads(job['dependencies'])
    child=None;deadline=time.monotonic()+job['timeout_seconds']
    try:
        child=subprocess.Popen([sys.executable,'-m','agentdesk.local_inference'],cwd=Path(__file__).resolve().parent.parent,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env={'PATH':'/usr/bin:/bin','PYTHONUTF8':'1'})
        data=json.dumps(payload,ensure_ascii=False).encode()
        while True:
            if stop.is_set() or execution.should_stop(job):
                child.kill();child.communicate();execution.finish(job['id'],job['fence'],None,cancelled=True);return
            remaining=deadline-time.monotonic()
            if remaining<=0:
                child.kill();child.communicate();execution.finish(job['id'],job['fence'],None,'Local time limit reached; request closed, outcome unknown');return
            try:
                stdout,_=child.communicate(input=data,timeout=min(.25,remaining));break
            except subprocess.TimeoutExpired:data=None
        if child.returncode or len(stdout)>64_000:raise ValueError('Local worker failed or exceeded response cap')
        envelope=json.loads(stdout)
        if envelope.get('ok') is True:execution.finish(job['id'],job['fence'],envelope['result'])
        else:
            reason=envelope.get('error');safe_errors={'Required local model not installed; no download or cloud fallback','Model cannot be verified as local','Remote inference forbidden','Local model changed since approval; create another plan','Local Ollama unavailable or timed out; no model downloaded','Unfinished response or unexpected tool call','Empty, oversized or credential-shaped draft','Model reported output above planned cap','Model reported input above context limit'}
            execution.finish(job['id'],job['fence'],None,reason if isinstance(reason,str) and reason in safe_errors else 'Local inference failed; check model availability, budget or response format')
    except (OSError,ValueError,TypeError,KeyError):
        execution.finish(job['id'],job['fence'],None,'Local worker failed; no draft stored')
    finally:
        if child is not None and child.poll() is None:child.kill();child.communicate()


class LocalWorker:
    """One local worker per SQLite database; explicit approval for each attempt."""
    def __init__(self,execution,runner=run_child,scheduler=None):
        self.execution=execution;self.runner=runner;self.scheduler=scheduler;self.last_tick=0.;self.stop_event=threading.Event();self.thread=threading.Thread(target=self.worker,name='agentdesk-local',daemon=True)
    def start(self):self.thread.start()
    def stop(self):
        self.stop_event.set()
        if self.thread.is_alive():self.thread.join(timeout=3)
    def worker(self):
        while not self.stop_event.is_set():
            try:
                if self.scheduler and time.monotonic()-self.last_tick>=1:
                    self.last_tick=time.monotonic()
                    try:self.scheduler.tick()
                    except Exception:pass # Manual queue must remain usable when the scheduler fails.
                job=self.execution.claim()
                if job:self.runner(self.execution,job,self.stop_event)
                else:self.stop_event.wait(.3)
            except Exception:
                # Avoid printing private briefs, results or provider bodies. Lease recovery handles interruption.
                self.stop_event.wait(1)
