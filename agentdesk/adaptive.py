"""Owner-approved, bounded routing for verifiable text tasks."""
import argparse
import json
from pathlib import Path
import re
import threading
import time

from .benchmark import CASES, grade
from .doctor import fingerprint
from .model_routing import LIGHT, available
from .safe_io import strict_json

STRONG = 'gpt-6.3-astra'
LEVELS = {'buttons':'simple','events':'medium','assignment':'complex'}
FIELDS = ('JSON structure','ok','tokens','failed')


def first_model(level):
    return {'simple':LIGHT,'medium':LIGHT,'complex':STRONG}[level]


def same_json(a, b):
    """JSON equality: 1 equals 1.0, but never true, at any depth."""
    if isinstance(a,list) and isinstance(b,list):
        return len(a)==len(b) and all(map(same_json,a,b))
    if isinstance(a,dict) and isinstance(b,dict):
        return a.keys()==b.keys() and all(same_json(a[k],b[k]) for k in a)
    return isinstance(a,bool)==isinstance(b,bool) and a==b


def validate_result(spec, text):
    if spec['benchmark']!='structured':
        return grade(spec['benchmark'],text)
    fields=spec['required']
    types={'string':str,'integer':int,'boolean':bool,'array':list}
    try:
        result=strict_json(text)
        return [isinstance(result,dict) and type(result.get(k)) is types[t]
                and (k not in spec['expected'] or same_json(result[k],spec['expected'][k]))
                for k,t in fields.items()]
    except (ValueError,RecursionError):
        return [False]*len(fields)


def custom_plan(project_id, task, budget):
    from .handoff import CREDENTIAL
    if not isinstance(task,dict) or not {'title','brief','level','required'}<=set(task)<={'title','brief','level','required','expected'} or not isinstance(task['title'],str) or not isinstance(task['brief'],str) or len(json.dumps(task,ensure_ascii=False))>12000:raise ValueError('Invalid structured task')
    level=task['level']
    if level not in ('simple','medium','complex') or type(budget) is not int or budget not in (1,2):
        raise ValueError('Choose a level and one or two calls')
    required=task['required']
    if not isinstance(required,dict) or not 1<=len(required)<=12 or not all(
            re.fullmatch('[a-zA-Z][a-zA-Z0-9_]{0,39}',k) and v in ('string','integer','boolean','array')
            for k,v in required.items()):
        raise ValueError('Invalid JSON field rules')
    expected=task.get('expected',{})
    if not isinstance(expected,dict) or not expected.keys()<=required.keys():
        raise ValueError('Invalid expected fields')
    if not all(validate_result({'benchmark':'structured','required':{k:required[k] for k in expected},
                               'expected':expected},json.dumps(expected))):
        raise ValueError('Expected field type mismatch')
    title=task['title'].strip()
    brief=task['brief'].strip()
    if not title or not brief or len(title)>100 or CREDENTIAL.search(json.dumps(task,ensure_ascii=False)):
        raise ValueError('Invalid title, brief or possible credentials')
    brief+='\nReturn only JSON. Required fields: '+json.dumps(required,sort_keys=True)
    if len(brief)>1600:raise ValueError('Brief too long')
    model=first_model(level)
    models=[LIGHT,STRONG] if level=='medium' and budget==2 else [model]
    return dict(project_id=project_id,cases=[('structured','specialist',title,brief)],
                levels={'structured':level},models=models,max_calls=len(models),seconds_per_call=90,
                deadline_seconds=200,provider='codex',files=False,custom=task)


def escalation(conn, task, epoch, parent_id, brief):
    """Only a successful but invalid draft from this exact task can be escalated."""
    spec = json.loads(task['spec'])
    parent = conn.execute('SELECT * FROM provider_jobs WHERE id=?',(parent_id,)).fetchone()
    if (not parent or spec.get('adaptive')!='medium' or spec.get('benchmark') not in ('events','structured')
            or parent['task_id']!=task['id'] or parent['task_epoch']!=epoch
            or parent['provider']!='codex' or parent['model']!=LIGHT
            or parent['status']!='succeeded' or parent['adopted_at'] or not available(STRONG)):
        raise ValueError('No eligible draft for escalation')
    original = json.loads(json.loads(parent['manifest'])['prompt'].split('\n\n',1)[1])['brief']
    stored=conn.execute('SELECT checks FROM adaptive_attempts WHERE job_id=? AND run_id=?',(parent_id,task['run_id'])).fetchone()
    checks=json.loads(stored['checks'] or 'null') if stored else None
    if not isinstance(checks,list) or len(checks)!=len(spec.get('required') or FIELDS) or any(type(c) is not bool for c in checks):raise ValueError('Stored validation is unavailable')
    if all(checks) or original!=brief or original!=spec['approved_brief']:
        raise ValueError('No failed checks for this request')
    return [k for k,passed in zip(spec.get('required') or FIELDS,checks) if not passed]


