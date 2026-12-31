"""A session continues in the other app: right folder, readable history, no duplicates."""
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from agentdesk import session_transfer as transfer
from agentdesk.live import project_slug

SID = '7b68e924-fb47-45f1-8aed-75b87297aa7f'
THREAD = '01a2c894-0dd1-7db1-9cb0-f3a354bb8df8'


class SessionTransferTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        self.shop, self.notes, self.chat = (self.home / n for n in ('shop', 'notes', 'new-chat'))
        for folder in (self.shop, self.notes):
            folder.mkdir()
            subprocess.run(['git', 'init', '-q', '-b', 'main', str(folder)], check=True)
        self.chat.mkdir()

    def write(self, path, rows):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(''.join(json.dumps(r) + '\n' for r in rows))
        return path

    def claude(self, *rows, cwd=None):
        base = {'cwd': str(cwd or self.home), 'sessionId': SID, 'timestamp': '2026-12-08T10:00:00.000Z'}
        out = [base | {'type': role, 'message': {'role': role, 'content': content}} | extra for role, content, extra in rows]
        return self.write(self.home / '.claude/projects/any' / (SID + '.jsonl'), out)

    def codex(self, *messages, cwd=None, files=(), commands=()):
        rows = [{'type': 'session_meta', 'payload': {'id': THREAD, 'cwd': str(cwd or self.chat)}}]
        rows += [{'timestamp': '2026-12-08T10:00:0%d.000Z' % (i % 10), 'type': 'response_item', 'payload': {
            'type': 'message', 'role': role, 'content': [{'type': 'input_text', 'text': text}]}} for i, (role, text) in enumerate(messages)]
        item = lambda value: {'type': 'event_msg', 'payload': {'type': 'item_completed', 'item': value}}
        rows += [item({'type': 'FileChange', 'changes': {str(f): {}}}) for f in files]
        rows += [item({'type': 'CommandExecution', 'cwd': str(c)}) for c in commands]
        return self.write(self.home / '.codex/sessions/2026/12/08' / ('rollout-2026-12-08T10-00-00-' + THREAD + '.jsonl'), rows)

    def read(self, provider):
        return transfer.read(provider, SID if provider == 'claude' else THREAD, self.home)

    def go(self, folder=None):
        return transfer.continue_in_claude(THREAD, folder or self.shop, self.home)

    def rows(self, result):
        path = self.home / '.claude/projects' / project_slug(self.shop) / (result['session_id'] + '.jsonl')
        return path, [json.loads(x) for x in path.read_text().splitlines()]

    def test_claude_history_has_only_the_conversation(self):
        text = lambda value: [{'type': 'text', 'text': value}]
        self.claude(
            ('user', '<system-reminder>\nhidden\n</system-reminder>\nAdd a discount', {}),
            ('assistant', [{'type': 'thinking', 'thinking': 'x'}, {'type': 'text', 'text': 'Editing.'},
                           {'type': 'tool_use', 'name': 'Edit', 'input': {'file_path': str(self.shop / 'cart.py')}}], {}),
            ('user', [{'type': 'tool_result', 'content': 'tool output'}], {}),
            ('user', 'meta', {'isMeta': True}), ('assistant', text('side'), {'isSidechain': True}),
            ('user', 'summary', {'isCompactSummary': True}),
            ('user', 'Add a discount', {'type': 'api-request-blob'}),                  # a service copy of the request
            ('assistant', text("You've hit your limit"), {'isApiErrorMessage': True}))
        session = self.read('claude')
        self.assertEqual([(m['role'], m['text']) for m in session['messages']], [('user', 'Add a discount'), ('assistant', 'Editing.')])
        self.assertEqual(session['files'], [str(self.shop / 'cart.py')])

    def test_the_owners_words_survive_the_filters(self):
        self.claude(
            ('user', '<command-message>fix</command-message>\n<command-name>/fix</command-name>\n<command-args>the cart</command-args>', {}),
            ('user', 'Remove <system-reminder> from the output and </system-reminder> too', {}),
            ('user', '<task-notification>done</task-notification>', {}),
            ('user', 'broken emoji \ud83d', {}))
        texts = [m['text'] for m in self.read('claude')['messages']]
        self.assertEqual(texts, ['/fix the cart', 'Remove <system-reminder> from the output and </system-reminder> too', 'broken emoji ?'])

    def test_one_project_reached_through_a_link_is_still_one(self):
        (self.home / 'alias').symlink_to(self.shop)
        self.codex(('user', 'Hello'), files=[self.shop / 'a.py', self.home / 'alias/b.py'])
        self.assertEqual(self.read('codex')['project'], str(self.shop))

    def test_a_blocked_target_is_an_error_not_a_dead_link(self):
        self.codex(('user', 'Hello'))
        blocked = self.home / '.claude/projects' / project_slug(self.shop)
        blocked.parent.mkdir(parents=True)
        blocked.write_text('x')
        self.assertRaises(ValueError, self.go)

    def test_codex_history_drops_context_and_import_marks(self):
        self.codex(('developer', 'rules'), ('user', '<environment_context>x</environment_context>'), ('user', '# AGENTS.md instructions for x'),
                   ('user', '<div> is not closed'),
                   ('assistant', 'Editing.\n\n[external_agent_tool_call: Edit]\nfile: %s\n[/external_agent_tool_call]' % (self.shop / 'cart.py')),
                   ('assistant', '[external_agent_tool_result]\nok\n[/external_agent_tool_result]'), ('assistant', '<EXTERNAL SESSION IMPORTED>'))
        session = self.read('codex')
        self.assertEqual([m['text'] for m in session['messages']], ['<div> is not closed', 'Editing.'])
        self.assertEqual(session['files'], [str(self.shop / 'cart.py')])

    def test_folder_comes_from_edited_files_not_from_where_the_chat_began(self):
        cases = [
            (dict(files=[self.shop / 'a/b.py', self.shop / 'c.py']), self.shop),
            (dict(files=['c.py'], cwd=self.notes), self.notes),                     # relative to the session folder
            (dict(commands=[self.shop, self.shop]), self.shop),                      # nothing edited
            (dict(files=[self.shop / 'c.py'], commands=[self.notes] * 9), self.shop),  # edits outweigh commands
            (dict(files=[self.shop / 'c.py', self.notes / 'd.py']), None),            # two projects: ask
            (dict(files=[self.home / 'loose.txt']), None),
            (dict(), None),                                                         # new-chat is not a project
            (dict(cwd=self.notes), self.notes),
        ]
        for fields, expected in cases:
            with self.subTest(fields=fields):
                self.codex(('user', 'Hello'), **fields)
                self.assertEqual(self.read('codex')['project'], str(expected) if expected else None)

    def test_a_home_folder_under_git_is_not_a_project(self):
        subprocess.run(['git', 'init', '-q', str(self.home)], check=True)
        self.codex(('user', 'Hello'), files=[self.home / 'loose.txt'])
        self.assertIsNone(self.read('codex')['project'])

    def test_claude_gets_a_new_session_with_history_dates_and_project_state(self):
        source = self.codex(('user', 'Add search'), ('user', 'Quickly'), ('assistant', 'Done. Tests remain.'))
        before = source.read_bytes()
        (self.shop / 'AGENTS.md').write_text('rules')
        result = self.go()
        path, rows = self.rows(result)
        self.assertTrue(result['created'])
        self.assertEqual(result['link'], 'claude://resume?session=' + result['session_id'])
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual([p.name for p in path.parent.iterdir()], [path.name])       # no temporary file left
        talk = [r for r in rows if r['type'] in ('user', 'assistant')]
        self.assertEqual([r['type'] for r in talk], ['user', 'assistant', 'user'])
        self.assertEqual(talk[0]['message']['content'], 'Add search\n\nQuickly')
        self.assertEqual(talk[1]['timestamp'], '2026-12-08T10:00:02.000Z')
        self.assertEqual({r['cwd'] for r in talk}, {str(self.shop)})
        self.assertEqual([r['parentUuid'] for r in talk], [None] + [r['uuid'] for r in talk[:-1]])
        for word in ('main', 'AGENTS.md'):
            self.assertIn(word, talk[-1]['message']['content'])

    def test_second_press_reopens_and_new_work_makes_one_new_session(self):
        talk = [('user', 'Add search'), ('assistant', 'Done.')]
        self.codex(*talk)
        first = self.go()
        path, _ = self.rows(first)
        with path.open('a') as f:
            f.write('{"type":"user","message":{"role":"user","content":"written in Claude"}}\n')
        again = self.go()
        self.assertEqual((again['session_id'], again['created']), (first['session_id'], False))
        self.assertIn('written in Claude', path.read_text())                        # the owner's work stays
        self.codex(*talk, ('user', 'More'), ('assistant', 'More done.'))
        later = self.go()
        self.assertNotEqual(later['session_id'], first['session_id'])
        texts = [r['message']['content'] for r in self.rows(later)[1] if r['type'] == 'user']
        self.assertEqual(texts.count('Add search'), 1)

    def test_a_long_history_keeps_the_newest_part_and_says_so(self):
        self.codex(('user', 'OLDEST'), ('assistant', 'x' * transfer.MAX_TEXT), ('user', 'NEWEST'))
        text = json.dumps(self.rows(self.go())[1][1:])                              # the title keeps the first request
        self.assertNotIn('OLDEST', text)
        self.assertIn('NEWEST', text)
        self.assertIn(THREAD, text)                                                  # where the full history is

    def test_unsafe_or_missing_input_writes_nothing(self):
        self.codex(('user', 'Hello'))
        (self.home / 'file').write_text('x')
        for folder in (self.home / 'file', self.home / 'missing', 'relative'):
            with self.subTest(folder=folder):
                self.assertRaises(ValueError, self.go, folder)
        self.assertRaises(ValueError, transfer.continue_in_claude, '../../x', self.shop, self.home)
        self.assertRaises(ValueError, transfer.read, 'codex', SID, self.home)
        self.codex()
        self.assertRaises(ValueError, self.go)                                       # nothing to continue
        self.assertFalse((self.home / '.claude/projects').exists())

    def test_a_folder_without_git_still_works(self):
        self.codex(('user', 'Hello'))
        self.assertTrue(self.go(self.chat)['created'])

    def test_symlinked_log_is_refused(self):
        real = self.codex(('user', 'Hello'))
        moved = self.home / 'moved.jsonl'
        os.rename(real, moved)
        real.symlink_to(moved)
        self.assertRaises(ValueError, self.read, 'codex')


