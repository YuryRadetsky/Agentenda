"""Claude Code edits and reviews a code task with file tools only; no other provider takes over."""
import json
import sys
import unittest
from unittest.mock import patch

from agentdesk import claude_code, managed_live, worktree_runner
from agentdesk.provider_transport import binary_identity
import test_task_start as start_tests


class ClaudeCodeTests(start_tests.TaskStartTests):
    # Only the fixture is shared; the inherited tests run in their own module.
    for _name in [n for n in dir(start_tests.TaskStartTests) if n.startswith('test_')]:
        locals()[_name] = None
    del _name

    def setUp(self):
        super().setUp()
        self.seen = self.root / 'seen'
        self.claude = self.root / 'fake-claude'
        self.make_claude()
        self.profile = 'default'
        found = {'codex': self.stub, 'claude': self.claude}

        def discovery(provider):
            if not found[provider].exists():
                raise ValueError('Provider CLI not installed or not on PATH')
            extra = {'auth_profile': self.profile} if provider == 'claude' else {}
            return {'identity': binary_identity(found[provider]), 'version': 'fixture'} | extra
        self.web.discovery = discovery
        self.cloud = dict(self.fields)
        self.fields = self.fields | {'agent': 'claude'}

    def make_claude(self, first=8, signed_in=True, subtype='success', weaken_tests=False):
        self.claude.write_text(
            '#!' + sys.executable + '\n'
            'import json,pathlib,sys\n'
            'if sys.argv[1:]==["auth","status"]: print(json.dumps({"loggedIn":' + repr(signed_in) + '})); sys.exit(0)\n'
            'prompt=sys.stdin.read();kind="edit" if "acceptEdits" in sys.argv else "review"\n'
            'with open(' + repr(str(self.seen)) + ',"a") as f: f.write(json.dumps([kind,sys.argv])+"\\n")\n'
            'if kind=="edit":\n'
            ' value=2 if "Bounded repair attempt" in prompt else ' + str(first) + '\n'
            ' pathlib.Path("main.py").write_text(f"value = {value}\\n")\n'
            ' if ' + repr(weaken_tests) + ': pathlib.Path("tests/test_value.py").write_text("")\n'
            'else: assert "+value = 2" in prompt\n'
            'print(json.dumps({"type":"result","subtype":' + repr(subtype) + ',"is_error":' + repr(subtype != 'success') + ',"result":"Claude notes","usage":{"input_tokens":5,"output_tokens":2},"total_cost_usd":0.01}))\n')
        self.claude.chmod(0o700)

    def finish(self, plan):
        started = self.approve(plan)
        self.web.thread.join(timeout=30)
        return self.web.action('task-result', {'id': started['id']})

    def requests(self):
        return [json.loads(line) for line in self.seen.read_text().splitlines()]

    def test_claude_edits_repairs_and_reviews_without_a_shell_or_codex_requests(self):
        plan = self.web.action('task-start-preview', self.fields)
        self.assertEqual((plan['agent'], plan['local_model']), ('claude', None))
        editor = plan['manifest']['editor']['manifest']
        self.assertNotIn('Codex', editor['cost_notice'])
        self.assertIn(self.GOAL, editor['prompt'])
        self.assertFalse(self.seen.exists())
        result = self.finish(plan)
        self.assertEqual((result['status'], result['agent'], result['review'], result['requests']), ('awaiting_owner', 'claude', 'Claude notes', 3), result)
        requests = self.requests()
        self.assertEqual([r[0] for r in requests], ['edit', 'edit', 'review'])
        for kind, argv in requests:
            self.assertIn('--restricted', argv)
            self.assertIn('--safe-mode', argv)   # personal instructions are not in the approved text
            self.assertIn('--strict-mcp-config', argv)
            self.assertIn('--no-session-persistence', argv)
            tools = argv[argv.index('--tools') + 1]
            self.assertEqual(tools, 'Read,Edit,Write,Glob,Grep' if kind == 'edit' else '')
            self.assertIn('--max-budget-usd', argv)
        self.assertEqual(set(self.calls.read_text().split()), {'test'})   # Codex only isolates the tests
        self.assertEqual((self.source / 'main.py').read_text(), 'value = 1\n')
        jobs = managed_live.snapshot(self.store, self.storage)['jobs']
        self.assertEqual(next(j['route']['agent'] for j in jobs if j['id'] == result['id']), 'claude')
        self.assertTrue(self.web.action('task-accept', {'id': result['id'], 'expected': result['expected']})['complete'])
        self.assertEqual((self.source / 'main.py').read_text(), 'value = 2\n')

    def test_readiness_exposes_only_preliminary_data_until_signed_in(self):
        copies = sorted(self.storage.iterdir())
        self.make_claude(signed_in=False)
        blocked = self.web.action('task-start-readiness', self.fields)
        self.assertIn('Claude Code is not signed in', blocked['blocked'])
        self.assertEqual(blocked['files'], ['main.py', 'tests/test_value.py'])
        self.assertEqual(blocked['limits']['max_model_calls'], 3)
        self.assertIn('unittest', blocked['commands'][0])
        for key in ('manifest', 'fingerprint', 'request_id', 'brief'):
            self.assertNotIn(key, blocked)
        self.make_claude(signed_in=True)
        ready = self.web.action('task-start-readiness', self.fields)
        self.assertNotIn('blocked', ready)
        self.assertEqual(ready['limits'], blocked['limits'])
        self.assertIn(self.GOAL, ready['manifest']['editor']['manifest']['prompt'])
        self.assertEqual(self.rows('runs'), [])
        self.assertEqual(sorted(self.storage.iterdir()), copies)
        self.assertFalse(self.calls.exists())
        self.assertFalse(self.seen.exists())

    def test_missing_or_signed_out_claude_is_refused_before_anything_exists(self):
        self.make_claude(signed_in=False)
        with self.assertRaisesRegex(ValueError, 'not signed in; run: claude auth login'):
            self.web.action('task-start-preview', self.fields)
        self.claude.unlink()
        with self.assertRaisesRegex(ValueError, 'Claude Code unavailable'):
            self.web.action('task-start-preview', self.fields)
        self.assertEqual(self.rows('runs'), [])
        self.assertFalse(self.calls.exists())

    def test_approval_names_the_worker(self):
        plan = self.web.action('task-start-preview', self.fields)
        self.assertRaises(ValueError, self.approve, plan, agent=None)
        self.assertRaises(ValueError, self.approve, plan, agent='other')
        self.assertRaises(ValueError, self.web.action, 'task-start-preview', self.fields | {'local_model': 'm:1'})
        self.assertEqual(self.rows('runs'), [])
        codex = self.web.action('task-start-preview', self.cloud)
        self.assertIsNone(codex['agent'])
        self.assertNotEqual(codex['manifest']['editor']['manifest']['identity'], plan['manifest']['editor']['manifest']['identity'])

    def test_failed_request_stops_without_a_retry(self):
        self.make_claude(subtype='error_max_budget_usd')
        result = self.finish(self.web.action('task-start-preview', self.fields))
        self.assertEqual((result['status'], len(self.requests())), ('needs_attention', 1))
        self.assertEqual(worktree_runner.status(self.storage, result['job_id'])['diagnostic'], 'budget')

    def test_manual_review_of_a_stopped_claude_task_never_goes_to_codex(self):
        self.make_claude(first=2, weaken_tests=True)
        result = self.finish(self.web.action('task-start-preview', self.fields))
        self.assertEqual(result['status'], 'needs_attention')
        params = {'id': result['job_id'], 'sha': self.web.action('inspect', {'id': result['job_id']})['patch_sha256']}
        for action in ('reviewer-preview', 'quality-preview'):
            with self.assertRaisesRegex(ValueError, 'approved for'):
                self.web.action(action, params)

    def test_replaced_claude_or_test_sandbox_stops_the_task(self):
        for path in (self.claude, self.stub):
            with self.subTest(path.name):
                plan = self.web.action('task-start-preview', self.fields)
                real = worktree_runner.execute

                def replaced(*args, **kwargs):
                    result = real(*args, **kwargs)
                    path.write_text(path.read_text() + '\n')
                    return result
                with patch('agentdesk.worktree_route.runner.execute', replaced):
                    result = self.finish(plan)
                self.assertEqual((result['status'], result['requests']), ('needs_attention', 1))

    def test_another_claude_account_never_continues_the_task(self):
        plan = self.web.action('task-start-preview', self.fields)
        real = worktree_runner.execute

        def switched(*args, **kwargs):
            result = real(*args, **kwargs)
            self.profile = 'agentdesk'
            return result
        with patch('agentdesk.worktree_route.runner.execute', switched):
            result = self.finish(plan)
        self.assertEqual((result['status'], len(self.requests())), ('needs_attention', 1))

    def test_sign_in_command_names_the_dedicated_profile(self):
        self.make_claude(signed_in=False)
        cli = {'identity': binary_identity(self.claude), 'auth_profile': 'agentdesk'}
        with patch('agentdesk.claude_code.environment', lambda *a: {'PATH': '/usr/bin:/bin'}):
            with self.assertRaisesRegex(ValueError, 'CLAUDE_CONFIG_DIR=~/.claude-agentdesk claude auth login'):
                claude_code.require_login(cli)


if __name__ == '__main__':
    unittest.main()
