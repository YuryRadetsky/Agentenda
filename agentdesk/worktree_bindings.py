"""Transactional task/role binding for an isolated repository execution."""
from __future__ import annotations
import json,uuid
from datetime import datetime,timedelta,timezone
from . import worktrees
from .worktree_runner import LOST_AFTER
from .handoff import CREDENTIAL

SCHEMA="""
CREATE TABLE IF NOT EXISTS worktree_bindings(
 id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id), run_id TEXT NOT NULL REFERENCES runs(id),
 role TEXT NOT NULL, context_digest TEXT NOT NULL, task_epoch INTEGER NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('preparing','prepared','running','cancelling','review_required','failed','cancelled','obsolete','released')),
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS worktree_active_task ON worktree_bindings(task_id)
 WHERE status IN ('preparing','prepared','running','cancelling','review_required');
"""
ACTIVE=('preparing','prepared','running','cancelling','review_required')


def active_for(conn,task_id):
    return conn.execute("SELECT 1 FROM worktree_bindings WHERE task_id=? AND status IN ('preparing','prepared','running','cancelling','review_required')",(task_id,)).fetchone() is not None


def context(store,conn,task_id,role):
    task,epoch,spec,definition=store.provider_execution.eligibility(conn,task_id,'codex',role)
    project=conn.execute('SELECT p.path,p.name FROM runs r JOIN projects p ON p.id=r.project_id WHERE r.id=?',(task['run_id'],)).fetchone()
    if not project['path']:raise ValueError('Worktree execution requires a registered folder-backed project')
    dependencies=[];remaining=1800
    for d in conn.execute('SELECT step_key,status,result FROM tasks WHERE run_id=? ORDER BY ordinal',(task['run_id'],)):
        if d['step_key'] not in spec['dependencies']:continue
        result=d['result']
        if CREDENTIAL.search(result) or len(result)>min(1200,remaining):raise ValueError('Dependency report contains possible credentials or exceeds the context limit')
        dependencies.append({'step':d['step_key'],'report':result});remaining-=len(result)
    return {'task_id':task_id,'run_id':task['run_id'],'task_epoch':epoch,'task_status':task['status'],
            'role':role,'model':definition['model'],'definition_digest':definition['digest'],
            'instructions':definition['instructions'],'deliverable':spec['deliverable'],'title':spec['title'],
            'project':project['path'],'project_name':project['name'],'dependencies':dependencies}


def abandoned(stamp):
    """Older than any launch or copy step can take, including on another server."""
    return datetime.fromisoformat(stamp)<datetime.now(timezone.utc)-timedelta(seconds=LOST_AFTER)


def expire_preparation(store,task_id):
    """Free a task whose copy was interrupted; a late prepare() rejects this state."""
    from .store import now
    with store.connection(True) as conn:
        for r in conn.execute("SELECT * FROM worktree_bindings WHERE task_id=? AND status='preparing'",(task_id,)).fetchall():
            if abandoned(r['updated_at']):
                conn.execute("UPDATE worktree_bindings SET status='failed',updated_at=? WHERE id=?",(now(),r['id']))
                store.event(conn,r['run_id'],task_id,'worktree_failed',{'job_id':r['id'],'role':r['role'],'verified':False,'merged':False})


def preview(store,task_id,role):
    with store.connection() as conn:
        ctx=context(store,conn,task_id,role)
        if store.provider_execution.conflict(conn,task_id):raise ValueError('Task already has an active execution')
    snapshot=worktrees.preview(ctx['project'])
    data={'context':ctx,'snapshot':snapshot}
    return {'manifest':snapshot['manifest'],'task':{k:ctx[k] for k in ('task_id','task_epoch','role','title','project_name','deliverable','model')},
            'fingerprint':worktrees.digest(data),'snapshot_fingerprint':snapshot['fingerprint']}


