"""Continue a Claude Code or Codex session in the other app.

The only module that reads conversation text, and only for the apps the owner
chose to watch. Text goes to the local page and to the other app's own session,
never to a model or the database. Source logs are never changed. Both log formats
are internal to their apps and may change with an update.
"""
from __future__ import annotations
import contextlib
import hashlib
import json
import os
import queue
import re
import shutil
import stat
import subprocess
import threading
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .codex_monitor import uuid_or_none
from .live import project_slug
from .worktrees import git

CODEX_SECONDS = 60
BUSY_SECONDS = 120
PAGE = 20
# shortcut: only the newest 60 sessions of each app are listed, page the list when someone needs older work.
MAX_LOGS = 60
MOVED = {'ru': 'Сессия перенесена из Codex через Agentenda.', 'en': 'This session was moved from Codex by Agentenda.'}
FROM = {'ru': 'Из Codex: ', 'en': 'From Codex: '}
NAMES = {'claude': 'Claude Code', 'codex': 'Codex'}
_CACHE = {}
_LOCK = threading.Lock()
# shortcut: the newest 200,000 characters move, add a summary when longer sessions prove too short.
MAX_TEXT = 200_000
EDITORS = {'Edit', 'Write', 'MultiEdit', 'NotebookEdit'}
REMINDER = re.compile(r'^<system-reminder>.*?</system-reminder>', re.S | re.M)
COMMAND = re.compile(r'<command-name>(.*?)</command-name>(?:.*?<command-args>(.*?)</command-args>)?', re.S)
IMPORTED = re.compile(r'\[external_agent_tool_(call|result)[^\]\n]*\].*?\[/external_agent_tool_\1\]', re.S)
IMPORTED_EDIT = re.compile(r'\[external_agent_tool_call: (?:%s)\]\nfile: (/[^\n]+)' % '|'.join(sorted(EDITORS)))
MARKUP = re.compile(r'`+|\*\*|^#+ |^\|[-:| ]+\|$|^\| *| *\|$| \|(?= )', re.M)
# Added by the apps around the owner's words, not written by the owner.
SERVICE = ('<environment_context>', '<user_instructions>', '<permissions', '<turn_aborted>', '# AGENTS.md instructions',
           '<EXTERNAL SESSION IMPORTED>', '<task-notification>', '<local-command-', '[Request interrupted',
           *MOVED.values())


def _log(provider, session_id, home):
    if provider not in ('claude', 'codex') or not uuid_or_none(session_id):
        raise ValueError('Unknown session')
    pattern = '.claude/projects/*/%s.jsonl' if provider == 'claude' else '.codex/sessions/*/*/*/rollout-*-%s.jsonl'
    found = list(Path(home).glob(pattern % session_id))
    if not found:
        raise ValueError('Session log not found')
    return max(found, key=lambda p: p.lstat().st_mtime)


