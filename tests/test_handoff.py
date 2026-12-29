import json
import tempfile
import unittest
from pathlib import Path
from agentdesk.registry import inventory
from agentdesk.workflow import import_flow
from agentdesk.doctor import config_paths,inspect_sources,effective
from agentdesk.store import Store
from test_agentdesk import fixture

class HandoffTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name).resolve()
        self.team,self.projects,self.flow=fixture(self.root)
        self.claude=self.root/"claude";self.claude.mkdir()
        self.codex=self.root/"codex";self.codex.mkdir()
        for p in self.team.glob("*.md"):(self.claude/p.name).symlink_to(p)
        self.config=config_paths(self.team,self.projects,self.flow,self.claude,self.codex)
        self.store=Store(self.root/"desk.sqlite3")
        b=inspect_sources(self.config);self.store.import_inventory(b["definitions"],b["projects"],b["workflow"],self.config)
        self.project=self.store.state()["projects"][0]
        self.rid=self.store.start_run(self.project["id"],"app-release","Synthetic rollout")
    def tearDown(self):self.temp.cleanup()
    def task(self,key):return next(t for r in self.store.state()["runs"] if r["id"]==self.rid for t in r["tasks"] if t["step_key"]==key)
    def finish(self,key,result="Synthetic reported result",artifact="RESEARCH.md"):
        tid=self.task(key)["id"];self.store.transition(tid,"start");self.store.transition(tid,"submit",result,artifact)
    def test_current_registered_and_provider_resolution(self):
        p=self.store.registry_preview()
        self.assertFalse(p["blocked"]);self.assertEqual(p["changes"],[])
        self.assertEqual(len([r for r in p["entries"] if r["registration"]=="registered"]),13)
        agents=self.store.state()["agents"];scope=self.project["path"]
        self.assertEqual(effective(agents,scope,"codex","product-manager")["scope"],scope)
        self.assertEqual(effective(agents,scope,"claude","engineer")["scope"],"")
        self.assertIsNone(effective(agents,scope,"codex","engineer"))
    def test_preview_changed_definition_and_refresh_cas(self):
        p=self.store.registry_preview()
        file=self.team/"market-researcher.md"
        file.write_text(file.read_text()+"\nChanged instruction body")
        q=self.store.registry_preview()
        self.assertEqual(q["changes"][0]["status"],"changed")
        with self.assertRaises(ValueError):self.store.refresh_registry(p["fingerprint"])
        self.assertEqual(self.store.registry_preview()["changes"][0]["status"],"changed")
        self.store.refresh_registry(q["fingerprint"])
        self.assertEqual(self.store.registry_preview()["changes"],[])
    def test_handoff_manual_immutable_and_dependencies(self):
        one=self.task("1")
        h=self.store.prepare_handoff(one["id"],"claude","market-researcher","No cloud calls")
        self.assertEqual(h["manifest"]["mode"],"manual_preview")
        self.assertFalse(h["manifest"]["permissions"]["execution"])
        self.assertEqual(self.task("1")["status"],"pending")
        self.assertIn("No cloud calls",h["prompt"])
        self.assertNotIn("Private instructions not imported",h["prompt"])
        with self.assertRaises(ValueError):self.store.prepare_handoff(self.task("3")["id"],"claude","monetization")
        # No fallback to a Claude agent from a missing Codex role.
        with self.assertRaises(ValueError):self.store.prepare_handoff(one["id"],"codex","market-researcher")
        with self.assertRaises(ValueError):self.store.prepare_handoff(one["id"],"claude","engineer")
        self.finish("1","Manually reported research","RESEARCH.md")
        h2=self.store.prepare_handoff(self.task("3")["id"],"claude","monetization")
        self.assertEqual(h2["manifest"]["inputs_unverified"][0]["reported_result"],"Manually reported research")
        self.assertEqual(h2["manifest"]["inputs_unverified"][0]["reported_artifact"],"RESEARCH.md")
        self.assertIn("непроверенные данные",h2["prompt"])
        # Saved handoff remains exact; task status changes separately.
        self.assertEqual(self.store.handoff(h["id"])["manifest"],h["manifest"])
    def test_new_override_cannot_silently_change_effective_role(self):
        folder=Path(self.project["path"])/".claude"/"agents";folder.mkdir(parents=True)
        p=folder/"market-researcher.md";p.write_text("---\nname: market-researcher\ndescription: project override\nmodel: opus\n---\nSpecific")
        with self.assertRaisesRegex(ValueError,"changed"):self.store.prepare_handoff(self.task("1")["id"],"claude","market-researcher")
        preview=self.store.registry_preview();self.assertEqual(preview["changes"][0]["status"],"added")
        self.store.refresh_registry(preview["fingerprint"])
        h=self.store.prepare_handoff(self.task("1")["id"],"claude","market-researcher")
        self.assertEqual(h["manifest"]["agent"]["scope"],"project")
        self.assertEqual(h["manifest"]["agent"]["model"],"opus")
    def test_registration_missing_or_unrelated_target(self):
        link=self.claude/"market-researcher.md";link.unlink()
        self.assertEqual(next(r for r in self.store.registry_preview()["entries"] if r["name"]=="market-researcher")["registration"],"missing")
        with self.assertRaisesRegex(ValueError,"registered"):self.store.prepare_handoff(self.task("1")["id"],"claude","market-researcher")
        link.symlink_to(self.team/"marketer.md")
        self.assertEqual(next(r for r in self.store.registry_preview()["entries"] if r["name"]=="market-researcher")["registration"],"different_target")
    def test_long_dependency_is_omitted_not_clipped(self):
        self.finish("1","X"*1201)
        h=self.store.prepare_handoff(self.task("3")["id"],"claude","monetization")
        self.assertTrue(h["manifest"]["inputs_unverified"][0]["result_omitted"])
        self.assertEqual(h["manifest"]["omitted_dependency_results"],1)
        self.assertNotIn("XXX",h["prompt"])
    def test_synthetic_credentials_omitted_from_handoff(self):
        token="sk-"+"a"*32
        with self.assertRaisesRegex(ValueError,"credential"):self.store.prepare_handoff(self.task("1")["id"],"claude","market-researcher",token)
        self.finish("1","Fixture token "+token)
        h=self.store.prepare_handoff(self.task("3")["id"],"claude","monetization")
        self.assertEqual(h["manifest"]["inputs_unverified"][0]["omission_reason"],"possible_credential")
        self.assertNotIn(token,h["prompt"])
    def test_http_preview_and_handoff(self):
        import threading
        from urllib.request import build_opener,ProxyHandler,Request
        from urllib.error import HTTPError
        from agentdesk.server import AppServer
        app=AppServer(self.store,0);thread=threading.Thread(target=app.serve_forever,daemon=True);thread.start()
        origin=f"http://127.0.0.1:{app.server_address[1]}";opener=build_opener(ProxyHandler({}))
        def call(path,body=None,authorized=True):
            headers={"X-AgentDesk-Token":app.token if authorized else "bad"} if body is None else {"Content-Type":"application/json","Origin":origin,"X-AgentDesk-Token":app.token if authorized else "bad"}
            return json.load(opener.open(Request(origin+path,data=None if body is None else json.dumps(body).encode(),headers=headers),timeout=10))
        try:
            preview=call("/api/registry/preview")
            self.assertEqual(preview["changes"],[])
            tid=self.task("1")["id"];path=f"/api/tasks/{tid}/handoff"
            with self.assertRaises(HTTPError) as err:call(path,{"role":"market-researcher","provider":"claude"},False)
            self.assertEqual(err.exception.code,403)
            h=call(path,{"role":"market-researcher","provider":"claude"})
            self.assertEqual(call("/api/handoffs/"+h["id"])["manifest"],h["manifest"])
            self.assertEqual(self.task("1")["status"],"pending")
        finally:app.shutdown();app.server_close();thread.join()
