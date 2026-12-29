from __future__ import annotations
import concurrent.futures
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.request import build_opener, ProxyHandler, Request
from urllib.error import HTTPError
from agentdesk.execution import Execution, LEASE_SECONDS, Simulator
from agentdesk.store import Store
from agentdesk.server import AppServer
from test_agentdesk import fixture
from agentdesk.registry import inventory
from agentdesk.workflow import import_flow

class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        root=Path(self.tmp.name).resolve()
        team,projects,flow=fixture(root)
        self.store=Store(root/"test.db")
        definitions,projects,_=inventory(team,projects)
        self.store.import_inventory(definitions,projects,import_flow(flow))
        real=self.store.state()["projects"][0]["id"]
        self.real=self.store.start_run(real,"app-release","Real folder")
        self.rid=self.store.start_run(self.store.add_project("Synthetic"),"app-release","Simulation")
        self.t=1000.0
        self.q=Execution(self.store,lambda:self.t)
    def tearDown(self):self.tmp.cleanup()
    def task(self,key,run=None):
        return next(t for r in self.store.state()["runs"] if r["id"]==(run or self.rid) for t in r["tasks"] if t["step_key"]==key)
    def plan(self,key="1",scenario="success",run=None):
        t=self.task(key,run)
        return self.q.plan(t["id"],t["spec"]["roles"][0],scenario)
    def job(self,j):
        return next(x for x in self.store.state()["execution_jobs"] if x["id"]==j)
    def test_explicit_approval_and_no_task_completion(self):
        j=self.plan()
        self.assertIsNone(self.q.claim())
        self.assertEqual(self.q.action(j["id"],"approve")["status"],"queued")
        claim=self.q.claim()
        self.assertEqual(claim["attempt"],1)
        self.assertTrue(self.q.finish(claim["id"],claim["fence"],True))
        self.assertEqual(self.job(j["id"])["status"],"succeeded")
        self.assertNotIn("fence",self.job(j["id"]))
        self.assertEqual(self.task("1")["status"],"pending")
        self.assertEqual(self.task("1")["attempt"],0)
        self.assertFalse(self.task("3")["ready"])
    def test_blocked_real_and_wrong_role(self):
        with self.assertRaises(ValueError):self.plan(run=self.real)
        with self.assertRaises(ValueError):self.plan("4")
        with self.assertRaises(ValueError):self.q.plan(self.task("1")["id"],"owner")
        j=self.plan()
        with self.assertRaises(ValueError):self.plan()
        self.q.action(j["id"],"cancel")
        self.plan()
    def test_cancel_fences_stale_result(self):
        j=self.plan();self.q.action(j["id"],"approve");claim=self.q.claim()
        self.q.action(j["id"],"cancel")
        self.assertFalse(self.q.finish(j["id"],claim["fence"],True))
        self.assertEqual(self.job(j["id"])["status"],"cancelled")
    def test_manual_transition_invalidates_plan(self):
        j=self.plan();self.q.action(j["id"],"approve");claim=self.q.claim()
        self.store.transition(self.task("1")["id"],"start")
        self.assertEqual(self.job(j["id"])["status"],"cancelled")
        self.assertFalse(self.q.finish(j["id"],claim["fence"],True))
    def test_failure_retry_is_bounded(self):
        j=self.plan(scenario="fail_once");self.q.action(j["id"],"approve")
        a=self.q.claim();self.q.finish(a["id"],a["fence"],False)
        self.assertEqual(self.job(j["id"])["status"],"queued")
        self.assertIsNone(self.q.claim())
        self.t+=1
        b=self.q.claim();self.assertEqual(b["attempt"],2)
        self.assertFalse(self.q.finish(a["id"],a["fence"],True))
        self.q.finish(b["id"],b["fence"],False)
        self.assertEqual(self.job(j["id"])["status"],"failed")
        self.t+=1;self.assertIsNone(self.q.claim())
    def test_restart_expiry_reclaim_and_fence(self):
        j=self.plan();self.q.action(j["id"],"approve");a=self.q.claim()
        self.t+=LEASE_SECONDS+1
        restarted=Execution(Store(self.store.path),lambda:self.t)
        self.assertFalse(restarted.finish(a["id"],a["fence"],True))
        self.assertIsNone(restarted.claim())
        self.t+=1
        b=restarted.claim()
        self.assertEqual(b["attempt"],2)
        self.assertNotEqual(a["fence"],b["fence"])
        self.assertFalse(restarted.finish(a["id"],a["fence"],True))
        self.assertTrue(restarted.finish(b["id"],b["fence"],True))
    def test_concurrent_claim_limit(self):
        j1=self.plan("1");j2=self.plan("2")
        other=self.store.start_run(self.store.add_project("Demo2"),"app-release","Other")
        j3=self.plan(run=other)
        for j in (j1,j2,j3):self.q.action(j["id"],"approve")
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            claims=[r for r in pool.map(lambda _:self.q.claim(),range(8)) if r]
        self.assertEqual(len(claims),2)
        self.assertEqual(len({j["id"] for j in claims}),2)
        self.q.finish(claims[0]["id"],claims[0]["fence"],True)
        self.assertIsNotNone(self.q.claim())
    def test_live_timeout_recovery(self):
        q=self.store.execution
        t=self.task("1")
        job=q.plan(t["id"],t["spec"]["roles"][0],"timeout_once")
        q.action(job["id"],"approve")
        engine=Simulator(q);engine.start()
        try:
            deadline=time.monotonic()+12
            while time.monotonic()<deadline:
                j=self.job(job["id"])
                if j["status"]=="succeeded":break
                time.sleep(.2)
            self.assertEqual(j["status"],"succeeded")
            self.assertEqual(j["attempt"],2)
            self.assertTrue(any("Lease expired" in e["detail"].get("note","") for e in self.store.state()["events"]))
        finally:engine.stop()
    def test_concurrent_duplicate_approval_and_run_cap(self):
        j=self.plan()
        def approve(_):
            try:self.q.action(j["id"],"approve");return 1
            except ValueError:return 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(approve,range(8))),1)
        self.q.action(j["id"],"cancel")
        for _ in range(29):
            n=self.plan();self.q.action(n["id"],"cancel")
        with self.assertRaises(ValueError):self.plan()
    def test_http_real_worker_retry(self):
        app=AppServer(self.store,0)
        thread=threading.Thread(target=app.serve_forever,daemon=True);thread.start()
        app.simulator.start()
        origin=f"http://127.0.0.1:{app.server_address[1]}"
        opener=build_opener(ProxyHandler({}))
        def call(path,body=None,token=app.token):
            h={"X-AgentDesk-Token":token} if body is None else {"Content-Type":"application/json","Origin":origin,"X-AgentDesk-Token":token}
            with opener.open(Request(origin+path,data=None if body is None else json.dumps(body).encode(),headers=h),timeout=10) as r:return json.load(r)
        try:
            t=self.task("1");path=f'/api/tasks/{t["id"]}/execution/plan'
            body={"role":t["spec"]["roles"][0],"scenario":"fail_once"}
            with self.assertRaises(HTTPError) as err:call(path,body,"bad")
            self.assertEqual(err.exception.code,403)
            j=call(path,body);self.assertEqual(j["status"],"planned")
            call(f'/api/execution/{j["id"]}/action',{"action":"approve"})
            deadline=time.monotonic()+10
            while time.monotonic()<deadline:
                job=self.job(j["id"])
                if job["status"]=="succeeded":break
                time.sleep(.2)
            self.assertEqual(job["status"],"succeeded")
            self.assertEqual(job["attempt"],2)
            self.assertTrue(any(e["action"]=="execution_retry" and e["actor"]=="simulator" for e in call("/api/state")["events"]))
        finally:
            app.simulator.stop();app.shutdown();app.server_close();thread.join()
