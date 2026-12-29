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
