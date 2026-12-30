"""The owner reviews, accepts, rejects or closes a code task from one screen."""
import os
import threading
import time
import unittest
from unittest.mock import patch

from agentdesk import managed_live, worktree_adoption
from agentdesk.worktrees import git
import test_task_start as start_tests


class TaskResultTests(start_tests.TaskStartTests):
    # Only the fixture is shared; the inherited tests run in their own module.
    for _name in [n for n in dir(start_tests.TaskStartTests) if n.startswith('test_')]:
        locals()[_name] = None
    del _name

    def run_task(self, **stub):
        if stub:
            self.make_stub(**stub)
        self.started = self.approve(self.web.action('task-start-preview', self.fields))
        self.web.thread.join(timeout=30)
        return self.result()

    def result(self):
        return self.web.action('task-result', {'id': self.started['id']})

    def statuses(self):
        return {t['step_key']: t['status'] for t in self.rows('tasks')}

    def live(self):
        jobs = managed_live.snapshot(self.store, self.storage)['jobs']
        return {j['id']: j for j in jobs if j['run_id'] == self.started['run_id']}

    def test_result_shows_the_evidence_and_one_acceptance_closes_the_task(self):
        result = self.run_task()
        self.assertEqual(result['status'], 'awaiting_owner')
        self.assertEqual([c['path'] for c in result['changes']], ['main.py'])
        self.assertIn('+value = 2', result['patch'])
        log = self.web.action('test-status', {'id': result['job_id'], 'sha': result['patch_sha256'], 'kind': 'python-unittest'})
        self.assertEqual(log['exit_code'], 0)
        self.assertIn('unittest', log['command'])
        self.assertEqual([(c['kind'], c['status']) for c in result['checks']],
                         [('python-unittest', 'passed'), ('independent_review', 'reviewed')])
        self.assertEqual(result['review'], 'Synthetic independent review')
        self.assertEqual((self.source / 'main.py').read_text(), 'value = 1\n')
        self.assertRaises(ValueError, self.web.action, 'task-accept', {'id': result['id'], 'expected': 'bad'})
        self.assertEqual((self.source / 'main.py').read_text(), 'value = 1\n')
        accept = {'id': result['id'], 'expected': result['expected']}
        self.assertTrue(self.web.action('task-accept', accept)['complete'])
        self.assertEqual((self.source / 'main.py').read_text(), 'value = 2\n')
        self.assertEqual(git(self.source, 'rev-parse', 'HEAD'), self.base)
        self.assertEqual(set(self.statuses().values()), {'done'})
        self.assertTrue(self.web.action('task-accept', accept)['complete'])   # double click
        self.assertEqual(self.result()['status'], 'applied')

    def test_blocked_acceptance_names_the_reason_and_changes_nothing(self):
        self.run_task(first_fail=False)
        (self.source / 'main.py').write_text('value = 5\n')
        result = self.result()
        self.assertIsNone(result['expected'])
        self.assertIn('source_checkout_dirty', result['blocked'])
        self.assertRaises(ValueError, self.web.action, 'task-accept', {'id': result['id'], 'expected': ''})
        self.assertEqual((self.source / 'main.py').read_text(), 'value = 5\n')
        self.assertEqual(self.statuses()['produce'], 'pending')
        git(self.source, 'checkout', '--', 'main.py')
        self.assertTrue(self.result()['expected'])

    def test_new_source_commit_keeps_review_evidence_and_blocks_acceptance(self):
        original = self.run_task(first_fail=False)
        git(self.source, 'commit', '--allow-empty', '-m', 'Project advanced')
        advanced = git(self.source, 'rev-parse', 'HEAD').decode().strip()
        blocked = self.result()
        self.assertIsNone(blocked['expected'])
        self.assertIn('source_commit_changed', blocked['blocked'])
        self.assertEqual((blocked['base'], blocked['current_commit']), (self.base.decode().strip(), advanced))
        self.assertEqual((blocked['checks'], blocked['patch'], blocked['review']),
                         (original['checks'], original['patch'], original['review']))
        with self.assertRaisesRegex(ValueError, 'source_commit_changed'):
            self.web.action('task-accept', {'id': original['id'], 'expected': original['expected']})
        self.assertEqual((self.source / 'main.py').read_text(), 'value = 1\n')
        git(self.source, 'checkout', '--detach', self.base.decode().strip())
        self.assertTrue(self.result()['expected'])

    def test_changed_candidate_does_not_inherit_passing_checks(self):
        original = self.run_task(first_fail=False)
        from agentdesk.worktrees import load
        _, _, work = load(self.storage, original['job_id'])
        (work / 'main.py').write_text('value = 7\n')
        changed = self.result()
        self.assertIsNone(changed['expected'])
        self.assertEqual(changed['blocked'], 'Reviewed patch changed')
        self.assertTrue(all(c['status']=='stale' and not c['verified'] for c in changed['checks']))
        self.assertEqual((self.source / 'main.py').read_text(), 'value = 1\n')

    def test_interrupted_acceptance_is_finished_without_a_second_application(self):
        result = self.run_task(first_fail=False)
        accept = {'id': result['id'], 'expected': result['expected']}
        with patch.object(worktree_adoption, 'record_task_result', side_effect=ValueError('Database is busy; try again')):
            self.assertRaises(ValueError, self.web.action, 'task-accept', accept)
        self.assertEqual((self.source / 'main.py').read_text(), 'value = 2\n')
        self.assertEqual(self.result()['status'], 'applied')
        self.assertFalse(self.result()['closed'])
        self.assertTrue(self.web.action('task-accept', {'id': result['id'], 'expected': ''})['complete'])
        self.assertTrue(self.result()['closed'])

    def test_resaved_but_unchanged_file_does_not_block_acceptance(self):
        self.run_task(first_fail=False)
        os.utime(self.source / 'main.py', (1_600_000_000, 1_600_000_000))   # also a copied or restored project
        index = (self.source / '.git' / 'index').read_bytes()
        result = self.result()
        self.assertIsNone(result['blocked'])
        self.assertEqual((self.source / '.git' / 'index').read_bytes(), index)   # looking changes nothing
        self.assertTrue(self.web.action('task-accept', {'id': result['id'], 'expected': result['expected']})['complete'])
        self.assertEqual((self.source / 'main.py').read_text(), 'value = 2\n')

    def test_reject_keeps_the_project_and_the_history(self):
        result = self.run_task()
        self.web.action('task-reject', {'id': result['id']})
        self.assertEqual((self.source / 'main.py').read_text(), 'value = 1\n')
        self.assertEqual(set(self.statuses().values()), {'cancelled'})
        self.assertEqual({j['status'] for j in self.live().values()}, {'released'})
        self.assertRaises(ValueError, self.web.action, 'task-accept', {'id': result['id'], 'expected': result['expected']})
        self.web.action('task-reject', {'id': result['id']})   # double click
        self.assertTrue(self.result()['closed'])

    def test_stopped_task_explains_itself_and_can_be_closed(self):
        result = self.run_task(first_fail=False, weaken_tests=True)
        self.assertEqual(result['status'], 'needs_attention')
        self.assertIn('Existing tests', result['error'])
        self.assertIsNone(result['expected'])
        self.assertRaises(ValueError, self.web.action, 'task-accept', {'id': result['id'], 'expected': ''})
        self.web.action('task-reject', {'id': result['id']})
        self.assertEqual(set(self.statuses().values()), {'cancelled'})

    def test_unverified_application_is_never_closed_as_unchanged(self):
        from agentdesk import worktree_bindings
        result = self.run_task(first_fail=False)
        with patch.object(worktree_bindings, 'release', side_effect=ValueError('Database is busy; try again')):
            self.assertRaises(ValueError, self.web.action, 'task-accept', {'id': result['id'], 'expected': result['expected']})
        self.assertEqual((self.source / 'main.py').read_text(), 'value = 2\n')
        self.assertTrue(self.result()['touched'])
        self.assertIsNone(self.result()['expected'])
        with self.assertRaisesRegex(ValueError, 'may already contain'):
            self.web.action('task-reject', {'id': result['id']})
        self.assertEqual(self.statuses()['produce'], 'pending')
        self.web.action('task-reject', {'id': result['id'], 'touched': True})
        self.assertEqual(set(self.statuses().values()), {'cancelled'})

    def test_task_interrupted_by_a_server_crash_closes_once_its_process_is_gone(self):
        from agentdesk import worktree_runner
        from agentdesk.store import Store
        from agentdesk.worktree_web import WorktreeWeb
        from agentdesk.worktrees import load
        with patch('agentdesk.worktree_web.threading.Thread'):   # approved, but the server dies before the worker runs
            self.started = self.approve(self.web.action('task-start-preview', self.fields))
        jid = self.started['id']
        with self.store.connection(True) as conn:
            conn.execute("UPDATE worktree_bindings SET status='running' WHERE id=?", (jid,))
        old = time.time() - 30
        worktree_runner.save_state(load(self.storage, jid)[1], {'status': 'running', 'started_at': old, 'heartbeat': old, 'supervisor_pgid': 99999})
        self.web = WorktreeWeb(Store(self.store.path), self.storage, self.discovery)
        self.assertEqual(self.result()['status'], 'interrupted_unknown')
        with patch('agentdesk.worktree_runner.os.killpg', return_value=None):
            self.assertRaises(ValueError, self.web.action, 'task-reject', {'id': jid})
        self.assertEqual(self.statuses()['produce'], 'pending')
        with patch('agentdesk.worktree_runner.os.killpg', side_effect=ProcessLookupError):
            self.web.action('task-reject', {'id': jid})
        self.assertEqual(set(self.statuses().values()), {'cancelled'})
        self.assertEqual({j['status'] for j in self.live().values()}, {'released'})

    def test_manual_workflow_keeps_its_own_steps(self):
        from agentdesk import task_start
        result = self.run_task(first_fail=False)
        with patch.object(task_start, 'identity', return_value='another-run'):
            self.assertFalse(self.live()[result['id']]['route']['one_approval'])
            for action, body in (('task-reject', {}), ('task-result', {}), ('task-accept', {'expected': result['expected']})):
                self.assertRaises(ValueError, self.web.action, action, body | {'id': result['id']})
        self.assertTrue(self.live()[result['id']]['route']['one_approval'])
        self.assertEqual(self.statuses()['produce'], 'pending')

    def test_running_task_can_be_stopped_but_not_closed(self):
        release = threading.Event()
        from agentdesk import worktree_runner
        real = worktree_runner.execute

        def slow(*args, **kwargs):
            release.wait(20)
            return real(*args, **kwargs)
        with patch('agentdesk.worktree_route.runner.execute', slow):
            self.started = self.approve(self.web.action('task-start-preview', self.fields))
            deadline = time.time() + 10
            while time.time() < deadline and self.result()['stage'] != 'editing':
                time.sleep(.05)
            self.assertRaises(ValueError, self.web.action, 'task-reject', {'id': self.started['id']})
            self.web.action('route-cancel', {'id': self.started['id']})
            release.set()
            self.web.thread.join(timeout=30)
        self.assertEqual(self.result()['status'], 'cancelled')
        self.assertFalse(self.calls.exists())

    def test_live_snapshot_links_the_route_to_its_current_copy(self):
        result = self.run_task()
        jobs = self.live()
        self.assertEqual(jobs[self.started['id']]['route']['job_id'], result['job_id'])
        self.assertIn(result['job_id'], jobs)
        self.assertNotEqual(result['job_id'], self.started['id'])


if __name__ == '__main__':
    unittest.main()
