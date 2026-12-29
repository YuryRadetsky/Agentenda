import concurrent.futures
import tempfile
import unittest
from pathlib import Path
from agentdesk.store import Store
from agentdesk.orchestration import preview,create
from agentdesk.local_execution import LocalExecution
from agentdesk.local_inference import MODEL

DRAFT={'draft':'Original synthetic draft','usage':{'input_tokens':42,'output_tokens':10},'truncated':False}

class AdoptionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve();self.s=Store(self.root/'desk.sqlite');pid=self.s.add_project('Synthetic');f={'project_id':pid,'goal':'Synthetic design','kind':'design','provider':'manual','constraints':'No real data'};p=preview(self.s,**f);self.rid=create(self.s,p['fingerprint'],**f)['run_id'];self.q=LocalExecution(self.s,model_info=lambda:{'model':MODEL,'digest':'fixture'});self.s.local_execution=self.q
    def tearDown(self):self.tmp.cleanup()
    def tasks(self):return {t['step_key']:t for r in self.s.state()['runs'] if r['id']==self.rid for t in r['tasks']}
    def act(self,key,action,result='',verdict=''):
        t=self.tasks()[key];return self.s.transition(t['id'],action,result,verdict=verdict,expected_attempt=t['attempt'])
    def call(self,key,context=False):
        t=self.tasks()[key];j=self.q.plan(t['id'],t['spec']['roles'][0],'Synthetic brief',128,30,context);self.q.action(j['id'],'approve');c=self.q.claim();self.q.finish(c['id'],c['fence'],DRAFT);return self.q.detail(j['id'])
    def adopt(self,j,report='Edited synthetic report',note='Owner checked the synthetic report',verdict=''):
        return self.q.adopt(j['id'],report,note,verdict,j['task_attempt'])
    def ready_output(self):
        self.adopt(self.call('plan'));self.act('plan','approve');self.adopt(self.call('produce'))
    def test_owner_adopts_draft_and_original_stays_immutable(self):
        j=self.call('plan');self.assertEqual(self.tasks()['plan']['status'],'pending')
        res=self.adopt(j);self.assertEqual(res['task_status'],'awaiting_approval');self.assertEqual(self.tasks()['plan']['result'],'Edited synthetic report');self.assertEqual(self.q.detail(j['id'])['draft'],DRAFT['draft']);self.assertTrue(self.q.detail(j['id'])['adoption']['edited']);self.assertFalse(self.tasks()['produce']['ready']);self.act('plan','approve');self.assertTrue(self.tasks()['produce']['ready'])
        self.assertRaises(ValueError,self.adopt,j)
    def test_review_context_is_explicit_and_versioned(self):
        self.ready_output();j=self.call('review',True);self.assertEqual(j['dependencies'][0]['reported_result'],'Edited synthetic report');self.assertEqual(j['dependencies'][0]['step'],'produce')
        self.assertRaises(ValueError,self.adopt,j);self.assertEqual(self.tasks()['review']['status'],'pending')
        self.adopt(j,verdict='changes_required');self.assertFalse(self.tasks()['verify']['ready']);self.act('review','rework','Fix report')
        self.assertFalse(self.q.detail(j['id'])['task_current']);self.assertRaises(ValueError,self.adopt,j,verdict='pass')
        self.adopt(self.call('produce'),report='New version');new=self.call('review',True);self.assertEqual(new['dependencies'][0]['reported_result'],'New version')
        self.adopt(new,verdict='pass');verify=self.call('verify',False);self.assertEqual(verify['dependencies'],[]);self.adopt(verify,verdict='pass');self.assertTrue(self.tasks()['accept']['ready'])
    def test_stale_draft_and_parallel_duplicate_rejected(self):
        j=self.call('plan');self.act('plan','start');self.assertRaises(ValueError,self.adopt,j)
        fresh=self.call('plan');
        def adopt(_):
            try:self.adopt(fresh);return True
            except ValueError:return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:self.assertEqual(sum(pool.map(adopt,range(4))),1)
    def test_missing_note_and_active_call_rejected_without_state_change(self):
        j=self.call('plan');self.assertRaises(ValueError,self.adopt,j,note='');self.assertEqual(self.tasks()['plan']['status'],'pending')
        t=self.tasks()['plan'];q=self.q.plan(t['id'],t['spec']['roles'][0],'Next attempt',128,30)
        self.assertRaises(ValueError,self.adopt,j);self.q.action(q['id'],'cancel');self.adopt(j)
    def test_over_budget_dependency_omitted_not_truncated(self):
        self.adopt(self.call('plan'),report='a'*1500);self.act('plan','approve');j=self.call('produce',True);self.assertIsNone(j['dependencies'][0]['reported_result']);self.assertEqual(j['dependencies'][0]['omission_reason'],'budget')
