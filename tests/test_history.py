import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from agentdesk.history import snapshot
from agentdesk.store import Store
from agentdesk.lifecycle import record
from agentdesk.workspace import add_single,update_monitors,update_lifecycle_capture,set_project_monitor
from agentdesk.worktrees import digest

class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve();self.repo=self.root/'Demo';self.repo.mkdir()
        self.storage=self.root/'jobs';self.storage.mkdir(mode=0o700)
        self.store=Store(self.root/'desk.sqlite');add_single(self.store,str(self.repo))
        self.pid=self.store.state()['projects'][0]['id'];self.now=time.time()+3
        self.at=datetime.fromtimestamp(self.now-2,timezone.utc).isoformat()
        with self.store.connection(True) as c:
            c.execute('INSERT INTO workflows VALUES (?,?,?)',('workflow','Test','{}'))
            c.execute('INSERT INTO runs VALUES (?,?,?,?,?,?)',('run',self.pid,'workflow','A fictional task','{}',self.at))
            c.execute("INSERT INTO tasks(id,run_id,step_key,ordinal,spec,status,updated_at) VALUES (?,?,?,?,?,'pending',?)",('task','run','step',0,'{"title":"Build a feature","deliverable":"PRIVATE_PROMPT"}',self.at))
            self.store.event(c,'run','task','start',{'note':'PRIVATE_NOTE','artifact':'/secret/FILE'})
    def snap(self,external=None):
        with patch('agentdesk.worktrees.git',side_effect=AssertionError('History must not call Git')):
            return snapshot(self.store,self.storage,clock=lambda:self.now,external=external)
    def hook(self,event,delta=0,**extra):
        with self.store.connection(True) as c:
            return record(c,'codex',{'session_id':'session123','cwd':str(self.repo),'hook_event_name':event,'prompt':'PRIVATE_PROMPT','response':'PRIVATE_RESPONSE',**extra},clock=lambda:self.now+delta)
    def enable(self):update_monitors(self.store,False,True);update_lifecycle_capture(self.store,'codex',True)
    def test_workflow_bounded_privacy_order(self):
        self.assertEqual(self.snap()['events'][0]['action'],'start')
        with self.store.connection(True) as c:
            for i in range(305):self.store.event(c,'run','task','submit',{'note':'PRIVATE_NOTE','job_id':'secret token!','artifact':'/secret/FILE'})
        result=self.snap();self.assertEqual(len(result['events']),300);self.assertTrue(result['truncated'])
        self.assertEqual(result['events'][0]['id'],'event:306');self.assertNotIn('PRIVATE_',json.dumps(result));self.assertNotIn('/secret/',json.dumps(result))
    def test_hook_history_legacy_privacy_and_opt_out(self):
        self.assertFalse(self.hook('UserPromptSubmit'));self.enable()
        self.assertTrue(self.hook('UserPromptSubmit',0));self.assertTrue(self.hook('SubagentStart',.1,agent_id='worker1',agent_type='designer'))
        self.assertTrue(self.hook('SubagentStop',.2,agent_id='worker1',agent_type='designer'))
        empty=lambda:{'projects':[],'codex_supported':True}
        r=self.snap(empty);rows=[e for e in r['events'] if e['source']=='hook'];self.assertEqual([x['action'] for x in rows],['hook_SubagentStop','hook_SubagentStart','hook_UserPromptSubmit'])
        self.assertFalse(any(e['source']=='observed' for e in r['events']));self.assertNotIn('PRIVATE_',json.dumps(r))
        with self.store.connection(True) as c:c.execute("DELETE FROM lifecycle_history WHERE event='UserPromptSubmit'")
        self.assertTrue(any(e['source']=='observed' and e['action']=='hook_UserPromptSubmit' for e in self.snap(empty)['events']))
        update_lifecycle_capture(self.store,'codex',False);self.assertFalse(any(e['source'] in ('hook','observed') for e in self.snap(empty)['events']))
        with self.store.connection() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM lifecycle_history').fetchone()[0],2)
    def test_history_retention_and_exclusion(self):
        self.enable()
        with patch('agentdesk.lifecycle.MAX_HISTORY',3):
            for i in range(5):self.hook('UserPromptSubmit',i)
        with self.store.connection() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM lifecycle_history').fetchone()[0],3)
        set_project_monitor(self.store,self.pid,False)
        self.assertFalse(any(e['source']=='hook' for e in self.snap(lambda:{'projects':[],'codex_supported':True})['events']))
    def test_receipt_timestamps_and_privacy(self):
        jid='a'*32;job=self.storage/jid;job.mkdir(mode=0o700);manifest={'repository':str(self.repo),'files':['PRIVATE_FILE'],'commit':'a'*40}
        def write(name,data,delta):
            p=job/name;p.write_text(json.dumps(data));os.utime(p,(self.now+delta,self.now+delta))
        write('manifest.json',{'id':jid,'plan':{'manifest':manifest,'fingerprint':digest(manifest)},'workspace':str(job/'workspace')},-20)
        write('execution.json',{'status':'review_required','elapsed_seconds':2,'output':'PRIVATE_OUTPUT'},-10)
        sha='b'*64;write('test-python-unittest-'+sha+'.json',{'patch_sha256':sha,'kind':'python-unittest','status':'passed','verified':True,'output_excerpt':'PRIVATE_TEST'},-1)
        result=self.snap();receipts=[e for e in result['events'] if e['source']=='receipt'];self.assertEqual([e['action'] for e in receipts],['receipt_test','receipt_implementation','receipt_prepared']);self.assertTrue(receipts[0]['verified']);self.assertEqual(receipts[0]['freshness'],'not_rechecked');self.assertEqual(receipts[0]['job_id'],jid);self.assertNotIn('PRIVATE_',json.dumps(result));self.assertNotIn(str(self.repo),json.dumps(result))
    def test_external_observation_not_completion(self):
        update_monitors(self.store,False,True)
        report=lambda:{'projects':[{'project_id':self.pid,'name':'Demo','sessions':[{'session_id':'external1','provider':'Codex','updated_at':self.at,'observation':'recorded','title':'PRIVATE_PROMPT'}]}],'codex_supported':True}
        rows=self.snap(report)['events'];e=next(x for x in rows if x['source']=='observed');self.assertEqual(e['action'],'session_observed');self.assertEqual(e['state'],'recorded');self.assertNotIn('PRIVATE_',json.dumps(rows));set_project_monitor(self.store,self.pid,False);self.assertFalse(any(x['source']=='observed' for x in self.snap(report)['events']))
    def test_endpoint_requires_owner_origin_and_token(self):
        from agentdesk.server import AppServer
        import threading,urllib.request,urllib.error
        server=AppServer(self.store,0);server.worktree_web.storage=self.storage
        self.addCleanup(server.server_close);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();self.addCleanup(server.shutdown)
        base='http://127.0.0.1:'+str(server.server_port)
        def post(headers):return urllib.request.urlopen(urllib.request.Request(base+'/api/history',data=b'{}',headers={'Content-Type':'application/json',**headers}),timeout=3)
        with self.assertRaises(urllib.error.HTTPError) as denied:post({})
        self.assertEqual(denied.exception.code,403)
        # Server origins is computed from actual bind port for the test fixture.
        server.origins={base}
        with post({'Origin':base,'X-AgentDesk-Token':server.token}) as resp:self.assertEqual(json.load(resp)['events'][0]['action'],'start')

    def _graph_worktree(self, run_id, task_id, jid, state, *, usage=None, adoption=False):
        """Synthetic private receipt tree; never call a model or inspect Git."""
        folder=self.storage/jid;folder.mkdir(mode=0o700)
        manifest={'repository':str(self.repo),'files':['PRIVATE_FILENAME'],'commit':'a'*40}
        def write(name,data):
            (folder/name).write_text(json.dumps(data))
        write('manifest.json',{'id':jid,'plan':{'manifest':manifest,'fingerprint':digest(manifest)},'workspace':str(folder/'workspace')})
        if usage is not None:
            write('execution.json',{'status':'review_required','usage':usage,'elapsed_seconds':4,
                                    'requested_model':'gpt-fixture','output':'PRIVATE_OUTPUT'})
        if adoption:
            write('adoption.json',{'status':'applied','verified':True,'patch_sha256':'b'*64,'human_review_note':'PRIVATE_NOTE'})
        with self.store.connection(True) as c:
            c.execute('INSERT INTO worktree_bindings VALUES (?,?,?,?,?,?,?,?,?)',
                      (jid,task_id,run_id,'developer','digest',1,state,self.at,self.at))
            if usage is not None:self.store.event(c,run_id,task_id,'worktree_running',{'job_id':jid})
            if adoption:self.store.event(c,run_id,task_id,'worktree_owner_recorded',{'job_id':jid})
        return write

    def _new_graph_run(self, rid, tid, *, status='pending', attempt=0):
        with self.store.connection(True) as c:
            c.execute('INSERT INTO runs VALUES (?,?,?,?,?,?)',(rid,self.pid,'workflow','A fictional task','{}',self.at))
            c.execute("INSERT INTO tasks(id,run_id,step_key,ordinal,spec,status,attempt,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                      (tid,rid,'produce',0,'{"title":"Build a feature","deliverable":"PRIVATE_PROMPT"}',status,attempt,self.at))

    def test_persistent_code_graph_counts_calls_and_only_final_checks(self):
        from agentdesk.history import run_graph
        rid='1'*16;tid='2'*16;a='a'*32;b='b'*32;pending='c'*32
        self._new_graph_run(rid,tid,status='done',attempt=1)
        u1=dict(input_tokens=60,output_tokens=5,cached_input_tokens=40)
        u2=dict(input_tokens=100,output_tokens=11,cached_input_tokens=80)
        ur=dict(input_tokens=20,output_tokens=3,cached_input_tokens=10)
        w1=self._graph_worktree(rid,tid,a,'released',usage=u1)
        w2=self._graph_worktree(rid,tid,b,'released',usage=u2,adoption=True)
        self._graph_worktree(rid,tid,pending,'cancelled')
        w1('test-python-unittest-'+'a'*64+'.json',{'patch_sha256':'a'*64,'kind':'python-unittest','status':'failed','verified':True,'exit_code':1,'output_excerpt':'PRIVATE_TEST'})
        w2('test-python-unittest-'+'b'*64+'.json',{'patch_sha256':'b'*64,'kind':'python-unittest','status':'passed','verified':True,'exit_code':0,'output_excerpt':'PRIVATE_TEST'})
        w2('reviewer-'+'b'*64+'.json',{'patch_sha256':'b'*64,'status':'reviewed','usage':ur,'report':'PRIVATE_REVIEW'})
        w1('route.json',dict(route_id=a,status='awaiting_owner',stage='review',expires_at=self.now+42,
                             max_model_calls=3,reserved_model_calls=3,final_job_id=b,final_patch_sha256='b'*64,
                             attempts=[dict(job_id=a,patch_sha256='a'*64,edit_status='review_required',edit_usage=u1,
                                 checks=[dict(kind='python-unittest',status='failed',verified=True,exit_code=1)]),
                                 dict(job_id=b,patch_sha256='b'*64,edit_status='review_required',edit_usage=u2,review_requested=True,
                                      review_usage=ur,checks=[dict(kind='python-unittest',status='passed',verified=True,exit_code=0)])]))
        # Populate more recent bindings so a global limit would hide the run.
        for i in range(60):
            new_id=f'{i+32:016x}';new_task=f'{i+300:016x}';new_job=f'{i+200:032x}'
            self._new_graph_run(new_id,new_task)
            with self.store.connection(True) as c:
                c.execute('INSERT INTO worktree_bindings VALUES (?,?,?,?,?,?,?,?,?)',
                          (new_job,new_task,new_id,'developer','digest',1,'released',self.at,self.at))
        reopened=Store(self.store.path)
        with patch('agentdesk.worktrees.git',side_effect=AssertionError('Graph must not run Git')):
            graph=run_graph(reopened,rid,self.storage,clock=lambda:self.now)
        jobs=graph['jobs'];self.assertEqual(len(jobs),4)
        self.assertEqual(graph['summary']['attempts'],3)
        self.assertEqual(graph['summary']['reported_attempts'],3)
        self.assertEqual(graph['summary']['total_tokens'],199)
        self.assertEqual(graph['summary']['checks_total'],1)
        self.assertEqual(graph['summary']['checks_passed'],1)
        by_id={j['id']:j for j in jobs}
        self.assertEqual(by_id[a]['checks'],[False]);self.assertFalse(by_id[a]['final'])
        self.assertTrue(by_id[b]['final']);self.assertEqual(by_id[b]['escalated_from'],a)
        self.assertTrue(by_id[b]['owner_recorded']);self.assertEqual(by_id[b]['adoption_status'],'applied')
        independent=next(j for j in jobs if j['stage']=='reviewer');self.assertEqual(independent['review_of'],b)
        self.assertIsNone(independent['checks']);self.assertFalse(independent['final'])
        self.assertFalse(by_id[pending]['model_call'])
        self.assertEqual(graph['routes'][0]['phase'],'accepted')
        self.assertNotIn('PRIVATE_',json.dumps(graph));self.assertNotIn(str(self.repo),json.dumps(graph))

    def test_unknown_review_receipt_and_missing_model_usage(self):
        from agentdesk.history import run_graph
        rid='3'*16;tid='4'*16;a='d'*32;self._new_graph_run(rid,tid)
        u=dict(input_tokens=12,output_tokens=1)
        put=self._graph_worktree(rid,tid,a,'review_required',usage=u)
        patch_sha='c'*64
        put('route.json',dict(route_id=a,status='running',stage='checking',expires_at=self.now+42,max_model_calls=2,reserved_model_calls=2,
                              attempts=[dict(job_id=a,patch_sha256=patch_sha,edit_usage=u,review_requested=True)]))
        graph=run_graph(Store(self.store.path),rid,self.storage,clock=lambda:self.now)
        self.assertEqual(graph['routes'][0]['phase'],'interrupted_unknown')
        self.assertEqual(graph['summary']['attempts'],2);self.assertEqual(graph['summary']['reported_attempts'],1)
        self.assertIsNone(graph['summary']['total_tokens']);self.assertEqual(graph['summary']['reported_tokens'],13)
        review=next(j for j in graph['jobs'] if j['stage']=='reviewer');self.assertEqual(review['status'],'interrupted_unknown')
        self.assertEqual(review['tokens'],{});self.assertIsNone(review['checks'])
        server_graph=run_graph(self.store,rid,self.storage,clock=lambda:self.now,active_route=('route',a))
        self.assertEqual(server_graph['routes'][0]['phase'],'checking')

    def test_code_run_graph_endpoint_requires_origin_and_uses_selected_storage(self):
        from agentdesk.server import AppServer
        import threading,urllib.request,urllib.error
        rid='5'*16;tid='6'*16;a='f'*32;self._new_graph_run(rid,tid)
        self._graph_worktree(rid,tid,a,'review_required',usage={'input_tokens':7,'output_tokens':1})
        server=AppServer(self.store,0);server.worktree_web.storage=self.storage
        self.addCleanup(server.server_close)
        worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start();self.addCleanup(server.shutdown)
        base='http://127.0.0.1:'+str(server.server_port);server.origins={base}
        def get(headers):
            return urllib.request.urlopen(urllib.request.Request(base+'/api/history/graph',data=json.dumps({'run_id':rid}).encode(),headers={'Content-Type':'application/json',**headers}),timeout=3)
        with self.assertRaises(urllib.error.HTTPError) as denied:get({})
        self.assertEqual(denied.exception.code,403)
        with get({'Origin':base,'X-AgentDesk-Token':server.token}) as resp:
            payload=json.load(resp);self.assertEqual(payload['jobs'][0]['id'],a);self.assertEqual(payload['summary']['total_tokens'],8)

    def test_approval_only_is_unknown_not_a_charged_attempt(self):
        from agentdesk.history import run_graph
        rid='7'*16;tid='8'*16;a='e'*32;b='9'*32
        self._new_graph_run(rid,tid)
        wa=self._graph_worktree(rid,tid,a,'released')
        wa('web-editor.approval.json',{'fingerprint':'PRIVATE_APPROVAL'})
        wb=self._graph_worktree(rid,tid,b,'review_required',usage={'input_tokens':2,'output_tokens':3})
        sha='e'*64
        wb('web-reviewer-'+sha+'.approval.json',{'fingerprint':'PRIVATE_APPROVAL'})
        wb('web-test-'+sha+'-python-unittest.approval.json',{'fingerprint':'PRIVATE_APPROVAL'})
        graph=run_graph(Store(self.store.path),rid,self.storage,clock=lambda:self.now)
        self.assertEqual(graph['summary']['attempts'],1)
        self.assertEqual(graph['summary']['unconfirmed_dispatches'],2)
        self.assertEqual(graph['summary']['reported_tokens'],5)
        self.assertIsNone(graph['summary']['total_tokens'])
        self.assertEqual(graph['summary']['checks_unknown'],1)
        unknown=[j for j in graph['jobs'] if j['unknown_dispatch']]
        self.assertEqual(len(unknown),2)
        self.assertTrue(all(j['status']=='interrupted_unknown' and not j['model_call'] for j in unknown))
        self.assertNotIn('PRIVATE_',json.dumps(graph))