def _rows(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with open(fd, encoding='utf-8', errors='replace') as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError('Unsafe session log')
        for line in stream:
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue                         # the app may be writing the last line now
            if isinstance(row, dict):
                yield row


def _blocks(content):
    if isinstance(content, str):
        return [{'type': 'text', 'text': content}]
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _line(text):
    text = text.strip() if isinstance(text, str) else ''
    for prefix in FROM.values():
        text = text.removeprefix(prefix)
    return text.splitlines()[0][:120] if text else ''


def _text(blocks):
    parts = []
    for block in blocks:
        text = block.get('text')
        if block.get('type') in ('text', 'input_text', 'output_text') and isinstance(text, str):
            text = text.encode('utf-8', 'replace').decode()          # half of an emoji cannot be saved
            text = IMPORTED.sub('', REMINDER.sub('', text)).strip()
            command = COMMAND.search(text) if text.startswith('<command-') else None
            if command:
                text = ' '.join(filter(None, command.groups())).strip()
            if text and not text.startswith(SERVICE):
                parts.append(text)
    return '\n\n'.join(parts)


def _root(path, home):
    try:
        path = path.resolve()
        for folder in (path, *path.parents):
            if folder == home:
                return None
            if (folder / '.git').exists():
                return str(folder)
    except (OSError, RuntimeError):
        pass
    return None


def _project(files, folders, cwd, home):
    """The one Git project this session worked in, or None when the owner must choose."""
    for paths in (files, folders, [cwd] if cwd else []):
        roots = Counter(filter(None, (_root(Path(p), home) for p in paths)))
        if roots:
            root, count = roots.most_common(1)[0]
            return root if count >= .8 * sum(roots.values()) else None
    return None


def _spent(limits):
    """When a used-up Codex limit returns; None while something is left."""
    windows = [w for w in (limits.get('primary'), limits.get('secondary')) if isinstance(w, dict)]
    return max((w['resets_at'] for w in windows if type(w.get('used_percent')) in (int, float) and w['used_percent'] >= 100
                and type(w.get('resets_at')) is int), default=None)


# shortcut: messages the owner edited away in Claude are kept in order, follow parentUuid when the history screen shows them.
def _read(provider, session_id, home, path=None):
    messages, files, folders, cwd = [], [], [], None
    title = origin = source = opened = limit = None
    for row in _rows(path or _log(provider, session_id, home)):
        title = _line(row.get('customTitle')) or title or _line(row.get('aiTitle'))
        origin = uuid_or_none(row.get('agentendaThread')) or origin
        body = row.get('message') if provider == 'claude' else row.get('payload')
        if not isinstance(body, dict):
            continue
        role, blocks = body.get('role'), _blocks(body.get('content'))
        if provider == 'claude':
            if isinstance(row.get('cwd'), str):
                cwd = cwd or row['cwd']
                folders.append(row['cwd'])
            if row.get('error') == 'rate_limit' and row.get('isApiErrorMessage') and not row.get('isSidechain'):
                quota = row.get('quotaLimits')
                limit = quota.get('resetsAt') if isinstance(quota, dict) else None
            if row.get('type') not in ('user', 'assistant') or any(
                    row.get(k) for k in ('isMeta', 'isSidechain', 'isCompactSummary', 'isApiErrorMessage')):
                continue
            for block in blocks:
                value = block.get('input')
                if block.get('type') == 'tool_use' and block.get('name') in EDITORS and isinstance(value, dict):
                    files.append(value.get('file_path') or value.get('notebook_path'))
        else:
            item = body.get('item')
            if row.get('type') == 'session_meta':
                cwd = cwd or body.get('cwd')
                source = source or body.get('source')
                if path and isinstance(source, dict):
                    break                        # a subagent never gets a card, skip the rest of its log
            elif body.get('type') == 'token_count':
                limits = body.get('rate_limits')
                if isinstance(limits, dict) and isinstance(limits.get('primary'), dict):   # other plans report no windows
                    limit = _spent(limits)
            elif body.get('type') == 'task_started':
                opened = len(messages) if str(body.get('turn_id')).startswith('external-import-turn') else None
            elif body.get('type') == 'task_complete' and opened is not None:
                # Imported rows carry the import time; the turn keeps when it was really said.
                if type(body.get('completed_at')) in (int, float):
                    for message in messages[opened:]:
                        message['at'] = datetime.fromtimestamp(body['completed_at'], timezone.utc).isoformat().replace('+00:00', 'Z')
                opened = None
            elif isinstance(item, dict) and item.get('type') == 'FileChange' and isinstance(item.get('changes'), dict):
                files.extend(item['changes'])
            elif isinstance(item, dict) and item.get('type') == 'CommandExecution':
                folders.append(item.get('cwd'))
            if row.get('type') != 'response_item' or body.get('type') != 'message':
                continue
            for block in blocks:
                files.extend(IMPORTED_EDIT.findall(str(block.get('text'))))
        text = _text(blocks)
        if role in ('user', 'assistant') and text:
            messages.append({'role': role, 'text': text, 'at': row.get('timestamp')})
            if provider == 'claude' and role == 'assistant':
                limit = None                     # it answered again
    cwd = cwd if isinstance(cwd, str) and cwd.startswith('/') else None
    files = sorted({os.path.normpath(os.path.join(cwd or '/', f)) for f in files if isinstance(f, str) and f})
    folders = [f for f in folders if isinstance(f, str) and f.startswith('/')]
    first = next((m['text'] for m in messages if m['role'] == 'user'), '')
    return {'provider': provider, 'session_id': session_id, 'cwd': cwd, 'messages': messages, 'files': files,
            'title': title or _line(first), 'origin': origin, 'helper': isinstance(source, dict),
            'limit': limit if type(limit) is int else None,
            'project': _project(files, folders, cwd, Path(home).resolve())}


def read(provider, session_id, home=None):
    try:
        return _read(provider, session_id, home or Path.home())
    except OSError:
        raise ValueError('Session log unavailable') from None


def _git_state(folder, lang):
    ru = lang == 'ru'
    try:
        branch = git(folder, 'branch', '--show-current').decode('utf-8', 'replace').strip()
        changed = git(folder, 'status', '--porcelain').decode('utf-8', 'replace').splitlines()
    except ValueError:
        return ['Состояние Git прочитать не удалось.' if ru else 'Git state could not be read.']
    text = 'Ветка: %s. Незакоммиченных файлов: %d.' if ru else 'Branch: %s. Uncommitted files: %d.'
    return [text % (branch or ('не выбрана' if ru else 'none'), len(changed)), *changed[:30]]


def _state(folder, thread, omitted, lang):
    ru = lang == 'ru'
    lines = [MOVED[lang], ('Папка проекта: %s' if ru else 'Project folder: %s') % folder, *_git_state(folder, lang)]
    if os.path.isfile(folder / 'AGENTS.md'):
        lines.append('Сначала прочитай правила проекта в AGENTS.md.' if ru else 'Read the project rules in AGENTS.md first.')
    if omitted:
        lines.append(('Начало переписки не поместилось. Полная история: сессия Codex %s.' if ru else
                      'The beginning did not fit. Full history: Codex session %s.') % thread)
    lines.append('Код мог измениться после этой переписки: проверь его, прежде чем продолжать.' if ru else
                 'The code may have changed since this conversation: check it before you continue.')
    return '\n'.join(lines)


def _newest(messages):
    total, kept = 0, []
    for message in reversed(messages):
        total += len(message['text'])
        if kept and total > MAX_TEXT:
            break
        kept.insert(0, message | {'text': message['text'][-MAX_TEXT:]})
    return kept


def _folder(value):
    try:
        folder = Path(value)
        if folder.is_absolute() and folder.is_dir():
            return folder.resolve(strict=True)
    except (OSError, RuntimeError, TypeError, ValueError):
        pass
    raise ValueError('Choose an existing project folder')


def continue_in_claude(thread, folder, home=None, lang='ru'):
    """Create a Claude Code session from a Codex thread, or reopen the one made from the same messages."""
    home = Path(home or Path.home())
    folder = _folder(folder)
    session = read('codex', thread, home)
    messages = session['messages']
    if not messages:
        raise ValueError('This session has no messages to continue')
    slug = project_slug(folder)
    if len(slug) > 200:
        raise ValueError('The project folder path is too long for Claude Code')
    seed = json.dumps([thread, str(folder), [[m['role'], m['text']] for m in messages]], ensure_ascii=False)
    sid = str(uuid.uuid5(uuid.NAMESPACE_URL, 'agentenda:' + hashlib.sha256(seed.encode()).hexdigest()))
    target = home / '.claude' / 'projects' / slug / (sid + '.jsonl')
    result = {'session_id': sid, 'link': 'claude://resume?session=' + sid, 'created': False}
    if target.exists():
        return result                            # the owner may have continued it already
    kept = _newest(messages)
    omitted = len(kept) < len(messages) or len(kept[0]['text']) < len(messages[-len(kept)]['text'])
    now = datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    turns = []
    for message in kept:
        if turns and turns[-1]['role'] == message['role']:
            turns[-1]['text'] += '\n\n' + message['text']
        else:
            turns.append(dict(message))
    if turns[0]['role'] == 'assistant':
        turns.insert(0, {'role': 'user', 'text': FROM[lang] + session['title'], 'at': turns[0]['at']})
    turns.append({'role': 'user', 'text': _state(folder, thread, omitted, lang), 'at': now})
    title = FROM[lang] + (_titles(home).get(thread) or session['title'])[:60]
    rows, parent = [{'type': 'custom-title', 'customTitle': title, 'sessionId': sid}], None
    for turn in turns:
        body = {'role': turn['role'], 'content': turn['text']}
        if turn['role'] == 'assistant':
            body = {'role': 'assistant', 'content': [{'type': 'text', 'text': turn['text']}], 'id': 'msg_' + uuid.uuid4().hex,
                    'type': 'message', 'model': '<synthetic>', 'stop_reason': 'end_turn', 'stop_sequence': None,
                    'usage': {'input_tokens': 0, 'output_tokens': 0}}
        current = str(uuid.uuid4())
        rows.append({'parentUuid': parent, 'isSidechain': False, 'userType': 'external', 'cwd': str(folder), 'sessionId': sid,
                     'version': 'agentenda', 'type': turn['role'], 'message': body, 'uuid': current,
                     'timestamp': turn['at'] if isinstance(turn['at'], str) else now})
        parent = current
    rows[-1]['agentendaThread'] = thread             # links the copy to its source in the list
    _create(target, ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))
    return result | {'created': True}