def preview(project_id, budget):
    if type(budget) is not int or budget not in (3,4):
        raise ValueError('Choose three or four calls')
    return dict(project_id=project_id, cases=CASES, levels=LEVELS, models=[LIGHT,STRONG],
                max_calls=budget, seconds_per_call=90, escalation='failed medium checks only',
                deadline_seconds=360, provider='codex', files=False)


def route_status(store,rid):
    """Reconcile expired leases, never infer success or resubmit a lost call."""
    from .provider_execution import adoption_blocked
    from .provider_transport import usage
    from .store import now
    if not isinstance(rid,str) or not re.fullmatch('[a-f0-9]{16}',rid):raise ValueError('Unknown adaptive route')
    with store.connection(True) as conn:
        row=conn.execute('SELECT * FROM adaptive_routes WHERE run_id=?',(rid,)).fetchone()
        if not row:raise ValueError('Unknown adaptive route')
        stamp=store.provider_execution.clock();state=row['state']
        records=conn.execute('SELECT a.*,j.status,j.model,j.lease_until,j.task_id,j.cancel_requested,j.usage,j.adopted_at,j.updated_at,j.created_at FROM adaptive_attempts a JOIN provider_jobs j ON j.id=a.job_id WHERE a.run_id=? ORDER BY ordinal',(rid,)).fetchall()
        if state=='active':
            if any(a['status']=='running' and a['lease_until']<=stamp for a in records):state='interrupted_unknown'
            elif stamp>=row['deadline']:state='interrupted_unknown' if any(a['status']=='running' for a in records) else 'expired'
            if state!='active':_state_in(conn,store,rid,state,'lease_or_deadline')
        if state!='active':
            for a in records:
                job=store.provider_execution.row(conn,a['job_id'])
                if a['status']=='queued':store.provider_execution.cancel(conn,job,'Route no longer active')
                elif a['status']=='running' and a['lease_until']<=stamp:
                    conn.execute("UPDATE provider_jobs SET status=?,error='Provider lease expired; outcome unknown',fence='',lease_until=0,updated_at=? WHERE id=?",('cancelled' if a['cancel_requested'] else 'failed',now(),a['job_id']))
                    store.provider_execution.event(conn,job,'interrupted_unknown','Lease expired; outcome unknown')
        if state=='awaiting_owner' and not conn.execute("SELECT 1 FROM tasks WHERE run_id=? AND status!='done'",(rid,)).fetchone():
            state='accepted';conn.execute('UPDATE adaptive_routes SET state=? WHERE run_id=?',(state,rid))
        attempts=[]
        for a in records:
            job=store.provider_execution.row(conn,a['job_id'])
            spec=json.loads(conn.execute('SELECT spec FROM tasks WHERE id=?',(a['task_id'],)).fetchone()[0]);checks=json.loads(a['checks'] or 'null')
            verified_values=spec.get('benchmark')!='structured' or bool(spec.get('expected'))
            status=job['status']
            outcome_unknown=status=='running' and state in ('interrupted_unknown','expired') or status=='failed' and 'unknown' in job['error']
            attempts.append(dict(job_id=a['job_id'],task_id=a['task_id'],ordinal=a['ordinal'],parent_id=a['parent_id'],status=status,model=a['model'],
                checks=checks,validation={'state':'not_checked' if checks is None else 'passed' if all(checks) else 'failed','scope':'structure_and_values' if verified_values else 'structure_only'},
                usage=usage(json.loads(job['usage'] or '{}')),adoptable=not adoption_blocked(conn,job),adopted=bool(job['adopted_at']),outcome_unknown=outcome_unknown,
                created_at=job['created_at'],updated_at=job['updated_at']))
        phase=state
        if state=='active':
            phase='running' if any(a['status']=='running' for a in attempts) else 'queued' if not attempts or any(a['status']=='queued' for a in attempts) else 'checking'
        elif state=='expired':phase='stopped'
        owner_decision='review' if state=='awaiting_owner' and any(a['adoptable'] for a in attempts) else 'reject_or_replan' if state=='awaiting_owner' else None
        reported=[a for a in attempts if {'input_tokens','output_tokens'}<=a['usage'].keys()]
        counts=[a['usage'][k] for a in attempts for k in ('input_tokens','output_tokens') if k in a['usage']]
        title=conn.execute('SELECT title FROM runs WHERE id=?',(rid,)).fetchone()[0]
        return dict(run_id=rid,title=title,state=state,phase=phase,remaining=row['budget']-row['reserved'],budget=row['budget'],deadline=row['deadline'],attempts=attempts,
                    owner_decision=owner_decision,reported_attempts=len(reported),total_tokens=sum(counts) if counts and len(reported)==len(attempts) else None,
                    reported_tokens=sum(counts) if counts else None)


