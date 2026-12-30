"""Explicit, conflict-safe application of an owner-reviewed patch.

No commit, merge, or push. The source index/working copy are changed only after
an exact adoption fingerprint is approved. A failure is never auto-retried.
"""
from __future__ import annotations
import hashlib,json,os,time,uuid
from pathlib import Path
from .safe_io import read_object
from . import worktree_tests,worktree_reviewer,worktree_bindings as bindings
from .handoff import CREDENTIAL
from .worktrees import load,review_snapshot,apply_preview,git,digest
from .worktree_runner import status as execution_status


class SourceNotReady(ValueError):
    def __init__(self, check):
        super().__init__('Source is not ready: '+check['reason'])
        self.check=check


def preview(store,storage,jid,sha,note,allow_unverified):
    if not isinstance(note,str) or not note.strip() or len(note)>1200 or CREDENTIAL.search(note) or type(allow_unverified) is not bool:raise ValueError('Provide an explicit review note without credentials')
    from . import worktree_route
    worktree_route.require_adoption(storage,jid,sha,allow_unverified)
    record,job,_=load(storage,jid)
    if (job/'apply.claim').exists():raise ValueError('An application attempt already exists; no automatic retry')
    if execution_status(storage,jid)['status']!='review_required':raise ValueError('Only a completed implementation can be applied')
    bound=bindings.row(store,jid)
    if bound:bindings.get_context(store,jid,'review_required')
    report,patch=review_snapshot(storage,jid)
    if report['patch_sha256']!=sha:raise ValueError('Diff changed; inspect it again')
    check=apply_preview(storage,jid,sha)
    if not check['ready']:raise SourceNotReady(check)
    tests=[]
    for test in worktree_tests.options(storage,jid):
        evidence=worktree_tests.status(storage,jid,sha,test['id'])
        tests.append({'kind':test['id'],'status':evidence['status'],'verified':evidence.get('verified',False),'exit_code':evidence.get('exit_code')})
    reviewer=worktree_reviewer.status(storage,jid,sha)['status']
    passed=bool(tests) and all(t['status']=='passed' and t['verified'] and t['exit_code']==0 for t in tests)
    has_failed=any(t['status'] in ('failed','failed_to_verify','stale','interrupted_unknown') for t in tests)
    if (not passed or has_failed or reviewer!='reviewed') and not allow_unverified:raise ValueError('Review/test evidence is incomplete or failing; explicitly acknowledge the remaining risk')
    m={'id':jid,'patch_sha256':sha,'base':report['base'],'source':record['plan']['manifest']['repository'],
       'changes':report['changes'],'tests':tests,'independent_review':reviewer,'human_review_note':note.strip(),
       'allow_incomplete_evidence':allow_unverified,'operation':'apply_to_worktree_and_index',
       'commit':False,'push':False,'automatic_merge':False,'task_binding':None if not bound else {k:bound[k] for k in ('task_id','role','task_epoch','context_digest')}}
    return {'manifest':m,'fingerprint':digest(m)}


def atomic_state(job,state):
    temp=job/('adoption-'+uuid.uuid4().hex+'.tmp')
    with temp.open('x') as out:json.dump(state,out,ensure_ascii=False,indent=2);out.flush();os.fsync(out.fileno())
    os.replace(temp,job/'adoption.json')


