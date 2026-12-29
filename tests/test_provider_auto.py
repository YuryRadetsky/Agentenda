import concurrent.futures,json,tempfile,threading,unittest,time
from pathlib import Path
from agentdesk.store import Store
from agentdesk.doctor import config_paths,inspect_sources
from agentdesk.orchestration import preview,create
from agentdesk.provider_transport import binary_identity
from agentdesk.provider_execution import ProviderExecution
from agentdesk.provider_auto import ProviderAuto
from test_agentdesk import fixture

class ProviderAutoTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name).resolve();self.s=Store(self.root/'desk.sqlite');reg=self.root/'registry';reg.mkdir();team,projects,flow=fixture(reg);cg=reg/'claude';cg.mkdir();co=reg/'codex';co.mkdir();self.co=co
        for name in ('product-manager','designer','design-reviewer','usability-tester','planner','engineer','code-reviewer','app-tester'):
            (co/(name+'.toml')).write_text(f'name="{name}"\ndescription="Synthetic"\nmodel="inherit"\ndeveloper_instructions="Synthetic role {name}"\n')
        config=config_paths(team,projects,flow,cg,co);b=inspect_sources(config);self.s.import_inventory(b['definitions'],b['projects'],b['workflow'],config);self.real=next(p['id'] for p in self.s.state()['projects'] if p['path']);self.virtual=self.s.add_project('Fictional');self.stub=self.root/'fixture-cli';self.stub.write_text('#!/bin/sh\nexit 0\n');self.stub.chmod(0o700);self.timestamp=time.time();self.s.provider_execution=ProviderExecution(self.s,discovery=lambda p:{'identity':binary_identity(self.stub),'version':'fixture','auth_profile':'default'});self.q=self.s.provider_execution;self.a=ProviderAuto(self.s,clock=lambda:self.timestamp);self.s.provider_auto=self.a;self.rid=self.create_run(self.virtual,'design')
    def create_run(self,pid,kind):
        fields={'project_id':pid,'goal':'Synthetic task','kind':kind,'provider':'codex','constraints':'No source files'};r=preview(self.s,**fields);self.assertEqual(r['plan']['steps'][0]['assignment']['availability'],'registered');return create(self.s,r['fingerprint'],**fields)['run_id']
    def task(self,key='plan'):return next(t for r in self.s.state()['runs'] if r['id']==self.rid for t in r['tasks'] if t['step_key']==key)
    def authorize(self,n=2):r=self.a.preview(self.rid,n,30);return self.a.start(self.rid,n,30,r['fingerprint'])
    def status(self):return next(r['provider_auto'] for r in self.s.state()['runs'] if r['id']==self.rid)
    def fake_finish(self,jid,success=True):
        j=self.q.claim();self.assertEqual(j['id'],jid);self.q.finish(jid,j['fence'],{'draft':'Synthetic draft','usage':{'input_tokens':2,'output_tokens':3}} if success else None,'Synthetic failure');return j
    def test_same_automatic_grant_confirmation_is_idempotent(self):
        report=self.a.preview(self.rid,2,30)
        first=self.a.start(self.rid,2,30,report['fingerprint'])
        self.assertEqual(first,self.a.start(self.rid,2,30,report['fingerprint']))
        with self.assertRaises(ValueError):self.a.start(self.rid,2,30,'different')
        with self.assertRaises(ValueError):self.a.start(self.rid,3,30,report['fingerprint'])
        self.assertEqual(len(first['jobs']),0)

    def test_once_approved_budget_and_owner_review(self):
        report=self.a.preview(self.rid,2,30);self.assertIsNone(self.a.tick());self.assertIsNone(self.q.claim());self.assertRaises(ValueError,self.a.start,self.rid,2,30,'bad');self.a.start(self.rid,2,30,report['fingerprint'])
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:rs=list(pool.map(lambda _:self.a.tick(),range(4)))
        self.assertEqual(len([x for x in rs if x]),1);j=next(x for x in rs if x);self.fake_finish(j);self.assertEqual(self.task()['status'],'pending');self.assertIsNone(self.a.tick());self.assertEqual(self.status()['note'],'owner_review');self.q.adopt(j,'Owner-reviewed synthetic result','Checked fixture','',self.task()['attempt']);self.assertIsNone(self.a.tick());self.s.transition(self.task()['id'],'approve',expected_attempt=self.task()['attempt']);j2=self.a.tick();self.assertIsNotNone(j2);self.assertIn('Owner-reviewed synthetic result',self.q.detail(j2)['manifest']['prompt']);self.fake_finish(j2);self.q.adopt(j2,'Owner checked second result','Checked fixture','',self.task('produce')['attempt']);self.assertIsNone(self.a.tick());self.assertEqual(self.status()['state'],'complete');self.assertEqual(self.status()['remaining'],0)
    def test_pause_resume_and_expired_grant(self):
        self.authorize();j=self.a.tick();self.a.action(self.rid,'pause');self.assertIsNone(self.q.claim());self.assertEqual(self.q.detail(j)['status'],'queued');self.a.action(self.rid,'resume');claimed=self.q.claim();self.assertEqual(claimed['id'],j);self.timestamp+=1801;self.assertTrue(self.q.should_stop(claimed));self.a.tick();self.assertEqual(self.status()['state'],'expired');self.assertIsNone(self.q.claim())
    def test_failure_does_not_retry_and_stop_cancels(self):
        self.authorize();j=self.a.tick();self.fake_finish(j,False);self.assertIsNone(self.a.tick());self.assertEqual(self.status()['state'],'paused');self.assertEqual(self.status()['note'],'call_failed_no_retry');self.a.action(self.rid,'resume');self.assertIsNone(self.a.tick());self.assertEqual(len(self.status()['jobs']),1);self.a.action(self.rid,'stop');self.assertEqual(self.status()['state'],'stopped')
    def test_provider_and_role_drift_fail_closed(self):
        report=self.a.preview(self.rid,2,30);self.stub.write_text(self.stub.read_text()+'# changed');self.assertRaises(ValueError,self.a.start,self.rid,2,30,report['fingerprint']);self.authorize();path=self.co/'product-manager.toml';path.write_text(path.read_text()+'# changed');self.assertIsNone(self.a.tick());self.assertEqual(self.status()['state'],'paused');self.assertEqual(self.status()['jobs'],[])
    def test_code_and_real_test_stages_excluded(self):
        self.rid=self.create_run(self.real,'development');m=self.a.preview(self.rid,4,30)['manifest'];self.assertEqual(len(m['tasks']),1);self.assertEqual(m['tasks'][0]['role'],'planner');self.assertEqual(m['max_calls'],1);self.assertEqual(sum(t['reason']=='code_or_check_requires_explicit_approval' for t in m['manual_tasks']),3);self.assertFalse(m['project_files']);self.assertFalse(m['auto_accept'])

    def test_independent_quality_drafts_do_not_wait_for_sibling_acceptance(self):
        self.authorize(4)
        plan=self.a.tick();self.fake_finish(plan)
        self.assertIsNone(self.a.tick())  # Production requires the accepted plan.
        self.q.adopt(plan,'Synthetic plan approved','Checked fixture','',self.task()['attempt'],approve_step=True)
        produce=self.a.tick();self.fake_finish(produce)
        self.assertIsNone(self.a.tick())  # Checks require accepted production.
        self.q.adopt(produce,'Approved synthetic production','Checked fixture','',self.task('produce')['attempt'])
        review=self.a.tick();self.fake_finish(review)
        self.assertEqual(self.task('review')['status'],'pending')
        verify=self.a.tick();self.assertIsNotNone(verify);self.assertNotEqual(review,verify)
        prompt=self.q.detail(verify)['manifest']['prompt']
        self.assertIn('Approved synthetic production',prompt)
        self.assertNotIn('Synthetic draft',prompt)
        self.fake_finish(verify)
        self.assertIsNone(self.a.tick());self.assertEqual(self.status()['note'],'owner_review')
        self.q.adopt(review,'Owner reviewed first check','Checked fixture','pass',self.task('review')['attempt'])
        self.q.adopt(verify,'Owner reviewed second check','Checked fixture','pass',self.task('verify')['attempt'])
        self.assertIsNone(self.a.tick());self.assertEqual(self.status()['state'],'complete')
        self.assertEqual(self.task('accept')['status'],'pending')
        self.assertEqual(len(self.status()['jobs']),4)

    def test_rework_gate_blocks_independent_successor_and_no_retry(self):
        self.authorize(4)
        plan=self.a.tick();self.fake_finish(plan)
        self.q.adopt(plan,'Checked plan','Owner review','',self.task()['attempt'],approve_step=True)
        produce=self.a.tick();self.fake_finish(produce)
        self.q.adopt(produce,'Checked result','Owner review','',self.task('produce')['attempt'])
        review=self.a.tick();self.fake_finish(review)
        verify=self.a.tick();self.assertIsNotNone(verify)
        self.q.adopt(review,'Defect found','Owner review','changes_required',self.task('review')['attempt'])
        self.assertIsNone(self.q.claim()) # queued verification is no longer authorized by readiness
        self.assertIsNone(self.a.tick());self.assertEqual(self.status()['state'],'paused')
        self.assertEqual(self.task('accept')['status'],'pending')

    def test_light_model_bound_to_grant_and_queue(self):
        from unittest.mock import patch
        fields=dict(project_id=self.virtual,goal='Переведи подписи кнопок на английский',
                    kind='design',provider='codex',constraints='')
        rid=create(self.s,preview(self.s,**fields)['fingerprint'],**fields)['run_id']
        with patch('agentdesk.model_routing.available',return_value=True):
            grant=self.a.preview(rid,2,30)
            self.assertEqual([x['model'] for x in grant['manifest']['tasks']],
                             ['gpt-6-luna','gpt-6-luna','inherit','inherit'])
            self.a.start(rid,2,30,grant['fingerprint'])
            job=self.q.detail(self.a.tick())
            self.assertEqual(job['manifest']['args'][-3:-1],['--model','gpt-6-luna'])
            self.assertEqual(self.q.claim()['model'],'gpt-6-luna')

    def test_preserve_strong_or_explicit_model(self):
        from unittest.mock import patch
        from agentdesk.model_routing import select_model
        with patch('agentdesk.model_routing.available',return_value=True):
            for provider,model,key,brief in [('codex','inherit','review','Translate text'),
                ('codex','inherit','produce','Summarize security risks'),
                ('codex','pinned','plan','Translate text'),('claude','inherit','plan','Translate text')]:
                self.assertEqual(select_model(provider,model,key,{},brief),model)
        with patch('agentdesk.model_routing.available',return_value=False):
            self.assertEqual(select_model('codex','inherit','plan',{},'Translate text'),'inherit')
