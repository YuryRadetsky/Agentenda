import tempfile
import unittest
from pathlib import Path
from agentdesk.store import Store
from agentdesk.orchestration import preview,create,classify,choose
from agentdesk.source_catalog import preview as source_preview,apply
from agentdesk.mcp_adapter import TaskScope


class OrchestrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve();self.store=Store(self.root/'desk.db');self.pid=self.store.add_project('Synthetic workspace')
        self.fields={'project_id':self.pid,'goal':'Improve UX design of a fictional app','kind':'auto','provider':'either','constraints':'No paid APIs'}
    def tearDown(self):self.tmp.cleanup()
    def plan(self,**changes):return preview(self.store,**{**self.fields,**changes})
    def start(self,**changes):
        fields={**self.fields,**changes};r=preview(self.store,**fields);self.rid=create(self.store,r['fingerprint'],**fields)['run_id'];return self.rid
    def tasks(self):return {t['step_key']:t for r in self.store.state()['runs'] if r['id']==self.rid for t in r['tasks']}
    def act(self,key,action,result='',verdict='',expected=None):
        t=self.tasks()[key];return self.store.transition(t['id'],action,result,verdict=verdict,expected_attempt=t['attempt'] if expected is None else expected)
    def done(self,key,verdict=''):
        self.act(key,'start');return self.act(key,'submit','Synthetic report',verdict=verdict)
    def ready_output(self):
        self.done('plan');self.act('plan','approve');self.done('produce')
    def test_preview_pure_and_manual_fallback(self):
        r=self.plan();p=r['plan'];self.assertEqual(p['kind'],'design');self.assertEqual(len(p['steps']),5);self.assertEqual(self.store.state()['runs'],[])
        self.assertTrue(all(s['assignment']['provider']=='manual' for s in p['steps']))
        self.assertEqual(p['steps'][4]['dependencies'],['review','verify']);self.assertFalse(p['execution'])
        self.assertEqual(self.plan()['fingerprint'],r['fingerprint']);self.assertEqual(classify('debug crash')[0],'debug')
        self.assertEqual(classify('market research')[0],'research');self.assertEqual(classify('unknown')[0],'development')
    def test_catalog_match_and_changed_preview(self):
        old=self.plan();folder=self.root/'Definitions';folder.mkdir();f=folder/'designer.md';f.write_text('---\nname: designer\ndescription: Design\nmodel: sonnet\n---\nPrivate instructions')
        r,_=source_preview(self.store,str(folder),'claude');apply(self.store,str(folder),'claude','',r['fingerprint'])
        with self.assertRaises(ValueError):create(self.store,old['fingerprint'],**self.fields)
        p=self.plan()['plan'];assignment=p['steps'][1]['assignment'];self.assertEqual(assignment['role'],'designer');self.assertEqual(assignment['availability'],'catalog_only')
        self.assertNotIn('Private instructions',str(p));self.assertEqual(self.plan(provider='codex')['plan']['steps'][1]['assignment']['provider'],'manual')
    def test_scope_and_conflicting_definitions(self):
        def row(scope,digest,origin='legacy'):return {'scope':scope,'provider':'claude','name':'engineer','origin':origin,'digest':digest,'source_path':'x','model':'test'}
        self.assertEqual(choose([row('','a'),row('/p','b')],'/p','either',('engineer',))['digest'],'b')
        self.assertEqual(choose([row('/p','b'),row('/p','c','catalog')],'/p','either',('engineer',))['availability'],'missing_definition')
    def test_approval_and_parallel_quality_gates(self):
        self.start();self.assertEqual(self.done('plan'),'awaiting_approval')
        with self.assertRaises(ValueError):self.act('produce','start')
        self.act('plan','approve');self.done('produce')
        self.assertTrue(self.tasks()['review']['ready']);self.assertTrue(self.tasks()['verify']['ready']);self.act('review','start')
        with self.assertRaises(ValueError):self.act('review','submit','No verdict')
        self.act('review','submit','Verified','pass');self.assertFalse(self.tasks()['accept']['ready']);self.done('verify','pass');self.assertTrue(self.tasks()['accept']['ready'])
        self.done('accept');self.act('accept','approve');self.assertEqual(self.tasks()['accept']['status'],'done')
    def test_rework_invalidates_sibling_reports_and_blocks_acceptance(self):
        self.start();self.ready_output();old=self.tasks()['verify'];scope=TaskScope(self.store.path,old['id'],old['spec']['roles'][0]);self.done('review','changes_required')
        self.assertEqual(self.tasks()['review']['status'],'failed');self.assertFalse(self.tasks()['verify']['ready'])
        with self.assertRaises(ValueError):self.act('verify','start')
        with self.assertRaises(ValueError):self.act('review','retry')
        self.act('review','rework','Fix report issues');tasks=self.tasks();self.assertEqual(tasks['produce']['status'],'pending');self.assertEqual(tasks['plan']['status'],'done');self.assertFalse(tasks['verify']['ready']);self.assertFalse(tasks['accept']['ready'])
        self.done('produce');self.act('verify','start')
        with self.assertRaises(ValueError):scope.context()
        with self.assertRaises(ValueError):self.act('verify','submit','Old report','pass',expected=old['attempt'])
        self.act('verify','submit','Fresh report','pass');self.done('review','pass');self.assertTrue(self.tasks()['accept']['ready'])
    def test_manual_handoff_and_mcp_full_goal(self):
        self.start(goal='Write research report '+('x'*220),kind='research');t=self.tasks()['plan'];role=t['spec']['roles'][0];h=self.store.prepare_handoff(t['id'],'manual',role)
        self.assertIn('No paid APIs',h['prompt']);self.assertGreater(len(h['manifest']['goal']),180);self.assertFalse(h['manifest']['permissions']['execution'])
        scope=TaskScope(self.store.path,t['id'],role);c=scope.context();self.assertEqual(c['goal'],h['manifest']['goal']);self.assertEqual(c['constraints'],'No paid APIs')
    def test_credential_and_invalid_plan_rejected(self):
        with self.assertRaises(ValueError):self.plan(goal='sk-'+'x'*32)
        with self.assertRaises(ValueError):self.plan(kind='arbitrary')
        with self.assertRaises(ValueError):create(self.store,'fake',**self.fields)
        self.assertEqual(self.store.state()['runs'],[])

    def test_registered_role_preferred_and_definition_drift_changes_plan(self):
        from test_agentdesk import fixture
        from agentdesk.doctor import config_paths,inspect_sources
        registry=self.root/'registry';registry.mkdir();team,projects,flow=fixture(registry);cg=registry/'claude';cg.mkdir();co=registry/'codex';co.mkdir();role=co/'engineer.toml'
        role.write_text('name="engineer"\ndescription="Fixture"\nmodel="inherit"\ndeveloper_instructions="Synthetic instructions"\n');config=config_paths(team,projects,flow,cg,co);b=inspect_sources(config);self.store.import_inventory(b['definitions'],b['projects'],b['workflow'],config);pid=next(p['id'] for p in self.store.state()['projects'] if p['path']);fields={'project_id':pid,'goal':'Synthetic development','kind':'development','provider':'either','constraints':''};old=preview(self.store,**fields);self.assertEqual(old['plan']['steps'][1]['assignment']['provider'],'codex');self.assertEqual(old['plan']['steps'][1]['assignment']['availability'],'registered');self.assertNotIn('Synthetic instructions',str(old));role.write_text(role.read_text()+'\n# changed')
        self.assertNotEqual(preview(self.store,**fields)['fingerprint'],old['fingerprint']);self.assertRaises(ValueError,create,self.store,old['fingerprint'],**fields)
