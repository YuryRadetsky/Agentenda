import concurrent.futures
import json
import threading
import urllib.request
from urllib.error import HTTPError
from agentdesk.server import AppServer
import tempfile
import unittest
from pathlib import Path
from agentdesk.store import Store
from agentdesk.local_execution import LocalExecution
from agentdesk.local_inference import MODEL
from agentdesk.orchestration import preview,create
from agentdesk.workspace import add_single

DRAFT={'draft':'Synthetic draft','usage':{'input_tokens':42,'output_tokens':10},'truncated':False}
class DispatcherTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name).resolve(); self.s=Store(self.root/'desk.sqlite'); pid=self.s.add_project('Synthetic'); self.rid=self.make_run(pid);self.s.local_execution=LocalExecution(self.s,model_info=lambda:{'model':MODEL,'digest':'fixture'});self.d=self.s.dispatcher
    def tearDown(self):self.tmp.cleanup()
    def make_run(self,pid):
        f=dict(project_id=pid,goal='Synthetic app design',kind='design',provider='manual',constraints='Fictional data');return create(self.s,preview(self.s,**f)['fingerprint'],**f)['run_id']
    def state(self):return next(r for r in self.s.state()['runs'] if r['id']==self.rid)
    def task(self,key):return next(t for t in self.state()['tasks'] if t['step_key']==key)
    def authorize(self,n=4):return self.d.start(self.rid,'Make a fictional app design',n,128,30)
    def finish_job(self,job,error=False):
        q=self.s.local_execution;claimed=q.claim();self.assertEqual(claimed['id'],job)
        q.finish(job,claimed['fence'],None if error else DRAFT,'synthetic failure' if error else '')
    def adopt(self,job,text='Owner-reviewed synthetic report',verdict=''):
        q=self.s.local_execution;detail=q.detail(job);q.adopt(job,text,'Reviewed by owner',verdict,detail['task_attempt'])
    def transition(self,key,action,result='',verdict=''):
        t=self.task(key);return self.s.transition(t['id'],action,result,verdict=verdict,expected_attempt=t['attempt'])
    def test_end_to_end_auto_dispatch_and_handoff(self):
        self.assertIsNone(self.d.tick());self.authorize();plan=self.d.tick();self.assertTrue(plan);self.assertIsNone(self.d.tick());self.finish_job(plan);self.assertIsNone(self.d.tick());self.assertEqual(self.task('plan')['status'],'pending');self.adopt(plan);self.assertEqual(self.task('plan')['status'],'awaiting_approval');self.assertIsNone(self.d.tick());self.transition('plan','approve');produce=self.d.tick();self.assertEqual(self.s.local_execution.detail(produce)['dependencies'][0]['reported_result'],'Owner-reviewed synthetic report');self.finish_job(produce);self.adopt(produce,'Approved synthetic design');review=self.d.tick();self.assertEqual(self.s.local_execution.detail(review)['dependencies'][0]['reported_result'],'Approved synthetic design');self.finish_job(review);self.adopt(review,verdict='pass');verify=self.d.tick();self.finish_job(verify);self.adopt(verify,verdict='pass');self.assertIsNone(self.d.tick());self.assertTrue(self.task('accept')['ready']);self.transition('accept','start');self.transition('accept','submit','Owner final decision');self.transition('accept','approve');self.d.tick();self.assertEqual(self.state()['dispatcher']['state'],'complete');self.assertEqual(len(self.state()['dispatcher']['jobs']),4)
    def test_one_step_review_preserves_existing_dispatch_authorization(self):
        self.authorize(2);job=self.d.tick();self.finish_job(job);q=self.s.local_execution
        detail=q.detail(job);self.assertTrue(detail['approval_required'])
        with self.assertRaises(ValueError):q.adopt(job,'Reviewed','Note','',detail['task_attempt'],approve_step=1)
        self.assertEqual(self.task('plan')['status'],'pending')
        out=q.adopt(job,'Owner reviewed report','Checked fixture','',detail['task_attempt'],approve_step=True)
        self.assertEqual(out['task_status'],'done')
        self.assertEqual(q.detail(job)['draft'],'Synthetic draft')
        nxt=self.d.tick();self.assertTrue(nxt)
        self.assertEqual(q.detail(nxt)['dependencies'][0]['reported_result'],'Owner reviewed report')
        self.finish_job(nxt);d=q.detail(nxt)
        self.assertFalse(d['approval_required'])
        with self.assertRaises(ValueError):q.adopt(nxt,'Reviewed','Note','',d['task_attempt'],approve_step=True)
        self.assertEqual(self.task('produce')['status'],'pending')
        q.adopt(nxt,'Reviewed next','Note','',d['task_attempt'])
        self.assertIsNone(self.d.tick());self.assertEqual(len(self.state()['dispatcher']['jobs']),2)

    def test_concurrent_ticks_dispatch_once(self):
        self.authorize();
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:ids=list(pool.map(lambda _:self.d.tick(),range(6)))
        self.assertEqual(len([x for x in ids if x]),1);self.assertEqual(len(self.state()['dispatcher']['jobs']),1)
    def test_pause_resume_stop_cancel_owned_queue(self):
        self.authorize();self.d.action(self.rid,'pause');self.assertIsNone(self.d.tick());self.d.action(self.rid,'resume');j=self.d.tick();self.d.action(self.rid,'stop');self.assertEqual(self.s.local_execution.detail(j)['status'],'cancelled');self.assertIsNone(self.d.tick());self.assertRaises(ValueError,self.d.action,self.rid,'resume')
    def test_failure_does_not_retry(self):
        self.authorize();j=self.d.tick();self.finish_job(j,error=True);self.assertIsNone(self.d.tick());self.assertEqual(self.state()['dispatcher']['state'],'paused');self.d.action(self.rid,'resume');self.assertIsNone(self.d.tick());self.assertEqual(len(self.state()['dispatcher']['jobs']),1)
    def test_budget_and_dependency_omission_pause(self):
        self.authorize(1);j=self.d.tick();self.finish_job(j);self.adopt(j);self.transition('plan','approve');self.assertIsNone(self.d.tick());self.assertEqual(self.state()['dispatcher']['state'],'paused');self.assertEqual(len(self.state()['dispatcher']['jobs']),1)
    def test_large_dependency_rollback(self):
        self.authorize();j=self.d.tick();self.finish_job(j);self.adopt(j,'X'*1400);self.transition('plan','approve');self.assertIsNone(self.d.tick());self.assertEqual(self.state()['dispatcher']['state'],'paused');self.assertEqual(len(self.state()['dispatcher']['jobs']),1);self.assertEqual(len(self.s.state()['local_jobs']),1)
    def test_real_project_cannot_be_authorized(self):
        folder=self.root/'Real';folder.mkdir();add_single(self.s,str(folder));pid=next(p['id'] for p in self.s.state()['projects'] if p['path']);rid=self.make_run(pid);self.assertRaises(ValueError,self.d.start,rid,'text',4,128,30)
    def test_persistence_restart_and_no_duplicate(self):
        self.authorize();job=self.d.tick();other=Store(self.s.path);self.assertIsNone(other.dispatcher.tick());self.assertEqual(other.local_execution.detail(job)['status'],'queued')

    def test_http_owner_authorization_and_worker(self):
        app=AppServer(self.s,0);server_thread=threading.Thread(target=app.serve_forever,daemon=True);server_thread.start();base='http://127.0.0.1:'+str(app.server_address[1])
        def post(path,body,approved=True):
            headers={'Origin':base,'Content-Type':'application/json','X-AgentDesk-Token':app.token if approved else 'invalid'}
            with urllib.request.urlopen(urllib.request.Request(base+path,data=json.dumps(body).encode(),headers=headers),timeout=4) as response:return json.load(response)
        def fake_runner(execution,job,stop):execution.finish(job['id'],job['fence'],DRAFT)
        app.local_worker.runner=fake_runner
        try:
            path='/api/runs/'+self.rid+'/dispatch/start';body={'brief':'Fictional request','max_jobs':4,'max_tokens':128,'timeout_seconds':30}
            with self.assertRaises(HTTPError) as err:post(path,body,False)
            self.assertEqual(err.exception.code,403);self.assertIsNone(self.state()['dispatcher']);post(path,body);app.local_worker.start()
            import time
            deadline=time.monotonic()+4
            while time.monotonic()<deadline:
                jobs=self.state()['dispatcher']['jobs']
                if jobs and jobs[0]['status']=='succeeded':break
                time.sleep(.05)
            self.assertEqual(jobs[0]['status'],'succeeded');self.assertEqual(self.task('plan')['status'],'pending')
            self.assertEqual(post('/api/runs/'+self.rid+'/dispatch/action',{'action':'stop'})['state'],'stopped')
        finally:app.local_worker.stop();app.shutdown();app.server_close();server_thread.join(timeout=3)
