from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from agentdesk.store import Store
from agentdesk import workspace
from agentdesk.registry import inventory
from agentdesk.workflow import import_flow
from agentdesk.doctor import config_paths
from test_agentdesk import fixture

class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name).resolve()
        self.store=Store(self.root/"desk.db")
    def tearDown(self):self.tmp.cleanup()
    def folder(self,name):
        p=self.root/name;p.mkdir();return p
    def test_clean_install_without_legacy_paths(self):
        state=self.store.state()
        self.assertFalse(state["workspace"]["initialized"])
        self.assertEqual(state["projects"],[])
        self.assertEqual(state["agents"],[])
        self.assertEqual({w["id"] for w in state["workflows"]},{"general-development"})
        p=self.store.add_project("Synthetic")
        rid=self.store.start_run(p,"general-development","Example task")
        run=next(r for r in self.store.state()["runs"] if r["id"]==rid)
        self.assertEqual(run["total"],5)
        handoff=self.store.prepare_handoff(run["tasks"][0]["id"],"manual","planner")
        self.assertEqual(handoff["manifest"]["agent"]["scope"],"builtin")
        self.assertFalse(handoff["manifest"]["permissions"]["execution"])
        workspace.finish(self.store)
        self.assertTrue(Store(self.store.path).workspace_settings()["initialized"])
    def test_multiple_roots_independent_auto_and_single(self):
        a,b,c=self.folder("My Work"),self.folder("Another"),self.folder("Single App")
        (a/"ProjectA").mkdir();(b/"ProjectB").mkdir()
        workspace.add_root(self.store,str(a),True);workspace.add_root(self.store,str(b),False)
        workspace.add_single(self.store,str(c))
        (a/"AutoA").mkdir();(b/"ManualB").mkdir()
        self.assertEqual(self.store.discover_project_folders()["new"],1)
        self.assertEqual(self.store.discover_project_folders(manual=True)["new"],1)
        self.assertEqual({p["name"] for p in self.store.state()["projects"]},{"ProjectA","ProjectB","Single App","AutoA","ManualB"})
        root=self.store.workspace_settings()["roots"][0]
        workspace.root_action(self.store,root["id"],"remove")
        self.assertEqual(len(self.store.state()["projects"]),5)
        (a/"DoNotAdd").mkdir()
        self.assertEqual(self.store.discover_project_folders(manual=True)["new"],0)
    def test_nested_roots_and_aliases_rejected(self):
        a=self.folder("Root");nested=a/"Nested";nested.mkdir()
        workspace.add_root(self.store,str(a),True)
        with self.assertRaises(ValueError):workspace.add_root(self.store,str(nested),True)
        alias=self.root/"Short";alias.symlink_to(a,target_is_directory=True)
        with self.assertRaises(ValueError):workspace.add_single(self.store,str(alias))
    def test_monitors_explicit_opt_in(self):
        with patch("agentdesk.live.snapshot") as snap:
            self.store.live_snapshot()
            self.assertFalse(snap.call_args.kwargs["include_claude"])
            self.assertFalse(snap.call_args.kwargs["include_codex"])
            workspace.update_monitors(self.store,True,False)
            self.store.live_snapshot()
            self.assertTrue(snap.call_args.kwargs["include_claude"])
            self.assertFalse(snap.call_args.kwargs["include_codex"])
    def test_project_monitor_exclusion_preserves_catalog(self):
        folder=self.folder("Personal")
        pid=workspace.add_single(self.store,str(folder))["project_id"]
        workspace.update_monitors(self.store,True,True)
        workspace.set_project_monitor(self.store,pid,False)
        with patch("agentdesk.live.snapshot",return_value={}) as snap:
            r=self.store.live_snapshot()
            self.assertEqual(snap.call_args.args[0],[])
            self.assertEqual(r["excluded_projects"],1)
        self.assertEqual(len(self.store.state()["projects"]),1)
        workspace.set_project_monitor(self.store,pid,True)
        with patch("agentdesk.live.snapshot",return_value={}) as snap:
            self.store.live_snapshot()
            self.assertEqual(len(snap.call_args.args[0]),1)
    def test_legacy_migration_preserves_existing_workflow_and_roots(self):
        team,projects,flow=fixture(self.root)
        defs,ps,_=inventory(team,projects)
        cfg=config_paths(team,projects,flow,self.root/"cl",self.root/"co")
        self.store.import_inventory(defs,ps,import_flow(flow),cfg)
        state=self.store.state()
        self.assertEqual(state["workspace"]["roots"][0]["path"],str(projects))
        self.assertIn("app-release",{w["id"] for w in state["workflows"]})
        old=self.store.start_run(state["projects"][0]["id"],"app-release","Existing")
        another=self.folder("Independent")
        workspace.add_root(self.store,str(another),False)
        self.store.import_inventory(defs,ps,import_flow(flow),cfg)
        self.assertEqual(len(self.store.workspace_settings()["roots"]),2)
        self.assertTrue(any(r["id"]==old for r in self.store.state()["runs"]))

    def test_system_monitor_is_opt_in(self):
        from agentdesk.workspace import update_system_monitor
        self.assertFalse(self.store.workspace_settings()['system_monitor'])
        update_system_monitor(self.store,True);self.assertTrue(self.store.workspace_settings()['system_monitor'])
        update_system_monitor(self.store,False);self.assertFalse(self.store.workspace_settings()['system_monitor'])
        with self.assertRaises(ValueError):update_system_monitor(self.store,'yes')
