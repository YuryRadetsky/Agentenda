import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from agentdesk.store import Store
from agentdesk.workspace import add_single,update_monitors,update_lifecycle_capture,set_project_monitor
from agentdesk.lifecycle import record,report,config_preview,ingest

class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve();self.project=self.root/'Project';self.project.mkdir();self.other=self.root/'Other';self.other.mkdir();self.store=Store(self.root/'desk.sqlite');add_single(self.store,str(self.project));self.pid=self.store.state()['projects'][0]['id'];update_monitors(self.store,True,True);self.start=time.time()+2
    def tearDown(self):self.tmp.cleanup()
    def enabled(self,p='claude'):update_lifecycle_capture(self.store,p,True)
    def payload(self,event,**kw):return {'hook_event_name':event,'session_id':'fixture-session','cwd':str(self.project),'prompt':'PRIVATE PROMPT','last_assistant_message':'PRIVATE RESPONSE','tool_input':{'command':'PRIVATE CMD'},'transcript_path':'/private/secret.jsonl',**kw}
    def emit(self,event,provider='claude',delta=0,**kw):
        with self.store.connection(True) as c:return record(c,provider,self.payload(event,**kw),clock=lambda:self.start+delta)
    def snapshot(self,delta=0):
        with self.store.connection() as c:return report(c,clock=lambda:self.start+delta)
    def test_opt_in_and_scope_and_no_payload_copy(self):
        self.assertFalse(self.emit('UserPromptSubmit'));self.enabled();self.assertFalse(self.emit('UserPromptSubmit',cwd=str(self.other)));self.assertTrue(self.emit('UserPromptSubmit'));self.assertTrue(self.emit('SubagentStart',agent_id='agent-abcdef01',agent_type='designer'))
        r=self.snapshot();self.assertEqual(len(r['observations']),2);self.assertEqual({a['state'] for a in r['observations']},{'open'});self.assertNotIn('PRIVATE',str(r));self.assertNotIn('secret.jsonl',str(r));self.assertNotIn(str(self.project),str(r))
        with self.store.connection() as c:self.assertNotIn('PRIVATE',str([dict(x) for x in c.execute('SELECT * FROM lifecycle_observations')]))
    def test_root_stop_does_not_invent_child_completion(self):
        self.enabled();self.emit('UserPromptSubmit');self.emit('SubagentStart',agent_id='agent-abcdef01',agent_type='designer',delta=1);self.emit('Stop',delta=2);r=self.snapshot(2)
        state={a['agent_id']:a['state'] for a in r['observations']};self.assertEqual(state,{'':'returned','abcdef01':'open'})
        self.emit('SubagentStop',delta=3,agent_id='agent-abcdef01',agent_type='designer');self.assertEqual({a['agent_id']:a['state'] for a in self.snapshot(3)['observations']}['abcdef01'],'returned')
    def test_stale_interrupt_and_permission(self):
        self.enabled();self.emit('UserPromptSubmit');self.emit('Notification',notification_type='permission_prompt',delta=1);self.assertEqual(self.snapshot(2)['observations'][0]['state'],'waiting');self.assertEqual(self.snapshot(700)['observations'][0]['state'],'stale');self.emit('SubagentStart',agent_id='abcdef01',delta=710);self.emit('Interrupt',delta=711);self.assertEqual({a['agent_id']:a['state'] for a in self.snapshot(711)['observations']}['abcdef01'],'uncertain')
    def test_provider_and_excluded_project(self):
        self.enabled('codex');self.assertTrue(self.emit('SubagentStart','codex',agent_id='thread-abc',agent_type='reviewer'));self.assertFalse(self.emit('SubagentStart','claude',agent_id='agent-abc'));set_project_monitor(self.store,self.pid,False);self.assertFalse(self.emit('Stop','codex'));self.assertEqual(self.snapshot()['observations'],[])
    def test_disable_hides_without_deleting_history(self):
        self.enabled();self.emit('UserPromptSubmit');update_lifecycle_capture(self.store,'claude',False);self.assertEqual(self.snapshot()['observations'],[])
        with self.store.connection() as c:self.assertEqual(c.execute('SELECT count(*) FROM lifecycle_observations').fetchone()[0],1)
    def test_hook_cli_emits_only_empty_json(self):
        self.enabled();p=self.payload('SubagentStart',agent_id='agent-abcdef01',agent_type='tester');r=subprocess.run([sys.executable,'-m','agentdesk.observe_hook','--db',str(self.store.path),'--provider','claude'],input=json.dumps(p),text=True,capture_output=True,timeout=5);self.assertEqual(r.returncode,0);self.assertEqual(r.stdout.strip(),'{}');self.assertEqual(r.stderr,'');self.assertEqual(self.snapshot()['observations'][0]['role'],'tester')
        for provider in ('claude','codex'):
            preview=config_preview(self.store.path,provider);self.assertFalse(preview['installed']);self.assertIn('SubagentStart',preview['config']['hooks']);self.assertIn('SubagentStop',preview['config']['hooks']);self.assertNotIn('bypass',str(preview));command=preview['config']['hooks']['SessionStart'][0]['hooks'][0]['command'];self.assertIn('agentdesk.observe_hook',command)
            # Providers run the hook from their own directory, without an installed package.
            with tempfile.TemporaryDirectory() as elsewhere:r=subprocess.run(command,shell=True,cwd=elsewhere,input='{}',text=True,capture_output=True,timeout=5)
            self.assertEqual((r.returncode,r.stdout.strip(),r.stderr),(0,'{}',''))
    def test_session_compaction_does_not_reset_work(self):
        self.enabled();self.emit('UserPromptSubmit');self.assertFalse(self.emit('SessionStart',source='compact',delta=1));self.assertEqual(self.snapshot(1)['observations'][0]['state'],'open')
