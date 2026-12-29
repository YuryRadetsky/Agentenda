"""Walk through the real WorktreeWeb entry point with a synthetic CLI."""
import json
import pathlib
import sys
import tempfile
import threading
import unittest

from agentdesk import quality_pipeline, worktree_tests, worktree_reviewer
from agentdesk.provider_transport import binary_identity
from agentdesk.store import Store, now
from agentdesk.worktree_runner import save_state
from agentdesk.worktree_web import WorktreeWeb
from agentdesk.worktrees import git, inspect, load, prepare, preview


class QualityPipelineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = pathlib.Path(temp.name).resolve()
        self.source = self.root / "source"
        self.source.mkdir()
        git(self.source, "init", "--template=")
        git(self.source, "config", "user.name", "Fixture")
        git(self.source, "config", "user.email", "fixture@example.invalid")
        (self.source / "main.py").write_text("value = 1\n")
        tests = self.source / "tests"
        tests.mkdir()
        (tests / "test_value.py").write_text(
            "import unittest\nfrom main import value\n"
            "class Value(unittest.TestCase):\n"
            " def test_value(self): self.assertEqual(value, 2)\n"
        )
        git(self.source, "add", ".")
        git(self.source, "commit", "-m", "Fixture")
        self.base = git(self.source, "rev-parse", "HEAD")
        self.storage = self.root / "jobs"
        self.store = Store(self.root / "workspace.sqlite")
        with self.store.connection(True) as conn:
            conn.execute("INSERT INTO projects VALUES (?,?,?,?)", ("fixture", "Fixture", str(self.source), now()))
        self.calls = self.root / "calls"
        stub = self.root / "fake-codex"
        stub.write_text(
            "#!" + sys.executable + "\n"
            "import json,os,subprocess,sys,pathlib\n"
            "log=pathlib.Path(" + repr(str(self.calls)) + ")\n"
            "with log.open('a') as f: f.write(('test' if 'sandbox' in sys.argv else 'review')+'\\n')\n"
            "if 'sandbox' in sys.argv:\n"
            " assert '--sandbox-state-disable-network' in sys.argv\n"
            " assert not list(pathlib.Path(os.environ['CODEX_HOME']).iterdir())\n"
            " sys.exit(subprocess.call(sys.argv[sys.argv.index('--')+1:]))\n"
            "assert 'read-only' in sys.argv and '+value = 2' in sys.stdin.read()\n"
            "for event in [{'type':'turn.started'}, {'type':'item.completed','item':{'type':'agent_message','text':'Synthetic review draft'}}, {'type':'turn.completed','usage':{'output_tokens':7}}]: print(json.dumps(event))\n"
        )
        stub.chmod(0o700)
        self.discovery = lambda p: {"identity": binary_identity(stub), "version": "fixture"}
        self.web = WorktreeWeb(self.store, self.storage, self.discovery)
        self.addCleanup(self.web.stop)
        self.stub = stub

    def patch(self, value=2):
        snap = preview(str(self.source))
        job = prepare(str(self.source), snap["fingerprint"], self.storage)
        self.jid = job["id"]
        self.work = pathlib.Path(job["workspace"])
        (self.work / "main.py").write_text(f"value = {value}\n")
        _, folder, _ = load(self.storage, self.jid)
        save_state(folder, {"status": "review_required"})
        self.sha = inspect(self.storage, self.jid)["patch_sha256"]
        return {"id": self.jid, "sha": self.sha}

    def run_pipeline(self, params):
        plan = self.web.action("quality-preview", params)
        self.assertEqual(plan["manifest"]["max_model_calls"], 1)
        self.assertFalse(plan["manifest"]["automatic_adoption"])
        self.assertFalse(self.calls.exists())
        self.assertRaises(ValueError, self.web.action, "quality-run", dict(params, expected="wrong"))
        self.assertFalse(self.calls.exists())
        self.web.action("quality-run", dict(params, expected=plan["fingerprint"]))
        self.web.thread.join(timeout=15)
        self.assertFalse(self.web.thread.is_alive())
        self.assertEqual((self.source / "main.py").read_text(), "value = 1\n")
        self.assertEqual(git(self.source, "rev-parse", "HEAD"), self.base)
        self.assertEqual(git(self.source, "status", "--porcelain=v1"), b"")
        return self.web.action("quality-status", params)

    def test_quality_pipeline_passes_and_waits_for_owner(self):
        params = self.patch()
        result = self.run_pipeline(params)
        self.assertEqual(result["status"], "completed")
        self.assertEqual([x["status"] for x in result["steps"]], ["passed", "reviewed"])
        self.assertEqual(self.calls.read_text().splitlines(), ["test", "review"])
        self.assertEqual(worktree_tests.status(self.storage, self.jid, self.sha, "python-unittest")["exit_code"], 0)
        self.assertEqual(worktree_reviewer.status(self.storage, self.jid, self.sha)["report"], "Synthetic review draft")
        self.assertRaises(ValueError, self.web.action, "quality-preview", params)
        self.assertEqual(self.web.action("adoption-status", {"id": self.jid})["status"], "not_started")
        (self.work / "main.py").write_text("value = 3\n")
        self.assertEqual(self.web.action("quality-status", params)["status"], "stale")

    def test_failed_tests_do_not_spend_model_call(self):
        result = self.run_pipeline(self.patch(8))
        self.assertEqual(result["status"], "needs_attention")
        self.assertFalse(result["review_requested"])
        self.assertEqual(self.calls.read_text().splitlines(), ["test"])
        self.assertEqual([x["status"] for x in result["steps"]], ["failed", "not_completed"])
        self.assertEqual(worktree_reviewer.status(self.storage, self.jid, self.sha)["status"], "not_started")

    def test_cancel_before_first_step(self):
        self.patch()
        plan = quality_pipeline.preview(self.storage, self.jid, self.sha, self.discovery)
        stop = threading.Event()
        stop.set()
        result = quality_pipeline.execute(self.storage, self.jid, self.sha, plan["fingerprint"], self.discovery, stop)
        self.assertEqual(result["status"], "cancelled")
        self.assertFalse(self.calls.exists())

    def test_provider_change_invalidates_approved_plan(self):
        params = self.patch()
        plan = self.web.action("quality-preview", params)
        self.stub.write_text(self.stub.read_text() + "# drift\n")
        self.assertRaises(ValueError, self.web.action, "quality-run", dict(params, expected=plan["fingerprint"]))
        self.assertFalse(self.calls.exists())

    def test_quality_http_requires_token_and_exact_fingerprint(self):
        import urllib.request
        import urllib.error
        from agentdesk.server import AppServer
        params = self.patch()
        app = AppServer(self.store, 0)
        app.worktree_web = self.web
        thread = threading.Thread(target=app.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (app.shutdown(), app.server_close(), thread.join(timeout=3)))
        base = "http://127.0.0.1:" + str(app.server_address[1])
        def post(action, body, authorized=True):
            headers = {"Origin": base, "Content-Type": "application/json",
                       "X-AgentDesk-Token": app.token if authorized else "invalid"}
            req = urllib.request.Request(base + "/api/worktrees/" + action, json.dumps(body).encode(), headers=headers)
            with urllib.request.urlopen(req, timeout=10) as response:
                return json.load(response)
        with urllib.request.urlopen(base+"/worktrees", timeout=10) as response:
            self.assertIn(b'id="quality-preview"', response.read())
        with self.assertRaises(urllib.error.HTTPError) as err:
            post("quality-preview", params, False)
        self.assertEqual(err.exception.code, 403)
        self.assertFalse(self.calls.exists())
        plan=post("quality-preview", params)
        with self.assertRaises(urllib.error.HTTPError):
            post("quality-run", dict(params, expected="wrong"))
        self.assertEqual(post("quality-status", params)["status"], "not_started")
        post("quality-run", dict(params, expected=plan["fingerprint"]))
        self.web.thread.join(timeout=15)
        self.assertEqual(post("quality-status", params)["status"], "completed")
        self.assertEqual(self.calls.read_text().splitlines(), ["test", "review"])

    def test_provider_change_after_tests_stops_review(self):
        from unittest.mock import patch as mock
        params = self.patch()
        plan = self.web.action("quality-preview", params)
        original = worktree_tests.execute
        def drift(*args, **kwargs):
            result = original(*args, **kwargs)
            self.stub.write_text(self.stub.read_text() + "# drift after tests\n")
            return result
        with mock("agentdesk.quality_pipeline.worktree_tests.execute", side_effect=drift):
            result = quality_pipeline.execute(self.storage, self.jid, self.sha, plan["fingerprint"], self.discovery)
        self.assertEqual(result["status"], "needs_attention")
        self.assertFalse(result["review_requested"])
        self.assertEqual(self.calls.read_text().splitlines(), ["test"])

    def test_duplicate_quality_confirmation_returns_existing_pipeline(self):
        params=self.patch();plan=self.web.action('quality-preview',params)
        body=dict(params,expected=plan['fingerprint'])
        self.web.action('quality-run',body);self.web.thread.join(timeout=20)
        self.assertFalse(self.web.thread.is_alive())
        recovered=WorktreeWeb(Store(self.store.path),self.storage,self.discovery)
        self.assertEqual(recovered.action('quality-run',body)['status'],'completed')
        self.assertEqual(self.calls.read_text().splitlines(),['test','review'])
        self.assertIsNone(recovered.thread)

    def test_manual_reviewer_and_test_confirmation_are_idempotent(self):
        params=self.patch();test=dict(params,kind='python-unittest')
        plan=self.web.action('test-preview',test);body=dict(test,expected=plan['fingerprint'])
        self.web.action('test-run',body);self.web.thread.join(timeout=15)
        recovered=WorktreeWeb(Store(self.store.path),self.storage,self.discovery)
        self.assertEqual(recovered.action('test-run',body)['status'],'passed')
        plan=self.web.action('reviewer-preview',params);body=dict(params,expected=plan['fingerprint'])
        self.web.action('reviewer-run',body);self.web.thread.join(timeout=15)
        self.assertEqual(recovered.action('reviewer-run',body)['status'],'reviewed')
        self.assertEqual(self.calls.read_text().splitlines(),['test','review'])
        self.assertIsNone(recovered.thread)

    def test_owner_acceptance_requires_all_supported_checks_or_explicit_risk(self):
        from unittest.mock import patch
        params=self.patch();self.run_pipeline(params)
        adoption=dict(params,note='Owner inspected the synthetic review',allow_unverified=False)
        self.assertEqual(self.web.action('adoption-preview',adoption)['manifest']['independent_review'],'reviewed')
        original=worktree_tests.options
        def extra(storage,jid):
            return original(storage,jid)+[{'id':'npm-test','label':'Fixture other check','argv':[sys.executable,'-c','pass']}]
        with patch('agentdesk.worktree_tests.options',side_effect=extra):
            self.assertRaises(ValueError,self.web.action,'adoption-preview',adoption)
            self.assertTrue(self.web.action('adoption-preview',dict(adoption,allow_unverified=True))['manifest']['allow_incomplete_evidence'])
        self.assertEqual(self.web.action('adoption-status',{'id':self.jid})['status'],'not_started')

    def test_quality_cancel_survives_restart_before_dispatch(self):
        from unittest.mock import patch
        params=self.patch();plan=self.web.action('quality-preview',params)
        request=dict(params,expected=plan['fingerprint'])
        original=self.web._action
        def interrupted(action,body):
            if action=='quality-run':raise KeyboardInterrupt
            return original(action,body)
        with patch.object(self.web,'_action',side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):self.web.action('quality-run',request)
        reopened=WorktreeWeb(Store(self.store.path),self.storage,self.discovery)
        cancelled=reopened.action('quality-cancel',params)
        self.assertEqual(cancelled['status'],'interrupted_unknown')
        self.assertTrue(cancelled['cancel_requested'])
        restarted=WorktreeWeb(Store(self.store.path),self.storage,self.discovery)
        receipt=restarted.action('quality-run',request)
        self.assertEqual(receipt['status'],'interrupted_unknown')
        self.assertTrue(receipt['cancel_requested'])
        # Even if the original authorized worker wakes, it must see the marker.
        result=quality_pipeline.execute(self.storage,self.jid,self.sha,plan['fingerprint'],self.discovery)
        self.assertEqual(result['status'],'cancelled')
        self.assertFalse(result['review_requested'])
        self.assertFalse(self.calls.exists())

    def test_other_controller_cancel_between_checks_prevents_review(self):
        from unittest.mock import patch
        params=self.patch();plan=self.web.action('quality-preview',params)
        other=WorktreeWeb(Store(self.store.path),self.storage,self.discovery)
        original=worktree_tests.execute
        def cancel_after_test(*args,**kwargs):
            result=original(*args,**kwargs)
            self.assertEqual(result['status'],'passed')
            self.assertTrue(other.action('quality-cancel',params)['cancel_requested'])
            return result
        with patch('agentdesk.worktree_tests.execute',side_effect=cancel_after_test):
            self.web.action('quality-run',dict(params,expected=plan['fingerprint']))
            self.web.thread.join(timeout=20)
        self.assertFalse(self.web.thread.is_alive())
        receipt=other.action('quality-status',params)
        self.assertEqual(receipt['status'],'cancelled')
        self.assertTrue(receipt['cancel_requested'])
        self.assertFalse(receipt['review_requested'])
        self.assertEqual(self.calls.read_text().splitlines(),['test'])
