from __future__ import annotations
import concurrent.futures
import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import build_opener,ProxyHandler,Request
from urllib.error import HTTPError
from agentdesk.registry import inventory,parse_definition
from agentdesk.workflow import import_flow,validate_workflow
from agentdesk.store import Store
from agentdesk.server import AppServer

ROLES={1:["market-researcher"],2:["engineer"],3:["monetization"],4:["product-manager"],5:["designer"],6:["architect"],7:["engineer"],8:["code-reviewer","app-tester"],9:["product-manager","designer","marketer"],10:["translator"],11:["aso-specialist"],12:["product-manager"],13:["product-manager"]}
def fixture(root):
    team=root/"team";team.mkdir();projects=root/"projects";projects.mkdir();p=projects/"Example";p.mkdir()
    for role in sorted({r for roles in ROLES.values() for r in roles}|{"docs-editor"}):
        (team/(role+".md")).write_text(f"---\nname: {role}\ndescription: Fixture {role}\nmodel: sonnet\n---\nPrivate instructions not imported.")
    override=p/".codex"/"agents";override.mkdir(parents=True)
    (override/"product-manager.toml").write_text('name="product-manager"\ndescription="Override"\nmodel="test"\ndeveloper_instructions="Do not copy this body"\n')
    flow=root/"FLOW.md"
    flow.write_text("| Step | Who | Result | File |\n"+"\n".join(f"| {n}. Stage {n} | "+", ".join(f"`{r}`" for r in roles)+" | Result | file.md |" for n,roles in ROLES.items()))
    return team,projects,flow
class DeskTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve()
        self.team,self.projects,self.flow=fixture(self.root)
        self.store=Store(self.root/"db.sqlite3")
        self.defs,self.ps,self.warnings=inventory(self.team,self.projects)
        self.w=import_flow(self.flow)
        self.store.import_inventory(self.defs,self.ps,self.w)
        self.pid=self.store.state()["projects"][0]["id"]
        self.rid=self.store.start_run(self.pid,"app-release","Synthetic run")
    def tearDown(self):self.tmp.cleanup()
    def tasks(self):return {t["step_key"]:t for t in next(r for r in self.store.state()["runs"] if r["id"]==self.rid)["tasks"]}
    def act(self,key,action,result="",artifact=""):return self.store.transition(self.tasks()[key]["id"],action,result,artifact)
    def finish(self,key):
        self.act(key,"start");return self.act(key,"submit","Fixture completed")
    def test_inventory_and_no_prompt_copy(self):
        self.assertEqual(len([r for r in self.defs if not r["scope"]]),12)
        self.assertEqual(len(self.defs),13);self.assertEqual(self.warnings,[])
        self.assertNotIn("Private instructions",json.dumps(self.defs))
        self.assertNotIn("Do not copy",json.dumps(self.defs))
        self.assertEqual(len(self.w["steps"]),15)
        self.assertEqual(self.w["steps"][0]["dependencies"],[])
        self.assertEqual(self.w["steps"][1]["dependencies"],[])
        self.assertEqual(self.tasks()["8-review"]["spec"]["roles"],["code-reviewer"])
        self.assertEqual(self.tasks()["8-test"]["spec"]["roles"],["app-tester"])
    def test_dependencies_and_approval(self):
        with self.assertRaises(ValueError):self.act("4","start")
        self.finish("1");self.finish("3")
        with self.assertRaises(ValueError):self.act("4","start")
        self.finish("2");self.assertEqual(self.finish("4"),"awaiting_approval")
        with self.assertRaises(ValueError):self.act("5","start")
        self.act("4","approve")
        self.assertEqual(self.finish("5"),"awaiting_approval")
        self.act("5","reject","Need different design")
        with self.assertRaises(ValueError):self.act("6","start")
        self.act("5","retry");self.finish("5");self.act("5","approve")
        self.act("6","skip","Small change")
        self.finish("7")
        self.assertTrue(self.tasks()["8-review"]["ready"])
        self.assertTrue(self.tasks()["8-test"]["ready"])
        self.finish("8-review")
        with self.assertRaises(ValueError):self.act("9","start")
        self.finish("8-test")
        self.assertTrue(self.tasks()["9"]["ready"])
        for k in ("9","10","11","12"):self.finish(k)
        with self.assertRaises(ValueError):self.act("13","start")
        self.finish("12-release");self.act("12-release","approve")
        self.assertEqual(self.finish("13"),"awaiting_approval")
        self.act("13","approve")
        self.assertEqual(len([t for t in self.tasks().values() if t["status"] in ("done","skipped")]),15)
    def test_no_optional_approval_skip_or_fake_completion(self):
        with self.assertRaises(ValueError):self.act("1","submit","Never started")
        with self.assertRaises(ValueError):self.act("1","skip","No")
        with self.assertRaises(ValueError):self.act("1","approve")
        self.act("1","start")
        with self.assertRaises(ValueError):self.act("1","submit")
        self.act("1","cancel","Changed priorities");self.act("1","retry")
        self.assertEqual(self.tasks()["1"]["status"],"pending")
    def test_snapshot_stays_when_reimporting(self):
        old=self.tasks()["1"]["spec"]["title"]
        newer=json.loads(json.dumps(self.w));newer["steps"][0]["title"]="Changed"
        self.store.import_inventory(self.defs,self.ps,newer)
        self.assertEqual(self.tasks()["1"]["spec"]["title"],old)
        self.assertEqual(self.store.state()["workflows"][0]["steps"][0]["title"],"Changed")
    def test_concurrent_start_only_once(self):
        tid=self.tasks()["1"]["id"]
        def start(_):
            try:self.store.transition(tid,"start");return True
            except ValueError:return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(start,range(2))),1)
        self.assertEqual(self.tasks()["1"]["attempt"],1)
    def test_invalid_cycle_and_symlink(self):
        other=json.loads(json.dumps(self.w["steps"]));other[0]["dependencies"]=["13"]
        with self.assertRaises(ValueError):validate_workflow(other)
        alias=self.root/"alias.md";alias.symlink_to(self.team/"engineer.md")
        with self.assertRaises(ValueError):parse_definition(alias,"claude","")
    def test_http_and_csrf(self):
        app=AppServer(self.store,0);thread=threading.Thread(target=app.serve_forever,daemon=True);thread.start()
        origin=f"http://127.0.0.1:{app.server_address[1]}";opener=build_opener(ProxyHandler({}))
        def call(path,body=None,authorized=True,host=None):
            headers={"X-AgentDesk-Token":app.token if authorized else "bad"}
            if body is not None:headers.update({"Content-Type":"application/json","Origin":origin})
            if host:headers["Host"]=host
            return opener.open(Request(origin+path,data=None if body is None else json.dumps(body).encode(),headers=headers),timeout=10)
        try:
            self.assertIn(b"Agentenda",call("/").read())
            self.assertIn(b"function overview",call("/app.js").read())
            state=json.load(call("/api/state"));self.assertEqual(state["mode"],"manual");self.assertIsNone(state["usage"])
            with self.assertRaises(HTTPError) as error:call("/api/projects",{"name":"blocked"},False)
            self.assertEqual(error.exception.code,403)
            with self.assertRaises(HTTPError) as error:call("/api/state",host="evil.invalid")
            self.assertEqual(error.exception.code,403)
            self.assertIn("project_id",json.load(call("/api/projects",{"name":"New virtual project"})))
            tid=self.tasks()["1"]["id"]
            self.assertEqual(json.load(call(f"/api/tasks/{tid}/transition",{"action":"start"}))["status"],"running")
            self.assertEqual(json.load(call(f"/api/tasks/{tid}/transition",{"action":"submit","result":"Synthetic result"}))["status"],"done")
        finally:app.shutdown();app.server_close();thread.join()