# Answers like `codex app-server`: imports a session, then takes a new folder for it.
FAKE_CODEX = """#!%s
import datetime, json, os, sys
home = os.environ['HOME']; thread = '%s'
log = home + '/.codex/sessions/2026/12/08/rollout-2026-12-08T10-00-00-' + thread + '.jsonl'
say = lambda value: print(json.dumps(value), flush=True)
for line in sys.stdin:
    ask = json.loads(line); method = ask['method']; result = {}
    if method == 'externalAgentConfig/import':
        source = ask['params']['migrationItems'][0]['details']['sessions'][0]['path']
        done = os.path.exists(log)
        if not done:
            os.makedirs(os.path.dirname(log))
            rows = [{'type': 'session_meta', 'payload': {'id': thread, 'cwd': home}}]
            for r in map(json.loads, open(source)):
                text = r['message']['content']
                said = datetime.datetime.fromisoformat(r['timestamp'].replace('Z', '+00:00')).timestamp()
                turn = lambda kind, **more: rows.append({'type': 'event_msg', 'payload': {'type': kind, 'turn_id': 'external-import-turn-1'} | more})
                turn('task_started')
                rows.append({'type': 'response_item', 'payload': {'type': 'message', 'role': r['type'], 'content': [{'type': 'input_text', 'text': text}]}})
                turn('task_complete', completed_at=said)
            open(log, 'w').write(''.join(json.dumps(r) + '\\n' for r in rows))
            json.dump({'records': [{'source_path': source, 'imported_thread_id': thread}]}, open(home + '/.codex/external_agent_session_imports.json', 'w'))
        say({'id': ask['id'], 'result': {}})
        say({'method': 'externalAgentConfig/import/completed', 'params': {'itemTypeResults': [{'successes': [] if done else [{'target': thread}], 'failures': []}]}})
        continue
    if method == 'thread/resume':
        open(home + '/resumed', 'w').write(ask['params']['cwd'])
        result = {'cwd': ask['params']['cwd']}
    if 'id' in ask: say({'id': ask['id'], 'result': result})
""" % (sys.executable, THREAD)