def _create(target, text):
    """Publish a complete private file at once; never replace an existing session."""
    temporary = target.with_name('.' + uuid.uuid4().hex)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), 'w', encoding='utf-8') as stream:
            stream.write(text)
        os.link(temporary, target)
    except OSError:
        if not target.is_file():                 # otherwise a second press at the same moment made it
            raise ValueError('Could not save the session for Claude Code') from None
    finally:
        if temporary.parent.is_dir():
            temporary.unlink(missing_ok=True)


def codex_binary():
    from .provider_transport import CODEX_MAC_BUNDLE, TRUSTED_PATH
    path = str(CODEX_MAC_BUNDLE) if CODEX_MAC_BUNDLE.is_file() else shutil.which('codex', path=TRUSTED_PATH)
    if not path:
        raise ValueError('Codex is not installed on this Mac')
    return path


class _AppServer:
    """One short conversation with `codex app-server`; it imports sessions without calling a model."""

    def __init__(self, home):
        self.deadline, self.number, self.lines = time.monotonic() + CODEX_SECONDS, 0, queue.Queue()
        from .provider_transport import TRUSTED_PATH
        env = {'HOME': str(home), 'PATH': TRUSTED_PATH, 'LANG': 'en_US.UTF-8'}
        self.process = subprocess.Popen([codex_binary(), 'app-server'], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, text=True, encoding='utf-8', errors='replace', env=env, cwd=home)
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        for line in self.process.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def send(self, value):
        self.process.stdin.write(json.dumps(value) + '\n')
        self.process.stdin.flush()

    def wait(self, wanted):
        while True:
            try:
                line = self.lines.get(timeout=max(0, self.deadline - time.monotonic()))
            except queue.Empty:
                line = None
            if line is None:
                raise ValueError('Codex did not answer')
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict) and wanted(value):
                return value

    def call(self, method, params):
        self.number += 1
        number = self.number
        self.send({'id': number, 'method': method, 'params': params})
        answer = self.wait(lambda v: v.get('id') == number and 'method' not in v)
        if 'error' in answer:
            raise ValueError('Codex refused the session')

    def close(self):
        self.process.terminate()
        try:
            self.process.wait(3)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        for stream in (self.process.stdin, self.process.stdout):
            with contextlib.suppress(OSError):   # it may have died with our last line unread
                stream.close()