def cancel_route(store,rid):
    """Stop future reservations, including the gap between two attempts."""
    with store.connection(True) as conn:
        route=conn.execute('SELECT state FROM adaptive_routes WHERE run_id=?',(rid,)).fetchone()
        if not route:raise ValueError('Unknown adaptive route')
        if route['state'] in ('active','awaiting_owner'):
            conn.execute("UPDATE adaptive_routes SET state='cancelled' WHERE run_id=?",(rid,))
            store.event(conn,rid,None,'adaptive_cancelled',{'reason':'owner_cancelled'})
            for row in conn.execute("SELECT * FROM provider_jobs WHERE run_id=? AND status IN ('planned','queued','running')",(rid,)).fetchall():
                store.provider_execution.cancel(conn,row,'Owner cancelled adaptive route')
    return route_status(store,rid)


POLICY_VERSION = 'adaptive-v1'


def _steps(plan):
    steps=[]
    for key,role,title,brief in plan['cases']:
        level=plan['levels'][key]
        steps.append(dict(key=key,stage=1,title=title,roles=[role],adaptive=level,benchmark=key,approved_brief=brief,
                          assignment={'model':first_model(level)},deliverable=title,artifact='',
                          dependencies=[],approval=True,optional=False))
        if plan.get('custom'):steps[-1].update(required=plan['custom']['required'],expected=plan['custom'].get('expected',{}))
    return steps


def _canonical(plan, approval):
    if not isinstance(plan,dict) or not isinstance(approval,str):raise ValueError('Review the exact route before starting')
    custom=plan.get('custom')
    reviewed=custom_plan(plan['project_id'],custom,plan['max_calls']) if custom else preview(plan['project_id'],plan['max_calls'])
    if 'request_id' in plan:
        if not isinstance(plan['request_id'],str) or not re.fullmatch('[a-zA-Z0-9_-]{1,64}',plan['request_id']):raise ValueError('Invalid request ID')
        reviewed['request_id']=plan['request_id']
    if 'dispatch' in plan:
        if plan['dispatch']!='background' or plan.get('policy_version')!=POLICY_VERSION or not re.fullmatch('[a-f0-9]{64}',plan.get('provider_binding','')):
            raise ValueError('Invalid route authorization')
        if 'request_id' not in reviewed or not custom:raise ValueError('A unique structured task is required')
        reviewed.update(dispatch='background',policy_version=POLICY_VERSION,provider_binding=plan['provider_binding'])
    # JSON round trips may turn tuples into arrays. A canonical digest is the
    # comparison, not Python's container types.
    if fingerprint(plan)!=approval or fingerprint(reviewed)!=approval:raise ValueError('Review the exact route before starting')
    return json.loads(json.dumps(reviewed,ensure_ascii=False))


def _provider_binding(cli):
    return fingerprint({'identity':cli['identity'],'version':cli['version'],'auth_profile':cli.get('auth_profile','default')})


