"""P0 cross-entry-point reliability, against temporary SQLite and fake providers."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from agentdesk import adaptive
from agentdesk.provider_execution import ProviderWorker
from agentdesk.provider_transport import binary_identity
from agentdesk.server import AppServer
from agentdesk.store import Store


class AdaptiveWebTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.db=Path(self.tmp.name)/'desk.sqlite'
        self.store=Store(self.db);self.pid=self.store.add_project('Example virtual')
        for path in ('agentdesk.adaptive.available','agentdesk.provider_execution.available'):
            mock=patch(path,return_value=True);mock.start();self.addCleanup(mock.stop)
        self.bind(self.store)
        self.app=None;self.thread=None;self.worker=None
        self.addCleanup(self.stop)
        self.start(self.store)
        self.payload=dict(project_id=self.pid,task=dict(title='Total',level='medium',brief='Compute 2+3',
                        required={'total':'integer'},expected={'total':5}),budget=2,request_id='fixture-one')

    def bind(self,store,version='fixture'):
        store.provider_execution.discovery=lambda p:dict(identity=binary_identity(sys.executable),version=version)

    def start(self,store):
        self.app=AppServer(store,0)
        self.app.worktree_web.storage=Path(self.tmp.name)/'worktrees'
        self.thread=threading.Thread(target=self.app.serve_forever,daemon=True);self.thread.start()
        self.base='http://127.0.0.1:'+str(self.app.server_port)

    def stop(self):
        if self.worker:self.worker.stop();self.worker=None
        if self.app:self.app.shutdown();self.app.server_close();self.thread.join(timeout=3);self.app=None

    def post(self,path,data,authorized=True):
        headers={'Content-Type':'application/json'}
        if authorized:headers.update({'Origin':self.base,'X-AgentDesk-Token':self.app.token})
        req=urllib.request.Request(self.base+path,json.dumps(data).encode(),headers=headers)
        with urllib.request.urlopen(req,timeout=8) as response:return json.load(response)

    def preview(self):return self.post('/api/adaptive/preview',self.payload)
    def confirm(self,p):return self.post('/api/adaptive/confirm',{'plan':p['plan'],'approval':p['approval']})
    def status(self,rid):return self.post('/api/adaptive/status',{'run_id':rid})

    def wait_state(self,rid,wanted):
        deadline=time.monotonic()+8
        while time.monotonic()<deadline:
            result=self.status(rid)
            if result['state']==wanted:return result
            time.sleep(.05)
        self.fail(f'Expected {wanted}, got {result["state"]}')

    def test_exact_confirmation_and_recovery_with_worker(self):
        preview=self.preview()
        self.assertEqual(preview['summary']['max_calls'],2)
        with self.store.connection() as c:self.assertEqual(c.execute('SELECT count(*) FROM provider_jobs').fetchone()[0],0)
        with self.assertRaises(urllib.error.HTTPError) as denied:self.post('/api/adaptive/confirm',{'plan':preview['plan'],'approval':preview['approval']},False)
        self.assertEqual(denied.exception.code,403)
        changed=json.loads(json.dumps(preview));changed['plan']['custom']['brief']='Changed'
        with self.assertRaises(urllib.error.HTTPError):self.confirm(changed)
        with ThreadPoolExecutor(max_workers=2) as pool:a,b=list(pool.map(self.confirm,[preview,preview]))
        rid=a['run_id'];self.assertEqual(b['run_id'],rid);self.assertEqual(a['remaining'],1)
        jid=a['attempts'][0]['job_id'];self.assertEqual(b['attempts'][0]['job_id'],jid)
        self.stop();reopened=Store(self.db);self.bind(reopened);self.start(reopened)
        calls=[]
        def runner(q,job,stop):
            calls.append(job['id']);prompt=json.loads(job['manifest'])['prompt']
            self.assertNotIn('expected',prompt)
            q.finish(job['id'],job['fence'],dict(draft='{"total":4}' if len(calls)==1 else '{"total":5}',
                usage={'input_tokens':100,'cached_input_tokens':80} if len(calls)==1 else {'input_tokens':90,'output_tokens':10}))
        self.worker=ProviderWorker(reopened.provider_execution,runner);self.worker.start()
        final=self.wait_state(rid,'awaiting_owner')
        self.assertEqual(calls,[jid,final['attempts'][1]['job_id']]);self.assertEqual(final['remaining'],0)
        self.assertEqual([x['validation']['state'] for x in final['attempts']],['failed','passed'])
        self.assertEqual(final['attempts'][1]['parent_id'],jid);self.assertEqual(final['reported_attempts'],1)
        self.assertIsNone(final['total_tokens']);self.assertEqual(final['reported_tokens'],200)
        self.assertFalse(final['attempts'][0]['adoptable']);self.assertTrue(final['attempts'][1]['adoptable'])
        new=final['attempts'][1];detail=self.post('/api/provider/'+new['job_id']+'/detail',{})
        with self.assertRaises(urllib.error.HTTPError):self.post('/api/provider/'+new['job_id']+'/adopt',dict(report='{"total":4}',review_note='Changed',verdict='',expected_attempt=detail['task_attempt'],approve_step=True))
        self.post('/api/provider/'+new['job_id']+'/adopt',dict(report=detail['draft'],review_note='Reviewed example',verdict='',expected_attempt=detail['task_attempt'],approve_step=True))
        self.assertEqual(self.status(rid)['state'],'accepted');self.assertEqual(self.confirm(preview)['run_id'],rid)
        graph=self.post('/api/history/graph',{'run_id':rid});self.assertEqual(graph['summary']['reported_tokens'],200)
        self.assertEqual(len(calls),2)

    def test_cancellation_and_unknown_never_dispatch_after_restart(self):
        a=self.confirm(self.preview());rid=a['run_id'];jid=a['attempts'][0]['job_id']
        self.assertEqual(self.post('/api/adaptive/cancel',{'run_id':rid})['state'],'cancelled')
        self.assertIsNone(self.store.provider_execution.claim())
        self.payload['request_id']='fixture-two'
        b=self.confirm(self.preview());rid2=b['run_id'];q=self.store.provider_execution
        claimed=q.claim();self.assertEqual(claimed['id'],b['attempts'][0]['job_id'])
        with self.store.connection(True) as conn:conn.execute('UPDATE provider_jobs SET lease_until=0 WHERE id=?',(claimed['id'],))
        self.stop();reopened=Store(self.db);self.bind(reopened);self.start(reopened)
        adaptive.tick(reopened)
        self.assertEqual(self.status(rid2)['state'],'interrupted_unknown');self.assertIsNone(reopened.provider_execution.claim())
        self.assertEqual(len(self.status(rid2)['attempts']),1);self.assertEqual(self.status(rid)['attempts'][0]['job_id'],jid)
        graph=self.post('/api/history/graph',{'run_id':rid2});self.assertEqual(graph['routes'][0]['phase'],'interrupted_unknown')
        self.assertEqual(graph['jobs'][0]['status'],'interrupted_unknown');self.assertIsNone(graph['summary']['total_tokens'])

    def test_provider_change_blocks_confirm_and_manual_bypass(self):
        p=self.preview();self.bind(self.store,'changed')
        with self.assertRaises(urllib.error.HTTPError):self.confirm(p)
        self.bind(self.store);status=self.confirm(p);task=status['attempts'][0]['task_id']
        with self.assertRaises(ValueError):self.store.transition(task,'start',expected_attempt=0)
        with self.assertRaises(ValueError):self.store.provider_execution.plan(task,'codex','specialist','new request',30,False)
        with self.assertRaises(ValueError):self.store.local_execution.plan(task,'specialist','new request',128,30)
        with self.assertRaises(ValueError):self.store.execution.plan(task,'specialist')
        with self.assertRaises(ValueError):self.store.provider_auto.preview(status['run_id'],2,30)
        self.assertEqual(self.status(status['run_id'])['remaining'],1)

    def test_both_invalid_stays_for_owner_decision(self):
        p=self.preview();r=self.confirm(p);rid=r['run_id']
        q=self.store.provider_execution
        for _ in range(2):
            adaptive.tick(self.store);j=q.claim();q.finish(j['id'],j['fence'],dict(draft='{}',usage={}))
        adaptive.tick(self.store);result=self.status(rid)
        self.assertEqual(result['state'],'awaiting_owner');self.assertEqual(result['owner_decision'],'reject_or_replan')
        self.assertTrue(all(not a['adoptable'] for a in result['attempts']))
        self.assertEqual(self.post('/api/adaptive/cancel',{'run_id':rid})['state'],'cancelled')
