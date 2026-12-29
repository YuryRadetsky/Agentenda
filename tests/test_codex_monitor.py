import sqlite3
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4
from agentdesk.live import snapshot
from agentdesk.codex_monitor import metadata_db

class CodexMonitorTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name).resolve()
        self.home=self.root/".codex";self.home.mkdir()
        self.claude=self.root/".claude";self.claude.mkdir()
        self.project=self.root/"Example";self.project.mkdir()
        self.other=self.root/"Outside";self.other.mkdir()
        self.rows=[{"id":"demo","name":"Example","path":str(self.project)}]
        self.state=self.home/"state_5.sqlite";self.hist=self.home/"thread_history_1.sqlite"
        with sqlite3.connect(self.state) as c:
            c.executescript("""CREATE TABLE project_roots(project_id TEXT,path TEXT);
              CREATE TABLE threads(id TEXT,title TEXT,model TEXT,agent_role TEXT,created_at INTEGER,
              updated_at INTEGER,updated_at_ms INTEGER,attached_thread_parent_id TEXT,
              cwd TEXT,project_id TEXT,archived INTEGER,first_user_message TEXT,thread_source TEXT,source TEXT);
              CREATE TABLE thread_spawn_edges(parent_thread_id TEXT,child_thread_id TEXT,status TEXT);""")
            c.execute("INSERT INTO project_roots VALUES (?,?)",("project",str(self.project)))
        with sqlite3.connect(self.hist) as c:
            c.executescript("CREATE TABLE thread_turns(thread_id TEXT,status TEXT,started_at INTEGER,completed_at INTEGER,rollout_ordinal INTEGER,error_json TEXT);")
    def tearDown(self):self.tmp.cleanup()
    def thread(self,status="completed",path=None,project_id=None,role=None,updated=None,parent=None,thread_source=None,source=None):
        sid=str(uuid4());updated=updated or 1798550000
        with sqlite3.connect(self.state) as c:
            c.execute("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(sid,"Synthetic title","test-model",role,updated-20,updated,updated*1000,parent,str(path or self.project),project_id,0,"private message",thread_source,source))
        with sqlite3.connect(self.hist) as c:
            c.execute("INSERT INTO thread_turns VALUES (?,?,?,?,?,?)",(sid,status,updated-10,updated if status=="completed" else None,1,"private error"))
        return sid
    def test_scoped_persisted_status_and_child(self):
        p=self.thread("inProgress",updated=1798550000)
        child=self.thread("completed",role="reviewer",project_id="project",path=self.other)
        self.thread("inProgress",path=self.other)
        self.thread("inProgress",thread_source="guardian_review")
        with sqlite3.connect(self.state) as c:c.execute("INSERT INTO thread_spawn_edges VALUES (?,?,?)",(p,child,"completed"))
        from agentdesk.codex_monitor import read_snapshot
        g={"project_id":"demo","name":"Example","sessions":[]}
        r=read_snapshot([(g,self.project)],self.home,clock=lambda:1798550005)
        self.assertTrue(r["available"])
        self.assertEqual(len(g["sessions"]),1)
        s=g["sessions"][0]
        self.assertEqual(s["provider_status"],"recorded_in_progress")
        self.assertIsNone(s["pid_present"])
        self.assertEqual(s["agents"][0]["role"],"reviewer")
        self.assertEqual(s["agents"][0]["status"],"finished")
        from agentdesk.live import stamp
        self.assertEqual(s["agents"][0]["started_at"],stamp(1798549990))
        self.assertEqual(s["agents"][0]["completed_at"],stamp(1798550000))
        self.assertNotIn("private message",str(g));self.assertNotIn("private error",str(g))
    def test_stale_not_running(self):
        self.thread("inProgress")
        from agentdesk.codex_monitor import read_snapshot
        g={"project_id":"demo","name":"Example","sessions":[]}
        read_snapshot([(g,self.project)],self.home,clock=lambda:1798551000)
        self.assertEqual(g["sessions"][0]["provider_status"],"recorded_stale")
    def test_codex_works_without_claude_and_read_only(self):
        self.thread()
        r=snapshot(self.rows,self.claude,include_codex=True,codex_home=self.home)
        self.assertTrue(r["codex_supported"])
        self.assertEqual(r["projects"][0]["sessions"][0]["provider_status"],"recorded_completed")
        with metadata_db(self.state) as db:
            with self.assertRaises(sqlite3.OperationalError):db.execute("DELETE FROM threads")
    def test_schema_change_fails_closed(self):
        self.hist.unlink()
        r=snapshot(self.rows,self.claude,include_codex=True,codex_home=self.home)
        self.assertFalse(r["codex_supported"])
        self.assertEqual(r["projects"][0]["sessions"],[])

    def test_recent_item_extends_long_turn_without_reading_item_body(self):
        sid=self.thread("inProgress",updated=1798550000)
        with sqlite3.connect(self.hist) as c:
            c.execute("ALTER TABLE thread_turns ADD COLUMN turn_id TEXT")
            c.execute("UPDATE thread_turns SET turn_id='turn1'")
            c.execute("CREATE TABLE thread_items(thread_id TEXT,turn_id TEXT,rollout_ordinal INTEGER,created_at_ms INTEGER,started_at_ms INTEGER,completed_at_ms INTEGER,item_json TEXT)")
            c.execute("INSERT INTO thread_items VALUES (?,?,?,?,?,?,?)",(sid,"turn1",1,1798550990000,None,None,"private item body"))
        from agentdesk.codex_monitor import read_snapshot
        g={"project_id":"demo","name":"Example","sessions":[]}
        r=read_snapshot([(g,self.project)],self.home,clock=lambda:1798551000)
        self.assertTrue(r["event_metadata"]);s=g["sessions"][0]
        self.assertEqual(s["observation"],"recorded")
        self.assertEqual(s["evidence_source"],"turn_item_time")
        self.assertEqual(s["process_identity"],"unverified")
        self.assertNotIn("private item body",str(g))
    def test_nested_codex_links_and_recent_child(self):
        p=self.thread("completed")
        child=self.thread("completed",role="manager")
        grandchild=self.thread("inProgress",role="tester")
        with sqlite3.connect(self.state) as c:
            c.executemany("INSERT INTO thread_spawn_edges VALUES (?,?,?)",[(p,child,"completed"),(child,grandchild,"running")])
        from agentdesk.codex_monitor import read_snapshot
        g={"project_id":"demo","name":"Example","sessions":[]}
        read_snapshot([(g,self.project)],self.home,clock=lambda:1798550005)
        self.assertEqual(len(g["sessions"]),1)
        agents={a["id"]:a for a in g["sessions"][0]["agents"]}
        self.assertEqual(agents[grandchild]["parent_id"],child)
        self.assertEqual(agents[grandchild]["observation"],"recorded")

    def test_subagent_identity_and_activity_from_metadata(self):
        import json
        root=self.thread()
        child=self.thread("inProgress",source=json.dumps({"subagent":{"thread_spawn":{
            "agent_path":"/root/ux_ui","agent_nickname":"Noether","agent_role":None}}}))
        with sqlite3.connect(self.state) as c:
            c.execute("INSERT INTO thread_spawn_edges VALUES (?,?,?)",(root,child,"running"))
            c.execute("ALTER TABLE threads ADD COLUMN agent_nickname TEXT")
            c.execute("UPDATE threads SET title='' WHERE id=?",(child,))
        with sqlite3.connect(self.hist) as c:
            c.execute("ALTER TABLE thread_turns ADD COLUMN turn_id TEXT")
            c.execute("UPDATE thread_turns SET turn_id='turn1'")
            c.execute("CREATE TABLE thread_items(thread_id,turn_id,rollout_ordinal,created_at_ms,started_at_ms,completed_at_ms,item_type,item_json)")
            c.execute("INSERT INTO thread_items VALUES (?,?,?,?,?,?,?,?)",(child,"turn1",1,1798550000000,None,None,"fileChange","private body"))
        from agentdesk.codex_monitor import read_snapshot
        g={"sessions":[]}
        read_snapshot([(g,self.project)],self.home,clock=lambda:1798550005)
        agent=g["sessions"][0]["agents"][0]
        self.assertEqual((agent["name"],agent["role"],agent["activity"]),("Noether","ux_ui","Изменение файлов"))
        self.assertIsNone(agent["task"])
        self.assertNotIn("private body",str(g))

    def test_label_is_scoped_to_one_turn(self):
        from agentdesk.store import Store
        from agentdesk import workspace
        from unittest.mock import patch
        store=Store(self.root/"desk.db")
        workspace.update_monitors(store,False,True)
        sid,turn=str(uuid4()),str(uuid4())
        store.label_turn(sid,turn,"Проверка экрана")
        def read(t):
            agent={"id":sid,"turn_id":t}
            result={"projects":[{"sessions":[{"provider":"Codex","agents":[agent]}]}]}
            with patch("agentdesk.live.snapshot",return_value=result):store.live_snapshot()
            return agent.get("task_label")
        self.assertEqual(read(turn),"Проверка экрана")
        self.assertIsNone(read(str(uuid4())))
        store.label_turn(sid,turn,"")
        self.assertIsNone(read(turn))
