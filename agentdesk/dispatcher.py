"""Bounded, owner-authorized workflow dispatch. Never launches cloud models automatically."""
from __future__ import annotations
import json
from .local_execution import MAX_CALLS,TIMEOUTS,MAX_TEXT
from .handoff import CREDENTIAL

SCHEMA="""
CREATE TABLE IF NOT EXISTS auto_runs(
 run_id TEXT PRIMARY KEY REFERENCES runs(id), state TEXT NOT NULL CHECK(state IN ('active','paused','stopped','complete')),
 brief TEXT NOT NULL, model TEXT NOT NULL,digest TEXT NOT NULL,max_jobs INTEGER NOT NULL,max_tokens INTEGER NOT NULL,
 timeout_seconds INTEGER NOT NULL,note TEXT NOT NULL,updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auto_dispatches(
 run_id TEXT NOT NULL REFERENCES auto_runs(run_id), task_id TEXT NOT NULL REFERENCES tasks(id),task_epoch INTEGER NOT NULL,
 job_id TEXT NOT NULL UNIQUE REFERENCES local_jobs(id),PRIMARY KEY(run_id,task_id,task_epoch)
);
"""

def summary(conn,run_id):
    row=conn.execute('SELECT * FROM auto_runs WHERE run_id=?',(run_id,)).fetchone()
    if row is None:return None
    result=dict(row)
    result['jobs']=[dict(x) for x in conn.execute('SELECT d.task_id,d.task_epoch,d.job_id,j.status FROM auto_dispatches d JOIN local_jobs j ON j.id=d.job_id WHERE d.run_id=? ORDER BY j.created_at,j.id',(run_id,))]
    result['remaining']=max(0,result['max_jobs']-len(result['jobs']))
    result.pop('digest');return result