def _imports(home):
    """Codex's own record of imported Claude logs: {thread: Claude session}."""
    try:
        records = json.loads((Path(home) / '.codex/external_agent_session_imports.json').read_text())['records']
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    links = {}
    for record in records if isinstance(records, list) else ():
        if isinstance(record, dict):
            thread, session = uuid_or_none(record.get('imported_thread_id')), uuid_or_none(Path(str(record.get('source_path'))).stem)
            if thread and session:
                links[thread] = session
    return links


def continue_in_codex(session_id, folder, home=None):
    """Let Codex import a Claude session itself, or reopen the one it already has."""
    home = Path(home or Path.home())
    folder = _folder(folder)
    session = read('claude', session_id, home)
    if not session['messages']:
        raise ValueError('This session has no messages to continue')
    path = _log('claude', session_id, home)
    try:
        server = _AppServer(home)
    except OSError:
        raise ValueError('Codex could not start') from None
    try:
        server.call('initialize', {'clientInfo': {'name': 'agentenda', 'version': '1'}, 'capabilities': {'experimentalApi': True}})
        server.send({'method': 'initialized'})
        details = {'sessions': [{'path': str(path), 'cwd': session['cwd'] or str(folder), 'title': session['title']}]}
        server.call('externalAgentConfig/import', {'migrationItems': [
            {'itemType': 'SESSIONS', 'description': 'Agentenda', 'cwd': None, 'details': details}]})
        server.wait(lambda v: v.get('method') == 'externalAgentConfig/import/completed')
        thread = next((t for t, s in reversed(_imports(home).items()) if s == session_id), None)
        if not thread:
            raise ValueError('Codex did not import the session')
        # Codex silently keeps the old copy once work went on there; never open it as if it were complete.
        try:
            have = ' '.join(' '.join(m['text'] for m in read('codex', thread, home)['messages']).split())
        except ValueError:
            raise ValueError('Codex no longer has this session') from None
        place = 0
        for text in [m['text'] for m in session['messages'] if not m['text'].startswith('/')][-5:]:
            part = ' '.join(text.split())[:80]
            place = have.find(part, place)
            if place < 0:
                raise ValueError('Codex already has an older version of this session')
            place += len(part)
        server.call('thread/resume', {'threadId': thread, 'cwd': str(folder)})
    except OSError:
        raise ValueError('Codex stopped unexpectedly') from None
    finally:
        server.close()
    rules = 'CLAUDE.md' if (folder / 'CLAUDE.md').is_file() and not (folder / 'AGENTS.md').exists() else None
    return {'session_id': thread, 'link': 'codex://threads/' + thread, 'rules': rules}


