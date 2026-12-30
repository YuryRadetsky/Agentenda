from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from agentdesk.managed_live import snapshot
from agentdesk.store import Store
from agentdesk.worktrees import digest


class ManagedLiveTests(TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.storage = self.root / 'private'
        self.storage.mkdir(mode=0o700)
        self.now = 1800000000
        self.store = Store(self.root / 'db.sqlite')
        self.repo = self.root / 'synthetic-project'
        self.repo.mkdir()
        self.stamp = datetime.fromtimestamp(self.now, timezone.utc).isoformat()
        with self.store.connection(True) as conn:
            conn.execute('INSERT INTO projects VALUES (?,?,?,?)', ('project', 'Demo', str(self.repo), self.stamp))
            conn.execute('INSERT INTO workflows VALUES (?,?,?)', ('workflow', 'Demo', '{}'))
            conn.execute('INSERT INTO runs VALUES (?,?,?,?,?,?)', ('run', 'project', 'workflow', 'Demo', '{}', self.stamp))
            conn.execute("INSERT INTO tasks(id,run_id,step_key,ordinal,spec,status,updated_at) VALUES (?,?,?,?,?,'pending',?)",
                         ('task', 'run', 'implementation', 0, '{"title":"Make feature","deliverable":"PRIVATE_PROMPT"}', self.stamp))

    def write(self, name, data):
        (self.job / name).write_text(json.dumps(data))

    def create(self, jid='a'*32, bound=False, binding='prepared'):
        self.jid = jid
        self.job = self.storage / jid
        self.job.mkdir(mode=0o700)
        manifest = {'repository': str(self.repo), 'files': ['PRIVATE_FILE'], 'commit': 'a'*40}
        self.write('manifest.json', {'id': jid, 'plan': {'manifest': manifest, 'fingerprint': digest(manifest)},
                                     'workspace': str(self.job / 'workspace')})
        if bound:
            with self.store.connection(True) as conn:
                conn.execute('INSERT INTO worktree_bindings VALUES (?,?,?,?,?,?,?,?,?)',
                             (jid, 'task', 'run', 'developer', 'private_digest', 1, binding, self.stamp, self.stamp))

    def snap(self):
        with patch('agentdesk.worktrees.git', side_effect=AssertionError('Live must not invoke Git')):
            return snapshot(self.store, self.storage, clock=lambda: self.now)

    def test_running_bound_progress_and_privacy(self):
        self.create(bound=True, binding='running')
        self.write('execution.json', {'status':'running', 'heartbeat':self.now-1, 'started_at':self.now-10,
                                    'progress':{'file_events':4, 'commands_completed':2, 'private':'PRIVATE_LOG'},
                                    'prompt':'PRIVATE_PROMPT', 'error':'PRIVATE_LOG'})
        result = self.snap()
        row = result['jobs'][0]
        self.assertEqual((row['stage'], row['status'], row['elapsed_seconds']), ('implementation','running',10))
        self.assertEqual((row['project_id'],row['task_id'],row['task_title'],row['role']),
                         ('project','task','Make feature','developer'))
        self.assertEqual(row['progress'], {'file_events':4,'commands_completed':2})
        self.assertEqual(result['summary']['running'], 1)
        output = json.dumps(result)
        for marker in ('PRIVATE_PROMPT','PRIVATE_LOG','PRIVATE_FILE',str(self.repo),'private_digest'):
            self.assertNotIn(marker, output)

    def test_stale_heartbeat_and_cancel(self):
        self.create()
        self.write('execution.json', {'status':'running','heartbeat':self.now-16,'started_at':self.now-60})
        self.assertEqual(self.snap()['jobs'][0]['status'], 'interrupted_unknown')
        self.write('execution.json', {'status':'running','heartbeat':self.now-1,'started_at':self.now-60})
        (self.job/'cancel.requested').touch()
        self.assertEqual(self.snap()['jobs'][0]['status'],'cancelling')

    def test_review_and_offline_test_states(self):
        self.create()
        self.write('execution.json', {'status':'review_required','elapsed_seconds':10})
        sha='b'*64
        self.write('reviewer-'+sha+'.json',{'status':'running','started_at':self.now-12,'patch_sha256':sha})
        row=self.snap()['jobs'][0]
        self.assertEqual((row['stage'],row['status'],row['elapsed_seconds']),('reviewer','running',12))
        self.write('reviewer-'+sha+'.json',{'status':'reviewed','patch_sha256':sha,'report':'PRIVATE_REPORT'})
        self.write('test-python-unittest-'+sha+'.json',{'status':'running','started_at':self.now-14,
                                                      'patch_sha256':sha,'kind':'python-unittest'})
        row=self.snap()['jobs'][0]
        self.assertEqual((row['stage'],row['provider'],row['status']),('test','local','running'))
        self.assertEqual(row['review'][0]['freshness'],'not_rechecked')
        self.write('test-python-unittest-'+sha+'.json',{'status':'running','started_at':self.now-136,
                                                      'patch_sha256':sha,'kind':'python-unittest'})
        row=self.snap()['jobs'][0]
        self.assertEqual(row['status'],'needs_attention')
        self.assertEqual(row['tests'][0]['status'],'interrupted_unknown')
        self.write('test-python-unittest-'+sha+'.json',{'status':'passed','verified':True,
                                                      'patch_sha256':sha,'kind':'python-unittest','output_excerpt':'PRIVATE_TEST'})
        result=self.snap()
        self.assertEqual(result['jobs'][0]['pending_action'],'review_patch')
        self.assertEqual(result['jobs'][0]['tests'][0]['freshness'],'not_rechecked')
        self.assertNotIn('PRIVATE_', json.dumps(result))

    def test_apply_and_record_task(self):
        self.create(bound=True,binding='released')
        self.write('execution.json',{'status':'review_required'})
        self.write('adoption.json',{'status':'applying','started_at':self.now-80})
        self.assertEqual(self.snap()['jobs'][0]['status'],'needs_attention')
        self.write('adoption.json',{'status':'applied','verified':True,'human_review_note':'PRIVATE_NOTE'})
        result = self.snap()
        self.assertEqual(result['jobs'][0]['pending_action'],'record_task_result')
        self.assertNotIn('PRIVATE_NOTE',json.dumps(result))

    def test_symlink_and_corrupt_receipts(self):
        self.create()
        outside=self.root/'outside.json'
        outside.write_text('{"status":"running","secret":"PRIVATE_OUTSIDE"}')
        (self.job/'execution.json').symlink_to(outside)
        self.assertEqual(self.snap()['jobs'][0]['status'],'interrupted_unknown')
        self.job.joinpath('execution.json').unlink()
        self.job.joinpath('execution.json').write_text('{"status": []}')
        self.assertEqual(self.snap()['jobs'][0]['status'],'interrupted_unknown')
        (self.storage/('c'*32)).symlink_to(self.job)
        self.assertEqual(len(self.snap()['jobs']),1)

    def test_partial_claim_stale_and_missing_manifest(self):
        import os
        self.create()
        claim=self.job/'execution.claim'
        claim.touch()
        os.utime(claim,(self.now-2,self.now-2))
        self.assertEqual(self.snap()['jobs'][0]['status'],'starting')
        os.utime(claim,(self.now-16,self.now-16))
        self.assertEqual(self.snap()['jobs'][0]['status'],'interrupted_unknown')
        self.job.joinpath('manifest.json').unlink()
        self.assertEqual(self.snap()['jobs'],[])

    def test_obsolete_binding_does_not_invent_running(self):
        self.create(bound=True)
        with self.store.connection(True) as conn:
            conn.execute("UPDATE tasks SET attempt=2 WHERE id='task'")
        self.assertEqual(self.snap()['jobs'][0]['status'],'obsolete')

    def test_text_requests_appear_once_with_current_lease_and_owner_action(self):
        import sys
        from agentdesk.provider_transport import binary_identity
        from agentdesk.local_inference import MODEL
        virtual=self.store.add_project('Virtual fixture');r1=self.store.start_run(virtual,'general-development','Synthetic local');r2=self.store.start_run(virtual,'general-development','Synthetic provider')
        with self.store.connection() as conn:
            t1=dict(conn.execute('SELECT * FROM tasks WHERE run_id=? ORDER BY ordinal LIMIT 1',(r1,)).fetchone());t2=dict(conn.execute('SELECT * FROM tasks WHERE run_id=? ORDER BY ordinal LIMIT 1',(r2,)).fetchone())
        t1['spec']=json.loads(t1['spec']);t2['spec']=json.loads(t2['spec'])
        local=self.store.local_execution;local.clock=lambda:self.now;local.model_info=lambda:{'model':MODEL,'digest':'fixture'}
        provider=self.store.provider_execution;provider.clock=lambda:self.now;provider.discovery=lambda p:{'identity':binary_identity(sys.executable),'version':'fixture'}
        j1=local.plan(t1['id'],t1['spec']['roles'][0],'PRIVATE_LOCAL_BRIEF',128,30);local.action(j1['id'],'approve');c=local.claim()
        j2=provider.plan(t2['id'],'codex',t2['spec']['roles'][0],'PRIVATE_PROVIDER_BRIEF',30,False)
        result=self.snap();rows={j['id']:j for j in result['jobs']};self.assertEqual(rows[j1['id']]['status'],'running');self.assertEqual(rows[j1['id']]['kind'],'local');self.assertEqual(rows[j2['id']]['pending_action'],'approve_execution');self.assertEqual(result['summary']['running'],1);self.assertEqual(result['summary']['attention'],1);self.assertNotIn('PRIVATE_',json.dumps(result))
        self.assertTrue(local.finish(c['id'],c['fence'],{'draft':'PRIVATE_DRAFT','usage':{'input_tokens':10,'output_tokens':2},'truncated':False}));self.assertEqual(next(j for j in self.snap()['jobs'] if j['id']==j1['id'])['pending_action'],'review_draft');self.assertNotIn('PRIVATE_DRAFT',json.dumps(self.snap()))
        self.assertEqual(rows[j2['id']]['tokens'],{})
        with self.store.connection(True) as conn:
            conn.execute('UPDATE provider_jobs SET usage=? WHERE id=?',
                         (json.dumps(dict(input_tokens=42,cached_input_tokens=20,output_tokens=3,secret='PRIVATE')),j2['id']))
        job=next(j for j in self.snap()['jobs'] if j['id']==j2['id'])
        self.assertEqual(job['tokens'],dict(input_tokens=42,cached_input_tokens=20,output_tokens=3))
        self.assertEqual(job['model'],j2['model'])
        provider.action(j2['id'],'approve',j2['fingerprint']);provider.claim();self.now+=60;self.assertEqual(next(j for j in self.snap()['jobs'] if j['id']==j2['id'])['status'],'interrupted_unknown')

    def test_live_endpoint_uses_private_metadata_projection(self):
        import threading,urllib.request,urllib.error
        from agentdesk.server import AppServer
        self.create(bound=True,binding='prepared');app=AppServer(self.store,0);app.worktree_web.storage=self.storage;worker=threading.Thread(target=app.serve_forever,daemon=True);worker.start();base='http://127.0.0.1:'+str(app.server_address[1])
        try:
            h={'Origin':base,'Content-Type':'application/json','X-AgentDesk-Token':'invalid'}
            with self.assertRaises(urllib.error.HTTPError) as e:urllib.request.urlopen(urllib.request.Request(base+'/api/managed-live',b'{}',headers=h),timeout=3)
            self.assertEqual(e.exception.code,403);h['X-AgentDesk-Token']=app.token
            with urllib.request.urlopen(urllib.request.Request(base+'/api/managed-live',b'{}',headers=h),timeout=3) as response:data=json.load(response)
            self.assertEqual(data['jobs'][0]['id'],self.jid);self.assertEqual(data['jobs'][0]['status'],'prepared');self.assertNotIn(str(self.repo),json.dumps(data))
        finally:app.shutdown();app.server_close();worker.join(timeout=3)

    def test_route_says_where_and_why_a_task_stopped(self):
        self.create()
        check = lambda kind, status: {'kind': kind, 'status': status}
        passed, reviewed = check('python-unittest', 'passed'), check('independent_review', 'reviewed')
        done = lambda *checks: [{'edit_status': 'review_required', 'checks': list(checks)}]
        cases = [
            ('running', 'editing', [], 'edit'), ('running', 'repairing', done(check('python-unittest', 'failed')), 'edit'),
            ('running', 'checking', done(), 'tests'), ('awaiting_owner', 'review', done(passed, reviewed), 'decision'),
            ('needs_attention', 'stopped', [{'edit_status': 'failed', 'checks': []}], 'edit'),
            ('needs_attention', 'stopped', done(check('python-unittest', 'failed'), check('independent_review', 'not_completed')), 'tests'),
            ('needs_attention', 'stopped', done(passed, check('independent_review', 'failed')), 'review'),
            ('cancelled', 'stopped', done(passed, check('independent_review', 'cancelled')), 'review'),
            ('needs_attention', 'stopped', [], 'edit'),
            ('needs_attention', 'stopped', done(), 'tests'),   # edited, but the checks never started
        ]
        for status, stage, attempts, step in cases:
            with self.subTest(status=status, step=step):
                self.write('route.json', dict(route_id=self.jid, status=status, stage=stage, reserved_model_calls=1, max_model_calls=3,
                                              expires_at=self.now+42, attempts=attempts, error='Detected test commands changed'))
                route = snapshot(self.store, self.storage, clock=lambda: self.now, active_route=('route', self.jid))['jobs'][0]['route']
                self.assertEqual((route['step'], route['error']), (step, 'Detected test commands changed'))
        self.write('route.json', dict(route_id=self.jid, status='needs_attention', stage='stopped', reserved_model_calls=1, max_model_calls=3,
                                      expires_at=self.now+42, attempts=done(), error='Editor produced no candidate patch'))
        self.assertEqual(self.snap()['jobs'][0]['route']['step'], 'edit')

    def test_route_budget_and_interruption(self):
        self.create()
        route = dict(route_id=self.jid, status='running', stage='checking',
                     reserved_model_calls=1, max_model_calls=3, expires_at=self.now+42,
                     attempts=[{'edit_usage': {'input_tokens':100, 'cached_input_tokens':80,
                                               'output_tokens':False}, 'brief':'PRIVATE_BRIEF'}])
        self.write('route.json',route)
        def current():
            return snapshot(self.store,self.storage,clock=lambda:self.now,
                            active_route=('route',self.jid))['jobs'][0]
        self.assertEqual(self.snap()['jobs'][0]['status'],'interrupted_unknown')
        job=current()
        self.assertEqual(job['status'],'running')
        self.assertEqual(job['route']['seconds_left'],42)
        self.assertEqual(job['route']['tokens'],{'input_tokens':100,'cached_input_tokens':80})
        self.assertNotIn('PRIVATE_BRIEF',json.dumps(job))
        self.now+=43
        self.assertEqual(current()['status'],'interrupted_unknown')
        self.write('route.json',dict(route,reserved_model_calls=4))
        self.assertIsNone(current()['route'])