class ContinueInCodexTests(SessionTransferTests):
    for _name in [n for n in dir(SessionTransferTests) if n.startswith('test_')]:
        locals()[_name] = None
    del _name

    def setUp(self):
        super().setUp()
        binary = self.home / 'fake-codex'
        binary.write_text(FAKE_CODEX)
        binary.chmod(0o755)
        patcher = patch.object(transfer, 'codex_binary', return_value=str(binary))
        patcher.start()
        self.addCleanup(patcher.stop)

    def go(self):
        return transfer.continue_in_codex(SID, self.shop, self.home)

    def test_codex_imports_the_session_and_works_in_the_project_folder(self):
        source = self.claude(('user', 'Add search', {}), ('assistant', 'Done.', {}))
        before = source.read_bytes()
        result = self.go()
        self.assertEqual((result['session_id'], result['link']), (THREAD, 'codex://threads/' + THREAD))
        self.assertEqual((self.home / 'resumed').read_text(), str(self.shop))
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(self.go()['session_id'], THREAD)                            # already imported
        work, = transfer.listing(('claude', 'codex'), self.home)
        self.assertEqual((work['provider'], work['both']), ('claude', True))          # nothing was written in Codex yet

    def test_codex_is_told_about_rules_it_does_not_read_itself(self):
        self.claude(('user', 'Add search', {}))
        self.assertIsNone(self.go()['rules'])
        (self.shop / 'CLAUDE.md').write_text('x')
        self.assertEqual(self.go()['rules'], 'CLAUDE.md')
        (self.shop / 'AGENTS.md').write_text('x')
        self.assertIsNone(self.go()['rules'])

    def test_work_that_codex_did_not_take_is_an_error_not_an_old_session(self):
        self.claude(('user', 'Add search', {}))
        self.go()
        self.claude(('user', 'Add search', {}), ('assistant', 'Newest work', {}))
        self.assertRaises(ValueError, self.go)

    def test_a_repeated_short_answer_does_not_hide_missing_work(self):
        talk = [('user', 'Add search', {}), ('assistant', 'Done.', {})]
        self.claude(*talk)
        self.go()
        self.claude(*talk, ('user', 'Add filters', {}), ('assistant', 'Done.', {}))
        self.assertRaises(ValueError, self.go)

    def test_an_import_deleted_in_codex_is_explained(self):
        self.claude(('user', 'Add search', {}))
        self.go()
        real = transfer._log
        gone = lambda provider, *rest: real(provider, *rest) if provider == 'claude' else (_ for _ in ()).throw(ValueError('Session log not found'))
        with patch.object(transfer, '_log', side_effect=gone):
            self.assertRaisesRegex(ValueError, 'no longer has', self.go)

    def test_a_silent_codex_does_not_hang(self):
        self.claude(('user', 'Add search', {}))
        with patch.object(transfer, 'codex_binary', return_value='/bin/cat'), patch.object(transfer, 'CODEX_SECONDS', .3):
            self.assertRaises(ValueError, self.go)


