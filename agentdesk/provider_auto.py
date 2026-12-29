"""One explicitly approved, bounded run of text-only specialist drafts.

No worktree edits, provider substitution, unreviewed output adoption, retry,
or approval of unknown repository content. The approval policy is durable;
actual provider calls still pass the normal queue and identity checks.
"""
from __future__ import annotations
import json
import time
from .doctor import fingerprint
from .handoff import CREDENTIAL
from .provider_transport import binary_identity,claude_profile

SCHEMA="""CREATE TABLE IF NOT EXISTS provider_auto_grants(
 run_id TEXT PRIMARY KEY REFERENCES runs(id),state TEXT NOT NULL,manifest TEXT NOT NULL,fingerprint TEXT NOT NULL,
 expires_at REAL NOT NULL,note TEXT NOT NULL,updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS provider_auto_jobs(
 run_id TEXT NOT NULL REFERENCES provider_auto_grants(run_id),task_id TEXT NOT NULL REFERENCES tasks(id),task_epoch INTEGER NOT NULL,
 job_id TEXT NOT NULL UNIQUE REFERENCES provider_jobs(id),PRIMARY KEY(run_id,task_id,task_epoch));
"""
ACTIVE=('active','paused')
TTL=1800


def summary(conn,rid):
    row=conn.execute('SELECT * FROM provider_auto_grants WHERE run_id=?',(rid,)).fetchone()
    if row is None:return None
    plan=json.loads(row['manifest']);jobs=[dict(r) for r in conn.execute('''SELECT j.id,j.task_id,j.status,j.provider,j.role FROM provider_auto_jobs a JOIN provider_jobs j ON j.id=a.job_id WHERE a.run_id=? ORDER BY j.created_at,j.id''',(rid,))]
    return {'state':row['state'],'note':row['note'],'expires_at':row['expires_at'],'max_calls':plan['max_calls'],'remaining':max(0,plan['max_calls']-len(jobs)),'jobs':jobs}

from .model_routing import select_model


