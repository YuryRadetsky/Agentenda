"""Loopback-only worktree journey; source paths come from the project registry."""
from __future__ import annotations
import json
import os
import threading
from pathlib import Path
from . import worktrees,worktree_runner,worktree_bindings as bindings,worktree_reviewer,worktree_tests,worktree_adoption
from .provider_transport import discover
from . import quality_pipeline, worktree_route, task_start, task_result, local_model
from .safe_io import read_object

class WorktreeWeb:
    def __init__(self,store,storage=None,discovery=discover):
        self.store=store
        # A recovered database must never inherit the original machine's
        # unbound or bound worktree jobs from the global default directory.
        if storage is None:
            with store.connection() as conn:recovered=conn.execute("SELECT 1 FROM settings WHERE key='recovery_fence'").fetchone()
            storage=store.path.with_name(store.path.name+".isolated-worktrees") if recovered else worktrees.default_root()
        self.storage=Path(storage);self.discovery=discovery
        self.lock=threading.RLock();self.thread=None;self.active=None;self.stop_event=None;self.start_errors={}
    def projects(self):
        with self.store.connection() as conn:
            return [dict(r) for r in conn.execute('SELECT id,name,path FROM projects WHERE path IS NOT NULL ORDER BY name,id')]
    def source(self,project_id):
        with self.store.connection() as conn:
            row=conn.execute('SELECT path FROM projects WHERE id=?',(project_id,)).fetchone()
        if row is None or not row['path']:raise ValueError('Choose a registered folder-backed project')
        return row['path']
    def record(self,jid):
        record,_,_=worktrees.load(self.storage,jid)
        if not any(p['path']==record['plan']['manifest']['repository'] for p in self.projects()):raise ValueError('The source project is no longer registered')
        return record
    def jobs(self):
        if not self.storage.exists():return []
        root=worktrees.private_root(self.storage);result=[]
        candidates=[]
        with os.scandir(root) as entries:
            for i,entry in enumerate(entries):
                if i>=1000:break
                if not worktrees.JOB.fullmatch(entry.name) or not entry.is_dir(follow_symlinks=False):continue
                try:candidates.append((entry.stat(follow_symlinks=False).st_mtime,entry.name))
                except OSError:continue
        for _,name in sorted(candidates,reverse=True)[:100]:
            p=root/name
            try:
                rec=self.record(p.name);s=worktree_runner.status(self.storage,p.name);bound=bindings.row(self.store,p.name);adoption=worktree_adoption.status(self.storage,p.name)
                result.append({'binding_status':bound['status'] if bound else None,'adoption_status':adoption['status'],'id':p.name,'repository':rec['plan']['manifest']['repository'],'commit':rec['plan']['manifest']['commit'],'status':s['status'],'workspace':rec['workspace']})
            except (ValueError,OSError):continue
        return result
    def recoverable(self,jid,state):
        """The attempt has stopped, but its receipt or task binding was never closed."""
        if self.active==jid or state['status'] in ('starting','running','initializing','interrupted_unknown'):return False
        binding=bindings.row(self.store,jid)
        if state['status']=='interrupted' and 'recovered_at' not in state:return True
        if not binding or binding['status'] not in ('running','cancelling'):return False
        # Another server may have reserved the task and not started the process yet.
        return state['status']!='prepared' or bindings.abandoned(binding['updated_at'])
    def start(self,jid,brief,expected,timeout):
        self.record(jid)
        with self.lock:
            if self.thread and self.thread.is_alive():raise ValueError('An isolated Codex execution is already active')
            ctx=bindings.get_context(self.store,jid)
            plan=worktree_runner.preview_run(self.storage,jid,brief,timeout,self.discovery,ctx)
            if plan['fingerprint']!=expected:raise ValueError('Execution plan changed; review before approving')
            if ctx is not None:
                bound=bindings.begin(self.store,jid)
                if bound!=ctx:bindings.finish(self.store,jid,'failed');raise ValueError('Workflow context changed before launch')
            self.active=jid;self.stop_event=threading.Event();self.start_errors.pop(jid,None)
            def worker():
                try:
                    result=worktree_runner.execute(self.storage,jid,brief,expected,timeout,self.discovery,self.stop_event,ctx,(lambda:bindings.current(self.store,jid)) if ctx else None)
                    if ctx:bindings.finish(self.store,jid,result['status'])
                except (ValueError,OSError):
                    if ctx:bindings.finish(self.store,jid,'failed')
                    with self.lock:self.start_errors[jid]="Execution could not start; review a fresh plan"
                finally:
                    with self.lock:self.active=None
            self.thread=threading.Thread(target=worker,daemon=True,name='agentdesk-worktree');self.thread.start()
        return {'id':jid,'status':'starting'}
    def stop(self):
        with self.lock:
            jid=self.active;thread=self.thread
            if self.stop_event:self.stop_event.set()
        route=getattr(self,'route_active',None)
        if route:
            try:worktree_route.cancel(self.storage,route[1])
            except (ValueError,OSError):pass
        if jid:
            try:worktree_runner.cancel(self.storage,jid)
            except (ValueError,OSError):pass
        if thread and thread.is_alive():thread.join(timeout=3)
    # Manual launch approvals, like automatic route approvals, are durable
    # before the HTTP response. Existing individual dispatch claims still
    # fence the actual worker. No acknowledgement can cause a replay.
    _manual={
        'run':('editor','run-preview','status',{'id','brief','timeout'}),
        'quality-run':('quality','quality-preview','quality-status',{'id','sha'}),
        'test-run':('test','test-preview','test-status',{'id','sha','kind'}),
        'reviewer-run':('reviewer','reviewer-preview','reviewer-status',{'id','sha'}),
    }
    def approval_path(self,kind,body):
        jid=body['id'];_,folder,_=worktrees.load(self.storage,jid)
        sha=body.get('sha');check=body.get('kind')
        if kind=='quality':quality_pipeline.paths(self.storage,jid,sha)
        elif kind=='reviewer':worktree_reviewer.paths(self.storage,jid,sha)
        elif kind=='test':worktree_tests.paths(self.storage,jid,sha,check)
        name='web-'+kind+('-'+sha if sha is not None else '')+('-'+check if check is not None else '')+'.approval.json'
        return folder/name
    def approved_status(self,path,status,body):
        result=self._action(status,{k:v for k,v in body.items() if k in ('id','sha','kind')})
        active=getattr(self,'manual_request',None)==path and self.thread and self.thread.is_alive()
        if (path.exists() or path.is_symlink()) and result['status'] in ('not_started','prepared','initializing','starting','running','failed_to_start'):
            if active:result['status']='running' if result['status']=='running' else 'starting'
            else:result.update(status='interrupted_unknown',error='Approval was recorded; worker outcome unknown. No retry.')
        return result|{'id':body['id']}
    def action(self,action,body):
        if action in self._manual:
            kind,preview,status,fields=self._manual[action]
            if set(body)!=fields|{'expected'}:raise ValueError('Invalid worktree approval')
            path=self.approval_path(kind,body);fingerprint=worktrees.digest(body)
            with self.lock:
                def existing():
                    approved=read_object(path,4096,optional=True)
                    if approved is None:return None
                    if approved.get('submission')!=fingerprint:raise ValueError('A different request was already approved; no restart')
                    return self.approved_status(path,status,body)
                prior=existing()
                if prior is not None:return prior
                if self.thread and self.thread.is_alive():raise ValueError('An isolated execution is already active')
                plan=self._action(preview,{k:body[k] for k in fields})
                if plan['fingerprint']!=body['expected']:raise ValueError('Execution plan changed; approve it again')
                try:fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
                except FileExistsError:
                    prior=existing()
                    if prior is not None:return prior
                    raise ValueError('Existing approval cannot be identified; no retry') from None
                with os.fdopen(fd,'w') as stream:
                    json.dump({'submission':fingerprint,'fingerprint':body['expected']},stream)
                    stream.flush();os.fsync(stream.fileno())
                self.manual_request=path
                return self._action(action,body)
        for kind,preview,status,fields in self._manual.values():
            if action==preview and set(body)==fields:
                path=self.approval_path(kind,body)
                if path.exists() or path.is_symlink():raise ValueError('An approval already exists; inspect saved receipts')
            if action==status and set(body)==fields-{'brief','timeout'}:
                with self.lock:return self.approved_status(self.approval_path(kind,body),status,body)
        return self._action(action,body)
    def _action(self,action,body,discovery=None):
        discovery=discovery or self.discovery   # an approved local model stays with its route
        if action=='projects' and not body:return {'projects':self.projects(),'jobs':self.jobs()}
        if action=='record-task-result' and set(body) in ({'id','report'},{'id','report','complete_quality'}):
            self.record(body['id']);return worktree_adoption.record_task_result(self.store,self.storage,body['id'],body['report'],body.get('complete_quality',False))
        if action=='adoption-status' and set(body)=={'id'}:
            self.record(body['id']);result=worktree_adoption.status(self.storage,body['id'])
            return result|{'can_record_quality':worktree_adoption.can_record_quality(self.store,self.storage,body['id'],result)}
        if action in ('adoption-preview','adoption-apply'):
            required={'id','sha','note','allow_unverified'}|({'expected'} if action=='adoption-apply' else set())
            if set(body)!=required:raise ValueError('Invalid adoption request')
            jid=body['id'];self.record(jid)
            params=(self.store,self.storage,jid,body['sha'],body['note'],body['allow_unverified'])
            if action=='adoption-preview':return worktree_adoption.preview(*params)
            with self.lock:
                if self.thread and self.thread.is_alive():raise ValueError('Wait until isolated execution and checks finish')
                result=worktree_adoption.apply(*params,body['expected'])
                return result|{'can_record_quality':worktree_adoption.can_record_quality(self.store,self.storage,jid,result)}
        if action in ('route-preview','route-run','route-status','route-cancel'):
            required={'id'} if action in ('route-status','route-cancel') else {'id','brief','timeout','max_edits'}|({'expected'} if action=='route-run' else set())
            if set(body)!=required:raise ValueError('Invalid orchestration route request')
            jid=body['id'];self.record(jid);key=('route',jid)
            if action=='route-status':
                result=worktree_route.status(self.storage,jid)
                with self.lock:
                    if key==getattr(self,'route_active',None) and not result['attempts'] and result['status'] in ('not_started','interrupted_unknown'):result['status']='starting'
                    elif key in self.start_errors and result['status']=='not_started':result.update(status='failed_to_start',error=self.start_errors[key])
                    elif result['status'] in ('starting','running') and key!=getattr(self,'route_active',None):result.update(status='interrupted_unknown',error='Route not managed by this process; inspect individual receipts')
                return result
            if action=='route-preview':
                return worktree_route.preview(self.storage,jid,body['brief'],body['timeout'],body['max_edits'],self.discovery,worktree_route.context_for(self.store,jid,'prepared'))
            with self.lock:
                if action=='route-cancel':
                    result=worktree_route.cancel(self.storage,jid)
                    if key==getattr(self,'route_active',None) and self.stop_event and result.get('cancel_requested'):
                        self.stop_event.set()
                        return {'id':jid,'status':'cancelling','cancel_requested':True}
                    if result['status'] in ('starting','running') and key!=getattr(self,'route_active',None):
                        result.update(status='interrupted_unknown',error='Route not managed by this process; inspect individual receipts')
                    return result
                repeated=worktree_route.same_submission(self.storage,jid,body['brief'],body['timeout'],body['max_edits'],body['expected'])
                if repeated is not None:
                    if repeated['status'] in ('starting','running') and key!=getattr(self,'route_active',None):
                        repeated.update(status='interrupted_unknown',error='Route not managed by this process; inspect individual receipts')
                    return repeated|{'id':jid}
                if self.thread and self.thread.is_alive():raise ValueError('An isolated execution is already active')
                launch=worktree_route.authorize(self.store,self.storage,jid,body['brief'],body['timeout'],body['max_edits'],body['expected'],discovery)
                if launch is None:
                    result=worktree_route.status(self.storage,jid)
                    if result['status'] in ('starting','running'):result.update(status='interrupted_unknown',error='Route not managed by this process; inspect individual receipts')
                    return result|{'id':jid}
                self.active=jid;self.route_active=key;self.stop_event=threading.Event();self.start_errors.pop(key,None)
                def on_attempt(attempt_id):
                    with self.lock:self.active=attempt_id
                def worker():
                    try:worktree_route.execute(self.store,self.storage,jid,body['brief'],body['timeout'],body['max_edits'],body['expected'],discovery,self.stop_event,on_attempt,launch=launch)
                    except (ValueError,OSError):
                        with self.lock:self.start_errors[key]='Route could not start; review a fresh plan'
                    finally:
                        with self.lock:self.active=None;self.route_active=None
                self.thread=threading.Thread(target=worker,daemon=True,name='agentenda-orchestration-route');self.thread.start()
                return {'status':'starting','id':jid}
        if action in ('quality-preview','quality-status','quality-cancel','quality-run'):
            required={'id','sha'}|({'expected'} if action=='quality-run' else set())
            if set(body)!=required:raise ValueError('Invalid quality pipeline request')
            jid=body['id'];sha=body['sha'];self.record(jid)
            key=('quality',jid,sha)
            def current():
                try:
                    self.record(jid)
                    if bindings.row(self.store,jid):bindings.get_context(self.store,jid,'review_required')
                    return True
                except (ValueError,OSError):return False
            if action=='quality-preview':
                worktree_route.require_manual_evidence_action(self.storage,jid)
                if not current():raise ValueError('Workflow task binding changed')
                return quality_pipeline.preview(self.storage,jid,sha,self.discovery)
            if action=='quality-status':
                result=quality_pipeline.status(self.storage,jid,sha)
                with self.lock:
                    if key==getattr(self,'quality_active',None) and not result.get('steps') and result['status'] in ('not_started','interrupted_unknown'):result['status']='starting'
                    elif key in self.start_errors and result['status']=='not_started':result.update(status='failed_to_start',error=self.start_errors[key])
                    elif result['status']=='running' and key!=getattr(self,'quality_active',None):result.update(status='interrupted_unknown',error='Pipeline not managed by this process; inspect individual receipts')
                return result
            with self.lock:
                if action=='quality-cancel':
                    approval=self.approval_path('quality',body)
                    result=quality_pipeline.cancel(self.storage,jid,sha,approved=approval.exists())
                    if result.get('cancel_requested') and key==getattr(self,'quality_active',None) and self.stop_event:
                        self.stop_event.set()
                        return {'id':jid,'status':'cancelling','cancel_requested':True}
                    if result['status'] in ('not_started','running'):
                        result.update(status='interrupted_unknown',error='Cancellation recorded; worker outcome unknown. No retry.')
                    return result|{'id':jid}
                if self.thread and self.thread.is_alive():raise ValueError('An isolated execution is already active')
                worktree_route.require_manual_evidence_action(self.storage,jid)
                if not current():raise ValueError('Workflow task binding changed')
                plan=quality_pipeline.preview(self.storage,jid,sha,self.discovery)
                if plan['fingerprint']!=body['expected']:raise ValueError('Quality plan changed; approve it again')
                self.active=jid;self.quality_active=key;self.stop_event=threading.Event();self.start_errors.pop(key,None)
                def worker():
                    try:quality_pipeline.execute(self.storage,jid,sha,body['expected'],self.discovery,self.stop_event,current)
                    except (ValueError,OSError):
                        with self.lock:self.start_errors[key]='Quality pipeline could not start; review a fresh plan'
                    finally:
                        with self.lock:self.active=None;self.quality_active=None
                self.thread=threading.Thread(target=worker,daemon=True,name='agentenda-quality-pipeline');self.thread.start()
                return {'status':'starting','id':jid}
        if action=='test-options' and set(body)=={'id'}:
            self.record(body['id']);return {'options':worktree_tests.options(self.storage,body['id'])}
        if action in ('test-preview','test-status') and set(body)=={'id','sha','kind'}:
            self.record(body['id'])
            if action=='test-preview':
                worktree_route.require_manual_evidence_action(self.storage,body['id'])
                return worktree_tests.preview(self.storage,body['id'],body['sha'],body['kind'],self.discovery)
            result=worktree_tests.status(self.storage,body['id'],body['sha'],body['kind'])
            with self.lock:
                error=self.start_errors.get(('test',body['id'],body['sha'],body['kind']))
            if error and result['status']=='not_started':result.update(status='failed_to_start',error=error)
            return result
        if action=='test-run' and set(body)=={'id','sha','kind','expected'}:
            jid=body['id'];sha=body['sha'];kind=body['kind'];expected=body['expected'];self.record(jid)
            with self.lock:
                if self.thread and self.thread.is_alive():raise ValueError('An isolated execution is already active')
                worktree_route.require_manual_evidence_action(self.storage,jid)
                plan=worktree_tests.preview(self.storage,jid,sha,kind,self.discovery)
                if plan['fingerprint']!=expected:raise ValueError('Test plan changed; approve it again')
                self.active=jid;self.stop_event=threading.Event();key=('test',jid,sha,kind);self.start_errors.pop(key,None)
                def worker():
                    try:worktree_tests.execute(self.storage,jid,sha,kind,expected,self.discovery,self.stop_event)
                    except (ValueError,OSError):
                        with self.lock:self.start_errors[key]='Test could not start; review a fresh plan'
                    finally:
                        with self.lock:self.active=None
                self.thread=threading.Thread(target=worker,daemon=True,name='agentdesk-offline-tests');self.thread.start()
            return {'id':jid,'status':'starting'}
        if action=='reviewer-preview' and set(body)=={'id','sha'}:
            self.record(body['id']);worktree_route.require_manual_evidence_action(self.storage,body['id']);return worktree_reviewer.preview(self.storage,body['id'],body['sha'],self.discovery)
        if action=='reviewer-status' and set(body)=={'id','sha'}:
            self.record(body['id']);result=worktree_reviewer.status(self.storage,body['id'],body['sha'])
            with self.lock:error=self.start_errors.get(('reviewer',body['id'],body['sha']))
            if error and result['status']=='not_started':result.update(status='failed_to_start',error=error)
            return result
        if action=='reviewer-run' and set(body)=={'id','sha','expected'}:
            jid=body['id'];sha=body['sha'];expected=body['expected'];self.record(jid)
            with self.lock:
                if self.thread and self.thread.is_alive():raise ValueError('An isolated Codex execution is already active')
                worktree_route.require_manual_evidence_action(self.storage,jid)
                plan=worktree_reviewer.preview(self.storage,jid,sha,self.discovery)
                if plan['fingerprint']!=expected:raise ValueError('Review plan changed; approve it again')
                self.active=jid;self.stop_event=threading.Event();key=('reviewer',jid,sha);self.start_errors.pop(key,None)
                def worker():
                    try:worktree_reviewer.execute(self.storage,jid,sha,expected,self.discovery,self.stop_event)
                    except (ValueError,OSError):
                        with self.lock:self.start_errors[key]='Review could not start; review a fresh plan'
                    finally:
                        with self.lock:self.active=None
                self.thread=threading.Thread(target=worker,daemon=True,name='agentdesk-independent-review');self.thread.start()
            return {'id':jid,'status':'starting'}
        if action in ('export','apply-preview') and set(body)=={'id','expected'}:
            jid=body['id'];self.record(jid)
            if worktree_runner.status(self.storage,jid)['status'] in ('running','initializing','interrupted_unknown'):raise ValueError('Wait until execution has stopped')
            return worktrees.export_patch(self.storage,jid,body['expected']) if action=='export' else worktrees.apply_preview(self.storage,jid,body['expected'])
        if action=='task-info' and set(body)=={'task_id'}:
            with self.store.connection() as conn:
                task,epoch=self.store._active_epoch(conn,body['task_id']);import json
                spec=json.loads(task['spec']);roles=[];info=None
                for role in spec['roles']:
                    try:ctx=bindings.context(self.store,conn,task['id'],role)
                    except ValueError:continue
                    roles.append(role);info=ctx
                if not roles:raise ValueError('No verified Codex role is registered for this task and project')
                run=conn.execute('SELECT title,snapshot,workflow_id FROM runs WHERE id=?',(task['run_id'],)).fetchone();goal=json.loads(run['snapshot']).get('orchestration') or {}
                brief='\n'.join(x for x in (goal.get('goal') or run['title'],spec['title'],spec['deliverable'],('Ограничения: '+goal['constraints']) if goal.get('constraints') else '') if x)[:1600]
                return {'task_id':task['id'],'run_id':task['run_id'],'title':spec['title'],'deliverable':spec['deliverable'],'brief':brief,'generated':bool(goal) or run['workflow_id']=='general-development','goal':goal.get('goal') or run['title'],'constraints':goal.get('constraints') or '', 'roles':roles,'project':info['project'],'task_epoch':epoch}
        if action=='local-models' and not body:return local_model.available()
        if action in ('task-start-preview','task-start-readiness') and set(body)-{'local_model','agent'}=={'project_id','goal','kind','constraints'}:
            busy=bool(self.thread and self.thread.is_alive())
            readiness=action=='task-start-readiness'
            if busy and not readiness:raise ValueError('An isolated execution is already active')
            return task_start.preview(self.store,self.storage,self.discovery,{k:v for k,v in body.items() if k not in ('local_model','agent')},
                                      model=body.get('local_model'),agent=body.get('agent'),allow_blocked=readiness,busy=busy)
        if action=='task-start' and set(body)-{'local_model','agent'}=={'project_id','goal','kind','constraints','request_id','expected'}:return task_start.start(self,body)
        if action=='task-result' and set(body)=={'id'}:return task_result.preview(self,body['id'])
        if action=='task-reject' and set(body) in ({'id'},{'id','touched'}):return task_result.reject(self,body['id'],body.get('touched',False))
        if action=='task-accept' and set(body)=={'id','expected'}:return task_result.accept(self,body['id'],body['expected'])
        if action=='task-preview' and set(body)=={'task_id','role'}:
            bindings.expire_preparation(self.store,body['task_id']);return bindings.preview(self.store,body['task_id'],body['role'])
        if action=='task-prepare' and set(body)=={'task_id','role','expected'}:return bindings.prepare(self.store,body['task_id'],body['role'],body['expected'],self.storage)
        if action=='recover' and set(body)=={'id'}:
            jid=body['id'];self.record(jid)
            with self.lock:
                if self.thread and self.thread.is_alive():raise ValueError('Wait until isolated execution and checks finish')
                result=worktree_runner.status(self.storage,jid)
                if not self.recoverable(jid,result):raise ValueError('Cannot confirm that the process has stopped')
                if result['status']=='interrupted':result=worktree_runner.recover(self.storage,jid)
                bindings.finish(self.store,jid,result['status']);return result
        if action=='release' and set(body)=={'id'}:
            with self.lock:
                if self.active==body['id'] and self.thread and self.thread.is_alive():raise ValueError('Wait until isolated execution and checks finish')
            if worktree_runner.status(self.storage,body['id'])['status'] in ('running','initializing','interrupted_unknown'):raise ValueError('Wait until execution is stopped')
            return bindings.release(self.store,body['id'])
        if action=='preview' and set(body)=={'project_id'}:return worktrees.preview(self.source(body['project_id']))
        if action=='prepare' and set(body)=={'project_id','expected'}:return worktrees.prepare(self.source(body['project_id']),body['expected'],self.storage)
        if action in ('status','inspect','cancel') and set(body)=={'id'}:
            jid=body['id'];self.record(jid)
            if action=='status':
                result=worktree_runner.status(self.storage,jid);binding=bindings.row(self.store,jid)
                if binding:result['binding']={k:binding[k] for k in ('task_id','run_id','role','status')}
                with self.lock:
                    if jid in self.start_errors and result['status']=='prepared':result.update(status='failed_to_start',error=self.start_errors[jid])
                    elif self.active==jid and result['status']=='prepared':result['status']='starting'
                    result['recoverable']=self.recoverable(jid,result)
                return result
            if action=='cancel':return worktree_runner.cancel(self.storage,jid)
            if worktree_runner.status(self.storage,jid)['status'] in ('running','initializing','interrupted_unknown'):raise ValueError('Wait for a confirmed terminal state before reviewing changes')
            return worktrees.inspect(self.storage,jid)
        if action=='run-preview' and set(body)=={'id','brief','timeout'}:
            self.record(body['id']);return worktree_runner.preview_run(self.storage,body['id'],body['brief'],body['timeout'],self.discovery,bindings.get_context(self.store,body['id']))
        if action=='run' and set(body)=={'id','brief','timeout','expected'}:return self.start(body['id'],body['brief'],body['expected'],body['timeout'])
        raise ValueError('Invalid worktree request')
