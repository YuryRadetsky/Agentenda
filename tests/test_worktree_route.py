"""Route tests with real Git fixtures, local Python tests and a fake CLI."""
import json
import pathlib
import sys
import tempfile
import threading
import unittest

from agentdesk import worktree_route, worktree_adoption
from agentdesk.provider_transport import binary_identity
from agentdesk.store import Store, now
from agentdesk.worktree_web import WorktreeWeb
from agentdesk.worktrees import git, load, prepare, preview


class RouteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = pathlib.Path(temp.name).resolve()
        self.source = self.root / 'source'
        self.source.mkdir()
        git(self.source, 'init', '--template=')
        git(self.source, 'config', 'user.name', 'Fixture')
        git(self.source, 'config', 'user.email', 'fixture@example.invalid')
        (self.source / 'main.py').write_text('value = 1\n')
        (self.source / 'tests').mkdir()
        (self.source / 'tests' / 'test_value.py').write_text(
            'import unittest\nfrom main import value\n'
            'class Value(unittest.TestCase):\n'
            ' def test_value(self): self.assertEqual(value, 2)\n'
        )
        git(self.source, 'add', '.')
        git(self.source, 'commit', '-m', 'Fixture')
        self.base = git(self.source, 'rev-parse', 'HEAD')
        self.storage = self.root / 'jobs'
        self.store = Store(self.root / 'workspace.sqlite')
        with self.store.connection(True) as conn:
            conn.execute('INSERT INTO projects VALUES (?,?,?,?)', ('fixture', 'Fixture', str(self.source), now()))
        self.calls = self.root / 'calls'
        self.stub = self.root / 'fake-codex'
        self.make_stub()
        self.discovery = lambda p: {'identity': binary_identity(self.stub), 'version': 'fixture'}
        self.web = WorktreeWeb(self.store, self.storage, self.discovery)
        self.addCleanup(self.web.stop)
        self.job = self.web.action('prepare', {'project_id':'fixture',
            'expected':self.web.action('preview', {'project_id':'fixture'})['fingerprint']})
        self.jid = self.job['id']

    def make_stub(self, first_fail=True, transport_fail=False, change_scope=False, weaken_tests=False):
        self.stub.write_text(
            '#!'+sys.executable+'\n'
            'import json,os,subprocess,sys,pathlib\n'
            'log=pathlib.Path('+repr(str(self.calls))+')\n'
            'kind="test" if "sandbox" in sys.argv else "edit" if "workspace-write" in sys.argv else "review"\n'
            'with log.open("a") as f: f.write(kind+"\\n")\n'
            'if kind=="test": sys.exit(subprocess.call(sys.argv[sys.argv.index("--")+1:]))\n'
            'prompt=sys.stdin.read()\n'
            'if kind=="edit":\n'
            ' assert "--config" in sys.argv and "sandbox_workspace_write.network_access=false" in sys.argv\n'
            ' assert pathlib.Path("main.py").read_text()=="value = 1\\n"\n'
            ' if '+repr(transport_fail)+': sys.exit(1)\n'
            ' repair="Bounded repair attempt" in prompt\n'
            ' if repair: assert "python-unittest" in prompt and "exit code 1" in prompt and "raw logs" in prompt\n'
            ' value=8 if '+repr(first_fail)+' and not repair else 2\n'
            ' pathlib.Path("main.py").write_text(f"value = {value}\\n")\n'
            ' if '+repr(weaken_tests)+': pathlib.Path("tests/test_value.py").write_text("")\n'
            ' if '+repr(change_scope)+': pathlib.Path("package.json").write_text(json.dumps({"scripts":{"test":"echo x"}}))\n'
            ' for e in [{"type":"turn.started"},{"type":"turn.completed","usage":{"output_tokens":2}}]: print(json.dumps(e))\n'
            'else:\n'
            ' assert "read-only" in sys.argv and "+value = 2" in prompt\n'
            ' for e in [{"type":"turn.started"},{"type":"item.completed","item":{"type":"agent_message","text":"Synthetic independent review"}},{"type":"turn.completed","usage":{"output_tokens":3}}]: print(json.dumps(e))\n'
        )
        self.stub.chmod(0o700)

    def params(self, n=2):
        return {'id':self.jid,'brief':'Synthetic correction','timeout':120,'max_edits':n}

    def run_route(self, n=2):
        params=self.params(n)
        plan=self.web.action('route-preview',params)
        self.assertEqual(plan['manifest']['max_model_calls'],n+1)
        self.assertFalse(plan['manifest']['automatic_adoption'])
        self.assertFalse(self.calls.exists())
        self.assertRaises(ValueError,self.web.action,'route-run',dict(params,expected='bad'))
        self.assertFalse(self.calls.exists())
        self.web.action('route-run',dict(params,expected=plan['fingerprint']))
        self.web.thread.join(timeout=30)
        self.assertFalse(self.web.thread.is_alive())
        self.assertEqual((self.source/'main.py').read_text(),'value = 1\n')
        self.assertEqual(git(self.source,'rev-parse','HEAD'),self.base)
        self.assertEqual(git(self.source,'status','--porcelain=v1'),b'')
        return self.web.action('route-status',{'id':self.jid})

    def test_one_repair_then_review_within_three_calls(self):
        result=self.run_route()
        self.assertEqual(result['status'],'awaiting_owner',result)
        self.assertEqual(result['reserved_model_calls'],3)
        self.assertEqual(result['reported_tokens']['output_tokens'],{'total':7,'reported_calls':3})
        self.assertEqual(result['reported_tokens']['input_tokens']['reported_calls'],0)
        self.assertEqual(self.calls.read_text().splitlines(),['edit','test','edit','test','review'])
        self.assertEqual(len(result['attempts']),2)
        self.assertNotEqual(result['final_job_id'],self.jid)
        self.assertEqual(result['attempts'][0]['checks'][0]['status'],'failed')
        final=result['attempts'][1]
        self.assertEqual([x['status'] for x in final['checks']],['passed','reviewed'])
        _,_,old=load(self.storage,self.jid)
        _,_,new=load(self.storage,result['final_job_id'])
        self.assertEqual((old/'main.py').read_text(),'value = 8\n')
        self.assertEqual((new/'main.py').read_text(),'value = 2\n')
        self.assertEqual(worktree_adoption.status(self.storage,result['final_job_id'])['status'],'not_started')
        self.assertRaises(ValueError,self.web.action,'route-preview',self.params())

    def test_no_repair_if_not_authorized(self):
        result=self.run_route(1)
        self.assertEqual(result['status'],'needs_attention')
        self.assertEqual(result['reserved_model_calls'],1)
        self.assertEqual(self.calls.read_text().splitlines(),['edit','test'])
        self.assertEqual(len(result['attempts']),1)

    def test_successful_first_attempt_spends_no_repair(self):
        self.make_stub(first_fail=False)
        result=self.run_route()
        self.assertEqual(result['status'],'awaiting_owner')
        self.assertEqual(result['reserved_model_calls'],2)
        self.assertEqual(self.calls.read_text().splitlines(),['edit','test','review'])
        self.assertEqual(result['final_job_id'],self.jid)

    def test_transport_failure_never_retries(self):
        self.make_stub(transport_fail=True)
        result=self.run_route()
        self.assertEqual(result['status'],'needs_attention')
        self.assertEqual(result['reserved_model_calls'],1)
        self.assertEqual(self.calls.read_text().splitlines(),['edit'])

    def test_source_commit_drift_rejects_grant_before_launch(self):
        params=self.params()
        plan=self.web.action('route-preview',params)
        (self.source/'main.py').write_text('value = 9\n')
        git(self.source,'add','main.py')
        git(self.source,'commit','-m','Changed source')
        self.assertRaises(ValueError,self.web.action,'route-run',dict(params,expected=plan['fingerprint']))
        self.assertFalse(self.calls.exists())

    def test_cancel_before_first_attempt(self):
        params=self.params()
        plan=self.web.action('route-preview',params)
        stop=threading.Event()
        stop.set()
        result=worktree_route.execute(self.store,self.storage,self.jid,params['brief'],120,2,plan['fingerprint'],self.discovery,stop)
        self.assertEqual(result['status'],'cancelled')
        self.assertEqual(result['reserved_model_calls'],0)
        self.assertFalse(self.calls.exists())

    def test_candidate_changed_after_route_is_not_ready(self):
        self.make_stub(first_fail=False)
        result=self.run_route()
        _,_,work=load(self.storage,result['final_job_id'])
        (work/'main.py').write_text('value = 4\n')
        self.assertEqual(self.web.action('route-status',{'id':self.jid})['status'],'needs_attention')

    def test_scope_change_blocks_checks_and_review(self):
        from unittest.mock import patch
        from agentdesk import worktree_tests
        self.make_stub(first_fail=False, change_scope=True)
        original=worktree_tests.options
        def options(storage,jid):
            result=original(storage,jid)
            _,_,work=load(storage,jid)
            if (work/'package.json').exists() and not any(x['id']=='npm-test' for x in result):
                result.append({'id':'npm-test','label':'Fixture extra test','argv':[sys.executable,'-c','pass']})
            return result
        with patch('agentdesk.worktree_tests.options',side_effect=options):
            result=self.run_route()
        self.assertEqual(result['status'],'needs_attention')
        self.assertEqual(self.calls.read_text().splitlines(),['edit'])

    def test_bound_route_transfers_only_the_current_candidate(self):
        from test_agentdesk import fixture
        from agentdesk.doctor import config_paths,inspect_sources
        from agentdesk.orchestration import preview as team_preview,create as team_create
        from agentdesk.worktree_bindings import row
        reg=self.root/'registry';reg.mkdir();team,projects,flow=fixture(reg)
        codex=reg/'codex';codex.mkdir();claude=reg/'claude';claude.mkdir()
        for role in ('planner','engineer','code-reviewer','app-tester'):
            (codex/(role+'.toml')).write_text(f'name="{role}"\ndescription="Fixture"\nmodel="inherit"\ndeveloper_instructions="Synthetic role"\n')
        source=projects/'Example'
        git(source,'init','--template=');git(source,'config','user.name','Fixture');git(source,'config','user.email','fixture@example.invalid')
        (source/'main.py').write_text('value = 1\n')
        (source/'tests').mkdir();(source/'tests'/'test_value.py').write_text((self.source/'tests'/'test_value.py').read_text())
        git(source,'add','.');git(source,'commit','-m','Fixture bound')
        config=config_paths(team,projects,flow,claude,codex);bundle=inspect_sources(config)
        self.store.import_inventory(bundle['definitions'],bundle['projects'],bundle['workflow'],config)
        pid=next(p['id'] for p in self.store.state()['projects'] if p['path']==str(source))
        fields={'project_id':pid,'goal':'Synthetic development','kind':'development','provider':'codex','constraints':''}
        plan=team_preview(self.store,**fields);rid=team_create(self.store,plan['fingerprint'],**fields)['run_id']
        def task(key):return next(t for r in self.store.state()['runs'] if r['id']==rid for t in r['tasks'] if t['step_key']==key)
        t=task('plan');self.store.transition(t['id'],'start',expected_attempt=t['attempt'])
        t=task('plan');self.store.transition(t['id'],'submit','Synthetic approved plan',expected_attempt=t['attempt'])
        t=task('plan');self.store.transition(t['id'],'approve',expected_attempt=t['attempt'])
        t=task('produce');params={'task_id':t['id'],'role':'engineer'}
        snapshot=self.web.action('task-preview',params)
        self.jid=self.web.action('task-prepare',dict(params,expected=snapshot['fingerprint']))['id']
        result=self.run_route()
        self.assertEqual(result['status'],'awaiting_owner',result)
        self.assertEqual(row(self.store,self.jid)['status'],'released')
        current=row(self.store,result['final_job_id'])
        self.assertEqual(current['status'],'review_required')
        self.assertEqual(current['task_id'],t['id'])
        self.assertEqual(task('produce')['status'],'pending')
        self.assertEqual((source/'main.py').read_text(),'value = 1\n')
        self.assertRaises(ValueError,self.web.action,'adoption-preview',{'id':self.jid,'sha':result['attempts'][0]['patch_sha256'],'note':'Fixture','allow_unverified':True})
        final_id=result['final_job_id']
        params={'id':final_id,'sha':result['final_patch_sha256'],'note':'Owner checked synthetic reviewer findings and test receipts','allow_unverified':False}
        adopt=self.web.action('adoption-preview',params)
        applied=self.web.action('adoption-apply',dict(params,expected=adopt['fingerprint']))
        self.assertTrue(applied['can_record_quality'])
        recorded=self.web.action('record-task-result',{'id':final_id,'report':'Owner accepted synthetic candidate','complete_quality':True})
        self.assertEqual(recorded['quality_gates_recorded'],2)
        for key in ('produce','review','verify'):self.assertEqual(task(key)['status'],'done')
        self.assertEqual(task('accept')['status'],'pending')
        self.assertEqual(self.web.action('route-status',{'id':self.jid})['status'],'applied')


    def test_http_route_preview_requires_token(self):
        import urllib.request,urllib.error
        from agentdesk.server import AppServer
        app=AppServer(self.store,0);app.worktree_web=self.web
        thread=threading.Thread(target=app.serve_forever,daemon=True);thread.start()
        self.addCleanup(lambda:(app.shutdown(),app.server_close(),thread.join(timeout=3)))
        base='http://127.0.0.1:'+str(app.server_address[1])
        def post(action,body,ok=True):
            req=urllib.request.Request(base+'/api/worktrees/'+action,json.dumps(body).encode(),headers={'Origin':base,'Content-Type':'application/json','X-AgentDesk-Token':app.token if ok else 'invalid'})
            with urllib.request.urlopen(req,timeout=10) as r:return json.load(r)
        with urllib.request.urlopen(base+'/worktrees',timeout=10) as r:self.assertIn(b'id="route-preview"',r.read())
        with self.assertRaises(urllib.error.HTTPError) as err:post('route-preview',self.params(),False)
        self.assertEqual(err.exception.code,403)
        plan=post('route-preview',self.params())
        self.assertEqual(plan['manifest']['max_model_calls'],3)
        self.assertFalse(self.calls.exists())
        body=dict(self.params(),expected=plan['fingerprint'])
        self.assertEqual(post('route-run',body)['id'],self.jid)
        self.assertEqual(post('route-run',body)['id'],self.jid)
        self.web.thread.join(timeout=30)
        self.assertFalse(self.web.thread.is_alive())
        self.assertEqual(post('route-status',{'id':self.jid})['status'],'awaiting_owner')
        self.assertEqual(post('route-run',body)['status'],'awaiting_owner')
        self.assertEqual(self.calls.read_text().splitlines(),['edit','test','edit','test','review'])

    def test_existing_tests_cannot_be_weakened_by_automated_route(self):
        self.make_stub(first_fail=False, weaken_tests=True)
        result=self.run_route()
        self.assertEqual(result['status'],'needs_attention')
        self.assertIn('Existing tests',result['error'])
        self.assertEqual(self.calls.read_text().splitlines(),['edit'])

    def test_durable_confirmation_after_controller_loss_never_dispatches_again(self):
        params=self.params()
        plan=self.web.action('route-preview',params)
        launch=worktree_route.authorize(self.store,self.storage,self.jid,params['brief'],120,2,plan['fingerprint'],self.discovery)
        self.assertIsNotNone(launch)
        self.assertEqual(worktree_route.status(self.storage,self.jid)['status'],'starting')
        self.assertFalse(self.calls.exists())
        root=load(self.storage,self.jid)[1]
        grant=json.loads((root/'route.approval.json').read_text())
        self.assertEqual(grant,plan)
        recovered=WorktreeWeb(Store(self.store.path),self.storage,self.discovery)
        self.assertEqual(recovered.action('route-status',{'id':self.jid})['status'],'interrupted_unknown')
        repeated=recovered.action('route-run',dict(params,expected=plan['fingerprint']))
        self.assertEqual(repeated['id'],self.jid)
        self.assertEqual(repeated['status'],'interrupted_unknown')
        self.assertNotIn('manifest',repeated)
        self.assertRaises(ValueError,recovered.action,'route-run',dict(params,brief='different',expected=plan['fingerprint']))
        self.assertRaises(ValueError,recovered.action,'run-preview',{'id':self.jid,'brief':'Bypass','timeout':120})
        self.assertIsNone(recovered.thread)
        self.assertFalse(self.calls.exists())
        cancelled=recovered.action('route-cancel',{'id':self.jid})
        self.assertTrue(cancelled['cancel_requested'])
        self.assertTrue(WorktreeWeb(Store(self.store.path),self.storage,self.discovery).action('route-status',{'id':self.jid})['cancel_requested'])
        # Even the still-held original worker grant sees the durable cancel intent.
        result=worktree_route.execute(self.store,self.storage,self.jid,params['brief'],120,2,plan['fingerprint'],self.discovery,launch=launch)
        self.assertEqual(result['status'],'cancelled')
        self.assertEqual(result['reserved_model_calls'],0)
        self.assertFalse(self.calls.exists())

    def test_parallel_duplicate_confirmation_returns_identical_job(self):
        from concurrent.futures import ThreadPoolExecutor
        self.make_stub(first_fail=False)
        params=self.params()
        plan=self.web.action('route-preview',params)
        body=dict(params,expected=plan['fingerprint'])
        with ThreadPoolExecutor(max_workers=2) as pool:
            a,b=list(pool.map(lambda _:self.web.action('route-run',body),range(2)))
        self.assertEqual(a['id'],b['id'])
        self.web.thread.join(timeout=30)
        self.assertFalse(self.web.thread.is_alive())
        recovered=WorktreeWeb(Store(self.store.path),self.storage,self.discovery)
        receipt=recovered.action('route-run',body)
        self.assertEqual(receipt['status'],'awaiting_owner')
        self.assertEqual(receipt['id'],self.jid)
        self.assertEqual(self.calls.read_text().splitlines(),['edit','test','review'])
        self.assertIsNone(recovered.thread)

    def test_repair_candidate_owner_fence_and_explicit_risk_override(self):
        result=self.run_route()
        failed=result['attempts'][0]
        params={'id':failed['job_id'],'sha':failed['patch_sha256'],'note':'Explicit review','allow_unverified':True}
        self.assertRaises(ValueError,self.web.action,'adoption-preview',params)
        final=result['final_job_id']
        self.assertEqual(worktree_route.route_for(self.storage,final),self.jid)
        self.assertRaises(ValueError,self.web.action,'run-preview',{'id':final,'brief':'Bypass','timeout':120})
        self.assertEqual(self.web.action('adoption-preview',{'id':final,'sha':result['final_patch_sha256'],'note':'Owner checked','allow_unverified':False})['manifest']['patch_sha256'],result['final_patch_sha256'])

    def test_failed_checks_require_explicit_owner_risk_decision(self):
        result=self.run_route(1)
        params={'id':self.jid,'sha':result['attempts'][-1]['patch_sha256'],'note':'Owner inspected failure','allow_unverified':False}
        self.assertRaises(ValueError,self.web.action,'adoption-preview',params)
        self.assertTrue(self.web.action('adoption-preview',dict(params,allow_unverified=True))['manifest']['allow_incomplete_evidence'])
        # Preview is not an application, a commit, or an acceptance.
        self.assertEqual(worktree_adoption.status(self.storage,self.jid)['status'],'not_started')
        self.assertEqual((self.source/'main.py').read_text(),'value = 1\n')

    def test_manual_editor_approval_survives_restart_before_dispatch(self):
        from unittest.mock import patch
        params={'id':self.jid,'brief':'Synthetic manual correction','timeout':120}
        plan=self.web.action('run-preview',params)
        body=dict(params,expected=plan['fingerprint'])
        original=self.web._action
        def interrupted(action,request):
            if action=='run':raise KeyboardInterrupt
            return original(action,request)
        with patch.object(self.web,'_action',side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):self.web.action('run',body)
        recovered=WorktreeWeb(Store(self.store.path),self.storage,self.discovery)
        self.assertEqual(recovered.action('status',{'id':self.jid})['status'],'interrupted_unknown')
        self.assertEqual(recovered.action('run',body)['status'],'interrupted_unknown')
        self.assertRaises(ValueError,recovered.action,'route-preview',self.params())
        self.assertRaises(ValueError,recovered.action,'run-preview',params)
        self.assertFalse(self.calls.exists())

    def test_manual_editor_repeated_confirmation_after_completion(self):
        params={'id':self.jid,'brief':'Synthetic manual correction','timeout':120}
        plan=self.web.action('run-preview',params)
        body=dict(params,expected=plan['fingerprint'])
        self.web.action('run',body);self.web.thread.join(timeout=30)
        self.assertFalse(self.web.thread.is_alive())
        recovered=WorktreeWeb(Store(self.store.path),self.storage,self.discovery)
        self.assertEqual(recovered.action('run',body)['status'],'review_required')
        self.assertEqual(self.calls.read_text().splitlines(),['edit'])
        self.assertIsNone(recovered.thread)