class ProviderAuto:
    def __init__(self,store,clock=time.time):self.store=store;self.clock=clock
    def _policy(self,conn,rid,max_calls,timeout):
        if type(max_calls) is not int or not 1<=max_calls<=4 or type(timeout) is not int or timeout not in (30,60,90,120):raise ValueError('Choose a bounded call count and time limit')
        run=conn.execute('SELECT r.*,p.name project_name,p.path FROM runs r JOIN projects p ON p.id=r.project_id WHERE r.id=?',(rid,)).fetchone()
        if not run:raise ValueError('Unknown task')
        if conn.execute('SELECT 1 FROM adaptive_routes WHERE run_id=?',(rid,)).fetchone():raise ValueError('Use the approved adaptive route controls')
        plan=json.loads(run['snapshot']).get('orchestration');
        if not plan:raise ValueError('Create a task from a goal before enabling supervised execution')
        brief='\n'.join(x for x in (plan['goal'],('Ограничения: '+plan['constraints']) if plan.get('constraints') else '') if x)
        if not brief or len(brief)>1600 or CREDENTIAL.search(brief):raise ValueError('Task goal or constraints are too large or contain possible credentials')
        entries=[];manual=[]
        for task in conn.execute('SELECT * FROM tasks WHERE run_id=? ORDER BY ordinal',(rid,)):
            if task['status'] in ('done','skipped'):continue
            spec=json.loads(task['spec']);a=spec.get('assignment') or {};role=a.get('role');provider=a.get('provider');kind=plan.get('kind')
            # Code implementation, independent diff review and test evidence
            # must remain in their dedicated isolated-worktree workflows.
            code=bool(run['path']) and (kind in ('development','debug') and task['step_key'] in ('produce','review','verify') or role in ('engineer','developer','ios-developer') and task['step_key'] not in ('plan','review','verify','test'))
            if code or task['status']!='pending' or a.get('availability')!='registered' or provider not in ('codex','claude') or not a.get('digest') or spec['roles']!=[role] or role in ('owner','main-session'):
                manual.append({'task_id':task['id'],'title':spec['title'],'reason':'code_or_check_requires_explicit_approval' if code else 'owner_or_unregistered'});continue
            entries.append({'task_id':task['id'],'title':spec['title'],'epoch':task['attempt']+1,'provider':provider,'role':role,'model':select_model(provider,a['model'],task['step_key'],spec,brief),'digest':a['digest']})
        if not entries:raise ValueError('No registered eligible text stages; select a registered provider role first')
        return {'run_id':rid,'project_id':run['project_id'],'project_name':run['project_name'],'snapshot_digest':fingerprint(json.loads(run['snapshot'])),'brief':brief,'tasks':entries,'manual_tasks':manual,
                'max_calls':min(max_calls,len(entries)),'requested_max_calls':max_calls,'timeout_seconds':timeout,'duration_seconds':TTL,'scope':'text_drafts_only','dependencies':'owner_reviewed_reports_only','dispatch_independent_ready_stages':True,'project_files':False,'auto_accept':False,'retry':False}
    def preview(self,rid,max_calls,timeout):
        with self.store.connection() as conn:
            if summary(conn,rid):raise ValueError('An automatic grant already exists for this run')
            policy=self._policy(conn,rid,max_calls,timeout)
        providers={p:self.store.provider_execution.discovery(p) for p in sorted({t['provider'] for t in policy['tasks']})}
        manifest=policy|{'providers':providers};return {'manifest':manifest,'fingerprint':fingerprint(manifest)}
    def start(self,rid,max_calls,timeout,expected):
        from .store import now
        def existing(conn):
            row=conn.execute('SELECT fingerprint,manifest FROM provider_auto_grants WHERE run_id=?',(rid,)).fetchone()
            if not row:return None
            saved=json.loads(row['manifest'])
            if expected!=row['fingerprint'] or type(max_calls) is not int or type(timeout) is not int or saved['requested_max_calls']!=max_calls or saved['timeout_seconds']!=timeout:raise ValueError('Grant already exists; no new request authorized')
            return summary(conn,rid)
        with self.store.connection() as conn:
            if (prior:=existing(conn)) is not None:return prior
        try:report=self.preview(rid,max_calls,timeout)
        except ValueError:
            with self.store.connection() as conn:
                if (prior:=existing(conn)) is not None:return prior
            raise
        manifest=report['manifest']
        if expected!=report['fingerprint']:raise ValueError('Plan, provider or grant changed; review again')
        with self.store.connection(True) as conn:
            if (prior:=existing(conn)) is not None:return prior
            current=self._policy(conn,rid,max_calls,timeout)|{'providers':manifest['providers']}
            if fingerprint(current)!=expected:raise ValueError('Task plan changed before approval')
            conn.execute('INSERT INTO provider_auto_grants VALUES (?,?,?,?,?,?,?)',(rid,'active',json.dumps(current,ensure_ascii=False),expected,self.clock()+TTL,'waiting',now()))
            self.store.event(conn,rid,None,'auto_provider_authorized',{'max_calls':current['max_calls'],'scope':'text_drafts_only','expires_seconds':TTL,'human_review_required':True});return summary(conn,rid)
    def _state(self,conn,row,state,note):
        from .store import now
        if row['state']==state and row['note']==note:return
        conn.execute('UPDATE provider_auto_grants SET state=?,note=?,updated_at=? WHERE run_id=?',(state,note,now(),row['run_id']))
        if row['state']!=state:self.store.event(conn,row['run_id'],None,'auto_provider_'+state,{'reason':note})
    def _cancel(self,conn,rid,queued_only=False):
        states="('planned','queued')" if queued_only else "('planned','queued','running')"
        for j in conn.execute(f'SELECT j.* FROM provider_auto_jobs a JOIN provider_jobs j ON j.id=a.job_id WHERE a.run_id=? AND j.status IN {states}',(rid,)).fetchall():self.store.provider_execution.cancel(conn,j,'Automatic grant paused, stopped or expired')
    def action(self,rid,action):
        with self.store.connection(True) as conn:
            row=conn.execute('SELECT * FROM provider_auto_grants WHERE run_id=?',(rid,)).fetchone()
            if not row or row['state'] not in ACTIVE:raise ValueError('No active grant')
            if action=='pause' and row['state']=='active':self._state(conn,row,'paused','owner_paused')
            elif action=='resume' and row['state']=='paused' and self.clock()<row['expires_at']:self._state(conn,row,'active','waiting')
            elif action=='stop':self._state(conn,row,'stopped','owner_stopped');self._cancel(conn,rid)
            else:raise ValueError('Grant transition not allowed')
            return summary(conn,rid)
    def _grant_for_job(self,conn,jid):return conn.execute('SELECT g.* FROM provider_auto_jobs a JOIN provider_auto_grants g ON g.run_id=a.run_id WHERE a.job_id=?',(jid,)).fetchone()
    def check_launch(self,conn,jid):
        row=self._grant_for_job(conn,jid)
        if not row:return True
        if row['state']=='paused' and self.clock()<row['expires_at']:return False
        grant=json.loads(row['manifest'])
        if row['state']!='active' or self.clock()>=row['expires_at'] or fingerprint(grant)!=row['fingerprint']:raise ValueError('Automatic authorization is no longer active')
        job=conn.execute('SELECT * FROM provider_jobs WHERE id=?',(jid,)).fetchone();manifest=json.loads(job['manifest'])
        entry=next((x for x in grant['tasks'] if x['task_id']==job['task_id'] and x['epoch']==job['task_epoch']),None)
        if not entry or any(entry[k]!=job[k] for k in ('provider','role','model')) or entry['digest']!=manifest['definition_digest'] or grant['providers'][job['provider']]['identity']!=manifest['identity'] or manifest.get('auth_profile','default')!=grant['providers'][job['provider']].get('auth_profile','default'):
            raise ValueError('Queued job exceeds its grant')
        return True
    def running_allowed(self,conn,jid):
        row=self._grant_for_job(conn,jid)
        return row is None or row['state'] in ACTIVE and self.clock()<row['expires_at']
    def tick(self):
        with self.store.connection() as conn:
            if not conn.execute("SELECT 1 FROM provider_auto_grants WHERE state IN ('active','paused') LIMIT 1").fetchone():return None
        with self.store.connection(True) as conn:
            for row in conn.execute("SELECT * FROM provider_auto_grants WHERE state IN ('active','paused') ORDER BY updated_at LIMIT 20").fetchall():
                if self.clock()>=row['expires_at']:
                    self._state(conn,row,'expired','expired');self._cancel(conn,row['run_id']);continue
                if row['state']!='active':continue
                conn.execute('SAVEPOINT auto_provider')
                try:
                    result=self._dispatch(conn,row);conn.execute('RELEASE auto_provider')
                except (ValueError,TypeError,KeyError,OSError):
                    conn.execute('ROLLBACK TO auto_provider');conn.execute('RELEASE auto_provider');self._state(conn,row,'paused','changed_or_invalid');continue
                if result:return result
    def _dispatch(self,conn,row):
        rid=row['run_id'];grant=json.loads(row['manifest']);q=self.store.provider_execution
        if fingerprint(grant)!=row['fingerprint']:raise ValueError('Grant identity changed')
        tasks=conn.execute('SELECT * FROM tasks WHERE run_id=? ORDER BY ordinal',(rid,)).fetchall();run=conn.execute('SELECT snapshot FROM runs WHERE id=?',(rid,)).fetchone()
        if fingerprint(json.loads(run['snapshot']))!=grant['snapshot_digest']:raise ValueError('Workflow changed')
        if any(t['status'] in ('failed','cancelled') for t in tasks):self._state(conn,row,'paused','task_failed');return
        jobs=conn.execute('SELECT j.* FROM provider_auto_jobs a JOIN provider_jobs j ON j.id=a.job_id WHERE a.run_id=?',(rid,)).fetchall()
        if any(j['status'] in ('failed','cancelled') for j in jobs):self._state(conn,row,'paused','call_failed_no_retry');return
        if any(j['status'] in ('planned','queued','running') for j in jobs):self._state(conn,row,'active','running');return
        unreviewed={j['task_id'] for j in jobs if j['status']=='succeeded' and not j['adopted_at']}
        awaiting_owner=bool(unreviewed) or any(t['status']=='awaiting_approval' for t in tasks)
        # Old manifests retain their original semantics. New grants may start
        # independent ready steps while another draft is waiting for review;
        # successors still require an owner-reviewed dependency report.
        independent=grant.get('dispatch_independent_ready_stages') is True
        if any(j['task_id'] in unreviewed and not q.current(conn,j) for j in jobs if j['status']=='succeeded' and not j['adopted_at']):raise ValueError('Draft attempt changed before review')
        if awaiting_owner and (not independent or len(jobs)>=grant['max_calls']):
            self._state(conn,row,'active','owner_review');return
        if len(jobs)>=grant['max_calls']:self._state(conn,row,'complete','budget_used');return
        authorized={a['task_id']:a for a in grant['tasks']}
        if all(t['status'] in ('done','skipped') for t in tasks if t['id'] in authorized):self._state(conn,row,'complete','eligible_steps_done');return
        manual_ready=False
        for t in tasks:
            if t['status']!='pending' or t['id'] in unreviewed or not self.store.readiness(t,tasks)[0]:continue
            a=authorized.get(t['id'])
            if not a:manual_ready=True;continue
            if t['attempt']+1!=a['epoch']:raise ValueError('Task attempt changed')
            if conn.execute('SELECT 1 FROM provider_jobs WHERE task_id=? AND task_epoch=?',(t['id'],a['epoch'])).fetchone():raise ValueError('Task already attempted')
            if q.conflict(conn,t['id']):self._state(conn,row,'active','other_execution');return
            _,_,spec,definition=q.eligibility(conn,t['id'],a['provider'],a['role'])
            cli=grant['providers'][a['provider']]
            if definition['digest']!=a['digest'] or select_model(a['provider'],definition['model'],t['step_key'],spec,grant['brief'])!=a['model'] or binary_identity(cli['identity']['path'])!=cli['identity'] or a['provider']=='claude' and claude_profile()!=cli.get('auth_profile','default'):raise ValueError('Provider or definition changed')
            job=q.plan_in(conn,t['id'],a['provider'],a['role'],grant['brief'],grant['timeout_seconds'],True,cli)
            if job['model']!=a['model']:raise ValueError('Model changed since approval')
            q.queue_in(conn,q.row(conn,job['id']),'Covered by bounded run authorization')
            conn.execute('INSERT INTO provider_auto_jobs VALUES (?,?,?,?)',(rid,t['id'],a['epoch'],job['id']));self.store.event(conn,rid,t['id'],'auto_provider_queued',{'job_id':job['id'],'provider':a['provider'],'role':a['role']});self._state(conn,row,'active','running');return job['id']
        self._state(conn,row,'active','owner_review' if awaiting_owner else 'manual_step' if manual_ready else 'waiting')
        return None
