import concurrent.futures,json,os,sys,tempfile,threading,unittest,time,urllib.request
from urllib.error import HTTPError
from agentdesk.server import AppServer
from pathlib import Path
from agentdesk.store import Store
from agentdesk.orchestration import preview,create
from agentdesk.provider_execution import ProviderExecution,run_child
from agentdesk.provider_transport import parse_output,binary_identity,command,environment,diagnose,claude_profile
from unittest.mock import patch
from agentdesk.doctor import config_paths,inspect_sources
from test_agentdesk import fixture

CLAUDE={'type':'result','subtype':'success','is_error':False,'result':'Synthetic provider draft','usage':{'input_tokens':42,'output_tokens':10},'total_cost_usd':0.001}
CODEX=[{'type':'thread.started'},{'type':'turn.started'},{'type':'item.completed','item':{'type':'reasoning','text':'ignored'}},{'type':'item.completed','item':{'type':'agent_message','text':'Synthetic provider draft'}},{'type':'turn.completed','usage':{'input_tokens':42,'output_tokens':10}}]

def jsonl(items):return '\n'.join(json.dumps(x) for x in items).encode()

class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve();self.s=Store(self.root/'desk.sqlite');pid=self.s.add_project('Synthetic');f=dict(project_id=pid,goal='Synthetic design',kind='design',provider='manual',constraints='Fictional');self.rid=create(self.s,preview(self.s,**f)['fingerprint'],**f)['run_id']
        self.stub=self.root/'fixture-cli';self.stub.write_text('#!'+sys.executable+'\nimport sys,json,os,pathlib\nassert not list(pathlib.Path.cwd().iterdir())\nassert "OPENAI_API_KEY" not in os.environ and "ANTHROPIC_API_KEY" not in os.environ\nassert "Synthetic" in sys.stdin.read()\nif "--print" in sys.argv:\n print('+repr(json.dumps(CLAUDE))+')\nelse:\n print('+repr(jsonl(CODEX).decode())+')\n');self.stub.chmod(0o700)
        self.q=ProviderExecution(self.s,discovery=lambda p:{'identity':binary_identity(self.stub),'version':'fixture'});self.s.provider_execution=self.q
    def tearDown(self):self.tmp.cleanup()
    def task(self,key='plan'):return next(t for r in self.s.state()['runs'] if r['id']==self.rid for t in r['tasks'] if t['step_key']==key)
    def plan(self,provider='claude',key='plan',context=False):
        t=self.task(key);return self.q.plan(t['id'],provider,t['spec']['roles'][0],'Synthetic request',30,context)
    def test_explicit_approval_and_single_claim(self):
        j=self.plan();self.assertIsNone(self.q.claim());self.assertRaises(ValueError,self.q.action,j['id'],'approve','incorrect');self.q.action(j['id'],'approve',j['fingerprint'])
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:jobs=list(pool.map(lambda _:self.q.claim(),range(4)))
        self.assertEqual(len([x for x in jobs if x]),1)
    def test_actual_subprocess_with_both_fake_clis(self):
        for provider in ('claude','codex'):
            j=self.plan(provider);self.q.action(j['id'],'approve',j['fingerprint']);claimed=self.q.claim();run_child(self.q,claimed,threading.Event());self.assertEqual(self.q.detail(j['id'])['status'],'succeeded');self.assertEqual(self.q.detail(j['id'])['draft'],'Synthetic provider draft');self.assertEqual(self.task()['status'],'pending')
    def test_paid_answer_survives_a_busy_database(self):
        import sqlite3
        j=self.plan();self.q.action(j['id'],'approve',j['fingerprint']);claimed=self.q.claim()
        writer=sqlite3.connect(self.s.path,check_same_thread=False);self.addCleanup(writer.close)
        finish=self.q.finish;calls=[]
        def busy_first(*args,**kwargs):
            calls.append(args)
            if len(calls)==1:
                writer.execute('BEGIN IMMEDIATE');timer=threading.Timer(.5,writer.rollback);timer.start();self.addCleanup(timer.join)
            return finish(*args,**kwargs)
        with patch('agentdesk.store.BUSY_TIMEOUT',.05),patch.object(self.q,'finish',busy_first):run_child(self.q,claimed,threading.Event())
        detail=self.q.detail(j['id']);self.assertGreater(len(calls),1);self.assertEqual(detail['status'],'succeeded');self.assertEqual(detail['draft'],'Synthetic provider draft');self.assertEqual(detail['usage']['input_tokens'],42)
    def test_busy_cancellation_check_does_not_kill_the_paid_call(self):
        from agentdesk.store import DatabaseBusy
        j=self.plan();self.q.action(j['id'],'approve',j['fingerprint']);claimed=self.q.claim()
        with patch.object(self.q,'should_stop',side_effect=[DatabaseBusy('busy')]+[False]*200):run_child(self.q,claimed,threading.Event())
        self.assertEqual(self.q.detail(j['id'])['status'],'succeeded')
    def test_owner_adopts_and_dependency_handoff(self):
        j=self.plan();self.q.action(j['id'],'approve',j['fingerprint']);claimed=self.q.claim();self.q.finish(j['id'],claimed['fence'],{'draft':'Synthetic draft','usage':{}});detail=self.q.detail(j['id']);self.q.adopt(j['id'],'Owner corrected result','Checked fixture','',detail['task_attempt']);t=self.task();self.assertEqual(t['status'],'awaiting_approval');self.s.transition(t['id'],'approve',expected_attempt=t['attempt']);new=self.plan('codex','produce',True);self.assertIn('Owner corrected result',new['manifest']['prompt']);self.assertRaises(ValueError,self.q.adopt,j['id'],'again','note','',detail['task_attempt'])
    def test_same_confirmation_is_idempotent_and_cancel_preserves_reported_usage(self):
        j=self.plan();first=self.q.action(j['id'],'approve',j['fingerprint'])
        self.assertEqual(self.q.action(j['id'],'approve',j['fingerprint'])['id'],first['id'])
        claimed=self.q.claim();self.assertEqual(self.q.action(j['id'],'approve',j['fingerprint'])['status'],'running')
        self.q.action(j['id'],'cancel');self.q.finish(j['id'],claimed['fence'],{'draft':'Discarded answer','usage':{'input_tokens':42,'output_tokens':7}})
        detail=self.q.detail(j['id']);self.assertEqual(detail['status'],'cancelled');self.assertEqual(detail['draft'],'')
        self.assertEqual(detail['usage'],{'input_tokens':42,'output_tokens':7});self.assertIsNone(self.q.claim())

    def test_owner_can_adopt_and_approve_in_one_transaction(self):
        j=self.plan();self.q.action(j['id'],'approve',j['fingerprint']);claimed=self.q.claim()
        self.q.finish(j['id'],claimed['fence'],{'draft':'Synthetic draft','usage':{}})
        detail=self.q.detail(j['id']);self.assertTrue(detail['approval_required'])
        with self.assertRaises(ValueError):self.q.adopt(j['id'],'Owner report','Checked','',detail['task_attempt'],approve_step='true')
        self.assertEqual(self.task()['status'],'pending')
        result=self.q.adopt(j['id'],'Owner report','Checked','',detail['task_attempt'],approve_step=True)
        self.assertEqual(result['task_status'],'done');self.assertEqual(self.task('produce')['ready'],True)
        self.assertEqual(self.q.detail(j['id'])['draft'],'Synthetic draft')
        with self.assertRaises(ValueError):self.q.adopt(j['id'],'Repeated','Checked','',detail['task_attempt'],approve_step=True)
        events=self.s.state()['events'];self.assertTrue(any(e['action']=='approve' and e['task_id']==self.task()['id'] for e in events))
        nxt=self.plan('codex','produce',True);self.q.action(nxt['id'],'approve',nxt['fingerprint']);n=self.q.claim();self.q.finish(nxt['id'],n['fence'],{'draft':'Synthetic next draft','usage':{}})
        detail=self.q.detail(nxt['id']);self.assertFalse(detail['approval_required'])
        with self.assertRaises(ValueError):self.q.adopt(nxt['id'],'Next report','Checked','',detail['task_attempt'],approve_step=True)
        self.assertEqual(self.task('produce')['status'],'pending')

    def test_binary_change_blocks_approval_and_task_change_invalidates(self):
        j=self.plan();self.stub.write_text(self.stub.read_text()+'\n# changed');self.assertRaises(ValueError,self.q.action,j['id'],'approve',j['fingerprint']);t=self.task();self.s.transition(t['id'],'start',expected_attempt=t['attempt']);self.assertEqual(self.q.detail(j['id'])['status'],'cancelled')
    def test_cross_mode_and_cancellation(self):
        j=self.plan();t=self.task();self.assertRaises(ValueError,self.s.execution.plan,t['id'],t['spec']['roles'][0]);self.q.action(j['id'],'approve',j['fingerprint']);claimed=self.q.claim();self.q.action(j['id'],'cancel');self.q.finish(j['id'],claimed['fence'],{'draft':'late response','usage':{}});self.assertEqual(self.q.detail(j['id'])['status'],'cancelled');self.assertEqual(self.q.detail(j['id'])['draft'],'');self.assertRaises(ValueError,self.q.action,j['id'],'approve',j['fingerprint'])
    def catalog_fixture(self):
        from agentdesk import source_catalog,workspace
        folder=self.root/'Repo';folder.mkdir()
        pid=workspace.add_single(self.s,str(folder))['project_id']
        definitions=self.root/'Catalog';definitions.mkdir()
        role=definitions/'planner.toml'
        role.write_text('name = "planner"\nmodel = "inherit"\ndeveloper_instructions = "Synthetic catalog instructions"\n')
        report,_=source_catalog.preview(self.s,str(definitions),'codex','')
        source_catalog.apply(self.s,str(definitions),'codex','',report['fingerprint'])
        fields=dict(project_id=pid,goal='Synthetic research',kind='research',provider='codex',constraints='')
        self.rid=create(self.s,preview(self.s,**fields)['fingerprint'],**fields)['run_id']
        self.assertEqual(self.task()['spec']['assignment']['availability'],'catalog_only')
        return role

    def test_catalog_role_runs_only_owner_approved_text(self):
        from agentdesk.worktree_bindings import preview as worktree_preview
        self.catalog_fixture()
        job=self.plan('codex');m=job['manifest']
        self.assertEqual(m['definition_source'],'catalog_definition')
        self.assertIn('Synthetic catalog instructions',m['prompt'])
        self.assertFalse(m['project_files_included'])
        self.assertIsNone(self.q.claim())
        with self.assertRaises(ValueError):self.s.provider_auto.preview(self.rid,4,30)
        with self.assertRaises(ValueError):worktree_preview(self.s,self.task()['id'],'planner')
        self.q.action(job['id'],'approve',job['fingerprint'])
        claimed=self.q.claim();run_child(self.q,claimed,threading.Event())
        self.assertEqual(self.q.detail(job['id'])['status'],'succeeded')
        self.assertEqual(self.task()['status'],'pending')
        detail=self.q.detail(job['id'])
        self.q.adopt(job['id'],'Synthetic accepted draft','Owner verified fixture','',detail['task_attempt'])
        self.assertEqual(self.task()['status'],'awaiting_approval')

    def test_catalog_mutation_blocks_approved_request(self):
        role=self.catalog_fixture();job=self.plan('codex')
        self.q.action(job['id'],'approve',job['fingerprint'])
        role.write_text(role.read_text()+'# changed\n')
        self.assertIsNone(self.q.claim())
        self.assertEqual(self.q.detail(job['id'])['status'],'cancelled')

    def test_catalog_conflict_blocks_preview(self):
        from agentdesk import source_catalog
        self.catalog_fixture();other=self.root/'Other';other.mkdir()
        (other/'planner.toml').write_text('name = "planner"\ndeveloper_instructions = "Different definition"\n')
        report,_=source_catalog.preview(self.s,str(other),'codex','')
        source_catalog.apply(self.s,str(other),'codex','',report['fingerprint'])
        with self.assertRaises(ValueError):self.plan('codex')

    def test_parser_rejects_tools_errors_and_incomplete(self):
        self.assertEqual(parse_output('claude',json.dumps(CLAUDE).encode())['draft'],'Synthetic provider draft');self.assertEqual(parse_output('codex',jsonl(CODEX))['usage']['output_tokens'],10)
        for trace in (CODEX[:-1],CODEX+[{'type':'item.completed','item':{'type':'command_execution'}}],CODEX+[{'type':'turn.failed'}]):self.assertRaises(ValueError,parse_output,'codex',jsonl(trace))
        self.assertRaises(ValueError,parse_output,'claude',json.dumps(CLAUDE|{'is_error':True}).encode())
    def test_registered_role_exact_body_and_change(self):
        registry=self.root/'registry';registry.mkdir();team,projects,flow=fixture(registry);cg=self.root/'claude';cg.mkdir();co=self.root/'codex';co.mkdir()
        for p in team.glob('*.md'):(cg/p.name).symlink_to(p)
        config=config_paths(team,projects,flow,cg,co);b=inspect_sources(config);self.s.import_inventory(b['definitions'],b['projects'],b['workflow'],config);pid=next(p['id'] for p in self.s.state()['projects'] if p['path']);rid=self.s.start_run(pid,'app-release','Synthetic actual role');t=next(r for r in self.s.state()['runs'] if r['id']==rid)['tasks'][0];j=self.q.plan(t['id'],'claude','market-researcher','Synthetic role task',30,False);self.assertEqual(j['manifest']['definition_source'],'registered_definition');self.assertIn('Private instructions not imported',j['manifest']['prompt']);self.assertFalse(j['manifest']['project_files_included']);p=team/'market-researcher.md';p.write_text(p.read_text()+'\nChanged');self.assertRaises(ValueError,self.q.action,j['id'],'approve',j['fingerprint'])
    def test_command_flags_and_env(self):
        for provider in ('claude','codex'):
            args=command(provider,binary_identity(self.stub),'inherit');self.assertNotIn('--dangerously-bypass-hook-trust',args);self.assertNotIn('danger-full-access',args);self.assertNotIn('--trust',args);self.assertNotIn('--dangerously-skip-permissions',args)
        self.assertNotIn('OPENAI_API_KEY',environment());self.assertNotIn('ANTHROPIC_API_KEY',environment())

    def test_dedicated_claude_profile_is_explicit_and_private(self):
        with patch('agentdesk.provider_transport.Path.home',return_value=self.root):
            self.assertEqual(claude_profile(),'default')
            profile=self.root/'.claude-agentdesk';profile.mkdir(mode=0o700)
            self.assertEqual(claude_profile(),'agentdesk')
            self.assertEqual(environment('claude','agentdesk')['CLAUDE_CONFIG_DIR'],str(profile))
            self.assertNotIn('CLAUDE_CONFIG_DIR',environment('claude','default'))
            self.assertNotIn('CLAUDE_CONFIG_DIR',environment('codex','default'))
            self.assertRaises(ValueError,environment,'codex','agentdesk')
            profile.chmod(0o755);self.assertRaises(ValueError,environment,'claude','agentdesk')
            profile.rmdir();profile.symlink_to(self.root,target_is_directory=True)
            self.assertRaises(ValueError,environment,'claude','agentdesk')

    def test_approval_pins_authorization_profile(self):
        self.q.discovery=lambda p:{'identity':binary_identity(self.stub),'version':'fixture','auth_profile':'agentdesk'}
        j=self.plan();self.assertEqual(j['manifest']['auth_profile'],'agentdesk')
        self.assertIn('auth_profile',j['manifest'])
        with self.s.connection(True) as conn:
            manifest=j['manifest']|{'auth_profile':'default'}
            conn.execute('UPDATE provider_jobs SET manifest=? WHERE id=?',(json.dumps(manifest),j['id']))
        self.assertRaises(ValueError,self.q.action,j['id'],'approve',j['fingerprint'])

    def test_http_preview_authorization_and_worker(self):
        app=AppServer(self.s,0);server_thread=threading.Thread(target=app.serve_forever,daemon=True);server_thread.start();base='http://127.0.0.1:'+str(app.server_address[1])
        def post(path,body,approved=True):
            headers={'Origin':base,'Content-Type':'application/json','X-AgentDesk-Token':app.token if approved else 'invalid'}
            with urllib.request.urlopen(urllib.request.Request(base+path,data=json.dumps(body).encode(),headers=headers),timeout=4) as response:return json.load(response)
        try:
            t=self.task();path='/api/tasks/'+t['id']+'/provider/plan';body={'provider':'claude','role':t['spec']['roles'][0],'brief':'Synthetic request','timeout_seconds':30,'include_dependencies':False}
            with self.assertRaises(HTTPError) as err:post(path,body,False)
            self.assertEqual(err.exception.code,403);j=post(path,body);self.assertEqual(j['status'],'planned');app.provider_worker.start();time.sleep(.15);self.assertEqual(self.q.detail(j['id'])['status'],'planned')
            post('/api/provider/'+j['id']+'/action',{'action':'approve','expected':j['fingerprint']});deadline=time.monotonic()+5
            while time.monotonic()<deadline and self.q.detail(j['id'])['status']!='succeeded':time.sleep(.05)
            self.assertEqual(self.q.detail(j['id'])['status'],'succeeded');self.assertEqual(self.task()['status'],'pending')
        finally:app.provider_worker.stop();app.shutdown();app.server_close();server_thread.join(timeout=3)

    def test_diagnostics_never_preserve_raw_output(self):
        d=diagnose('claude',json.dumps(CLAUDE|{'subtype':'error_max_budget_usd','is_error':True,'result':'PRIVATE TEXT'}).encode(),b'secret sk-'+b'x'*32,1)
        self.assertEqual(d.code,'budget');self.assertEqual(d.reported_usage['output_tokens'],10);self.assertNotIn('PRIVATE',str(d));self.assertNotIn('secret',str(d))
        self.assertEqual(diagnose('claude',b'',b'Unknown option --something',1).code,'unsupported_option')
        self.assertEqual(diagnose('codex',b'',b'Please log in',1).code,'authentication')
        self.assertEqual(diagnose('claude',b'Failed to authenticate: this login reached its time limit and cannot be renewed.',b'',1).code,'authentication')
        self.assertEqual(diagnose('codex',b'???',b'',0,json.JSONDecodeError('invalid','',0)).code,'invalid_json')
