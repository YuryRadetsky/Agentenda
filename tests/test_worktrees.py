import json, os, pathlib, subprocess, sys, tempfile, unittest
from agentdesk.worktrees import preview,prepare,inspect,git
from agentdesk.worktree_runner import preview_run,execute,status,cancel,progress_from
from agentdesk.provider_transport import binary_identity

class WorktreeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=pathlib.Path(self.tmp.name).resolve();self.source=self.root/'source';self.source.mkdir();self.storage=self.root/'jobs'
        git(self.source,'init','--template=');git(self.source,'config','user.name','Fixture');git(self.source,'config','user.email','fixture@example.invalid')
        (self.source/'main.py').write_text('value = 1\n');(self.source/'.gitignore').write_text('ignored.txt\n');git(self.source,'add','.');git(self.source,'commit','-m','Fixture');self.base=git(self.source,'rev-parse','HEAD')
    def tearDown(self):self.tmp.cleanup()
    def test_isolated_checkout_and_review(self):
        (self.source/'main.py').write_text('local edit\n');(self.source/'untracked.txt').write_text('local only');(self.source/'ignored.txt').write_text('local private')
        status=git(self.source,'status','--porcelain=v1');p=preview(str(self.source));self.assertTrue(p['manifest']['dirty_checkout_excluded']);self.assertEqual(p['manifest']['commit'],self.base.decode().strip())
        j=prepare(str(self.source),p['fingerprint'],self.storage);work=pathlib.Path(j['workspace']);self.assertEqual((work/'main.py').read_text(),'value = 1\n');self.assertFalse((work/'untracked.txt').exists());self.assertFalse((work/'ignored.txt').exists());self.assertEqual(git(work,'remote'),b'')
        (work/'main.py').write_text('value = 2\n');(work/'new.py').write_text('hello = True\n');(work/'ignored.txt').write_text('not reviewed');index_before=git(work,'status','--porcelain=v1')
        report=inspect(self.storage,j['id']);self.assertEqual(report['changes'],[{'status':'M','path':'main.py'},{'status':'A','path':'new.py'}]);self.assertIn('+value = 2',report['patch']);self.assertNotIn('ignored.txt',report['patch']);self.assertEqual(git(work,'status','--porcelain=v1'),index_before);self.assertEqual(git(self.source,'status','--porcelain=v1'),status);self.assertEqual(git(self.source,'rev-parse','HEAD'),self.base);self.assertEqual((self.source/'main.py').read_text(),'local edit\n');self.assertFalse(report['merged']);self.assertNotIn(str(work),git(self.source,'worktree','list').decode())
    def test_changed_commit_requires_reapproval(self):
        p=preview(str(self.source));(self.source/'main.py').write_text('changed\n');git(self.source,'add','main.py');git(self.source,'commit','-m','Change');self.assertRaises(ValueError,prepare,str(self.source),p['fingerprint'],self.storage);self.assertFalse(self.storage.exists())
    def test_rejects_sensitive_files_and_symlinks(self):
        (self.source/'.env').write_text('synthetic');git(self.source,'add','.env');git(self.source,'commit','-m','Sensitive');self.assertRaises(ValueError,preview,str(self.source));git(self.source,'rm','.env');(self.source/'link').symlink_to('/tmp');git(self.source,'add','link');git(self.source,'commit','-m','Link');self.assertRaises(ValueError,preview,str(self.source))
    def test_review_blocks_symlink_and_sensitive_file(self):
        p=preview(str(self.source));j=prepare(str(self.source),p['fingerprint'],self.storage);work=pathlib.Path(j['workspace']);(work/'link').symlink_to('/tmp');self.assertRaises(ValueError,inspect,self.storage,j['id']);(work/'link').unlink();(work/'.env').write_text('synthetic');self.assertRaises(ValueError,inspect,self.storage,j['id'])
    def test_overlapping_storage_and_bad_fingerprint(self):
        p=preview(str(self.source));self.assertRaises(ValueError,prepare,str(self.source),p['fingerprint'],self.source/'nested');self.assertRaises(ValueError,prepare,str(self.source),'wrong',self.storage);self.assertFalse(self.storage.exists())
    def test_cli_entry_point(self):
        cmd=[sys.executable,'-m','agentdesk.worktrees','--storage',str(self.storage)];p=json.loads(subprocess.check_output(cmd+['preview',str(self.source)]));j=json.loads(subprocess.check_output(cmd+['prepare',str(self.source),'--approve',p['fingerprint']]));report=json.loads(subprocess.check_output(cmd+['inspect',j['id']]));self.assertEqual(report['changes'],[])

    def test_codex_worker_requires_approval_and_never_adopts(self):
        p=preview(str(self.source));j=prepare(str(self.source),p['fingerprint'],self.storage);work=pathlib.Path(j['workspace'])
        stub=self.root/'fake-codex';stub.write_text('#!'+sys.executable+'\nimport sys,os,json,pathlib\nassert "workspace-write" in sys.argv and "danger-full-access" not in sys.argv\nassert "sandbox_workspace_write.network_access=false" in sys.argv\nassert "ANTHROPIC_API_KEY" not in os.environ and "OPENAI_API_KEY" not in os.environ\nassert "Synthetic" in sys.stdin.read()\npathlib.Path("main.py").write_text("value = 9\\n")\nfor event in [{"type":"turn.started"},{"type":"item.completed","item":{"type":"file_change"}},{"type":"turn.completed","usage":{"input_tokens":12}}]: print(json.dumps(event))\n');stub.chmod(0o700)
        discovery=lambda p:{'identity':binary_identity(stub),'version':'fixture'}
        plan=preview_run(self.storage,j['id'],'Synthetic change',120,discovery);self.assertEqual((work/'main.py').read_text(),'value = 1\n');self.assertRaises(ValueError,execute,self.storage,j['id'],'Synthetic change','bad',120,discovery)
        result=execute(self.storage,j['id'],'Synthetic change',plan['fingerprint'],120,discovery);self.assertEqual(result['status'],'review_required');self.assertEqual(result['review']['changes'],[{'status':'M','path':'main.py'}]);self.assertEqual(result['usage']['input_tokens'],12);self.assertFalse(result['verified']);self.assertFalse(result['merged']);self.assertEqual((self.source/'main.py').read_text(),'value = 1\n');self.assertRaises(ValueError,preview_run,self.storage,j['id'],'Synthetic change',120,discovery)

    def test_live_status_and_cancel_preserve_partial_changes(self):
        import concurrent.futures,time
        p=preview(str(self.source));j=prepare(str(self.source),p['fingerprint'],self.storage);work=pathlib.Path(j['workspace'])
        stub=self.root/'slow-codex';stub.write_text('#!'+sys.executable+'\nimport sys,time,json,pathlib\nsys.stdin.read()\npathlib.Path("main.py").write_text("partial = True\\n")\nprint(json.dumps({"type":"item.started","item":{"type":"command_execution","command":"PRIVATE"}}),flush=True)\ntime.sleep(30)\n');stub.chmod(0o700)
        discovery=lambda p:{'identity':binary_identity(stub),'version':'fixture'}
        self.assertEqual(status(self.storage,j['id'])['status'],'prepared');plan=preview_run(self.storage,j['id'],'Synthetic cancellation',120,discovery)
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(execute,self.storage,j['id'],'Synthetic cancellation',plan['fingerprint'],120,discovery)
            deadline=time.monotonic()+5
            while time.monotonic()<deadline:
                current=status(self.storage,j['id'])
                if current.get('progress',{}).get('commands_started'):break
                time.sleep(.1)
            self.assertEqual(current['progress']['commands_started'],1);self.assertNotIn('PRIVATE',json.dumps(current));self.assertTrue(cancel(self.storage,j['id'])['cancel_requested']);result=future.result(timeout=5)
        self.assertEqual(result['status'],'cancelled');self.assertEqual(status(self.storage,j['id'])['status'],'cancelled');self.assertEqual(result['review']['changes'],[{'status':'M','path':'main.py'}]);self.assertEqual((self.source/'main.py').read_text(),'value = 1\n')

    def test_browser_api_registered_project_and_approval(self):
        import threading,time,urllib.request,urllib.error
        from agentdesk.store import Store
        from agentdesk.workspace import add_single
        from agentdesk.server import AppServer
        from agentdesk.worktree_web import WorktreeWeb
        store=Store(self.root/'desk.sqlite');pid=add_single(store,str(self.source))['project_id']
        stub=self.root/'web-codex';stub.write_text('#!'+sys.executable+'\nimport sys,json,pathlib\nsys.stdin.read()\npathlib.Path("main.py").write_text("value = 7\\n")\nfor event in [{"type":"turn.started"},{"type":"turn.completed","usage":{"output_tokens":2}}]: print(json.dumps(event))\n');stub.chmod(0o700)
        app=AppServer(store,0);app.worktree_web=WorktreeWeb(store,self.storage,lambda p:{'identity':binary_identity(stub),'version':'fixture'});thread=threading.Thread(target=app.serve_forever,daemon=True);thread.start();base='http://127.0.0.1:'+str(app.server_address[1])
        def post(action,body,auth=True):
            h={'Origin':base,'Content-Type':'application/json','X-AgentDesk-Token':app.token if auth else 'invalid'}
            with urllib.request.urlopen(urllib.request.Request(base+'/api/worktrees/'+action,json.dumps(body).encode(),headers=h),timeout=10) as result:return json.load(result)
        try:
            with urllib.request.urlopen(base+'/worktrees') as r:self.assertIn(b'/session.js',r.read())
            with self.assertRaises(urllib.error.HTTPError) as err:post('projects',{},False)
            self.assertEqual(err.exception.code,403);self.assertEqual(post('projects',{})['projects'][0]['id'],pid)
            with self.assertRaises(urllib.error.HTTPError):post('preview',{'project_id':'invalid'})
            p=post('preview',{'project_id':pid});j=post('prepare',{'project_id':pid,'expected':p['fingerprint']});jid=j['id'];task={'id':jid,'brief':'Synthetic web change','timeout':120};plan=post('run-preview',task)
            with self.assertRaises(urllib.error.HTTPError):post('run',dict(task,expected='bad'))
            self.assertEqual(post('status',{'id':jid})['status'],'prepared');post('run',dict(task,expected=plan['fingerprint']));deadline=time.monotonic()+5
            while time.monotonic()<deadline:
                current=post('status',{'id':jid})
                if current['status']=='review_required':break
                time.sleep(.1)
            self.assertEqual(current['status'],'review_required');report=post('inspect',{'id':jid});self.assertEqual(report['changes'],[{'status':'M','path':'main.py'}]);self.assertEqual((self.source/'main.py').read_text(),'value = 1\n');self.assertEqual(post('projects',{})['jobs'][0]['id'],jid)
        finally:app.worktree_web.stop();app.shutdown();app.server_close();thread.join(timeout=3)

    def test_workflow_binding_pins_role_and_blocks_other_execution(self):
        import time
        from agentdesk.store import Store
        from agentdesk.doctor import config_paths,inspect_sources
        from agentdesk.worktree_web import WorktreeWeb
        from agentdesk.worktree_bindings import row
        from test_agentdesk import fixture
        registry=self.root/'registry';registry.mkdir();team,projects,flow=fixture(registry);cg=registry/'claude';cg.mkdir();co=registry/'codex';co.mkdir();role=co/'market-researcher.toml'
        role.write_text('name="market-researcher"\ndescription="Fixture"\nmodel="inherit"\ndeveloper_instructions="Fixture assigned role instructions"\n');config=config_paths(team,projects,flow,cg,co);b=inspect_sources(config);store=Store(self.root/'bound.sqlite');store.import_inventory(b['definitions'],b['projects'],b['workflow'],config)
        project=projects/'Example';git(project,'init','--template=');git(project,'config','user.name','Fixture');git(project,'config','user.email','fixture@example.invalid');(project/'main.py').write_text('value = 1\n');git(project,'add','.');git(project,'commit','-m','Fixture');pid=store.state()['projects'][0]['id'];rid=store.start_run(pid,'app-release','Synthetic bound run');task=next(r for r in store.state()['runs'] if r['id']==rid)['tasks'][0];task_id=task['id']
        stub=self.root/'bound-codex';stub.write_text('#!'+sys.executable+'\nimport sys,json,time,pathlib\nassert "Fixture assigned role instructions" in sys.stdin.read()\npathlib.Path("main.py").write_text("partial = True\\n")\nprint(json.dumps({"type":"turn.started"}),flush=True)\ntime.sleep(30)\n');stub.chmod(0o700);discovery=lambda p:{'identity':binary_identity(stub),'version':'fixture'};svc=WorktreeWeb(store,self.storage,discovery);store.provider_execution.discovery=discovery
        try:
            info=svc.action('task-info',{'task_id':task_id});self.assertEqual(info['roles'],['market-researcher']);fields={'task_id':task_id,'role':'market-researcher'};plan=svc.action('task-preview',fields);self.assertEqual(plan['task']['role'],'market-researcher');j=svc.action('task-prepare',dict(fields,expected=plan['fingerprint']));jid=j['id'];self.assertEqual(row(store,jid)['status'],'prepared')
            with self.assertRaises(ValueError):store.provider_execution.plan(task_id,'codex','market-researcher','Synthetic conflicting plan',30,False)
            args={'id':jid,'brief':'Synthetic bound change','timeout':120};p=svc.action('run-preview',args);self.assertIn('Fixture assigned role instructions',p['manifest']['prompt']);self.assertNotIn(str(project),p['manifest']['prompt']);svc.action('run',dict(args,expected=p['fingerprint']));deadline=time.monotonic()+6;work=pathlib.Path(j['workspace'])
            while time.monotonic()<deadline and (work/'main.py').read_text()!='partial = True\n':time.sleep(.1)
            self.assertEqual((work/'main.py').read_text(),'partial = True\n');store.transition(task_id,'cancel','Synthetic cancellation',expected_attempt=task['attempt']);svc.thread.join(timeout=5);self.assertFalse(svc.thread.is_alive());self.assertEqual(row(store,jid)['status'],'obsolete');self.assertEqual(svc.action('status',{'id':jid})['status'],'cancelled');self.assertEqual((project/'main.py').read_text(),'value = 1\n');self.assertEqual(svc.action('release',{'id':jid})['status'],'released')
        finally:svc.stop()

    def test_watchdog_stops_its_child_after_controller_loss(self):
        import time
        folder=self.root/'watchdog';folder.mkdir();marker=folder/'supervisor.json';ticks=folder/'ticks.txt'
        stub=folder/'fake';stub.write_text('#!'+sys.executable+'\nimport time,pathlib\nwhile True:\n with pathlib.Path("ticks.txt").open("a") as f: f.write("tick\\n")\n time.sleep(.05)\n');stub.chmod(0o700)
        # The controller deliberately exits without graceful cleanup. The
        # watchdog must terminate its own group rather than kill any other PID.
        controller='import os,subprocess,sys,time,pathlib; from agentdesk.safe_io import isolated_module; p=pathlib.Path(sys.argv[1]); f=open(p/"log","wb"); subprocess.Popen([*isolated_module("agentdesk.worktree_supervisor"),str(os.getpid()),"120",str(p/"supervisor.json"),str(p/"fake")],cwd=p,stdin=subprocess.DEVNULL,stdout=f,stderr=f,start_new_session=True); deadline=time.monotonic()+3\nwhile not (p/"ticks.txt").exists() and time.monotonic()<deadline: time.sleep(.05)\nos._exit(0)'
        subprocess.run([sys.executable,'-c',controller,str(folder)],check=True,timeout=5);deadline=time.monotonic()+5
        while time.monotonic()<deadline and not marker.exists():time.sleep(.05)
        self.assertTrue(marker.exists());self.assertEqual(json.loads(marker.read_text())['reason'],'controller_lost');time.sleep(.15);count=ticks.stat().st_size;time.sleep(.4);self.assertEqual(ticks.stat().st_size,count)

    def test_watchdog_report_is_never_visible_half_written(self):
        from unittest.mock import patch
        from agentdesk import worktree_supervisor as supervisor
        folder=self.root/'report';folder.mkdir();report=folder/'supervisor.json';seen=[]
        real=json.dump
        def dump(*args,**kwargs):seen.append(report.exists());return real(*args,**kwargs)
        with patch.object(supervisor.json,'dump',side_effect=dump):supervisor.marker(report,'deadline')
        self.assertEqual(seen,[False]);self.assertEqual(json.loads(report.read_text())['reason'],'deadline')
        supervisor.marker(report,'supervisor_exit')                                   # the first reason stays
        self.assertEqual(json.loads(report.read_text())['reason'],'deadline')
        self.assertEqual([x.name for x in folder.iterdir()],['supervisor.json'])

    def test_patch_export_and_source_compatibility_without_writes(self):
        from agentdesk.worktrees import export_patch,apply_preview
        p=preview(str(self.source));j=prepare(str(self.source),p['fingerprint'],self.storage);work=pathlib.Path(j['workspace']);(work/'main.py').write_text('value = 8\n');(work/'binary.bin').write_bytes(b'\x00\x01\xff');r=inspect(self.storage,j['id']);sha=r['patch_sha256'];self.assertEqual(r['binary_files'],['binary.bin']);self.assertEqual(r['checks']['whitespace'],'passed');self.assertEqual(r['checks']['build_tests'],'not_verified');exported=export_patch(self.storage,j['id'],sha);self.assertEqual(exported['sha256'],sha);self.assertTrue(pathlib.Path(exported['path']).is_file());self.assertTrue(apply_preview(self.storage,j['id'],sha)['ready']);self.assertEqual((self.source/'main.py').read_text(),'value = 1\n');self.assertFalse((self.source/'binary.bin').exists());self.assertEqual(git(self.source,'status','--porcelain=v1'),b'')
        (self.source/'main.py').write_text('local edit\n');self.assertEqual(apply_preview(self.storage,j['id'],sha)['reason'],'source_checkout_dirty');self.assertEqual((self.source/'main.py').read_text(),'local edit\n');(work/'main.py').write_text('changed again\n');self.assertRaises(ValueError,export_patch,self.storage,j['id'],sha)

    def test_recovery_requires_confirmed_watchdog_group_exit(self):
        import time
        from unittest.mock import patch
        from agentdesk.worktree_runner import save_state,recover
        from agentdesk.worktrees import load
        p=preview(str(self.source));j=prepare(str(self.source),p['fingerprint'],self.storage);_,folder,_=load(self.storage,j['id'])
        save_state(folder,{'status':'running','started_at':time.time()-30,'heartbeat':time.time()-30,'supervisor_pgid':99999})
        with patch('agentdesk.worktree_runner.os.killpg',return_value=None):self.assertEqual(status(self.storage,j['id'])['status'],'interrupted_unknown');self.assertRaises(ValueError,recover,self.storage,j['id'])
        (folder/'supervisor.json').write_text(json.dumps({'reason':'controller_lost','termination_requested':True}));
        with patch('agentdesk.worktree_runner.os.killpg',return_value=None):self.assertEqual(status(self.storage,j['id'])['status'],'interrupted_unknown')
        with patch('agentdesk.worktree_runner.os.killpg',side_effect=ProcessLookupError):
            self.assertEqual(status(self.storage,j['id'])['status'],'interrupted');self.assertEqual(recover(self.storage,j['id'])['status'],'interrupted')
        self.assertIn('recovered_at',status(self.storage,j['id']))

    def lost_run(self,state=None,claim_age=None):
        from agentdesk.worktree_runner import save_state
        from agentdesk.worktrees import load
        p=preview(str(self.source));j=prepare(str(self.source),p['fingerprint'],self.storage);_,folder,_=load(self.storage,j['id'])
        if state:save_state(folder,state)
        if claim_age is not None:
            claim=folder/'execution.claim';claim.touch(0o600);old=claim.stat().st_mtime-claim_age;os.utime(claim,(old,old))
        return j['id']

    def test_power_loss_without_watchdog_marker_is_recoverable(self):
        import time
        from unittest.mock import patch
        from agentdesk.worktree_runner import recover
        old=time.time()-30;run={'status':'running','started_at':old,'heartbeat':old,'supervisor_pgid':99999}
        jid=self.lost_run(run)
        with patch('agentdesk.worktree_runner.os.killpg',side_effect=ProcessLookupError):self.assertEqual(recover(self.storage,jid)['status'],'interrupted')
        # After a restart an unrelated process may reuse the recorded group ID.
        rebooted=self.lost_run(run|{'boot_session':'before'});same=self.lost_run(run|{'boot_session':'now'});unknown=self.lost_run(run)
        with patch('agentdesk.worktree_runner.os.killpg',return_value=None),patch('agentdesk.worktree_runner.boot_session',return_value='now'):
            self.assertEqual(status(self.storage,rebooted)['status'],'interrupted')
            self.assertEqual(status(self.storage,same)['status'],'interrupted_unknown')
            self.assertEqual(status(self.storage,unknown)['status'],'interrupted_unknown')
        with patch('agentdesk.worktree_runner.os.killpg',return_value=None),patch('agentdesk.worktree_runner.boot_session',return_value=None):
            self.assertEqual(status(self.storage,rebooted)['status'],'interrupted_unknown')

    def test_crash_before_process_id_was_saved_is_recoverable_after_every_deadline(self):
        import time
        from agentdesk.worktree_runner import recover,LOST_AFTER
        stale=lambda age:{'status':'running','started_at':time.time()-age,'heartbeat':time.time()-age}
        self.assertEqual(status(self.storage,self.lost_run(stale(60)))['status'],'interrupted_unknown')
        self.assertEqual(recover(self.storage,self.lost_run(stale(LOST_AFTER+1)))['status'],'interrupted')
        self.assertEqual(status(self.storage,self.lost_run(claim_age=60))['status'],'initializing')
        jid=self.lost_run(claim_age=LOST_AFTER+1);self.assertEqual(status(self.storage,jid)['status'],'interrupted')
        self.assertEqual(recover(self.storage,jid)['status'],'interrupted');self.assertIn('recovered_at',status(self.storage,jid))

    def test_owner_can_free_a_task_left_running_by_a_server_crash(self):
        import time
        from unittest.mock import patch
        from agentdesk.store import Store
        from agentdesk.worktree_web import WorktreeWeb
        from agentdesk.worktree_bindings import row,active_for
        from agentdesk.workspace import add_single
        from agentdesk.worktrees import digest
        store=Store(self.root/'crash.sqlite');pid=add_single(store,str(self.source))['project_id'];task=self.bound_task(store,pid)
        web=WorktreeWeb(store,self.storage,lambda p:{})
        old=time.time()-30;finished={'started_at':old,'heartbeat':old}
        for state,expected in (({'status':'review_required'},'review_required'),({'status':'failed'},'failed'),(None,'failed'),({'status':'running','supervisor_pgid':99999},'failed')):
            with self.subTest(state=state):
                jid=self.lost_run(state and state|finished)
                with store.connection(True) as conn:conn.execute("INSERT INTO worktree_bindings VALUES (?,?,?,'fixture',?,0,'running',?,?)",(jid,task['id'],task['run_id'],digest({}),*['2020-01-01T00:00:00+00:00']*2))
                self.assertRaises(ValueError,web.action,'release',{'id':jid})
                with patch('agentdesk.worktree_runner.os.killpg',side_effect=ProcessLookupError),patch('agentdesk.worktree_bindings.context',return_value={}):
                    self.assertTrue(web.action('status',{'id':jid})['recoverable']);web.action('recover',{'id':jid})
                    self.assertFalse(web.action('status',{'id':jid})['recoverable'])
                self.assertEqual(row(store,jid)['status'],expected);web.action('release',{'id':jid})
                with store.connection() as conn:self.assertFalse(active_for(conn,task['id']))
        jid=self.lost_run({'status':'running','supervisor_pgid':99999}|finished)
        with store.connection(True) as conn:conn.execute("INSERT INTO worktree_bindings VALUES (?,?,?,'fixture',?,0,'running',?,?)",(jid,task['id'],task['run_id'],digest({}),*['2020-01-01T00:00:00+00:00']*2))
        with patch('agentdesk.worktree_runner.os.killpg',return_value=None):
            self.assertFalse(web.action('status',{'id':jid})['recoverable']);self.assertRaises(ValueError,web.action,'recover',{'id':jid})
        self.assertEqual(row(store,jid)['status'],'running')

    def test_fresh_launch_and_abandoned_preparation(self):
        from agentdesk.store import Store,now
        from agentdesk.worktree_web import WorktreeWeb
        from agentdesk.worktree_bindings import row
        from agentdesk.workspace import add_single
        store=Store(self.root/'fresh.sqlite');pid=add_single(store,str(self.source))['project_id'];task=self.bound_task(store,pid);web=WorktreeWeb(store,self.storage,lambda p:{})
        def bind(jid,state,stamp):
            with store.connection(True) as conn:conn.execute("INSERT INTO worktree_bindings VALUES (?,?,?,'fixture','digest',0,?,?,?)",(jid,task['id'],task['run_id'],state,stamp,stamp))
        # Another server may have reserved the task moments ago and not launched yet.
        jid=self.lost_run();bind(jid,'running',now());self.assertFalse(web.action('status',{'id':jid})['recoverable']);self.assertRaises(ValueError,web.action,'recover',{'id':jid})
        with store.connection(True) as conn:conn.execute("DELETE FROM worktree_bindings")
        # A crash while copying leaves no job to open; the next preview must free the task.
        for jid,stamp,expected in (('a'*32,now(),'preparing'),('b'*32,'2020-01-01T00:00:00+00:00','failed')):
            bind(jid,'preparing',stamp)
            try:web.action('task-preview',{'task_id':task['id'],'role':'missing'})
            except ValueError:pass
            self.assertEqual(row(store,jid)['status'],expected)
            with store.connection(True) as conn:conn.execute("DELETE FROM worktree_bindings")

    def bound_task(self,store,pid):
        from agentdesk.orchestration import preview as team,create
        fields=dict(project_id=pid,goal='Synthetic',kind='design',provider='manual',constraints='')
        run=create(store,team(store,**fields)['fingerprint'],**fields)['run_id']
        with store.connection() as conn:return dict(conn.execute('SELECT id,run_id FROM tasks WHERE run_id=? LIMIT 1',(run,)).fetchone())

    def test_running_process_records_the_boot_session(self):
        from agentdesk.worktree_runner import boot_session
        if sys.platform=='darwin':self.assertRegex(boot_session(),r'\A[0-9A-Fa-f-]{36}\Z')

    def test_independent_reviewer_exact_diff_separate_session_and_no_retry(self):
        from agentdesk import worktree_reviewer as reviewer
        p=preview(str(self.source));j=prepare(str(self.source),p['fingerprint'],self.storage);work=pathlib.Path(j['workspace']);editor=self.root/'editor';editor.write_text('#!'+sys.executable+'\nimport sys,json,pathlib\nsys.stdin.read()\npathlib.Path("main.py").write_text("value = 8\\n")\nfor ev in [{"type":"turn.started"},{"type":"turn.completed"}]:print(json.dumps(ev))\n');editor.chmod(0o700);ed=lambda p:{'identity':binary_identity(editor),'version':'fixture'};plan=preview_run(self.storage,j['id'],'Synthetic edit',120,ed);self.assertEqual(execute(self.storage,j['id'],'Synthetic edit',plan['fingerprint'],120,ed)['status'],'review_required');sha=inspect(self.storage,j['id'])['patch_sha256']
        stub=self.root/'reviewer';stub.write_text('#!'+sys.executable+'\nimport sys,json,pathlib\nassert "read-only" in sys.argv and "workspace-write" not in sys.argv\nassert not list(pathlib.Path.cwd().iterdir())\nassert "+value = 8" in sys.stdin.read()\nfor ev in [{"type":"turn.started"},{"type":"item.completed","item":{"type":"agent_message","text":"Synthetic review; tests not run."}},{"type":"turn.completed","usage":{"output_tokens":8}}]:print(json.dumps(ev))\n');stub.chmod(0o700);discovery=lambda p:{'identity':binary_identity(stub),'version':'fixture'};pr=reviewer.preview(self.storage,j['id'],sha,discovery);self.assertFalse(pr['manifest']['project_files_included']);self.assertRaises(ValueError,reviewer.execute,self.storage,j['id'],sha,'wrong',discovery);r=reviewer.execute(self.storage,j['id'],sha,pr['fingerprint'],discovery);self.assertEqual(r['status'],'reviewed');self.assertIn('tests not run',r['report']);self.assertFalse(r['verified']);self.assertRaises(ValueError,reviewer.preview,self.storage,j['id'],sha,discovery);(work/'main.py').write_text('value = 9\n');self.assertEqual(reviewer.status(self.storage,j['id'],sha)['status'],'stale');self.assertEqual((self.source/'main.py').read_text(),'value = 1\n')

    def test_sandboxed_offline_test_evidence_bound_to_diff(self):
        from agentdesk import worktree_tests as verification
        from agentdesk.worktree_runner import save_state
        from agentdesk.worktrees import load
        tests=self.source/'tests';tests.mkdir();(tests/'test_value.py').write_text('import unittest\nfrom main import value\nclass Value(unittest.TestCase):\n def test_value(self): self.assertEqual(value, 2)\n');git(self.source,'add','.');git(self.source,'commit','-m','Add fixture test');p=preview(str(self.source));j=prepare(str(self.source),p['fingerprint'],self.storage);work=pathlib.Path(j['workspace']);(work/'main.py').write_text('value = 2\n');_,folder,_=load(self.storage,j['id']);save_state(folder,{'status':'review_required'});sha=inspect(self.storage,j['id'])['patch_sha256']
        stub=self.root/'sandbox-fixture';stub.write_text('#!'+sys.executable+'\nimport sys,os,subprocess,pathlib\nassert ":workspace" in sys.argv and "--sandbox-state-disable-network" in sys.argv\nassert not list(pathlib.Path(os.environ["CODEX_HOME"]).iterdir())\nsys.exit(subprocess.call(sys.argv[sys.argv.index("--")+1:]))\n');stub.chmod(0o700);discovery=lambda p:{'identity':binary_identity(stub),'version':'fixture'}
        self.assertEqual(verification.options(self.storage,j['id'])[0]['id'],'python-unittest');pr=verification.preview(self.storage,j['id'],sha,'python-unittest',discovery);self.assertFalse(pr['manifest']['uses_model']);self.assertRaises(ValueError,verification.execute,self.storage,j['id'],sha,'python-unittest','wrong',discovery);r=verification.execute(self.storage,j['id'],sha,'python-unittest',pr['fingerprint'],discovery);self.assertEqual(r['status'],'passed');self.assertTrue(r['verified']);self.assertEqual(r['exit_code'],0);self.assertIn('Ran 1 test',r['output_excerpt']);self.assertEqual((self.source/'main.py').read_text(),'value = 1\n');(work/'main.py').write_text('value = 3\n');self.assertEqual(verification.status(self.storage,j['id'],sha,'python-unittest')['status'],'stale')

    def sandboxed_test_run(self,test_body,edit):
        from agentdesk import worktree_tests as verification
        from agentdesk.worktree_runner import save_state
        from agentdesk.worktrees import load
        tests=self.source/'tests';tests.mkdir();(tests/'test_value.py').write_text(test_body);git(self.source,'add','.');git(self.source,'commit','-m','Add fixture test')
        p=preview(str(self.source));j=prepare(str(self.source),p['fingerprint'],self.storage);work=pathlib.Path(j['workspace']);edit(work)
        _,folder,_=load(self.storage,j['id']);save_state(folder,{'status':'review_required'});sha=inspect(self.storage,j['id'])['patch_sha256']
        stub=self.root/'sandbox-fixture';stub.write_text('#!'+sys.executable+'\nimport sys,subprocess\nsys.exit(subprocess.call(sys.argv[sys.argv.index("--")+1:],cwd=sys.argv[sys.argv.index("-C")+1]))\n');stub.chmod(0o700);discovery=lambda p:{'identity':binary_identity(stub),'version':'fixture'}
        plan=verification.preview(self.storage,j['id'],sha,'python-unittest',discovery);result=verification.execute(self.storage,j['id'],sha,'python-unittest',plan['fingerprint'],discovery)
        self.assertEqual([x.name for x in folder.iterdir() if x.name.startswith('candidate-')],[])
        return result

    def test_evidence_covers_only_files_in_the_reviewed_patch(self):
        body='import unittest\nclass Value(unittest.TestCase):\n def test_value(self):\n  import helper,ignored_helper\n'
        def edit(work):
            (work/'helper.py').write_text('ok = True\n');(work/'ignored_helper.py').write_text('ok = True\n')
        (self.source/'.gitignore').write_text('ignored_helper.py\n')
        result=self.sandboxed_test_run(body,edit);self.assertEqual(result['status'],'failed');self.assertIn("No module named 'ignored_helper'",result['output_excerpt'])

    def test_candidate_tree_includes_edits_additions_and_deletions(self):
        (self.source/'old.py').write_text('x = 1\n')
        body='import unittest,pathlib\nfrom main import value\nclass Value(unittest.TestCase):\n def test_value(self):\n  import new\n  self.assertEqual(value,2);self.assertFalse(pathlib.Path("old.py").exists());self.assertEqual(pathlib.Path("data.bin").read_bytes(),b"\\0\\xff")\n'
        def edit(work):
            (work/'main.py').write_text('value = 2\n');(work/'new.py').write_text('');(work/'old.py').unlink();(work/'data.bin').write_bytes(b'\0\xff')
        result=self.sandboxed_test_run(body,edit);self.assertEqual(result['status'],'passed',result.get('output_excerpt'))

    def test_code_rewritten_during_tests_is_not_evidence(self):
        body='import unittest,pathlib\nclass Value(unittest.TestCase):\n def test_value(self):\n  pathlib.Path("main.py").write_text("value = 2\\n")\n  from main import value\n  self.assertEqual(value,2)\n'
        result=self.sandboxed_test_run(body,lambda work:(work/'new.py').write_text(''))
        self.assertEqual(result['status'],'stale',result.get('output_excerpt'));self.assertFalse(result['verified'])

    def test_ignored_attributes_do_not_change_tested_bytes(self):
        (self.source/'.gitignore').write_text('.gitattributes\n')
        body='import unittest,pathlib\nclass Value(unittest.TestCase):\n def test_value(self): self.assertEqual(pathlib.Path("main.py").read_bytes(),b"value = 1\\n")\n'
        def edit(work):
            (work/'new.py').write_text('');(work/'.gitattributes').write_text('*.py text eol=crlf\n')
        result=self.sandboxed_test_run(body,edit);self.assertEqual(result['status'],'passed',result.get('output_excerpt'))

    def test_background_processes_do_not_outlive_the_edit(self):
        import time
        p=preview(str(self.source));j=prepare(str(self.source),p['fingerprint'],self.storage);work=pathlib.Path(j['workspace'])
        stub=self.root/'leaky-codex';stub.write_text('#!'+sys.executable+'\nimport sys,json,subprocess\nsys.stdin.read()\nsubprocess.Popen(["/bin/sh","-c","sleep 1; echo late > main.py"])\nfor event in [{"type":"turn.started"},{"type":"turn.completed","usage":{}}]: print(json.dumps(event))\n');stub.chmod(0o700)
        discovery=lambda p:{'identity':binary_identity(stub),'version':'fixture'};plan=preview_run(self.storage,j['id'],'Synthetic change',120,discovery)
        self.assertEqual(execute(self.storage,j['id'],'Synthetic change',plan['fingerprint'],120,discovery)['status'],'review_required')
        time.sleep(1.3);self.assertEqual((work/'main.py').read_text(),'value = 1\n')

    def test_owner_adoption_requires_exact_approval_and_never_commits(self):
        from agentdesk import worktree_adoption as adoption
        from agentdesk.worktree_runner import save_state
        from agentdesk.worktrees import load
        from agentdesk.store import Store
        store=Store(self.root/'apply.sqlite');p=preview(str(self.source));j=prepare(str(self.source),p['fingerprint'],self.storage);work=pathlib.Path(j['workspace']);(work/'main.py').write_text('value = 7\n');_,folder,_=load(self.storage,j['id']);save_state(folder,{'status':'review_required'});sha=inspect(self.storage,j['id'])['patch_sha256'];self.assertRaises(ValueError,adoption.preview,store,self.storage,j['id'],sha,'Synthetic review',False);plan=adoption.preview(store,self.storage,j['id'],sha,'Synthetic review, no verified tests',True);self.assertEqual(git(self.source,'status','--porcelain=v1'),b'');self.assertRaises(ValueError,adoption.apply,store,self.storage,j['id'],sha,'Synthetic review, no verified tests',True,'wrong');self.assertEqual((self.source/'main.py').read_text(),'value = 1\n');r=adoption.apply(store,self.storage,j['id'],sha,'Synthetic review, no verified tests',True,plan['fingerprint']);self.assertEqual(r['status'],'applied');self.assertTrue(r['verified']);self.assertEqual((self.source/'main.py').read_text(),'value = 7\n');self.assertEqual(git(self.source,'rev-parse','HEAD'),self.base);self.assertEqual(git(self.source,'status','--porcelain=v1').decode().strip(),'M  main.py');self.assertFalse(r['commit_created']);self.assertFalse(r['pushed']);self.assertRaises(ValueError,adoption.preview,store,self.storage,j['id'],sha,'Synthetic review',True)

    def test_bound_acceptance_records_task_only_after_owner_action(self):
        import time
        from agentdesk.store import Store
        from agentdesk.doctor import config_paths,inspect_sources
        from agentdesk.worktree_web import WorktreeWeb
        from agentdesk.worktree_bindings import row
        from test_agentdesk import fixture
        registry=self.root/'accept-registry';registry.mkdir();team,projects,flow=fixture(registry);cg=registry/'claude';cg.mkdir();co=registry/'codex';co.mkdir();(co/'market-researcher.toml').write_text('name="market-researcher"\ndescription="Fixture"\nmodel="inherit"\ndeveloper_instructions="Fixture assigned role"\n');config=config_paths(team,projects,flow,cg,co);b=inspect_sources(config);store=Store(self.root/'accept.sqlite');store.import_inventory(b['definitions'],b['projects'],b['workflow'],config);project=projects/'Example';git(project,'init','--template=');git(project,'config','user.name','Fixture');git(project,'config','user.email','fixture@example.invalid');(project/'main.py').write_text('value = 1\n');git(project,'add','.');git(project,'commit','-m','Fixture');pid=store.state()['projects'][0]['id'];rid=store.start_run(pid,'app-release','Synthetic acceptance');task=next(r for r in store.state()['runs'] if r['id']==rid)['tasks'][0];task_id=task['id'];base=git(project,'rev-parse','HEAD')
        stub=self.root/'accept-codex';stub.write_text('#!'+sys.executable+'\nimport sys,json,pathlib\nsys.stdin.read()\npathlib.Path("main.py").write_text("value = 2\\n")\nfor ev in [{"type":"turn.started"},{"type":"turn.completed"}]:print(json.dumps(ev))\n');stub.chmod(0o700);svc=WorktreeWeb(store,self.storage,lambda p:{'identity':binary_identity(stub),'version':'fixture'})
        try:
            spec={'task_id':task_id,'role':'market-researcher'};p=svc.action('task-preview',spec);j=svc.action('task-prepare',dict(spec,expected=p['fingerprint']));jid=j['id'];req={'id':jid,'brief':'Synthetic acceptance change','timeout':120};plan=svc.action('run-preview',req);svc.action('run',dict(req,expected=plan['fingerprint']));svc.thread.join(timeout=6);self.assertEqual(row(store,jid)['status'],'review_required');sha=svc.action('inspect',{'id':jid})['patch_sha256'];review={'id':jid,'sha':sha,'note':'Synthetic operator checked patch; no tests','allow_unverified':True};ap=svc.action('adoption-preview',review);receipt=svc.action('adoption-apply',dict(review,expected=ap['fingerprint']));self.assertEqual(receipt['status'],'applied');self.assertEqual(row(store,jid)['status'],'released');current=next(r for r in store.state()['runs'] if r['id']==rid)['tasks'][0];self.assertEqual(current['status'],'pending');self.assertEqual(git(project,'rev-parse','HEAD'),base);self.assertEqual((project/'main.py').read_text(),'value = 2\n')
            recorded=svc.action('record-task-result',{'id':jid,'report':'Owner confirmed synthetic change; staged, not committed.'});self.assertIn(recorded['task_status'],('done','awaiting_approval'));current=next(r for r in store.state()['runs'] if r['id']==rid)['tasks'][0];self.assertIn('Owner confirmed',current['result']);self.assertRaises(ValueError,svc.action,'record-task-result',{'id':jid,'report':'Duplicate'})
        finally:svc.stop()

    def test_quota_failure_yields_diagnostic_without_raw_provider_output(self):
        p=preview(str(self.source));j=prepare(str(self.source),p['fingerprint'],self.storage);stub=self.root/'quota-codex';stub.write_text('#!'+sys.executable+'\nimport sys,json\nsys.stdin.read()\nprint(json.dumps({"type":"error","message":"usage_limit_reached PRIVATE_LOG"}))\nsys.exit(1)\n');stub.chmod(0o700);discovery=lambda p:{'identity':binary_identity(stub),'version':'fixture'};plan=preview_run(self.storage,j['id'],'Synthetic quota check',120,discovery);result=execute(self.storage,j['id'],'Synthetic quota check',plan['fingerprint'],120,discovery);self.assertEqual(result['status'],'failed');self.assertEqual(result['diagnostic'],'quota');self.assertNotIn('PRIVATE_LOG',json.dumps(result));self.assertEqual(result['review']['changes'],[]);self.assertRaises(ValueError,preview_run,self.storage,j['id'],'Synthetic quota check',120,discovery)