def open_app(provider, session_id):
    link = ('claude://resume?session=' if provider == 'claude' else 'codex://threads/') + session_id
    try:
        return subprocess.run(['/usr/bin/open', link], stdin=subprocess.DEVNULL, capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _titles(home):
    """Names Codex shows in its own list."""
    names = {}
    try:
        for row in _rows(Path(home) / '.codex/session_index.jsonl'):
            names[row.get('id')] = _line(row.get('thread_name'))
    except (OSError, ValueError):
        pass
    return names


def _time(value):
    try:
        moment = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return moment.timestamp() if moment.tzinfo else 0
    except ValueError:
        return 0


def _card(provider, path, home):
    """What the list needs from one log; kept in memory until the log changes."""
    info = path.lstat()
    key, version = str(path), (info.st_mtime_ns, info.st_size)
    if key not in _CACHE or _CACHE[key][0] != version:
        session = _read(provider, path.stem[-36:], home, path)
        last = session['messages'][-1] if session['messages'] else None
        hidden = session['helper'] or str(session['cwd']).startswith(('/private/tmp/', '/tmp/'))
        _CACHE[key] = version, None if hidden or not last else {
            'provider': provider, 'session_id': session['session_id'], 'title': session['title'], 'project': session['project'],
            'cwd': session['cwd'], 'origin': session['origin'], 'limit': session['limit'],
            'last': last | {'text': ' '.join(MARKUP.sub('', last['text']).split())[:300]}}
    card = _CACHE[key][1]
    return card and card | {'at': _time(card['last']['at']) or info.st_mtime, 'busy': time.time() - info.st_mtime < BUSY_SECONDS,
                          'limit': card['limit'] if (card['limit'] or 0) > time.time() else None}


def listing(providers, home=None, hidden=()):
    """One card per piece of work, taken from the app where it went furthest."""
    if not providers:
        return []
    home = Path(home or Path.home())
    patterns = {'claude': '.claude/projects/*/*.jsonl', 'codex': '.codex/sessions/*/*/*/rollout-*.jsonl'}
    cards, names = {}, _titles(home)
    for provider in providers:
        logs = []
        for path in home.glob(patterns[provider]):
            try:
                if uuid_or_none(path.stem[-36:]) and (provider == 'codex' or len(path.stem) == 36):
                    logs.append((path.lstat().st_mtime, path))
            except OSError:
                continue
        found = 0
        for _, path in sorted(logs, reverse=True):
            if found == MAX_LOGS:
                break
            try:
                card = _card(provider, path, home)
            except (OSError, ValueError):
                continue
            if card and card['session_id'] not in cards:
                found += 1
                cards[card['session_id']] = card | {'title': names.get(card['session_id']) or card['title']}
    imports, groups = _imports(home), {}
    for sid, card in cards.items():
        root, depth = sid, 0
        while depth < 50:
            above = imports.get(root) or (cards[root]['origin'] if root in cards else None)
            if not above or above == root:
                break
            root, depth = above, depth + 1
        groups.setdefault(root, []).append((card['at'], -depth, card))
    works = []
    for group in groups.values():
        card = max(group, key=lambda x: x[:2])[2]
        project = card['project'] or next((c['project'] for _, _, c in group if c['project']), None)
        if project not in hidden:
            copies = {}
            for _, _, member in sorted(group, key=lambda x: x[:2], reverse=True):
                if member['project'] not in hidden:
                    copies.setdefault(member['provider'], member['session_id'])
            works.append({k: card[k] for k in ('provider', 'session_id', 'title', 'last', 'busy', 'at', 'limit')}
                         | {'project': project, 'ids': [c['session_id'] for _, _, c in group],
                            'both': len(copies) > 1, 'copies': copies})
    return sorted(works, key=lambda w: w['at'], reverse=True)


def history(provider, session_id, before, home=None):
    """One page that ends before the given message, or the newest page."""
    if before is not None and (type(before) is not int or before < 0):
        raise ValueError('Invalid history position')
    messages = read(provider, session_id, home)['messages']
    end = len(messages) if before is None else min(before, len(messages))
    return {'messages': messages[max(0, end - PAGE):end], 'earlier': max(0, end - PAGE)}


def brief(provider, session_id, folder, home=None, lang='ru'):
    """Text the owner can paste by hand when the transfer itself fails."""
    ru, folder, session = lang == 'ru', _folder(folder), read(provider, session_id, home)
    lines = [('Продолжи работу, начатую в %s.' if ru else 'Continue work that began in %s.') % NAMES[provider],
             ('Папка проекта: %s' if ru else 'Project folder: %s') % folder, *_git_state(folder, lang),
             'Последние сообщения:' if ru else 'Latest messages:']
    who = {'user': 'Я' if ru else 'Me', 'assistant': NAMES[provider]}
    lines += ['%s: %s' % (who[m['role']], m['text'][:2000]) for m in session['messages'][-10:]]
    return '\n\n'.join(lines)


def web(store, action, body):
    """The local page's requests. Only apps the owner chose to watch are read."""
    from . import workspace
    with store.connection() as connection:
        settings = workspace.load(connection)
        paths = {r['id']: r['path'] for r in connection.execute('SELECT id,path FROM projects WHERE path IS NOT NULL')}
    watched = [p for p in ('claude', 'codex') if settings['monitors'][p]]
    if action == '' and not body:
        return {'sessions': listing(watched, hidden={paths.get(p) for p in settings['excluded_projects']} - {None})}
    provider, session_id = body.get('provider'), body.get('session_id')
    if provider not in watched:
        raise ValueError('Turn on watching for this app first')
    if action == '/history' and set(body) == {'provider', 'session_id', 'before'}:
        return history(provider, session_id, body['before'])
    if set(body) == {'provider', 'session_id', 'folder', 'lang'} and body['lang'] in MOVED:
        if action == '/brief':
            return {'text': brief(provider, session_id, body['folder'], lang=body['lang'])}
        if action == '/continue':
            with _LOCK:
                if provider == 'claude':
                    result = continue_in_codex(session_id, body['folder'])
                else:
                    result = continue_in_claude(session_id, body['folder'], lang=body['lang'])
            target = 'codex' if provider == 'claude' else 'claude'
            return result | {'provider': target, 'opened': open_app(target, result['session_id'])}
    raise ValueError('Invalid session request')