def web_preview(store, project_id, task, budget, request_id):
    if not isinstance(request_id,str) or not re.fullmatch('[a-zA-Z0-9_-]{1,64}',request_id):raise ValueError('Invalid request ID')
    with store.connection() as conn:
        if not conn.execute('SELECT 1 FROM projects WHERE id=? AND path IS NULL',(project_id,)).fetchone():raise ValueError('Select a virtual project')
    plan=custom_plan(project_id,task,budget)
    if not all(available(m) for m in plan['models']):raise ValueError('Selected model not available in local catalog')
    cli=store.provider_execution.discovery('codex')
    plan.update(request_id=request_id,dispatch='background',policy_version=POLICY_VERSION,provider_binding=_provider_binding(cli))
    return dict(plan=plan,approval=fingerprint(plan),summary=dict(provider='codex',models=plan['models'],max_calls=plan['max_calls'],
        seconds_per_call=plan['seconds_per_call'],deadline_seconds=plan['deadline_seconds'],files=False,validation='structure_and_values' if task.get('expected') else 'structure_only',
        risk={'simple':'low','medium':'moderate','complex':'higher'}[task['level']],model_selection='Owner-selected complexity; no model call for planning',
        provider_version=cli['version'],owner_acceptance=True,network_notice='Approved Codex calls use the signed-in allowance or API billing; unknown outcomes are never retried.'))


def _register(store,plan,approval,*,resume=False,background=False):
    from .store import dump,uid
    plan=_canonical(plan,approval)
    if background!=(plan.get('dispatch')=='background'):raise ValueError('Route dispatch mode differs from approval')
    with store.connection() as conn:
        prior=conn.execute('SELECT run_id,state FROM adaptive_routes WHERE approval=?',(approval,)).fetchone()
    if prior and (not resume or prior['state']!='active'):return prior['run_id'],False
    if resume and not prior:raise ValueError('Cannot resume a new route')
    if not all(available(m) for m in plan['models']):raise ValueError('Selected model not available')
    cli=store.provider_execution.discovery('codex')
    if background and _provider_binding(cli)!=plan['provider_binding']:raise ValueError('Provider executable or version changed; review a new plan')
    with store.connection(True) as conn:
        if not conn.execute('SELECT 1 FROM projects WHERE id=? AND path IS NULL',(plan['project_id'],)).fetchone():raise ValueError('Select a virtual project')
        existing=conn.execute('SELECT * FROM adaptive_routes WHERE approval=?',(approval,)).fetchone()
        if existing:
            rid=existing['run_id']
            if not resume or existing['state']!='active':return rid,False
            grant=conn.execute('SELECT manifest FROM adaptive_grants WHERE run_id=?',(rid,)).fetchone()
            if grant:
                if _provider_binding(json.loads(grant['manifest'])['cli'])!=_provider_binding(cli):raise ValueError('Provider changed; review a new plan')
                return rid,True
            # Legacy CLI runs are never promoted to background execution.
            first=conn.execute('SELECT j.manifest FROM adaptive_attempts a JOIN provider_jobs j ON j.id=a.job_id WHERE a.run_id=? ORDER BY a.ordinal LIMIT 1',(rid,)).fetchone()
            if not first or json.loads(first['manifest'])['identity']!=cli['identity']:raise ValueError('Legacy route requires a new approval')
        else:
            wid=uid();title=('Адаптивный маршрут · '+(plan['custom']['title'] if plan.get('custom') else 'Luna → Astra'))[:120]
            conn.execute('INSERT INTO workflows VALUES (?,?,?)',(wid,title,dump(dict(id=wid,name=title,steps=_steps(plan),stages=1,route=plan))))
            rid=store.start_run_in(conn,plan['project_id'],wid,title)
            conn.execute("INSERT INTO adaptive_routes(run_id,approval,state,budget,deadline) VALUES (?,?,'active',?,?)",(rid,approval,plan['max_calls'],store.provider_execution.clock()+plan['deadline_seconds']))
        conn.execute('INSERT INTO adaptive_grants VALUES (?,?,?)',(rid,dump({'plan':plan,'cli':cli,'policy_version':POLICY_VERSION}),int(background)))
        store.event(conn,rid,None,'adaptive_approved',{'max_calls':plan['max_calls'],'automatic':background})
    return rid,True


def _state_in(conn,store,rid,state,reason):
    changed=conn.execute("UPDATE adaptive_routes SET state=? WHERE run_id=? AND state='active'",(state,rid)).rowcount
    if changed:store.event(conn,rid,None,'adaptive_'+state,{'reason':reason})
    return changed


