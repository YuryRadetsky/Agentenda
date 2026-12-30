"""Review, accept, reject or close one approved code task.

Every decision goes through the existing adoption and workflow checks; this
module only collects their evidence and runs them in order.
"""
from __future__ import annotations
from . import task_start,worktree_adoption as adoption,worktree_bindings as bindings,worktree_reviewer,worktree_route,worktrees

NOTE='Accepted by the owner in Agentenda after reviewing the diff, tests and independent review'
OPEN=('pending','running','awaiting_approval')
RELEASABLE=('prepared','review_required','failed','cancelled','obsolete')


def load(web,route_id):
    web.record(route_id);bound=bindings.row(web.store,route_id)
    if not bound or bound['run_id']!=task_start.identity(route_id,'run'):raise ValueError('This copy does not belong to a task with one approval')
    return bound['run_id'],web._action('route-status',{'id':route_id})


def open_tasks(store,run_id):
    with store.connection() as conn:
        return [dict(r) for r in conn.execute('SELECT * FROM tasks WHERE run_id=? ORDER BY ordinal',(run_id,)) if r['status'] in OPEN]


def copies(store,run_id):
    with store.connection() as conn:return [dict(r) for r in conn.execute('SELECT id,status FROM worktree_bindings WHERE run_id=?',(run_id,))]


def touched(store,storage,run_id):
    """Any started application may have reached the project, even without a final receipt."""
    return any((storage/c['id']/'apply.claim').exists() for c in copies(store,run_id))


def preview(web,route_id):
    run_id,route=load(web,route_id);store,storage=web.store,web.storage
    attempts=route.get('attempts') or [];last=attempts[-1] if attempts else {}
    job=route.get('final_job_id') or route.get('current_job_id') or route_id
    result={'id':route_id,'run_id':run_id,'job_id':job,'status':route['status'],'stage':route.get('stage'),'local_model':route.get('local_model'),'agent':route.get('agent'),'error':route.get('error'),
            'attempts':len(attempts),'requests':route.get('reserved_model_calls',0),'checks':last.get('checks',[]),
            'changes':[],'patch':None,'patch_truncated':False,'patch_sha256':None,'review':None,'expected':None,
            'blocked':None,'base':None,'current_commit':None,
            'closed':not open_tasks(store,run_id),'touched':touched(store,storage,run_id)}
    if route['status'] in ('starting','running'):return result   # the copy is still being edited
    try:
        report=worktrees.inspect(storage,job);sha=report['patch_sha256']
        result.update({k:report[k] for k in ('changes','patch','patch_truncated','patch_sha256','base')})
        result['review']=worktree_reviewer.status(storage,job,sha).get('report')
    except (ValueError,OSError) as exc:
        result['blocked']=str(exc);return result
    if route.get('final_patch_sha256') and sha!=route['final_patch_sha256']:
        result['blocked']='Reviewed patch changed'
        result['checks']=[check | {'status':'stale','verified':False} for check in result['checks']]
        return result
    if route.get('error')=='Final patch or check evidence is stale':
        result['checks']=[check | {'status':'stale','verified':False} for check in result['checks']]
    if route['status']=='awaiting_owner' and not result['closed']:
        try:result['expected']=adoption.preview(store,storage,job,sha,NOTE,False)['fingerprint']
        except adoption.SourceNotReady as exc:
            result.update(blocked=str(exc),current_commit=exc.check.get('current_commit'))
        except ValueError as exc:result['blocked']=str(exc)
    return result


def idle(web):
    if web.thread and web.thread.is_alive():raise ValueError('Wait until isolated execution and checks finish')


def accept(web,route_id,expected):
    with web.lock:
        idle(web);run_id,route=load(web,route_id);store,storage=web.store,web.storage
        job=route.get('final_job_id')
        if route['status']=='awaiting_owner':
            state=adoption.apply(store,storage,job,route['final_patch_sha256'],NOTE,False,expected)
            if state['status']!='applied':raise ValueError('Application could not be verified; inspect the project and its Git index')
        elif route['status']!='applied':raise ValueError('This result cannot be accepted')
        # Everything below only records the applied patch, so an interrupted acceptance can be repeated.
        receipt=adoption.status(storage,job);task_id=receipt['task_binding']['task_id']
        if any(t['id']==task_id for t in open_tasks(store,run_id)):
            adoption.record_task_result(store,storage,job,NOTE,adoption.can_record_quality(store,storage,job,receipt))
        owner=next((t for t in open_tasks(store,run_id) if t['step_key']=='accept'),None)
        if owner:
            with store.connection(True) as conn:
                tasks=conn.execute('SELECT * FROM tasks WHERE run_id=?',(run_id,)).fetchall()
                if owner['status']=='pending' and store.readiness(owner,tasks)[0]:
                    store.transition_in(conn,owner['id'],'start',expected_attempt=owner['attempt'])
                    store.transition_in(conn,owner['id'],'submit',NOTE,expected_attempt=owner['attempt']+1)
                    store.transition_in(conn,owner['id'],'approve',expected_attempt=owner['attempt']+1)
        return {'run_id':run_id,'complete':not open_tasks(store,run_id)}


def reject(web,route_id,acknowledged=False):
    """Close the task; the project is untouched here and every copy stays on disk."""
    with web.lock:
        run_id,route=load(web,route_id);store,storage=web.store,web.storage
        if route['status'] not in ('awaiting_owner','needs_attention','cancelled','interrupted_unknown'):raise ValueError('Only a stopped or finished task can be closed')
        if getattr(web,'route_active',None)==('route',route_id):raise ValueError('Wait until isolated execution and checks finish')
        if touched(store,storage,run_id) and acknowledged is not True:raise ValueError('The project may already contain these changes; inspect it before closing')
        if route['status']=='interrupted_unknown':worktree_route.cancel(storage,route_id)
        for copy in copies(store,run_id):
            # Refuses while the process may still be alive.
            if copy['status'] in ('running','cancelling'):web._action('recover',{'id':copy['id']})
        with store.connection(True) as conn:
            for task in open_tasks(store,run_id):
                store.transition_in(conn,task['id'],'cancel','Closed by the owner without accepting the result',expected_attempt=task['attempt'])
        for copy in copies(store,run_id):
            if copy['status'] in RELEASABLE:bindings.release(store,copy['id'])
        return {'run_id':run_id,'closed':True}