def apply(store,storage,jid,sha,note,allow_unverified,expected):
    plan=preview(store,storage,jid,sha,note,allow_unverified);m=plan['manifest']
    if plan['fingerprint']!=expected:raise ValueError('Application plan changed; review it again')
    _,job,_=load(storage,jid);source=Path(m['source']);report,patch=review_snapshot(storage,jid)
    if report['patch_sha256']!=sha:raise ValueError('Diff changed since approval')
    try:fd=os.open(job/'apply.claim',os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd)
    except FileExistsError:raise ValueError('Application already claimed; no retry') from None
    state={'status':'applying','started_at':time.time(),'plan_fingerprint':expected,'patch_sha256':sha,'base':m['base'],'source':m['source'],'commit_created':False,'pushed':False,'staged':False,'tests':m['tests'],'independent_review':m['independent_review'],'human_review_note':m['human_review_note'],'task_binding':m['task_binding']};atomic_state(job,state)
    try:
        if m['task_binding']:bindings.get_context(store,jid,'review_required')
        check=apply_preview(storage,jid,sha)
        if not check['ready']:raise ValueError('Source changed immediately before application')
        # --index checks working tree and index preimages, and applies both
        # atomically unless the underlying Git operation fails. Never use --reject.
        git(source,'update-index','-q','--refresh',allowed_codes=(0,1))
        git(source,'apply','--index','-',input_bytes=patch)
        staged=git(source,'diff','--cached','--binary','--full-index','--no-ext-diff','--no-textconv','--no-renames',m['base'])
        same_head=git(source,'rev-parse','HEAD').decode().strip()==m['base']
        exact=hashlib.sha256(staged).hexdigest()==sha
        if not same_head or not exact:raise ValueError('Post-application verification did not match the reviewed patch')
        state.update(status='applied',staged=True,verified=True,head_unchanged=True)
        if m['task_binding']:
            # Release the execution slot; the owner still submits the task report.
            bindings.release(store,jid)
    except (ValueError,OSError):
        state.update(status='needs_attention',verified=False,error='Application could not be verified; inspect source and index. No automatic rollback or retry.')
    finally:state['finished_at']=time.time();atomic_state(job,state)
    return state


def status(storage,jid):
    record,job,_=load(storage,jid);path=job/'adoption.json'
    result=read_object(path,optional=True)
    if result is None:return {'status':'not_started','verified':False}
    manifest=record['plan']['manifest']
    if result.get('base')!=manifest['commit'] or result.get('source')!=manifest['repository'] or result.get('status') not in ('applying','applied','needs_attention'):
        raise ValueError('Adoption receipt does not match the approved worktree')
    if result['status']=='applying' and time.time()-result.get('started_at',0)>75:result.update(status='needs_attention',error='Application outcome unknown; inspect source, do not retry automatically')
    return result


def quality_gate_evidence(storage,jid,receipt):
    """Only real, current receipts on the adopted patch may close the gates."""
    sha=receipt['patch_sha256']
    source=Path(receipt['source'])
    if git(source,'rev-parse','HEAD').decode().strip()!=receipt['base'] or git(source,'diff','--name-only','-z'):
        raise ValueError('Adopted source changed since approval')
    staged=git(source,'diff','--cached','--binary','--full-index','--no-ext-diff','--no-textconv','--no-renames',receipt['base'])
    if hashlib.sha256(staged).hexdigest()!=sha:
        raise ValueError('Adopted staged patch changed since approval')
    review=worktree_reviewer.status(storage,jid,sha)
    if review['status']!='reviewed' or not review.get('report'):
        raise ValueError('Fresh independent review is required')
    commands=worktree_tests.options(storage,jid)
    if not commands:raise ValueError('No verified test command')
    evidence=[]
    for command in commands:
        result=worktree_tests.status(storage,jid,sha,command['id'])
        if result['status']!='passed' or result.get('verified') is not True or result.get('exit_code')!=0:
            raise ValueError('All supported test commands must have fresh passing evidence')
        evidence.append(command['id']+' (exit 0)')
    return evidence


