import tempfile
import unittest
import concurrent.futures
from pathlib import Path
from unittest.mock import patch
from agentdesk.registry import inventory
from agentdesk.workflow import import_flow
from agentdesk.doctor import config_paths
from agentdesk.store import Store
from agentdesk.discovery import Discovery,scan_root
from test_agentdesk import fixture

class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name).resolve()
        self.team,self.projects,self.flow=fixture(self.root)
        self.store=Store(self.root/"desk.db")
        d,p,_=inventory(self.team,self.projects)
        config=config_paths(self.team,self.projects,self.flow,self.root/"claude",self.root/"codex")
        self.store.import_inventory(d,p,import_flow(self.flow),config)
    def tearDown(self):self.tmp.cleanup()
    def test_auto_add_only_direct_folders_and_no_config_read(self):
        new=self.projects/"NewApp";new.mkdir()
        (new/".claude"/"agents").mkdir(parents=True)
        (new/".claude"/"agents"/"invalid.md").write_text("private instruction")
        (self.projects/".hidden").mkdir()
        (self.projects/"Alias").symlink_to(new,target_is_directory=True)
        (self.projects/"file.txt").write_text("ignore")
        before=self.store.state()["agents"]
        result=self.store.discover_project_folders()
        self.assertEqual(result["new"],1)
        self.assertEqual(self.store.state()["agents"],before)
        self.assertEqual({p["name"] for p in self.store.state()["projects"]},{"Example","NewApp"})
        self.assertEqual(self.store.discover_project_folders()["new"],0)
    def test_missing_preserves_run_history(self):
        previous=self.store.state()["projects"][0]
        rid=self.store.start_run(previous["id"],"app-release","Existing workflow")
        (self.projects/"Example").rename(self.projects/"Renamed")
        result=self.store.discover_project_folders()
        self.assertEqual(result["new"],1)
        self.assertEqual(result["missing"][0]["id"],previous["id"])
        self.assertEqual(self.store.state()["runs"][0]["id"],rid)
        self.assertEqual(len(self.store.state()["projects"]),2)
    def test_concurrent_discovery_no_duplicates(self):
        (self.projects/"New").mkdir()
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            result=list(pool.map(lambda _:self.store.discover_project_folders(),range(4)))
        self.assertEqual(sum(r["new"] for r in result),1)
    def test_limit_no_partial_changes(self):
        (self.projects/"New").mkdir()
        with patch("agentdesk.discovery.MAX_PROJECTS",1):
            self.assertTrue(self.store.discover_project_folders()["error"])
        self.assertEqual(len(self.store.state()["projects"]),1)
    def test_background_initial_scan(self):
        (self.projects/"Auto").mkdir();d=Discovery(self.store)
        d.start()
        try:
            import time
            until=time.monotonic()+3
            while not d.snapshot()["checked_at"] and time.monotonic()<until:time.sleep(.05)
            self.assertEqual(d.snapshot()["new"],1)
        finally:d.stop()