class ListingTests(SessionTransferTests):
    for _name in [n for n in dir(SessionTransferTests) if n.startswith('test_')]:
        locals()[_name] = None
    del _name

    def works(self, providers=('claude', 'codex')):
        return transfer.listing(providers, self.home)

    def test_a_card_says_where_the_work_stopped(self):
        self.claude(('user', 'Add search', {}), ('assistant', 'Done. ' + 'x' * 900, {}), cwd=self.shop)
        work, = self.works()
        self.assertEqual((work['provider'], work['session_id'], work['title'], work['project']), ('claude', SID, 'Add search', str(self.shop)))
        self.assertEqual(work['last']['role'], 'assistant')
        self.assertLessEqual(len(work['last']['text']), 300)
        self.assertEqual((work['both'], work['busy']), (False, True))                # the log changed a moment ago
        self.assertEqual(self.works(('codex',)), [])
        with patch.object(transfer, '_rows', side_effect=AssertionError('read while monitoring is off')):
            self.assertEqual(self.works(()), [])

    def test_a_preview_has_no_markup(self):
        self.claude(('assistant', '## Done\n\nRun `make`, **then** check C# code.\n\n| What | State |\n|---|---|\n| Tests | pass |', {}))
        self.assertEqual(self.works()[0]['last']['text'], 'Done Run make, then check C# code. What State Tests pass')

    def test_a_claude_session_stopped_by_the_limit_says_when_it_returns(self):
        soon = int(time.time()) + 3600
        def stop(resets):
            return ('assistant', [{'type': 'text', 'text': "You've hit your limit"}],
                    {'isApiErrorMessage': True, 'error': 'rate_limit', 'quotaLimits': {'status': 'rejected', 'resetsAt': resets}})
        ask, answer = ('user', 'Add a discount', {}), ('assistant', 'Done.', {})
        for rows, expected in (((ask, stop(soon)), soon), ((ask, stop(soon), ask), soon),
                               ((ask, stop(soon), answer), None),              # work went on
                               ((ask, stop(int(time.time()) - 60)), None),     # the limit is back
                               ((ask, stop('soon')), None),
                               ((ask, ('assistant', "You've hit your limit", {})), None)):   # only words
            with self.subTest(rows=rows):
                transfer._CACHE.clear()
                self.claude(*rows)
                self.assertEqual(self.works()[0]['limit'], expected)

    def test_a_codex_session_uses_its_last_known_limit(self):
        now = int(time.time())
        def used(first, second=5):
            window = lambda percent, resets: None if percent is None else {'used_percent': percent, 'resets_at': resets}
            return {'type': 'event_msg', 'payload': {'type': 'token_count', 'rate_limits': {
                'primary': window(first, now + 3600), 'secondary': window(second, now + 90000)}}}
        for rows, expected in (([used(100.0)], now + 3600), ([used(100.0), used(None, None)], now + 3600),
                               ([used(100.0, 100.0)], now + 90000), ([used(100.0), used(3.0)], None), ([used(99.0)], None)):
            with self.subTest(expected=expected, rows=len(rows)):
                transfer._CACHE.clear()
                path = self.codex(('user', 'Add a discount'))
                path.write_text(path.read_text() + ''.join(json.dumps(r) + '\n' for r in rows))
                self.assertEqual(self.works()[0]['limit'], expected)

    def test_the_newest_log_of_a_session_wins(self):
        newest = self.claude(('user', 'Newest', {}))
        old = self.home / '.claude/projects/other' / newest.name
        self.write(old, [json.loads(newest.read_text().replace('Newest', 'Old'))])
        os.utime(old, (time.time() - 600,) * 2)
        self.assertEqual(self.works()[0]['title'], 'Newest')

    def test_one_work_in_both_apps_is_one_card_that_follows_the_newest_message(self):
        old = {'timestamp': '2026-12-08T09:00:00.500Z'}
        source = self.claude(('user', 'Add search', old), ('assistant', 'Claude part', old), cwd=self.shop)
        (self.home / '.codex').mkdir()
        (self.home / '.codex/external_agent_session_imports.json').write_text(json.dumps(
            {'records': [{'source_path': str(source), 'imported_thread_id': THREAD}]}))
        turn = lambda kind, **more: {'timestamp': '2026-12-30T00:00:00Z', 'type': 'event_msg', 'payload': {'type': kind, 'turn_id': 'external-import-turn-1'} | more}
        message = lambda role, text, at: {'timestamp': at, 'type': 'response_item', 'payload': {
            'type': 'message', 'role': role, 'content': [{'type': 'input_text', 'text': text}]}}
        log = self.home / '.codex/sessions/2026/12/30' / ('rollout-2026-12-30T00-00-00-' + THREAD + '.jsonl')
        imported = [{'type': 'session_meta', 'payload': {'id': THREAD, 'cwd': str(self.home)}}, turn('task_started'),
                    message('user', 'Add search', '2026-12-30T00:00:00Z'), message('assistant', 'Claude part', '2026-12-30T00:00:00Z'),
                    turn('task_complete', completed_at=1796720400)]                   # 2026-12-08T09:00:00Z, the original time
        self.write(log, imported)
        work, = self.works()
        self.assertEqual((work['provider'], work['both']), ('claude', True))          # nothing new in Codex yet
        self.write(log, imported + [message('user', 'More', '2026-12-30T01:00:00Z'), message('assistant', 'Codex part', '2026-12-30T01:00:01Z')])
        work, = self.works()
        self.assertEqual((work['provider'], work['last']['text']), ('codex', 'Codex part'))
        self.assertEqual(work['copies'], {'codex': THREAD, 'claude': SID})
        self.assertEqual(sorted(work['ids']), sorted([SID, THREAD]))                   # both sides lead to this card
        copy = transfer.continue_in_claude(THREAD, self.shop, self.home)
        work, = self.works()
        self.assertEqual((work['provider'], work['session_id']), ('codex', THREAD))   # the copy has nothing newer
        path = self.home / '.claude/projects' / project_slug(self.shop) / (copy['session_id'] + '.jsonl')
        with path.open('a') as f:
            f.write(json.dumps({'type': 'assistant', 'timestamp': '2026-12-30T02:00:00Z', 'cwd': str(self.shop),
                                'message': {'role': 'assistant', 'content': 'Back in Claude'}}) + '\n')
        work, = self.works()
        self.assertEqual((work['provider'], work['session_id'], work['title']), ('claude', copy['session_id'], 'Add search'))
        self.assertEqual(work['copies'], {'claude': copy['session_id'], 'codex': THREAD})
        self.assertNotIn('codex', next(w for w in self.works(('claude',)) if w['session_id'] == copy['session_id'])['copies'])

    def test_helpers_and_scratch_sessions_are_left_out(self):
        self.write(self.home / '.codex/sessions/2026/12/08' / ('rollout-2026-12-08T10-00-00-' + THREAD + '.jsonl'), [
            {'type': 'session_meta', 'payload': {'id': THREAD, 'cwd': str(self.shop), 'source': {'subagent': {'other': 'guardian'}}}},
            {'type': 'response_item', 'payload': {'type': 'message', 'role': 'user', 'content': 'hi'}}])
        self.claude(('user', 'probe', {}), cwd='/private/tmp/probe')
        self.assertEqual(self.works(), [])

    def test_helpers_do_not_push_real_sessions_off_the_list(self):
        real = self.codex(('user', 'Real work'), cwd=self.shop)
        os.utime(real, (time.time() - 600,) * 2)
        for i in range(3):
            thread = THREAD[:-1] + str(i)
            self.write(real.with_name('rollout-2026-12-09T10-00-00-' + thread + '.jsonl'), [
                {'type': 'session_meta', 'payload': {'id': thread, 'cwd': str(self.shop), 'source': {'subagent': {}}}}])
        with patch.object(transfer, 'MAX_LOGS', 1):
            self.assertEqual([w['title'] for w in self.works()], ['Real work'])

    def test_unchanged_logs_are_read_once(self):
        path = self.claude(('user', 'Add search', {}))
        self.works()
        with patch.object(transfer, '_read', side_effect=AssertionError('read again')):
            self.works()
        os.utime(path, (time.time() - 600,) * 2)
        self.assertFalse(self.works()[0]['busy'])

    def test_history_starts_from_the_end(self):
        self.claude(*[('user' if i % 2 else 'assistant', 'm%d' % i, {}) for i in range(45)])
        page = transfer.history('claude', SID, None, self.home)
        self.assertEqual((page['messages'][-1]['text'], len(page['messages']), page['earlier']), ('m44', 20, 25))
        self.claude(*[('user' if i % 2 else 'assistant', 'm%d' % i, {}) for i in range(47)])   # the session goes on
        older = transfer.history('claude', SID, page['earlier'], self.home)
        self.assertEqual((older['messages'][-1]['text'], older['earlier']), ('m24', 5))
        for before in (-1, True, '1'):
            self.assertRaises(ValueError, transfer.history, 'claude', SID, before, self.home)

    def test_brief_can_be_pasted_when_the_transfer_fails(self):
        self.claude(('user', 'Add search', {}), ('assistant', 'Tests remain.', {}))
        text = transfer.brief('claude', SID, self.shop, self.home, 'en')
        for part in (str(self.shop), 'Add search', 'Tests remain.', 'Claude Code'):
            self.assertIn(part, text)


