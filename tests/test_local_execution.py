import concurrent.futures
import tempfile
import threading
import subprocess
from unittest.mock import Mock
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from agentdesk.store import Store
from agentdesk.local_execution import LocalExecution,LocalWorker,run_child,MAX_CALLS,MAX_OUTPUT_RESERVED
from agentdesk.local_inference import run,MODEL
from agentdesk.workspace import add_single

MODEL_INFO={'model':MODEL,'digest':'synthetic-digest'}
DRAFT={'draft':'Synthetic text draft','usage':{'input_tokens':42,'output_tokens':10},'truncated':False}

class FakeClient:
    def __init__(self,remote=False,tool=False):self.remote=remote;self.tool=tool;self.calls=[]
    def request(self,path,payload=None):
        self.calls.append((path,payload))
        if path=='/api/tags':return {'models':[{'name':MODEL,'digest':MODEL_INFO['digest'],'size':2_000_000_000,'remote_host':'example' if self.remote else None}]}
        if path=='/api/show':return {}
        return {'done':True,'done_reason':'stop','message':{'content':'Synthetic draft','tool_calls':[{}] if self.tool else []},'prompt_eval_count':30,'eval_count':8}

class LocalExecutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve();self.s=Store(self.root/'desk.sqlite');p=self.s.add_project('Synthetic');self.rid=self.s.start_run(p,'general-development','Test draft');self.t=1000
        self.q=LocalExecution(self.s,clock=lambda:self.t,model_info=lambda:MODEL_INFO);self.s.local_execution=self.q
    def tearDown(self):self.tmp.cleanup()
    def task(self,rid=None):return next(r for r in self.s.state()['runs'] if r['id']==(rid or self.rid))['tasks'][0]
    def plan(self,rid=None,tokens=128):
        t=self.task(rid);return self.q.plan(t['id'],t['spec']['roles'][0],'Synthetic test data',tokens,30)
    def claim(self,j):self.q.action(j['id'],'approve');return self.q.claim()
    def test_explicit_approval_and_result_not_task_completion(self):
        j=self.plan();self.assertEqual(j['status'],'planned');self.assertIsNone(self.q.claim());c=self.claim(j)
        self.assertEqual(c['attempt'],1);self.assertTrue(self.q.finish(c['id'],c['fence'],DRAFT));r=self.q.detail(j['id']);self.assertEqual(r['status'],'succeeded');self.assertEqual(r['draft'],DRAFT['draft']);self.assertFalse(r['output_is_verified']);self.assertEqual(self.task()['status'],'pending')
        self.assertNotIn('brief',self.s.state()['local_jobs'][0]);self.assertNotIn('draft',self.s.state()['local_jobs'][0]);self.assertNotIn('fence',str(r))
    def test_cancel_during_inference_fences_draft(self):
        j=self.plan();c=self.claim(j);self.q.action(j['id'],'cancel');self.assertTrue(self.q.should_stop(c));self.assertIsNone(self.q.claim());self.q.finish(c['id'],c['fence'],DRAFT);r=self.q.detail(j['id']);self.assertEqual(r['status'],'cancelled');self.assertFalse(r['has_draft']);self.assertFalse(self.q.finish(c['id'],c['fence'],DRAFT))
    def test_task_transition_invalidates_active_job(self):
        j=self.plan();c=self.claim(j);self.s.transition(self.task()['id'],'start');self.assertTrue(self.q.should_stop(c));self.q.finish(c['id'],c['fence'],DRAFT);self.assertEqual(self.q.detail(j['id'])['status'],'cancelled')
    def test_expired_lease_no_automatic_retry(self):
        j=self.plan();c=self.claim(j);self.t+=50;self.assertIsNone(self.q.claim());self.assertEqual(self.q.detail(j['id'])['status'],'failed');self.assertFalse(self.q.finish(c['id'],c['fence'],DRAFT));self.q.action(j['id'],'retry');c2=self.q.claim();self.assertEqual(c2['attempt'],2);self.q.finish(c2['id'],c2['fence'],None,'Test failure');self.assertRaises(ValueError,self.q.action,j['id'],'retry')
    def test_serial_claim_and_duplicate_approval(self):
        j=self.plan();other=self.s.start_run(self.s.add_project('Other'),'general-development','Another');j2=self.plan(other)
        def approve(_):
            try:self.q.action(j['id'],'approve');return 1
            except ValueError:return 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:self.assertEqual(sum(pool.map(approve,range(4))),1)
        self.q.action(j2['id'],'approve')
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:claims=[c for c in pool.map(lambda _:self.q.claim(),range(4)) if c]
        self.assertEqual(len(claims),1);c=claims[0];self.q.finish(c['id'],c['fence'],DRAFT);self.assertIsNotNone(self.q.claim())
    def test_budget_counts_attempts_not_just_success(self):
        for _ in range(MAX_CALLS):
            j=self.plan(tokens=512);c=self.claim(j);self.q.finish(c['id'],c['fence'],None,'Fixture failure')
        b=self.s.state()['runs'][0]['local_budget'];self.assertEqual(b['calls'],MAX_CALLS);self.assertEqual(b['output_reserved'],MAX_OUTPUT_RESERVED)
        j=self.plan();self.assertRaises(ValueError,self.q.action,j['id'],'approve')
    def test_real_project_invalid_role_and_credentials_rejected(self):
        p=self.root/'Real';p.mkdir();add_single(self.s,str(p));pid=next(p['id'] for p in self.s.state()['projects'] if p['name']=='Real');rid=self.s.start_run(pid,'general-development','No real file work')
        with self.assertRaises(ValueError):self.plan(rid)
        t=self.task()
        for role,brief,tokens in [('owner','Test',128),('planner','sk-'+'x'*32,128),('planner','Test',999)]:
            with self.assertRaises(ValueError):self.q.plan(t['id'],role,brief,tokens,30)
    def test_simulation_and_local_job_mutually_exclusive(self):
        j=self.plan();self.assertRaises(ValueError,self.s.execution.plan,self.task()['id'],'planner');self.q.action(j['id'],'cancel');self.s.execution.plan(self.task()['id'],'planner');self.assertRaises(ValueError,self.plan)
    def test_invalid_claimed_output_rejected(self):
        j=self.plan();c=self.claim(j);self.q.finish(c['id'],c['fence'],{**DRAFT,'usage':{'input_tokens':1,'output_tokens':129}});self.assertEqual(self.q.detail(j['id'])['status'],'failed')
    def test_worker_thread_uses_approved_queue(self):
        j=self.plan();self.q.action(j['id'],'approve')
        def fake_runner(q,c,stop):q.finish(c['id'],c['fence'],DRAFT)
        worker=LocalWorker(self.q,fake_runner);worker.start()
        try:
            deadline=time.monotonic()+3
            while time.monotonic()<deadline and self.q.detail(j['id'])['status']!='succeeded':time.sleep(.03)
            self.assertEqual(self.q.detail(j['id'])['status'],'succeeded')
        finally:worker.stop()
    def test_inference_allowlist_digest_and_no_tools(self):
        payload={**MODEL_INFO,'brief':'Test only','max_tokens':128,'role':'planner','deliverable':'Checklist'};client=FakeClient();out=run(payload,client);self.assertEqual(out['usage']['output_tokens'],8)
        self.assertEqual([x[0] for x in client.calls],['/api/tags','/api/show','/api/chat']);body=client.calls[-1][1];self.assertNotIn('tools',body);self.assertEqual(body['options']['num_predict'],128)
        with self.assertRaises(ValueError):run(payload,FakeClient(remote=True))
        with self.assertRaises(ValueError):run(payload,FakeClient(tool=True))
        with self.assertRaises(ValueError):run({**payload,'digest':'changed'},FakeClient())

    def test_worker_closes_child_on_cancel_and_timeout(self):
        j=self.plan();c=self.claim(j);stop=threading.Event();child=Mock();child.poll.return_value=0
        def interrupted(*args,**kwargs):
            if kwargs.get('timeout') is not None:
                stop.set();raise subprocess.TimeoutExpired('fixture',.25)
            return b'',None
        child.communicate.side_effect=interrupted
        with patch('agentdesk.local_execution.subprocess.Popen',return_value=child):run_child(self.q,c,stop)
        child.kill.assert_called_once();self.assertEqual(self.q.detail(j['id'])['status'],'cancelled')
        j=self.plan();c=self.claim(j);child=Mock();child.poll.return_value=0;child.communicate.return_value=(b'',None)
        with patch('agentdesk.local_execution.subprocess.Popen',return_value=child),patch('agentdesk.local_execution.time.monotonic',side_effect=[0,31]):run_child(self.q,c,threading.Event())
        child.kill.assert_called_once();self.assertEqual(self.q.detail(j['id'])['status'],'failed');self.assertIn('time limit',self.q.detail(j['id'])['error'])