def prepare(store,task_id,role,expected,storage):
    from .store import now
    plan=preview(store,task_id,role)
    if plan['fingerprint']!=expected:raise ValueError('Task or repository changed; review again')
    jid=uuid.uuid4().hex;stamp=now()
    with store.connection(True) as conn:
        ctx=context(store,conn,task_id,role)
        if worktrees.digest({'context':ctx,'snapshot':{'manifest':plan['manifest'],'fingerprint':plan['snapshot_fingerprint']}})!=expected or store.provider_execution.conflict(conn,task_id):raise ValueError('Task changed or another execution was started')
        conn.execute("INSERT INTO worktree_bindings VALUES (?,?,?,?,?,?,'preparing',?,?)",(jid,task_id,ctx['run_id'],role,worktrees.digest(ctx),ctx['task_epoch'],stamp,stamp))
        store.event(conn,ctx['run_id'],task_id,'worktree_reserved',{'job_id':jid,'role':role,'base':plan['manifest']['commit']})
    try:record=worktrees.prepare(ctx['project'],plan['snapshot_fingerprint'],storage,job_id=jid)
    except (ValueError,OSError):
        with store.connection(True) as conn:conn.execute("UPDATE worktree_bindings SET status='failed',updated_at=? WHERE id=? AND status='preparing'",(now(),jid))
        raise
    with store.connection(True) as conn:
        row=conn.execute('SELECT * FROM worktree_bindings WHERE id=?',(jid,)).fetchone()
        if row['status']!='preparing':raise ValueError('Task changed during creation; retained isolated copy is obsolete')
        try:ctx_new=context(store,conn,task_id,role)
        except ValueError:ctx_new=None
        if ctx_new is None or worktrees.digest(ctx_new)!=row['context_digest']:
            conn.execute("UPDATE worktree_bindings SET status='obsolete',updated_at=? WHERE id=?",(now(),jid));obsolete=True
        else:
            conn.execute("UPDATE worktree_bindings SET status='prepared',updated_at=? WHERE id=?",(now(),jid));store.event(conn,row['run_id'],task_id,'worktree_prepared',{'job_id':jid,'role':role});obsolete=False
    if obsolete:raise ValueError('Task changed during creation; retained isolated copy is obsolete')
    return record|{'task':plan['task']}


def row(store,jid):
    with store.connection() as conn:
        r=conn.execute('SELECT * FROM worktree_bindings WHERE id=?',(jid,)).fetchone()
        return dict(r) if r else None


def get_context(store,jid,expected_status='prepared'):
    with store.connection() as conn:
        r=conn.execute('SELECT * FROM worktree_bindings WHERE id=?',(jid,)).fetchone()
        if r is None:return None
        if r['status']!=expected_status:raise ValueError('Workflow task binding is not current')
        ctx=context(store,conn,r['task_id'],r['role'])
        if worktrees.digest(ctx)!=r['context_digest']:raise ValueError('Task or assigned role changed since preparation')
        return ctx


def begin(store,jid):
    from .store import now
    with store.connection(True) as conn:
        r=conn.execute('SELECT * FROM worktree_bindings WHERE id=?',(jid,)).fetchone()
        if r is None:return None
        if r['status']!='prepared':raise ValueError('Task binding is not ready')
        ctx=context(store,conn,r['task_id'],r['role'])
        if worktrees.digest(ctx)!=r['context_digest']:raise ValueError('Task or role changed; prepare again')
        conn.execute("UPDATE worktree_bindings SET status='running',updated_at=? WHERE id=?",(now(),jid));store.event(conn,r['run_id'],r['task_id'],'worktree_running',{'job_id':jid,'role':r['role']});return ctx


def current(store,jid):
    try:return get_context(store,jid,'running') is not None
    except (ValueError,OSError):return False


def finish(store,jid,outcome):
    from .store import now
    status=outcome if outcome in ('review_required','failed','cancelled') else 'failed'
    with store.connection(True) as conn:
        r=conn.execute('SELECT * FROM worktree_bindings WHERE id=?',(jid,)).fetchone()
        if r is None or r['status'] not in ('running','cancelling'):return
        if r['status']=='cancelling':status='obsolete'
        else:
            try:ctx=context(store,conn,r['task_id'],r['role'])
            except (ValueError,OSError):ctx=None
            if ctx is None or worktrees.digest(ctx)!=r['context_digest']:status='obsolete'
        conn.execute('UPDATE worktree_bindings SET status=?,updated_at=? WHERE id=?',(status,now(),jid));store.event(conn,r['run_id'],r['task_id'],'worktree_'+status,{'job_id':jid,'role':r['role'],'verified':False,'merged':False})


def invalidate(conn,task_id):
    from .store import now
    conn.execute("UPDATE worktree_bindings SET status=CASE WHEN status='running' THEN 'cancelling' WHEN status='cancelling' THEN 'cancelling' ELSE 'obsolete' END,updated_at=? WHERE task_id=? AND status IN ('preparing','prepared','running','cancelling','review_required')",(now(),task_id))


def release(store,jid):
    from .store import now
    with store.connection(True) as conn:
        r=conn.execute('SELECT * FROM worktree_bindings WHERE id=?',(jid,)).fetchone()
        if r is None or r['status'] not in ('prepared','review_required','failed','cancelled','obsolete'):raise ValueError('Cannot release an active running task')
        conn.execute("UPDATE worktree_bindings SET status='released',updated_at=? WHERE id=?",(now(),jid));store.event(conn,r['run_id'],r['task_id'],'worktree_released',{'job_id':jid,'files_retained':True})
    return {'id':jid,'status':'released','files_retained':True}
