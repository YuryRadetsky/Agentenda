import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentdesk.adaptive import preview, execute, fingerprint, LIGHT, STRONG
from agentdesk.provider_transport import binary_identity
from agentdesk.store import Store


class AdaptiveTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store=Store(Path(tmp.name)/'test.db')
        self.pid=self.store.add_project('Adaptive')
        self.store.provider_execution.discovery=lambda p:dict(identity=binary_identity(sys.executable),version='fixture')
        for path in ('agentdesk.adaptive.available','agentdesk.provider_execution.available'):
            mock=patch(path,return_value=True)
            mock.start()
            self.addCleanup(mock.stop)

    def simulate(self,budget=4,valid=False):
        calls=[]
        def runner(q,job,stop):
            calls.append(job['model'])
            answer='{"ok":2,"tokens":160,"failed":2}' if valid or job['model']==STRONG else '{}'
            q.finish(job['id'],job['fence'],dict(draft=answer,usage={'input_tokens':42}))
        plan=preview(self.pid,budget)
        execute(self.store,plan,fingerprint(plan),runner)
        return calls

    def test_failed_checks(self):
        self.assertEqual(self.simulate(),[LIGHT,LIGHT,STRONG,STRONG])

    def test_valid(self):
        self.assertEqual(self.simulate(valid=True),[LIGHT,LIGHT,STRONG])

    def test_budget(self):
        self.assertEqual(self.simulate(3),[LIGHT,LIGHT,STRONG])

    def test_failed_transport(self):
        calls=[]
        def fail(q,j,stop):
            calls.append(j['id'])
            q.finish(j['id'],j['fence'],None,'transport failed')
        p=preview(self.pid,4)
        self.assertRaises(ValueError,execute,self.store,p,fingerprint(p),fail)
        self.assertEqual(len(calls),1)

    def test_custom_check_and_handoff(self):
        from agentdesk.adaptive import custom_plan
        import json
        p=custom_plan(self.pid,dict(title='Total',level='medium',brief='Compute 2+3',
                                    required={'total':'integer'},expected={'total':5}),2)
        calls=[]
        def runner(q,job,stop):
            calls.append(job['model'])
            prompt=json.loads(job['manifest'])['prompt']
            self.assertNotIn('expected',prompt)
            if len(calls)==2:self.assertIn('recheck_fields',prompt)
            q.finish(job['id'],job['fence'],dict(draft='{"total":5}' if len(calls)==2 else '{"total":true}',usage={}))
        execute(self.store,p,fingerprint(p),runner)
        self.assertEqual(calls,[LIGHT,STRONG])

    def test_validator_rejects_ambiguous_or_mistyped_json(self):
        from agentdesk.adaptive import validate_result
        def check(expected,answer,kind='array'):
            return validate_result({'benchmark':'structured','required':{'n':kind},'expected':{'n':expected}},answer)
        self.assertEqual(check([1],'{"n":[1]}'),[True])
        self.assertEqual(check([{'a':1,'b':2}],'{"n":[{"b":2,"a":1}]}'),[True])
        self.assertEqual(check([1],'{"n":[true]}'),[False])
        self.assertEqual(check([{'a':0}],'{"n":[{"a":false}]}'),[False])
        self.assertEqual(check([1],'{"n":[0],"n":[1]}'),[False])
        self.assertEqual(check([{'a':1}],'{"n":[{"a":0,"a":1}]}'),[False])
        self.assertEqual(validate_result({'benchmark':'structured','required':{'n':'array'},'expected':{}},'{"n":[NaN]}'),[False])
        self.assertEqual(validate_result({'benchmark':'structured','required':{'n':'array'},'expected':{}},'{"n":[1e999]}'),[False])
        self.assertEqual(check([10],'{"n":[10.0]}'),[True])
        self.assertEqual(check([1,2],'{"n":[1]}'),[False])

    def test_web_confirmation_survives_a_busy_reservation(self):
        from agentdesk.adaptive import confirm_web, web_preview, tick, route_status
        from agentdesk.store import DatabaseBusy
        task=dict(title='Total',level='simple',brief='Compute 2+3',required={'total':'integer'},expected={'total':5})
        reviewed=web_preview(self.store,self.pid,task,1,'busy-fixture')
        with patch('agentdesk.adaptive._advance_in',side_effect=DatabaseBusy('busy')):
            route=confirm_web(self.store,reviewed['plan'],reviewed['approval'])
        self.assertEqual(route['attempts'],[])
        tick(self.store)
        self.assertEqual(len(route_status(self.store,route['run_id'])['attempts']),1)

    def test_busy_database_does_not_stop_an_approved_route(self):
        import sqlite3
        from agentdesk.adaptive import _register, advance
        from agentdesk.store import DatabaseBusy
        plan=preview(self.pid,3)
        rid,_=_register(self.store,plan,fingerprint(plan))
        with patch('agentdesk.store.BUSY_TIMEOUT',.05):
            writer=sqlite3.connect(self.store.path)
            self.addCleanup(writer.close)
            writer.execute('BEGIN IMMEDIATE')
            self.assertRaises(DatabaseBusy,advance,self.store,rid)
            writer.rollback()
        self.assertIsNotNone(advance(self.store,rid))

    def test_repeated_confirmation_never_dispatches_again(self):
        p=preview(self.pid,3)
        calls=[]
        def runner(q,j,stop):
            calls.append(j['id'])
            q.finish(j['id'],j['fence'],dict(draft='{}',usage={}))
        rid=execute(self.store,p,fingerprint(p),runner)
        self.assertEqual(execute(Store(self.store.path),p,fingerprint(p),runner),rid)
        self.assertEqual(len(calls),3)

    def test_restart_after_reservation_reuses_queued_job(self):
        from agentdesk.adaptive import route_status, custom_plan
        p=custom_plan(self.pid,dict(title='Total',level='simple',brief='Compute 2+3',
                                    required={'total':'integer'},expected={'total':5}),1)
        with patch.object(self.store.provider_execution,'claim',side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                execute(self.store,p,fingerprint(p),lambda *args: self.fail('unexpected call'))
        with self.store.connection() as conn:
            rid=conn.execute('SELECT run_id FROM adaptive_routes').fetchone()[0]
        first=route_status(self.store,rid)['attempts'][0]['job_id']
        reopened=Store(self.store.path)
        reopened.provider_execution.discovery=self.store.provider_execution.discovery
        calls=[]
        def runner(q,j,stop):
            calls.append(j['id'])
            q.finish(j['id'],j['fence'],dict(draft='{"total":5}',usage={'input_tokens':22,'output_tokens':7}))
        self.assertEqual(execute(reopened,p,fingerprint(p),runner,resume=True),rid)
        self.assertEqual(calls,[first])
        status=route_status(reopened,rid)
        self.assertEqual(status['state'],'awaiting_owner')
        self.assertEqual(status['remaining'],0)
        self.assertEqual(len(status['attempts']),1)

    def test_unknown_attempt_is_not_replayed_after_restart(self):
        from agentdesk.adaptive import route_status
        p=preview(self.pid,4)
        def interrupted(q,j,stop):raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):execute(self.store,p,fingerprint(p),interrupted)
        with self.store.connection() as conn:
            rid=conn.execute('SELECT run_id FROM adaptive_routes').fetchone()[0]
        reopened=Store(self.store.path)
        reopened.provider_execution.discovery=self.store.provider_execution.discovery
        self.assertEqual(execute(reopened,p,fingerprint(p),lambda *args:self.fail('replayed request'),resume=True),rid)
        with reopened.connection(True) as conn:
            conn.execute('UPDATE provider_jobs SET lease_until=0 WHERE run_id=?',(rid,))
        self.assertEqual(route_status(reopened,rid)['state'],'interrupted_unknown')
        self.assertEqual(execute(reopened,p,fingerprint(p),lambda *args:self.fail('replayed expired request'),resume=True),rid)
        self.assertEqual(len(route_status(reopened,rid)['attempts']),1)

    def test_graph_keeps_both_attempts_and_usage_after_adoption_and_later_runs(self):
        from agentdesk.adaptive import custom_plan
        from agentdesk.history import run_graph
        p=custom_plan(self.pid,dict(title='Total',level='medium',brief='Compute 2+3',
                                    required={'total':'integer'},expected={'total':5}),2)
        called=[]
        def runner(q,j,stop):
            called.append(j['id'])
            q.finish(j['id'],j['fence'],dict(draft='{"total":5}' if len(called)>1 else '{"total":4}',
                                              usage={'input_tokens':100,'cached_input_tokens':80,'output_tokens':10}))
        rid=execute(self.store,p,fingerprint(p),runner)
        q=self.store.provider_execution
        self.assertTrue(q.detail(called[0])['adoption_blocked'])
        self.assertFalse(q.detail(called[1])['adoption_blocked'])
        q.adopt(called[1],'{"total":5}','Reviewed', '', 0, approve_step=True)
        # Insert newer work through the actual queue API: the old graph is not
        # subject to the 50-job Live window, nor to the 300-event History limit.
        for i in range(52):
            newer=custom_plan(self.pid,dict(title='Later',level='simple',brief='Compute 2+3',
                                           required={'total':'integer'},expected={'total':5}),1)
            newer['request_id']=f'later-{i}'
            execute(self.store,newer,fingerprint(newer),runner)
        reopened=Store(self.store.path)
        graph=run_graph(reopened,rid)
        self.assertEqual(len(graph['jobs']),2)
        self.assertEqual(graph['summary']['total_tokens'],220)
        self.assertEqual(graph['summary']['reported_attempts'],2)
        self.assertEqual(graph['summary']['checks_passed'],1)
        self.assertEqual(graph['summary']['checks_total'],1)
        self.assertFalse(graph['jobs'][0]['final'])
        self.assertTrue(graph['jobs'][1]['final'])
        self.assertTrue(graph['jobs'][1]['adopted'])
        self.assertEqual(graph['jobs'][1]['escalated_from'],called[0])
        with reopened.connection(True) as conn:
            conn.execute("UPDATE provider_jobs SET usage='{}' WHERE id=?",(called[0],))
        partial=run_graph(reopened,rid)['summary']
        self.assertIsNone(partial['total_tokens'])
        self.assertEqual(partial['reported_tokens'],110)
        self.assertEqual(partial['reported_attempts'],1)

    def test_concurrent_confirmation_creates_at_most_one_route(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier, Lock
        p=preview(self.pid,3)
        barrier=Barrier(2)
        calls=[]
        lock=Lock()
        def discovery(provider):
            barrier.wait(timeout=5)
            return dict(identity=binary_identity(sys.executable),version='fixture')
        self.store.provider_execution.discovery=discovery
        def runner(q,j,stop):
            with lock:calls.append(j['id'])
            q.finish(j['id'],j['fence'],dict(draft='{}',usage={}))
        with ThreadPoolExecutor(max_workers=2) as pool:
            a,b=[pool.submit(execute,self.store,p,fingerprint(p),runner) for _ in range(2)]
            self.assertEqual(a.result(timeout=10),b.result(timeout=10))
        self.assertEqual(len(set(calls)),3)
        self.assertEqual(len(calls),3)
        with self.store.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM adaptive_routes').fetchone()[0],1)

    def test_cancel_between_attempts_blocks_new_requests(self):
        from agentdesk.adaptive import cancel_route
        p=preview(self.pid,4)
        def stopped(q,j,stop):
            q.finish(j['id'],j['fence'],dict(draft='{}',usage={}))
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):execute(self.store,p,fingerprint(p),stopped)
        with self.store.connection() as conn:
            rid=conn.execute('SELECT run_id FROM adaptive_routes').fetchone()[0]
        state=cancel_route(self.store,rid)
        self.assertEqual(state['state'],'cancelled')
        self.assertEqual(state['remaining'],3)
        self.assertEqual(execute(self.store,p,fingerprint(p),lambda *args:self.fail('request after cancel'),resume=True),rid)
        self.assertEqual(len(cancel_route(self.store,rid)['attempts']),1)

    def test_model_success_is_not_owner_acceptance_while_route_active_or_cancelled(self):
        from agentdesk.adaptive import cancel_route, custom_plan
        p=custom_plan(self.pid,dict(title='Total',level='simple',brief='Compute 2+3',
                                    required={'total':'integer'},expected={'total':5}),1)
        called=[]
        def stopped(q,j,stop):
            called.append(j['id'])
            q.finish(j['id'],j['fence'],dict(draft='{"total":5}',usage={}))
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):execute(self.store,p,fingerprint(p),stopped)
        q=self.store.provider_execution
        self.assertTrue(q.detail(called[0])['adoption_blocked'])
        with self.store.connection() as conn:
            rid=conn.execute('SELECT run_id FROM adaptive_routes').fetchone()[0]
        cancel_route(self.store,rid)
        self.assertTrue(q.detail(called[0])['adoption_blocked'])
        with self.assertRaises(ValueError):
            q.adopt(called[0],'{"total":5}','Reviewed','',0,approve_step=True)