def quality_gate_rows(store,conn,row,task):
    if task['step_key']!='produce':raise ValueError('Only a standard implementation task supports recording both checks')
    run=conn.execute('SELECT snapshot FROM runs WHERE id=?',(row['run_id'],)).fetchone()
    if not run or (json.loads(run['snapshot']).get('orchestration') or {}).get('kind') not in ('development','debug'):
        raise ValueError('Only an implementation workflow supports this path')
    gates=[]
    for key in ('review','verify'):
        gate=conn.execute('SELECT * FROM tasks WHERE run_id=? AND step_key=?',(row['run_id'],key)).fetchone()
        if not gate or gate['status']!='pending' or store.provider_execution.conflict(conn,gate['id']):
            raise ValueError('Quality gate is no longer available')
        spec=json.loads(gate['spec'])
        if spec.get('quality_gate') is not True or spec.get('rework_target')!='produce' or spec.get('dependencies')!=['produce']:
            raise ValueError('Quality gate differs from standard implementation workflow')
        gates.append(gate)
    return gates


def can_record_quality(store,storage,jid,receipt):
    if receipt.get('status')!='applied' or not receipt.get('verified') or not receipt.get('task_binding'):return False
    try:
        quality_gate_evidence(storage,jid,receipt)
        with store.connection() as conn:
            row=conn.execute('SELECT * FROM worktree_bindings WHERE id=?',(jid,)).fetchone()
            if not row or row['status']!='released':return False
            task,epoch=store._active_epoch(conn,row['task_id'])
            if epoch!=row['task_epoch'] or store.provider_execution.conflict(conn,row['task_id']):return False
            quality_gate_rows(store,conn,row,task)
        return True
    except (ValueError,OSError,KeyError,TypeError):return False


def record_task_result(store,storage,jid,report,complete_quality=False):
    from .store import short,now
    if type(complete_quality) is not bool:raise ValueError('Quality gate approval must be explicit')
    result=short(report,'Owner-reviewed task report',4000)
    if CREDENTIAL.search(result):raise ValueError('Possible credential in report')
    receipt=status(storage,jid)
    if receipt['status']!='applied' or not receipt.get('verified') or not receipt.get('task_binding'):raise ValueError('No verified application receipt bound to a workflow task')
    binding=receipt['task_binding']
    evidence=quality_gate_evidence(storage,jid,receipt) if complete_quality else None
    with store.connection(True) as conn:
        row=conn.execute('SELECT * FROM worktree_bindings WHERE id=?',(jid,)).fetchone()
        if row is None or row['status']!='released' or row['task_id']!=binding['task_id']:raise ValueError('Task link no longer available')
        task,epoch=store._active_epoch(conn,row['task_id']);spec=json.loads(task['spec'])
        if epoch!=row['task_epoch'] or store.provider_execution.conflict(conn,row['task_id']):raise ValueError('Task attempt changed or another execution is active')
        if spec.get('quality_gate'):raise ValueError('Use the workflow quality gate to record an explicit verdict')
        gates=quality_gate_rows(store,conn,row,task) if complete_quality else []
        attempt=task['attempt']
        if task['status']=='pending':store.transition_in(conn,row['task_id'],'start',expected_attempt=attempt);attempt+=1
        artifact='Reviewed staged patch '+receipt['patch_sha256'][:16]
        task_status=store.transition_in(conn,row['task_id'],'submit',result,artifact=artifact,expected_attempt=attempt)
        if gates:
            if task_status!='done':raise ValueError('Implementation was not completed; quality gates cannot be accepted')
            for gate in gates:
                note=('Owner accepted the independent review: '+receipt['human_review_note']
                      if gate['step_key']=='review' else 'Verified offline test receipts: '+', '.join(evidence))
                store.transition_in(conn,gate['id'],'start',expected_attempt=gate['attempt'])
                store.transition_in(conn,gate['id'],'submit',note,artifact=artifact,verdict='pass',expected_attempt=gate['attempt']+1)
        store.event(conn,row['run_id'],row['task_id'],'worktree_owner_recorded',{'job_id':jid,'patch_sha256':receipt['patch_sha256'],'staged':True,'commit_created':False,'pushed':False,'verified_application':True})
    return {'task_status':task_status,'task_id':row['task_id'],'quality_gates_recorded':len(gates)}
