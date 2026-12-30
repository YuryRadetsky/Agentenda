"""One owner approval covers the copy, the edit cycle and the review of a code task."""
from unittest.mock import patch

from agentdesk import worktree_adoption, worktree_route
from agentdesk.worktrees import git
from agentdesk.doctor import config_paths, inspect_sources
from test_agentdesk import fixture
import test_worktree_route as route_tests


class TaskStartTests(route_tests.RouteTests):
    # Only the fixture is shared; the inherited route tests run in their own module.
    for _name in [n for n in dir(route_tests.RouteTests) if n.startswith('test_')]:
        locals()[_name] = None
    del _name

    GOAL = 'Исправь значение и проверь тестами'

    def setUp(self):
        super().setUp()
        self.fields = {'project_id': 'fixture', 'goal': self.GOAL, 'kind': 'auto', 'constraints': 'Без новых зависимостей'}

    def commit(self, name, text):
        (self.source / name).write_text(text)
        git(self.source, 'add', '.')
        git(self.source, 'commit', '-m', name)

    def rows(self, table):
        with self.store.connection() as conn:
            return [dict(r) for r in conn.execute('SELECT * FROM ' + table)]

    def approve(self, plan, **changes):
        return self.web.action('task-start', self.fields | {'request_id': plan['request_id'], 'expected': plan['fingerprint']} | changes)

    def test_preview_shows_everything_and_changes_nothing(self):
        copies = sorted(self.storage.iterdir())
        plan = self.web.action('task-start-preview', self.fields)
        self.assertEqual((self.rows('runs'), self.rows('worktree_bindings')), ([], []))
        self.assertEqual(sorted(self.storage.iterdir()), copies)
        self.assertFalse(self.calls.exists())
        manifest = plan['manifest']
        self.assertEqual((manifest['max_model_calls'], manifest['automatic_adoption']), (3, False))
        self.assertIn(self.GOAL, manifest['editor']['manifest']['prompt'])
        self.assertIn('Без новых зависимостей', manifest['editor']['manifest']['prompt'])
        self.assertIn('existing tests', manifest['editor']['manifest']['prompt'])
        self.assertEqual(plan['files'], ['main.py', 'tests/test_value.py'])
        self.assertEqual(plan['commit'], self.base.decode().strip())

    def test_one_approval_runs_the_cycle_once_and_can_be_accepted(self):
        plan = self.web.action('task-start-preview', self.fields)
        started = self.approve(plan)
        self.assertEqual(self.approve(plan)['run_id'], started['run_id'])   # double click
        self.web.thread.join(timeout=30)
        result = self.web.action('route-status', {'id': started['id']})
        self.assertEqual(result['status'], 'awaiting_owner', result)
        self.assertEqual(result['reserved_model_calls'], 3)
        self.assertEqual(self.approve(plan)['run_id'], started['run_id'])   # after completion
        self.assertEqual(self.calls.read_text().splitlines(), ['edit', 'test', 'edit', 'test', 'review'])
        self.assertEqual(len(self.rows('runs')), 1)
        self.assertEqual([t['step_key'] for t in self.rows('tasks')], ['produce', 'review', 'verify', 'accept'])
        self.assertEqual((self.source / 'main.py').read_text(), 'value = 1\n')
        final = {'id': result['final_job_id'], 'sha': result['final_patch_sha256'], 'note': 'Checked', 'allow_unverified': False}
        expected = self.web.action('adoption-preview', final)['fingerprint']
        self.assertEqual(self.web.action('adoption-apply', final | {'expected': expected})['status'], 'applied')
        recorded = worktree_adoption.record_task_result(self.store, self.storage, final['id'], 'Done', True)
        self.assertEqual((recorded['task_status'], recorded['quality_gates_recorded']), ('done', 2))

    def test_changed_project_or_request_needs_a_new_approval(self):
        plan = self.web.action('task-start-preview', self.fields)
        self.assertRaises(ValueError, self.approve, plan, goal='Другая задача')
        self.assertRaises(ValueError, self.approve, plan, request_id='../x')
        copies = sorted(self.storage.iterdir())
        self.commit('main.py', 'value = 3\n')
        self.assertRaises(ValueError, self.approve, plan)
        self.assertEqual((self.rows('runs'), sorted(self.storage.iterdir())), ([], copies))
        self.assertFalse(self.calls.exists())

    def test_reasons_are_known_before_approval(self):
        def refused(text, **changes):
            with self.assertRaisesRegex(ValueError, text):
                self.web.action('task-start-preview', self.fields | changes)
        refused('Only code tasks', kind='research')
        self.commit('.env', 'X=1\n')
        refused('sensitive file')
        blocked = self.web.action('task-start-readiness', self.fields)
        self.assertIn('sensitive file', blocked['blocked'])
        self.assertNotIn('files', blocked)
        self.assertNotIn('fingerprint', blocked)
        git(self.source, 'rm', '-r', '-q', '.env', 'tests')
        git(self.source, 'commit', '-m', 'No tests')
        refused('No supported offline tests')
        plain = self.root / 'plain'
        plain.mkdir()
        with self.store.connection(True) as conn:
            conn.execute("INSERT INTO projects VALUES ('plain','Plain',?,'2026')", (str(plain),))
        refused('not a Git repository', project_id='plain')
        self.assertEqual(self.rows('runs'), [])

    def test_failure_before_the_grant_leaves_no_open_task_and_no_request(self):
        plan = self.web.action('task-start-preview', self.fields)
        with patch.object(worktree_route, 'authorize', side_effect=ValueError('Route plan changed; approve it again')):
            self.assertRaises(ValueError, self.approve, plan)
        self.assertEqual({t['status'] for t in self.rows('tasks')}, {'cancelled'})
        self.assertEqual([b['status'] for b in self.rows('worktree_bindings')], ['released'])
        with self.assertRaisesRegex(ValueError, 'review it again'):   # a repeat must not look like success
            self.approve(plan)
        self.assertFalse(self.calls.exists())

    def test_detected_tests_match_the_future_copy(self):
        # macOS finds Tests/ when asked for tests/, and an empty suite proves nothing.
        git(self.source, 'mv', 'tests', 'moved')
        git(self.source, 'mv', 'moved', 'Tests')
        self.commit('package.json', '{"scripts":{"test":"exit 0"}}')
        with patch('agentdesk.worktree_tests.shutil.which', lambda name, path=None: '/usr/bin/true' if name == 'npm' else None):
            plan = self.web.action('task-start-preview', self.fields)
            self.assertEqual(plan['tests'], ['npm test'])
            self.assertIn(self.approve(plan)['status'], ('starting', 'running'))
            self.web.thread.join(timeout=30)

    def test_registered_role_instructions_are_part_of_the_approval(self):
        registry = self.root / 'registry'
        registry.mkdir()
        team, projects, flow = fixture(registry)
        for name in ('claude', 'codex'):
            (registry / name).mkdir()
        (registry / 'codex' / 'engineer.toml').write_text(
            'name="engineer"\ndescription="Synthetic"\nmodel="inherit"\ndeveloper_instructions="Synthetic engineer rules"\n')
        config = config_paths(team, projects, flow, registry / 'claude', registry / 'codex')
        found = inspect_sources(config)
        self.store.import_inventory(found['definitions'], found['projects'], found['workflow'], config)
        plan = self.web.action('task-start-preview', self.fields)
        self.assertIn('Synthetic engineer rules', plan['manifest']['editor']['manifest']['prompt'])
        self.assertIn(self.approve(plan)['status'], ('starting', 'running'))
        self.web.thread.join(timeout=30)
        self.assertEqual(self.web.action('route-status', {'id': plan['request_id']})['status'], 'awaiting_owner')

    def test_role_without_instructions_is_limited_to_the_code_cycle(self):
        started = self.approve(self.web.action('task-start-preview', self.fields))
        self.web.thread.join(timeout=30)
        task = next(t for t in self.rows('tasks') if t['step_key'] == 'produce')
        self.store.provider_execution.discovery = self.discovery
        with self.assertRaisesRegex(ValueError, 'code cycle'):
            self.store.provider_execution.plan(task['id'], 'codex', 'engineer', 'Text', 30, False)
        self.assertEqual(started['run_id'], task['run_id'])

    def test_failure_while_saving_the_task_removes_the_unused_copy(self):
        plan = self.web.action('task-start-preview', self.fields)
        copies = sorted(self.storage.iterdir())
        with patch('agentdesk.orchestration.insert', self.failing_insert()):
            self.assertRaises(ValueError, self.approve, plan)
        self.assertEqual((self.rows('runs'), sorted(self.storage.iterdir())), ([], copies))
        self.assertEqual(self.approve(plan)['status'], 'starting')
        self.web.thread.join(timeout=30)

    def failing_insert(self):
        from agentdesk.orchestration import insert
        calls = []
        def attempt(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:   # the first call belongs to the rolled-back preview
                raise ValueError('Database is busy; try again')
            return insert(*args, **kwargs)
        return attempt