def _advance_in(store,rid):
    queue=store.provider_execution
    with store.connection(True) as conn:
        route=conn.execute('SELECT * FROM adaptive_routes WHERE run_id=?',(rid,)).fetchone()
        if not route or route['state']!='active':return None
        grant=conn.execute('SELECT manifest FROM adaptive_grants WHERE run_id=?',(rid,)).fetchone()
        if not grant:return None # No implicit migration or restart of legacy grants.
        manifest=json.loads(grant['manifest']);plan=_canonical(manifest['plan'],route['approval']);cli=manifest['cli']
        if manifest.get('policy_version')!=POLICY_VERSION:raise ValueError('Route rules changed')
        run=conn.execute('SELECT r.snapshot,p.path,p.id FROM runs r JOIN projects p ON p.id=r.project_id WHERE r.id=?',(rid,)).fetchone()
        if not run or run['path'] is not None or run['id']!=plan['project_id'] or fingerprint(json.loads(run['snapshot'])['route'])!=route['approval']:
            raise ValueError('Route scope changed')
        attempts=conn.execute('SELECT a.*,j.status,j.lease_until,j.task_id,j.manifest FROM adaptive_attempts a JOIN provider_jobs j ON j.id=a.job_id WHERE a.run_id=? ORDER BY a.ordinal',(rid,)).fetchall()
        stamp=queue.clock()
        if any(a['status']=='running' and a['lease_until']<=stamp for a in attempts):
            _state_in(conn,store,rid,'interrupted_unknown','provider_lease_expired');return None
        if stamp>=route['deadline']:
            _state_in(conn,store,rid,'interrupted_unknown' if any(a['status']=='running' for a in attempts) else 'expired','deadline');return None
        if route['reserved']!=len(attempts) or conn.execute('SELECT count(*) FROM provider_jobs WHERE run_id=?',(rid,)).fetchone()[0]!=len(attempts):raise ValueError('Route reservations changed')
        for a in attempts:
            if a['status']=='running':return None
            if a['status']=='queued':
                if route['deadline']-stamp<plan['seconds_per_call']:
                    _state_in(conn,store,rid,'expired','insufficient_time');queue.cancel(conn,queue.row(conn,a['job_id']),'Insufficient approved time remaining');return None
                return a['job_id']
            if a['status']!='succeeded':
                _state_in(conn,store,rid,'cancelled' if a['status']=='cancelled' else 'interrupted_unknown','previous_attempt_not_completed');return None
            checks=json.loads(a['checks'] or 'null')
            if not isinstance(checks,list) or not checks or any(type(c) is not bool for c in checks):
                _state_in(conn,store,rid,'stopped','validation_missing');return None
        # All prior jobs have durable successful responses and check results.
        # Locate precisely the next required attempt from the persisted route.
        target=None
        for step in _steps(plan):
            task=conn.execute('SELECT * FROM tasks WHERE run_id=? AND step_key=?',(rid,step['key'])).fetchone()
            if not task or fingerprint(json.loads(task['spec']))!=fingerprint(step) or task['status']!='pending' or task['attempt']!=0:raise ValueError('Approved task changed')
            previous=[a for a in attempts if a['task_id']==task['id']]
            if not previous:target=(step,task,None);break
            last=previous[-1]
            if not last['parent_id'] and step['adaptive']=='medium' and not all(json.loads(last['checks'])) and plan['max_calls']>len(plan['cases']):
                target=(step,task,last['job_id']);break
        if target is None:
            _state_in(conn,store,rid,'awaiting_owner','checks_finished');return None
        if route['deadline']-stamp<plan['seconds_per_call']:
            _state_in(conn,store,rid,'expired','insufficient_time');return None
        if route['reserved']>=route['budget']:
            _state_in(conn,store,rid,'stopped','budget_exhausted');return None
        from .provider_transport import binary_identity
        if binary_identity(cli['identity']['path'])!=cli['identity'] or not all(available(m) for m in plan['models']):raise ValueError('Approved provider changed')
        step,task,parent=target
        # The model reservation and queue entry are committed together, before
        # any worker may claim a paid call. The write transaction serializes
        # the CLI, HTTP requests, and the background worker.
        conn.execute('UPDATE adaptive_routes SET reserved=reserved+1 WHERE run_id=?',(rid,))
        job=queue.plan_in(conn,task['id'],'codex',step['roles'][0],step['approved_brief'],plan['seconds_per_call'],False,cli,escalated_from=parent,adaptive_authority=True)
        expected=STRONG if parent else first_model(step['adaptive'])
        if job['model']!=expected or job['manifest']['definition_source']!='generic_virtual_role':raise ValueError('Unexpected role definition or model')
        conn.execute('INSERT INTO adaptive_attempts(job_id,run_id,ordinal,parent_id) VALUES (?,?,?,?)',(job['id'],rid,route['reserved']+1,parent))
        queue.queue_in(conn,queue.row(conn,job['id']),'Approved route '+route['approval'])
        return job['id']


