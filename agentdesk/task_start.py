"""One owner approval for a code task: snapshot, bounded edit cycle and review.

The run, task and copy identifiers derive from the request, so the plan shown
before anything exists is byte-for-byte the plan worktree_route.authorize()
checks after the copy is made.
"""
from __future__ import annotations
import hashlib,shutil,tempfile,uuid
from pathlib import Path
from . import local_model,orchestration,worktree_bindings as bindings,worktree_route,worktree_runner,worktree_tests,worktrees

TIMEOUT=300
LOCAL_TIMEOUT=600   # a model on this Mac is slower
MAX_EDITS=2


def identity(request_id,name):return hashlib.sha256((request_id+'/'+name).encode()).hexdigest()[:16]


def brief_of(plan):
    # worktree_route stops the cycle when existing tests or their manifests change.
    return plan['goal']+'\n\nAdd new tests in new files. Changing existing tests, package.json, Package.swift or Package.resolved stops this run.'+('\n\nConstraints:\n'+plan['constraints'] if plan['constraints'] else '')


def team(conn,project_id,goal,kind,constraints):
    plan=orchestration.build(conn,project_id,goal,kind,'codex',constraints)
    if plan['kind'] not in ('development','debug'):raise ValueError('Only code tasks can start with one approval')
    # The approval itself replaces the separate planning step.
    steps=[s for s in plan['steps'] if s['key']!='plan'];produce=steps[0];produce['dependencies']=[]
    if produce['assignment']['availability']!='registered':
        produce['assignment']={'provider':'codex','role':'engineer','model':None,'scope':'built_in','availability':'built_in','digest':None}
        produce['roles']=['engineer']
    orchestration.validate_workflow(steps)
    return plan|{'steps':steps}


def create(store,conn,request_id,expected,fields):
    """Insert the run and return its plan with the context the editor will receive."""
    plan=team(conn,**fields)
    rid=orchestration.insert(store,conn,plan,expected,lambda name:identity(request_id,name))
    return plan,rid,bindings.context(store,conn,identity(request_id,'produce'),plan['steps'][0]['roles'][0])


def test_commands(source,manifest):
    """Detect tests in the approved commit exactly as in the future copy."""
    names=manifest['files']
    with tempfile.TemporaryDirectory(prefix='agentenda-tests-') as tmp:
        root=Path(tmp)
        for name in names:
            if name.startswith('tests/') and name.endswith('.py'):
                (root/name).parent.mkdir(parents=True,exist_ok=True);(root/name).touch()
        for name in ('Package.swift','package.json'):
            if name in names:(root/name).write_bytes(worktrees.git(source,'cat-file','blob',manifest['commit']+':'+name))
        return worktree_tests.detect(root)


def preview(store,storage,discovery,fields,request_id=None,model=None):
    discovery=local_model.discovery(discovery,model);timeout=LOCAL_TIMEOUT if model else TIMEOUT
    request_id=request_id or uuid.uuid4().hex
    if not isinstance(request_id,str) or not worktrees.JOB.fullmatch(request_id):raise ValueError('Invalid launch request')
    with store.connection() as conn:
        plan,_,context=create(store,conn,request_id,'preview',fields)
        conn.rollback()   # nothing exists until the owner approves
    source=Path(context['project'])
    if not (source/'.git').exists():raise ValueError('Project folder is not a Git repository')
    snapshot=worktrees.preview(source);manifest=snapshot['manifest']
    commands=test_commands(source,manifest)
    if not commands:raise ValueError('No supported offline tests on the approved baseline; use manual execution')
    storage=Path(storage).expanduser().resolve()
    editor=worktree_runner.editor_plan(request_id,storage/request_id/'workspace',snapshot,brief_of(plan),timeout,discovery('codex'),context)
    route=worktree_route.route_plan(request_id,snapshot,editor,commands,MAX_EDITS,timeout)
    return route|{'request_id':request_id,'local_model':model,'timeout':timeout,'goal':plan['goal'],'constraints':plan['constraints'],'project_id':plan['project_id'],
                  'project_name':plan['project_name'],'role':context['role'],'model':context['model'],
                  'files':manifest['files'],'commit':manifest['commit'],'snapshot_fingerprint':snapshot['fingerprint'],'source':str(source),
                  'brief':brief_of(plan),'tests':[c['label'] for c in commands]}


def existing(store,request_id):
    with store.connection() as conn:
        return conn.execute('SELECT 1 FROM runs WHERE id=?',(identity(request_id,'run'),)).fetchone() is not None


def prepare(store,storage,discovery,fields,request_id,expected,model=None):
    """Create the approved copy and its task; the provider is not contacted here."""
    plan=preview(store,storage,discovery,fields,request_id,model)
    if plan['fingerprint']!=expected:raise ValueError('Launch plan changed; review it again')
    record=worktrees.prepare(plan['source'],plan['snapshot_fingerprint'],storage,job_id=request_id)
    try:
        from .store import now
        with store.connection(True) as conn:
            _,rid,context=create(store,conn,request_id,expected,fields)
            digest=worktrees.digest(context)
            if digest!=plan['manifest']['editor']['manifest']['workflow_context_digest']:raise ValueError('Launch plan changed; review it again')
            conn.execute("INSERT INTO worktree_bindings VALUES (?,?,?,?,?,?,'prepared',?,?)",
                         (request_id,context['task_id'],rid,context['role'],digest,context['task_epoch'],now(),now()))
            store.event(conn,rid,context['task_id'],'worktree_prepared',{'job_id':request_id,'role':context['role']})
    except BaseException:
        shutil.rmtree(Path(record['workspace']).parent,ignore_errors=True)   # ours, unused and unlinked
        raise
    return plan


def abandon(store,request_id):
    """Close a task whose launch was refused before any provider grant."""
    with store.connection(True) as conn:
        for task in conn.execute("SELECT id,attempt FROM tasks WHERE run_id=? AND status='pending'",(identity(request_id,'run'),)).fetchall():
            store.transition_in(conn,task['id'],'cancel','Launch refused before any model request',expected_attempt=task['attempt'])
    bindings.release(store,request_id)


def start(web,body):
    fields={k:body[k] for k in ('project_id','goal','kind','constraints')};request_id=body['request_id'];expected=body['expected'];model=body.get('local_model')
    if not isinstance(request_id,str) or not worktrees.JOB.fullmatch(request_id):raise ValueError('Invalid launch request')
    run={'id':request_id,'run_id':identity(request_id,'run')}
    with web.lock:
        if existing(web.store,request_id):   # the same approval never launches twice
            state=web._action('route-status',{'id':request_id})
            if state['status']=='not_started':raise ValueError('Launch was refused or interrupted; review it again')
            return state|run
        if web.thread and web.thread.is_alive():raise ValueError('An isolated execution is already active')
        plan=prepare(web.store,web.storage,web.discovery,fields,request_id,expected,model)
        try:
            launched=web._action('route-run',{'id':request_id,'brief':plan['brief'],'timeout':plan['timeout'],'max_edits':MAX_EDITS,'expected':expected},local_model.discovery(web.discovery,model))
        except BaseException:
            if not worktree_route.paths(web.storage,request_id)[1].exists():abandon(web.store,request_id)
            raise
        return launched|run
