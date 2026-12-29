import tempfile
import unittest
from pathlib import Path
from agentdesk.store import Store
from agentdesk.source_catalog import preview,apply

class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name).resolve()
        self.store=Store(self.root/"desk.db")
        self.folder=self.root/"Definitions";self.folder.mkdir()
        self.file=self.folder/"my-agent.md"
        self.file.write_text("---\nname: my-agent\ndescription: Metadata\nmodel: sonnet\n---\nPrivate instructions not stored.")
    def tearDown(self):self.tmp.cleanup()
    def test_external_catalog_independent_and_metadata_only(self):
        r,b=preview(self.store,str(self.folder),"claude")
        self.assertEqual(r["count"],1)
        self.assertEqual(self.store.state()["workspace_agents"],[])
        result=apply(self.store,str(self.folder),"claude","",r["fingerprint"])
        self.assertFalse(result["registered"])
        state=self.store.state()
        self.assertEqual(state["agents"],[])
        self.assertEqual(state["workspace_agents"][0]["name"],"my-agent")
        self.assertNotIn("Private instructions",str(state))
    def test_changed_source_rejected_and_refresh(self):
        report,_=preview(self.store,str(self.folder),"claude")
        self.file.write_text(self.file.read_text()+" More")
        with self.assertRaises(ValueError):apply(self.store,str(self.folder),"claude","",report["fingerprint"])
        report,_=preview(self.store,str(self.folder),"claude")
        apply(self.store,str(self.folder),"claude","",report["fingerprint"])
        apply(self.store,str(self.folder),"claude","",report["fingerprint"])
        self.assertEqual(len(self.store.state()["agent_sources"]),1)
    def test_alias_not_imported(self):
        (self.folder/"alias.md").symlink_to(self.file)
        report,_=preview(self.store,str(self.folder),"claude")
        self.assertIsNone(report["fingerprint"])
        self.assertTrue(report["warnings"])