def advance(store,rid):
    from .store import DatabaseBusy
    try:return _advance_in(store,rid)
    except DatabaseBusy:raise # Nothing was reserved; the approved route stays active.
    except (ValueError,OSError,KeyError,TypeError,RecursionError):
        # A failed reservation transaction is rolled back; record a bounded,
        # non-sensitive stop reason. Do not retry a scope or provider mismatch.
        with store.connection(True) as conn:_state_in(conn,store,rid,'stopped','approved_scope_or_provider_changed')
        return None


def tick(store):
    with store.connection() as conn:
        ids=[r[0] for r in conn.execute("SELECT r.run_id FROM adaptive_routes r JOIN adaptive_grants g ON g.run_id=r.run_id WHERE r.state='active' AND g.automatic=1 ORDER BY r.deadline LIMIT 16")]
    for rid in ids:
        if advance(store,rid):return


def confirm_web(store, plan, approval):
    rid,_=_register(store,plan,approval,background=True)
    # No subprocess/model call in HTTP handler; reserve locally and return.
    from .store import DatabaseBusy
    try:advance(store,rid)
    except DatabaseBusy:pass # Already approved; the background worker reserves it.
    return route_status(store,rid)


def list_routes(store):
    with store.connection() as conn:
        rows=[dict(r) for r in conn.execute('SELECT a.run_id,r.title,a.state FROM adaptive_routes a JOIN runs r ON r.id=a.run_id ORDER BY r.created_at DESC,r.id LIMIT 50')]
    return {'routes':rows}


def execute(store, plan, approval, runner=None, *, resume=False):
    from .provider_execution import run_child
    rid,should_run=_register(store,plan,approval,resume=resume)
    if not should_run:return rid
    queue=store.provider_execution
    print('run',rid,flush=True)
    while True:
        jid=advance(store,rid)
        if not jid:return rid
        claimed=queue.claim(only_id=jid)
        if not claimed:return rid # another authorized worker owns the same job
        (runner or run_child)(queue,claimed,threading.Event())
        result=queue.detail(jid)
        if result['status']!='succeeded':
            if result['status'] in ('queued','running'):queue.action(jid,'cancel')
            raise ValueError(result['status']+' '+result['error'])
        print(jid,result['model'],result['usage'],flush=True)


if __name__=='__main__':
    from .store import Store
    parser=argparse.ArgumentParser()
    parser.add_argument('--db',type=Path,required=True)
    parser.add_argument('--project')
    parser.add_argument('--budget',type=int)
    parser.add_argument('--task',type=Path)
    parser.add_argument('--approve')
    parser.add_argument('--resume',action='store_true')
    parser.add_argument('--request-id')
    action=parser.add_mutually_exclusive_group()
    action.add_argument('--status')
    action.add_argument('--cancel')
    args=parser.parse_args()
    if args.cancel:
        print(json.dumps(cancel_route(Store(args.db),args.cancel),indent=2))
        raise SystemExit
    if args.status:
        print(json.dumps(route_status(Store(args.db),args.status),indent=2))
        raise SystemExit
    if not args.project:parser.error('--project required')
    plan=custom_plan(args.project,json.loads(args.task.read_text()),args.budget if args.budget is not None else 2) if args.task else preview(args.project,args.budget if args.budget is not None else 4)
    if args.request_id:plan['request_id']=args.request_id
    if args.approve:
        db=Store(args.db)
        print(json.dumps(route_status(db,execute(db,plan,args.approve,resume=args.resume)),indent=2))
    else:
        print(json.dumps(plan,ensure_ascii=False,indent=2),fingerprint(plan))