class EndpointTests(unittest.TestCase):
    def test_sessions_need_the_token_and_the_monitor(self):
        import threading
        import urllib.error
        import urllib.request
        from agentdesk import workspace
        from agentdesk.server import AppServer
        from agentdesk.store import Store
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = Path(temporary.name).resolve()
        store = Store(home / 'desk.sqlite')
        app = AppServer(store, 0)
        worker = threading.Thread(target=app.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(lambda: (app.shutdown(), app.server_close(), worker.join(3)))
        base = 'http://127.0.0.1:%d' % app.server_address[1]
        log = home / '.claude/projects/x' / (SID + '.jsonl')
        log.parent.mkdir(parents=True)
        log.write_text(json.dumps({'type': 'user', 'cwd': str(home / 'p'), 'timestamp': '2026-12-08T10:00:00Z',
                                   'message': {'role': 'user', 'content': 'Private words'}}) + '\n')

        def post(path, body, token=app.token):
            request = urllib.request.Request(base + path, json.dumps(body).encode(), {
                'Origin': base, 'Content-Type': 'application/json', 'X-AgentDesk-Token': token})
            try:
                with urllib.request.urlopen(request, timeout=5) as response:
                    return response.status, json.load(response)
            except urllib.error.HTTPError as error:
                return error.code, error.read().decode()
        session = {'provider': 'claude', 'session_id': SID}
        with patch('pathlib.Path.home', return_value=home), patch.object(transfer, 'open_app', return_value=True) as opened:
            self.assertEqual(post('/api/sessions', {}, 'wrong')[0], 403)
            self.assertEqual(post('/api/sessions', {}), (200, {'sessions': []}))      # monitoring is off
            status, text = post('/api/sessions/history', session | {'before': None})
            self.assertEqual(status, 400)
            self.assertNotIn('Private words', text)
            workspace.update_monitors(store, True, False)
            self.assertEqual(len(post('/api/sessions', {})[1]['sessions']), 1)
            self.assertEqual(post('/api/sessions/history', session | {'before': None})[1]['messages'][0]['text'], 'Private words')
            self.assertEqual(post('/api/sessions/continue', session | {'folder': str(home / 'missing'), 'lang': 'en'})[0], 400)
            opened.assert_not_called()
            (home / 'p').mkdir()
            with patch.object(transfer, 'continue_in_codex', return_value={'session_id': THREAD, 'link': 'codex://threads/' + THREAD, 'rules': None}):
                status, body = post('/api/sessions/continue', session | {'folder': str(home / 'p'), 'lang': 'en'})
            self.assertEqual((status, body['opened'], body['provider']), (200, True, 'codex'))
            opened.assert_called_once_with('codex', THREAD)


class SlugTests(unittest.TestCase):
    def test_folder_name_matches_claude_code(self):
        self.assertEqual(project_slug('/Users/me/my_app v2'), '-Users-me-my-app-v2')


if __name__ == '__main__':
    unittest.main()
