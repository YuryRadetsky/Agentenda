from __future__ import annotations
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from agentdesk.store import Store
from agentdesk.doctor import config_paths,inspect_sources
from agentdesk.local_planner import LocalPlanner
from test_agentdesk import fixture

def spec(name="accessibility-specialist"):
    return {"name":name,"description":"Synthetic role","instructions":"Review accessibility and report recommendations","expected_result":"Findings"}
class DynamicTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name).resolve()
        team,projects,flow=fixture(self.root);claude=self.root/"claude";claude.mkdir()
        for p in team.glob("*.md"):(claude/p.name).symlink_to(p)
        codex=self.root/"codex";codex.mkdir()
        config=config_paths(team,projects,flow,claude,codex)
        b=inspect_sources(config);self.s=Store(self.root/"desk.sqlite3")
        self.s.import_inventory(b["definitions"],b["projects"],b["workflow"],config)
        pid=self.s.state()["projects"][0]["id"];self.rid=self.s.start_run(pid,"app-release","Synthetic")
    def tearDown(self):self.temp.cleanup()
    def task(self,key):return next(t for r in self.s.state()["runs"] if r["id"]==self.rid for t in r["tasks"] if t["step_key"]==key)
    def role(self,ident):return next(a for a in self.s.state()["dynamic_agents"] if a["id"]==ident)
    def propose(self,name="accessibility-specialist",caps=None,budget=1000,parent_id=None,parent_role="market-researcher",key="1"):
        return self.s.propose_dynamic(self.task(key)["id"],parent_role,spec(name),caps or ["read_context","propose_result"],budget,parent_id)
    def test_owner_gate_and_result_handoff(self):
        p=self.propose();ident=p["id"]
        self.assertEqual(p["status"],"proposed")
        self.assertEqual(self.task("1")["status"],"pending")
        with self.assertRaises(ValueError):self.s.dynamic_action(ident,"complete","Not approved")
        self.s.dynamic_action(ident,"approve")
        self.assertEqual(self.role(ident)["status"],"approved")
        self.s.dynamic_action(ident,"complete","Fixture review found missing label")
        h=self.s.prepare_handoff(self.task("1")["id"],"claude","market-researcher")
        self.assertEqual(h["manifest"]["temporary_specialist_results_unverified"][0]["reported_result"],"Fixture review found missing label")
        self.assertIn("непроверенные данные",h["prompt"])
        self.assertFalse(h["manifest"]["permissions"]["execution"])
    def test_child_cannot_expand_depth_caps_budget(self):
        p=self.propose(caps=["read_context","propose_child"],budget=1000)
        self.s.dynamic_action(p["id"],"approve")
        with self.assertRaisesRegex(ValueError,"expand"):
            self.propose("review-helper",["read_context","propose_result"],300,p["id"],p["name"])
        c=self.propose("review-helper",["read_context","propose_child"],700,p["id"],p["name"])
        self.s.dynamic_action(c["id"],"approve")
        with self.assertRaisesRegex(ValueError,"depth"):
            self.propose("nested-review",["read_context"],100,c["id"],c["name"])
        with self.assertRaisesRegex(ValueError,"allocation"):
            self.propose("extra-helper",["read_context"],400,p["id"],p["name"])
        self.s.dynamic_action(p["id"],"retire","Task changed")
        self.assertEqual(self.role(c["id"])["status"],"retired")
    def test_blocked_task_wrong_role_and_invalid_caps(self):
        with self.assertRaises(ValueError):self.propose(key="3")
        with self.assertRaises(ValueError):self.propose(parent_role="designer")
        with self.assertRaises(ValueError):self.propose(caps=["shell"])
        with self.assertRaises(ValueError):self.propose(budget=2001)
        with self.assertRaises(ValueError):self.propose(name="engineer")
    def test_run_budget_count_and_rejection_no_bypass(self):
        for i in range(3):
            p=self.propose(f"helper-{i}",budget=2000)
            self.s.dynamic_action(p["id"],"reject","No need")
        with self.assertRaisesRegex(ValueError,"budget"):
            self.propose("another-helper",budget=1)
    def test_close_retires_profiles_and_retry_epoch(self):
        p=self.propose();self.s.dynamic_action(p["id"],"approve")
        task=self.task("1")["id"];self.s.transition(task,"start")
        self.assertEqual(self.role(p["id"])["epoch"],1)
        self.s.transition(task,"fail","Fixture failed")
        self.assertEqual(self.role(p["id"])["status"],"retired")
        self.s.transition(task,"retry")
        with self.assertRaisesRegex(ValueError,"attempt changed"):
            self.s.propose_dynamic(task,"market-researcher",spec("late-planner"),["read_context"],300,expected_epoch=1)
        p2=self.propose("new-attempt-helper")
        self.assertEqual(self.role(p2["id"])["epoch"],2)
    def test_model_proposal_never_grants_fields(self):
        with patch.object(LocalPlanner,"propose",return_value=(spec("local-helper"),{"model":"local-test"})):
            p=self.s.suggest_dynamic(self.task("1")["id"],"market-researcher","Fixture need",["read_context"],500)
        row=self.role(p["id"]);self.assertEqual(row["status"],"proposed");self.assertEqual(row["origin"],"local_planner");self.assertEqual(row["caps"],["read_context"])
        with patch.object(LocalPlanner,"propose",return_value=(dict(spec("bad-helper"),permissions=["shell"]),{})):
            with self.assertRaises(ValueError):self.s.suggest_dynamic(self.task("1")["id"],"market-researcher","Fixture need",["read_context"],500)
    def test_credential_and_invalid_model_response_blocked(self):
        with patch.object(LocalPlanner,"request",side_effect=[
          {"models":[{"name":"mimo-v2.6:9b","digest":"fixture","size":2_000_000_000,"remote_host":"unsafe"}]}]):
            with self.assertRaises(ValueError):LocalPlanner().propose("Fixture need",[])
        with patch.object(LocalPlanner,"request",side_effect=[
          {"models":[{"name":"mimo-v2.6:9b","digest":"fixture","size":2_000_000_000}]},{},
          {"message":{"content":json.dumps(dict(spec(),budget=999999))}}]):
            with self.assertRaises(ValueError):LocalPlanner().propose("Fixture need",[])
        with self.assertRaises(ValueError):self.s.suggest_dynamic(self.task("1")["id"],"market-researcher","sk-"+"a"*32,["read_context"],300)
    def test_http_owner_gate_and_no_execution(self):
        from agentdesk.server import AppServer
        from urllib.request import build_opener,ProxyHandler,Request
        app=AppServer(self.s,0);thread=threading.Thread(target=app.serve_forever,daemon=True);thread.start()
        origin=f"http://127.0.0.1:{app.server_address[1]}";opener=build_opener(ProxyHandler({}))
        def post(path,data):
            req=Request(origin+path,data=json.dumps(data).encode(),headers={"Content-Type":"application/json","Origin":origin,"X-AgentDesk-Token":app.token})
            return json.load(opener.open(req,timeout=10))
        try:
            path=f"/api/tasks/{self.task('1')['id']}/dynamic/propose"
            p=post(path,{"parent_role":"market-researcher","spec":spec(),"caps":["read_context"],"budget":1000})
            self.assertEqual(p["status"],"proposed")
            self.assertEqual(post("/api/dynamic/"+p["id"]+"/action",{"action":"approve"})["status"],"approved")
            self.assertEqual(self.task("1")["status"],"pending")
        finally:app.shutdown();app.server_close();thread.join()
