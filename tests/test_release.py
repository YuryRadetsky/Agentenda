import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

# Release helper intentionally uses only the standard library, independently
# of the installed Agentenda package.
PATH=Path(__file__).resolve().parents[1]/'release'/'install_agentdesk.py'
spec=importlib.util.spec_from_file_location('release_installer',PATH);installer=importlib.util.module_from_spec(spec);spec.loader.exec_module(installer)

class ReleaseInstallerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name).resolve();self.bundle=self.root/'bundle with spaces';self.bundle.mkdir();self.version='0.1.0a20';self.wheel=self.bundle/f'agentenda-{self.version}-py3-none-any.whl';self.wheel.write_bytes(b'fictional wheel bytes');self.digest=hashlib.sha256(self.wheel.read_bytes()).hexdigest();self.manifest=self.bundle/'release.json';self.manifest.write_text(json.dumps({'version':self.version,'wheel':self.wheel.name,'sha256':self.digest}));self.target=self.root/'Install Location'
    def test_manifest_validation_and_checksum(self):
        self.assertEqual(installer.bundle(self.bundle),(self.version,self.wheel,self.digest));self.wheel.write_bytes(b'changed');self.assertRaises(ValueError,installer.bundle,self.bundle)
    def test_path_escape_and_symlink_not_allowed(self):
        self.manifest.write_text(json.dumps({'version':self.version,'wheel':'../private.whl','sha256':self.digest}));self.assertRaises(ValueError,installer.bundle,self.bundle)
        private=self.root/'private';private.mkdir();alias=self.root/'alias';alias.symlink_to(private,target_is_directory=True);self.assertRaises(ValueError,installer.private_directory,alias)
        destination=self.root/'pointer';secret=self.root/'other';secret.write_text('unchanged');destination.symlink_to(secret);self.assertRaises(ValueError,installer.atomic_text,destination,'new');self.assertEqual(secret.read_text(),'unchanged')
    def test_failed_runtime_does_not_replace_previous_pointer(self):
        self.target.mkdir(mode=0o700);(self.target/'current').write_text('0.1.0a19\n');database=self.target/'agentdesk.sqlite3';database.write_bytes(b'fixture old database');runtime=self.target/'runtime';runtime.mkdir(mode=0o700);older=runtime/'0.1.0a19';older.mkdir(mode=0o700)
        with patch.object(installer.venv.EnvBuilder,'create',side_effect=RuntimeError('test build failure')):
            self.assertRaises(RuntimeError,installer.install,self.bundle,self.target)
        self.assertEqual((self.target/'current').read_text(),'0.1.0a19\n');self.assertEqual(database.read_bytes(),b'fixture old database');self.assertTrue(older.is_dir());self.assertFalse((runtime/self.version).exists())
    def test_existing_runtime_digest_mismatch_refused(self):
        self.target.mkdir(mode=0o700);runtime=self.target/'runtime';runtime.mkdir(mode=0o700);v=runtime/self.version;v.mkdir(mode=0o700);(v/'.release-sha256').write_text('bad')
        self.assertRaises(ValueError,installer.install,self.bundle,self.target);self.assertTrue(v.exists());self.assertFalse((self.target/'current').exists())
    def test_rebrand_storage_keeps_legacy_data(self):
        from agentdesk.workspace import storage_home
        from agentdesk.worktrees import default_root as worktree_root
        with patch("pathlib.Path.home",return_value=self.root), patch("sys.platform","darwin"):
            parent=self.root/"Library"/"Application Support"
            legacy=parent/"AgentDesk";new=parent/"Agentenda"
            legacy.mkdir(parents=True)
            self.assertEqual(installer.default_root(),new)
            self.assertEqual(storage_home(),new)
            self.assertEqual(worktree_root(),new/"isolated-worktrees")
            (legacy/"agentdesk.sqlite3").write_bytes(b"synthetic old state")
            new.mkdir()
            self.assertEqual(installer.default_root(),legacy)
            self.assertEqual(storage_home(),legacy)
            self.assertEqual(worktree_root(),legacy/"isolated-worktrees")
            self.assertEqual((legacy/"agentdesk.sqlite3").read_bytes(),b"synthetic old state")
    def test_public_and_legacy_command_share_database(self):
        import agentenda,agentdesk
        self.assertEqual(agentenda.__version__,agentdesk.__version__)
        db=self.root/"alias.sqlite3"
        old=subprocess.run([sys.executable,"-m","agentdesk","--db",str(db),"demo","--name","Synthetic rebrand fixture"],capture_output=True,text=True,check=True,timeout=10)
        created=json.loads(old.stdout)
        for module in ("agentenda","agentdesk"):
            result=subprocess.run([sys.executable,"-m",module,"--db",str(db),"state"],capture_output=True,text=True,check=True,timeout=10)
            state=json.loads(result.stdout)
            self.assertTrue(any(x["id"]==created["run_id"] for x in state["runs"]))
            version=subprocess.run([sys.executable,"-m",module,"--version"],capture_output=True,text=True,check=True,timeout=10)
            self.assertEqual(version.stdout.strip(),"Agentenda "+agentdesk.__version__)
    def test_version_without_database_creation(self):
        db=self.root/'absent'/'db.sqlite3';r=subprocess.run([sys.executable,'-m','agentdesk','--db',str(db),'--version'],capture_output=True,text=True,check=True,timeout=10);self.assertIn('Agentenda ',r.stdout);self.assertFalse(db.exists());self.assertFalse(db.parent.exists())
