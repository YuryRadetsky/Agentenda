from pathlib import Path
from unittest import TestCase
import tempfile
import json
import sys
from datetime import datetime,timezone
from uuid import uuid4
from agentdesk.live import snapshot,project_slug,normalize_tree,process_facts

class LiveTests(TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name).resolve()
        self.home=self.root/".claude";(self.home/"sessions").mkdir(parents=True)
        self.project=self.root/"ExampleMobileApp";self.project.mkdir()
        self.other=self.root/"Unrelated";self.other.mkdir()
        self.worktree=self.project/".claude"/"worktrees"/"alpha";self.worktree.mkdir(parents=True)
        self.sid=str(uuid4())
        self.rows=[{"id":"test","name":"ExampleMobileApp","path":str(self.project)}]
    def tearDown(self):self.tmp.cleanup()
    def write(self,p,v):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(v))
    def session(self,pid,cwd,sid=None,**extra):
        self.write(self.home/"sessions"/(str(pid)+".json"),{"pid":pid,"cwd":str(cwd),"sessionId":sid or self.sid,"status":"idle","name":"Synthetic","credential":"must-not-appear",**extra})
    def test_scoped_metadata_and_subagents(self):
        self.session(123,self.worktree)
        self.session(124,self.other)
        ad=self.home/"projects"/project_slug(self.worktree)/self.sid/"subagents"
        self.write(ad/"agent-abcdef123456.meta.json",{"agentType":"designer","model":"sonnet","finished":True,"prompt":"do-not-copy"})
        self.write(ad/"agent-abcdef123457.meta.json",{"agentType":"tester","finished":False})
        (ad/"agent-abcdef123457.jsonl").write_text("private transcript")
        r=snapshot(self.rows,self.home,lambda _:True)
        s=r["projects"][0]["sessions"]
        self.assertEqual(len(s),1)
        self.assertEqual(s[0]["provider_status"],"idle")
        self.assertEqual(s[0]["worktree"],"alpha")
        self.assertEqual({a["status"] for a in s[0]["agents"]},{"finished","not_finished"})
        out=json.dumps(r)
        for marker in ("must-not-appear","do-not-copy","private transcript","Unrelated"):
            self.assertNotIn(marker,out)
    def test_symlink_and_invalid_id_rejected(self):
        self.session(123,self.project,sid="../../bad")
        outside=self.root/"outside.json";self.write(outside,{"pid":124,"cwd":str(self.project),"sessionId":self.sid})
        (self.home/"sessions"/"124.json").symlink_to(outside)
        self.assertFalse(snapshot(self.rows,self.home)["projects"][0]["sessions"])
    def test_unknown_not_running_and_pid_presence(self):
        self.session(123,self.project,status="not_a_known_status")
        s=snapshot(self.rows,self.home,lambda _:False)["projects"][0]["sessions"][0]
        self.assertEqual(s["provider_status"],"unknown")
        self.assertFalse(s["pid_present"])

    def test_matched_process_fresh_stale_and_reused_pid(self):
        now=1798550000
        start="Mon Dec 28 15:16:22 2026"
        self.session(123,self.project,status="busy",procStart=start,pidDomain=sys.platform,updatedAt=(now-20)*1000,statusUpdatedAt=(now-30)*1000)
        facts=lambda pids:{123:{"start":start,"executable":"claude"}}
        def state(clock,probe=facts):return snapshot(self.rows,self.home,lambda _:True,process_probe=probe,clock=lambda:clock)["projects"][0]["sessions"][0]
        self.assertEqual(state(now)["process_identity"],"matched")
        self.assertEqual(state(now)["observation"],"working")
        self.assertEqual(state(now+1000)["observation"],"stale")
        mismatch=state(now,lambda _: {123:{"start":"Tue Dec 29 15:16:22 2026","executable":"claude"}})
        self.assertEqual((mismatch["process_identity"],mismatch["observation"]),("mismatch","unverified"))
        self.assertEqual(state(now,lambda _: {})["observation"],"unverified")
        self.assertEqual(state(now,lambda _:{123:{"start":start,"executable":"node"}})["observation"],"unverified")
    def test_claude_tree_stopped_and_nested(self):
        self.session(123,self.project)
        ad=self.home/"projects"/project_slug(self.project)/self.sid/"subagents"
        root="abcdef001234";child="abcdef001235"
        self.write(ad/f"agent-{root}.meta.json",{"agentType":"manager","spawnDepth":1,"finished":True})
        self.write(ad/f"agent-{child}.meta.json",{"agentType":"tester","spawnDepth":2,"parentAgentId":root,"stoppedByUser":True})
        s=snapshot(self.rows,self.home,lambda _:True,process_probe=lambda _: {})["projects"][0]["sessions"][0]
        a={r["id"]:r for r in s["agents"]}
        self.assertEqual(a[child]["parent_id"],root);self.assertEqual(a[child]["status"],"stopped")
    def test_tree_does_not_invent_missing_parent_or_cycle(self):
        rows=normalize_tree([{"id":"a","parent_id":"b"},{"id":"b","parent_id":"a"},{"id":"c","parent_id":"unknown","depth":2},{"id":"d","depth":2}])
        self.assertTrue(all(a["parent_id"] is None and a["relationship"]=="unlinked" for a in rows))

    def test_generic_metadata_write_cannot_refresh_an_old_status(self):
        now=1798550000
        start="Mon Dec 28 15:16:22 2026"
        facts=lambda pids:{123:{"start":start,"executable":"claude"}}
        def state(status,**timestamps):
            self.session(123,self.project,status=status,procStart=start,pidDomain=sys.platform,**timestamps)
            return snapshot(self.rows,self.home,lambda _:True,process_probe=facts,clock=lambda:now)["projects"][0]["sessions"][0]
        for status in ("busy","running","waiting_for_input","waiting_for_permission","waiting","failed"):
            with self.subTest(status=status):
                item=state(status,updatedAt=(now-1)*1000,statusUpdatedAt=(now-901)*1000)
                self.assertEqual(item["observation"],"stale")
                self.assertEqual(item["provider_status"],status)
                self.assertNotEqual(item["updated_at"],item["status_updated_at"])
                item=state(status,updatedAt=(now-1)*1000)
                self.assertEqual(item["observation"],"stale")
                self.assertIsNone(item["status_updated_at"])
                item=state(status,statusUpdatedAt=(now+10)*1000)
                self.assertEqual(item["observation"],"stale")

    def test_fresh_waiting_is_attention_not_working(self):
        now=1798550000
        start="Mon Dec 28 15:16:22 2026"
        facts=lambda pids:{123:{"start":start,"executable":"claude"}}
        self.session(123,self.project,status="waiting_for_permission",procStart=start,pidDomain=sys.platform,statusUpdatedAt=(now-5)*1000)
        report=snapshot(self.rows,self.home,lambda _:True,process_probe=facts,clock=lambda:now)
        session=report["projects"][0]["sessions"][0]
        self.assertEqual(session["observation"],"attention")
        self.assertEqual(report["checked_at"],datetime.fromtimestamp(now,timezone.utc).isoformat(timespec="seconds"))