class Dispatcher:
    def __init__(self,store):self.store=store
    def _run(self,conn,run_id):
        run=conn.execute('SELECT r.*,p.path FROM runs r JOIN projects p ON p.id=r.project_id WHERE r.id=?',(run_id,)).fetchone()
        if run is None:raise ValueError('Unknown process')
        if run['path'] is not None:raise ValueError('Automatic local text dispatch is limited to virtual projects; no project files sent')
        return run

    def start(self,run_id,brief,max_jobs,max_tokens,timeout_seconds):
        from .store import short,now
        brief=short(brief,'Shared explicit local brief',MAX_TEXT)
        if CREDENTIAL.search(brief):raise ValueError('Possible credential in shared brief')
        if type(max_jobs) is not int or not 1<=max_jobs<=MAX_CALLS or type(max_tokens) is not int or not 64<=max_tokens<=512 or type(timeout_seconds) is not int or timeout_seconds not in TIMEOUTS:
            raise ValueError('Invalid dispatch bounds')
        with self.store.connection() as conn:
            self._run(conn,run_id)
            if summary(conn,run_id) is not None:raise ValueError('Dispatcher already configured; resume or create a new process')
        model=self.store.local_execution.model_info() # Only checks an already installed model; no generation.
        with self.store.connection(True) as conn:
            self._run(conn,run_id)
            if summary(conn,run_id) is not None:raise ValueError('Dispatcher already configured')
            if conn.execute("SELECT 1 FROM tasks WHERE run_id=? AND status NOT IN ('done','skipped','cancelled')",(run_id,)).fetchone() is None:raise ValueError('No remaining tasks')
            conn.execute('INSERT INTO auto_runs VALUES (?,?,?,?,?,?,?,?,?,?)',(run_id,'active',brief,model['model'],model['digest'],max_jobs,max_tokens,timeout_seconds,'Waiting for the dispatcher',now()))
            self.store.event(conn,run_id,None,'dispatch_authorized',{'mode':'local_ollama','max_jobs':max_jobs,'max_tokens':max_tokens,'timeout_seconds':timeout_seconds,'owner_review_required':True})
            return summary(conn,run_id)

    def set_state(self,conn,row,state,note):
        from .store import now
        if row['state']==state and row['note']==note:return
        conn.execute('UPDATE auto_runs SET state=?,note=?,updated_at=? WHERE run_id=?',(state,note,now(),row['run_id']))
        if row['state']!=state:self.store.event(conn,row['run_id'],None,'dispatch_'+state,{'reason':note})

    def action(self,run_id,action):
        with self.store.connection(True) as conn:
            row=conn.execute('SELECT * FROM auto_runs WHERE run_id=?',(run_id,)).fetchone()
            if row is None:raise ValueError('No authorized dispatcher')
            if action=='pause' and row['state']=='active':self.set_state(conn,row,'paused','Owner paused further dispatch; already authorized job may finish')
            elif action=='resume' and row['state']=='paused':self.set_state(conn,row,'active','Owner resumed within the original limits')
            elif action=='stop' and row['state'] in ('paused','active'):
                self.set_state(conn,row,'stopped','Owner stopped automatic dispatch')
                for job in conn.execute("SELECT j.* FROM local_jobs j JOIN auto_dispatches d ON d.job_id=j.id WHERE d.run_id=? AND j.status IN ('planned','queued','running')",(run_id,)).fetchall():self.store.local_execution.cancel(conn,job,'Automatic dispatch stopped by owner')
            else:raise ValueError('Dispatcher transition not allowed')
            return summary(conn,run_id)

    def tick(self):
        # Avoid write transactions when no authorized runs exist.
        with self.store.connection() as conn:
            if not conn.execute("SELECT 1 FROM auto_runs WHERE state='active' LIMIT 1").fetchone():return None
        with self.store.connection(True) as conn:
            rows=conn.execute("SELECT * FROM auto_runs WHERE state='active' ORDER BY updated_at,run_id LIMIT 20").fetchall()
            for row in rows:
                try:result=self._dispatch(conn,row)
                except (ValueError,TypeError,KeyError):
                    self.set_state(conn,row,'paused','Workflow state requires owner intervention');continue
                if result:return result
        return None

    def _dispatch(self,conn,row):
        from .store import now
        rid=row['run_id'];self._run(conn,rid)
        tasks=conn.execute('SELECT * FROM tasks WHERE run_id=? ORDER BY ordinal',(rid,)).fetchall()
        if all(t['status'] in ('done','skipped') for t in tasks):self.set_state(conn,row,'complete','All workflow steps accepted');return
        if any(t['status'] in ('failed','cancelled') for t in tasks):self.set_state(conn,row,'paused','A step failed, was cancelled or needs rework');return
        if any(t['status']=='awaiting_approval' for t in tasks):self.set_state(conn,row,'active','Waiting for owner approval');return
        if conn.execute("SELECT 1 FROM local_jobs WHERE run_id=? AND status IN ('planned','queued','running')",(rid,)).fetchone() or conn.execute("SELECT 1 FROM execution_jobs WHERE run_id=? AND status IN ('planned','queued','running')",(rid,)).fetchone():self.set_state(conn,row,'active','Waiting for the current job');return
        if conn.execute("SELECT 1 FROM provider_jobs WHERE run_id=? AND status IN ('planned','queued','running')",(rid,)).fetchone():self.set_state(conn,row,'active','Waiting for the current job');return
        if any(t['status']=='running' for t in tasks):self.set_state(conn,row,'active','Waiting for manually started work');return
        for t in tasks:
            if t['status']!='pending' or not self.store.readiness(t,tasks)[0]:continue
            spec=json.loads(t['spec']);roles=spec['roles']
            if roles==['owner']:
                self.set_state(conn,row,'active','Waiting for final owner acceptance');return
            if len(roles)!=1 or roles[0] in ('owner','main-session'):
                self.set_state(conn,row,'paused','An ambiguous assignment needs owner selection');return
            epoch=t['attempt']+1
            external=conn.execute('SELECT status FROM provider_jobs WHERE task_id=? AND task_epoch=? ORDER BY created_at DESC,id DESC LIMIT 1',(t['id'],epoch)).fetchone()
            if external:
                if external['status']=='succeeded':self.set_state(conn,row,'active','Waiting for owner review of the draft');return
                self.set_state(conn,row,'paused','Previous attempt needs owner intervention; no automatic retry');return
            existing=conn.execute('SELECT status FROM local_jobs WHERE task_id=? AND task_epoch=? ORDER BY created_at DESC,id DESC LIMIT 1',(t['id'],epoch)).fetchone()
            if existing:
                if existing['status']=='succeeded':self.set_state(conn,row,'active','Waiting for owner review of the draft');return
                self.set_state(conn,row,'paused','Previous attempt needs owner intervention; no automatic retry');return
            if conn.execute('SELECT 1 FROM auto_dispatches WHERE run_id=? AND task_id=? AND task_epoch=?',(rid,t['id'],epoch)).fetchone():
                self.set_state(conn,row,'paused','Task was already dispatched for this attempt');return
            if len(summary(conn,rid)['jobs'])>=row['max_jobs']:
                self.set_state(conn,row,'paused','Authorized automatic dispatch budget exhausted');return
            # A savepoint guarantees the plan, queue entry and dispatch record are indivisible.
            conn.execute('SAVEPOINT dispatch_job')
            try:
                local=self.store.local_execution
                job=local.plan_in(conn,t['id'],roles[0],row['brief'],row['max_tokens'],row['timeout_seconds'],True,{'model':row['model'],'digest':row['digest']},strict_dependencies=True)
                local.queue_in(conn,local.row(conn,job['id']),'Covered by bounded owner-approved automatic dispatch')
                conn.execute('INSERT INTO auto_dispatches VALUES (?,?,?,?)',(rid,t['id'],epoch,job['id']))
                self.store.event(conn,rid,t['id'],'dispatch_queued',{'job_id':job['id'],'role':roles[0],'epoch':epoch})
                conn.execute('RELEASE dispatch_job')
            except ValueError:
                conn.execute('ROLLBACK TO dispatch_job');conn.execute('RELEASE dispatch_job')
                self.set_state(conn,row,'paused','Task limits, conflict or dependency report prevent safe dispatch');return
            self.set_state(conn,row,'active','Assigned '+roles[0]+'; draft must be reviewed')
            return job['id']
        self.set_state(conn,row,'active','No eligible task yet; dependencies or owner decision pending')
