import tempfile
import unittest
from pathlib import Path

from scripts.build_release import LIST, ROOT, REQUIRED, snapshot


class BuildReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.checkout=self.root/'inputs'
        self.dest=self.root/'snapshot'
        for name in REQUIRED:
            path=self.checkout/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text('fictional source')
        (self.checkout/LIST).write_text('\n'.join(sorted(REQUIRED)))

    def test_workspace_omits_private_and_unlisted_files(self):
        (self.checkout/'local.sqlite3').write_text('private')
        (self.checkout/'agentdesk/secrets.py').write_text('private')
        self.assertEqual(snapshot(self.checkout,self.dest),sorted(REQUIRED))
        self.assertFalse((self.dest/'agentdesk/secrets.py').exists())
        self.assertFalse((self.dest/'local.sqlite3').exists())

    def test_rejects_missing_modules_and_symlinks(self):
        path=self.checkout/'agentdesk/adaptive.py'
        path.unlink()
        self.assertRaises(FileNotFoundError,snapshot,self.checkout,self.dest)
        path.symlink_to(self.checkout/'agentdesk/model_routing.py')
        self.assertRaises(ValueError,snapshot,self.checkout,self.dest)

    def test_rejects_data_disguised_as_source(self):
        (self.checkout/'agentdesk/adaptive.py').write_bytes(b'SQLite format 3\0fixture')
        self.assertRaises(ValueError,snapshot,self.checkout,self.dest)

    def test_release_covers_runtime_files(self):
        reviewed=set((ROOT/LIST).read_text().splitlines())
        for pattern in ('agentdesk/*.py','agentenda/*.py','agentdesk/static/*.css',
                        'agentdesk/static/*.js','agentdesk/static/*.html','tests/test_*.py','scripts/*.py','scripts/*.cjs'):
            actual={str(file.relative_to(ROOT)) for file in ROOT.glob(pattern)}
            self.assertFalse(actual-reviewed, f'Review and add to {LIST}: {actual-reviewed}')
