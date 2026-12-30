"""A code task can run on an installed Ollama model and never falls back to the cloud."""
import json
import pathlib
import unittest
from unittest.mock import patch

from agentdesk import local_model, managed_live, worktree_reviewer, worktree_runner
import test_task_start as start_tests

MODEL = 'fixture-coder:9b'


def entry(name, **changes):
    return {'name': name, 'digest': 'd1', 'size': 5_000_000_000, 'capabilities': ['completion', 'tools']} | changes


class FakeOllama:
    models = []

    def request(self, path, payload=None):
        assert path == '/api/tags'
        if self.models is None:
            raise ValueError('Local Ollama unavailable or timed out; no model downloaded')
        return {'models': self.models}


class LocalModelTests(start_tests.TaskStartTests):
    # Only the fixture is shared; the inherited tests run in their own module.
    for _name in [n for n in dir(start_tests.TaskStartTests) if n.startswith('test_')]:
        locals()[_name] = None
    del _name

    def setUp(self):
        super().setUp()
        FakeOllama.models = [entry(MODEL)]
        patcher = patch('agentdesk.local_model.LocalPlanner', FakeOllama)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cloud = dict(self.fields)
        self.fields = self.fields | {'local_model': MODEL}
        self.seen = self.root / 'seen'

    def make_stub(self, **options):
        super().make_stub(**options)
        # Codex reports missing model metadata as a warning before the turn starts.
        warning = {'type': 'item.completed', 'item': {'type': 'error', 'severity': 'warning', 'message': 'Model metadata not found'}}
        text = self.stub.read_text().replace('prompt=sys.stdin.read()\n', 'prompt=sys.stdin.read()\n'
            'home=os.environ.get("CODEX_HOME")\n'
            'with open(' + repr(str(self.root / 'seen')) + ',"a") as f: f.write(json.dumps([kind,sys.argv,home,home and os.listdir(home)])+"\\n")\n'
            'print(json.dumps(' + repr(warning) + '))\n', 1)
        self.stub.write_text(text)

    def finish(self, plan):
        started = self.approve(plan)
        self.web.thread.join(timeout=30)
        return self.web.action('task-result', {'id': started['id']})

    def requests(self):
        return [json.loads(line) for line in self.seen.read_text().splitlines()]

    def test_only_local_models_that_can_use_tools_are_offered(self):
        FakeOllama.models = [entry(MODEL), entry('cloud:1t', remote_host='https://ollama.com'), entry('cloud2:1t', remote_model='x'),
                             entry('embed:1', capabilities=['embedding']), entry('chat:1', capabilities=['completion']),
                             entry('bad name'), entry('nodigest:1', digest=''), {'name': None}, 'x']
        self.assertEqual(self.web.action('local-models', {}), {'models': [{'name': MODEL, 'size': 5_000_000_000}]})
        FakeOllama.models = None
        self.assertEqual(self.web.action('local-models', {}), {'models': []})

    def test_every_request_of_the_cycle_stays_on_this_mac(self):
        plan = self.web.action('task-start-preview', self.fields)
        self.assertEqual(plan['local_model'], MODEL)
        editor = plan['manifest']['editor']['manifest']
        self.assertEqual(editor['timeout_seconds'], 600)
        self.assertNotIn('signed-in', editor['cost_notice'])
        result = self.finish(plan)
        self.assertEqual((result['status'], result['local_model']), ('awaiting_owner', MODEL), result)
        requests = self.requests()
        self.assertEqual([r[0] for r in requests], ['edit', 'edit', 'review'])
        for kind, argv, home, files in requests:
            self.assertEqual(argv[argv.index('--local-provider') + 1], 'ollama')
            self.assertIn('--oss', argv)
            self.assertEqual(argv[argv.index('--model') + 1], MODEL)
            self.assertEqual(files, [])                             # no signed-in account to fall back to
            self.assertFalse(pathlib.Path(home).exists())           # removed afterwards
        jobs = managed_live.snapshot(self.store, self.storage)['jobs']
        self.assertEqual(next(j['route']['local_model'] for j in jobs if j['id'] == result['id']), MODEL)
        self.assertTrue(self.web.action('task-accept', {'id': result['id'], 'expected': result['expected']})['complete'])

    def test_codex_tasks_are_unchanged(self):
        self.fields = self.cloud
        plan = self.web.action('task-start-preview', self.fields)
        result = self.finish(plan)
        self.assertEqual((plan['local_model'], result['local_model'], result['status']), (None, None, 'awaiting_owner'))
        for kind, argv, home, files in self.requests():
            self.assertNotIn('--oss', argv)
            self.assertIsNone(home)

    def test_missing_or_changed_model_never_starts(self):
        plan = self.web.action('task-start-preview', self.fields)
        for models in (None, [], [entry(MODEL, digest='d2')], [entry(MODEL, remote_host='https://ollama.com')]):
            FakeOllama.models = models
            self.assertRaises(ValueError, self.approve, plan)
        FakeOllama.models = [entry(MODEL)]
        self.assertRaises(ValueError, self.approve, plan, local_model=None)   # approved for this Mac, not for the cloud
        self.assertRaises(ValueError, self.web.action, 'task-start-preview', self.fields | {'local_model': 'other:1'})
        self.assertEqual(self.rows('runs'), [])
        self.assertFalse(self.calls.exists())

    def test_model_replaced_during_the_work_stops_before_the_next_request(self):
        plan = self.web.action('task-start-preview', self.fields)
        real = worktree_runner.execute

        def replaced(*args, **kwargs):
            result = real(*args, **kwargs)
            FakeOllama.models = [entry(MODEL, digest='d2')]
            return result
        with patch('agentdesk.worktree_route.runner.execute', replaced):
            result = self.finish(plan)
        self.assertEqual(result['status'], 'needs_attention')
        self.assertEqual([r[0] for r in self.requests()], ['edit'])

    def test_manual_review_of_a_stopped_local_task_never_reaches_the_cloud(self):
        self.make_stub(first_fail=False, weaken_tests=True)
        result = self.finish(self.web.action('task-start-preview', self.fields))
        self.assertEqual(result['status'], 'needs_attention')
        params = {'id': result['job_id'], 'sha': self.web.action('inspect', {'id': result['job_id']})['patch_sha256']}
        for action in ('reviewer-preview', 'quality-preview'):
            with self.assertRaisesRegex(ValueError, 'approved for'):
                self.web.action(action, params)

    def test_long_local_review_is_not_reported_as_lost(self):
        plan = self.web.action('task-start-preview', self.fields)
        ages = {}
        real = worktree_reviewer.inspect

        def during(storage, jid):   # the review receipt says "running" at this point
            for path in (self.storage / jid).glob('reviewer-*.json'):
                state = json.loads(path.read_text())
                if state['status'] == 'running':
                    for age in (200, 400):
                        jobs = managed_live.snapshot(self.store, self.storage, clock=lambda: state['started_at'] + age)['jobs']
                        ages[age] = next(j for j in jobs if j['id'] == jid)['review'][0]['status']
            return real(storage, jid)
        with patch.object(worktree_reviewer, 'inspect', during):
            self.finish(plan)
        self.assertEqual(ages, {200: 'running', 400: 'interrupted_unknown'})

    def test_real_errors_are_not_mistaken_for_warnings(self):
        ok = [{'type': 'turn.started'}, {'type': 'turn.completed'}]
        raw = lambda *items: '\n'.join(json.dumps(i) for i in items).encode()
        for item in ({'type': 'error', 'message': 'x'}, {'type': 'error', 'severity': 'error'}):
            self.assertRaises(ValueError, worktree_runner.read_events, raw(*ok, {'type': 'item.completed', 'item': item}))
            self.assertRaises(ValueError, worktree_reviewer.parse_output, 'codex', raw(*ok, {'type': 'item.completed', 'item': item}))


if __name__ == '__main__':
    unittest.main()
