"""Bounded read-only metadata projection of managed isolated executions.

No Git, provider, test runner, prompt, patch, or transcript calls are made.
Receipts describe observed outcomes, not current patch validity. Review/adoption
actions must still perform their own fresh checks.
"""
from __future__ import annotations

import json
import math
import os
import re
import stat
import time
from datetime import datetime, timezone

from . import worktrees
from .handoff import CREDENTIAL

MAX_JOBS = 100
MAX_ROOT_ENTRIES = 1000
MAX_JOB_ENTRIES = 512
MAX_CHECKS = 24
MAX_RECEIPT = 64_000
HEARTBEAT_AGE = 15
CHECK_AGE = 135
ADOPTION_AGE = 75
CHECK_NAME = re.compile(r'(reviewer|test-(python-unittest|swift-package|npm-test))-([0-9a-f]{64})\.(json|claim)\Z')
ACTIVE = {'running', 'starting', 'cancelling'}
ATTENTION = {'needs_review', 'awaiting_approval', 'failed', 'interrupted_unknown',
             'needs_attention', 'obsolete'}
FINISHED = {'applied', 'released', 'cancelled'}
PROGRESS = ('commands_started', 'commands_completed', 'file_events', 'messages')
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _entry(fd, name):
    """Return no-follow stat, or None for absent. Never open special files."""
    try:
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        return info
    except FileNotFoundError:
        return None


def _json(fd, name, limit=MAX_RECEIPT):
    info = _entry(fd, name)
    if info is None:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_nlink!=1 or info.st_size > limit:
        raise ValueError('Invalid receipt')
    f = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(f, 'rb') as stream:
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode) or opened.st_uid!=os.getuid() or opened.st_nlink!=1 or (opened.st_dev,opened.st_ino)!=(info.st_dev,info.st_ino) or opened.st_size > limit:
            raise ValueError('Invalid receipt')
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('Oversized receipt')
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError('Invalid receipt')
    return value


def _number(value):
    return value if type(value) in (float, int) and 0 <= value < 10**12 and math.isfinite(value) else None


def _age(stamp, now):
    stamp = _number(stamp)
    # Large future skew is not evidence that a worker is alive.
    return None if stamp is None or stamp > now + 5 else max(0, now - stamp)


def _elapsed(state, now, status):
    if status in ACTIVE:
        age = _age(state.get('started_at'), now)
        return round(age, 1) if age is not None else None
    value = _number(state.get('elapsed_seconds'))
    return round(value, 1) if value is not None else None


def _label(value, default):
    # Registered names/titles/role only, not commands, instructions or filenames.
    if not isinstance(value, str) or CREDENTIAL.search(value) or re.search(r'(?:^|\s)(?:/|~/|[A-Za-z]:\\)', value):
        return default
    return ' '.join(value.split())[:180] or default


def _claim(fd, name, now):
    info = _entry(fd, name)
    if info is None:
        return None
    age = _age(info.st_mtime, now)
    if not stat.S_ISREG(info.st_mode) or age is None or age > HEARTBEAT_AGE:
        return 'interrupted_unknown'
    return 'starting'


def _receipt_stamp(fd, filename, now):
    """File write timestamp is a receipt observation, not an asserted finish time."""
    try:
        info = _entry(fd, filename)
        if info and stat.S_ISREG(info.st_mode) and _age(info.st_mtime, now) is not None:
            return datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat()
    except (OSError, ValueError, OverflowError):
        pass
    return None


def _execution(fd, now):
    try:
        state = _json(fd, 'execution.json')
        if state is None:
            return {'status': _claim(fd, 'execution.claim', now) or 'prepared',
                    'elapsed_seconds': None, 'progress': {}}
        status = state.get('status')
        if status == 'running':
            age = _age(state.get('heartbeat', state.get('started_at')), now)
            if age is None or age > HEARTBEAT_AGE:
                status = 'interrupted_unknown'
            elif _entry(fd, 'cancel.requested') is not None:
                status = 'cancelling'
        elif status == 'interrupted':
            status = 'interrupted_unknown'
        elif status not in {'review_required', 'failed', 'cancelled', 'needs_attention', 'interrupted_unknown'}:
            status = 'interrupted_unknown'
        counts = state.get('progress')
        counts = {key: counts[key] for key in PROGRESS if isinstance(counts, dict) and
                  type(counts.get(key)) is int and 0 <= counts[key] < 10**9}
        return {'status': status, 'elapsed_seconds': _elapsed(state, now, status), 'progress': counts, 'recorded_at': _receipt_stamp(fd, 'execution.json', now)}
    except (OSError, ValueError, TypeError):
        return {'status': 'interrupted_unknown', 'elapsed_seconds': None, 'progress': {}}


def _checks(fd, now):
    names = set()
    truncated = False
    # Match exact receipt/claim filenames; ignore logs and workspaces.
    with os.scandir(fd) as entries:
        for i, entry in enumerate(entries):
            if i >= MAX_JOB_ENTRIES:
                truncated = True
                break
            match = CHECK_NAME.fullmatch(entry.name)
            if match:
                key = entry.name.rsplit('.', 1)[0]
                names.add(key)
                if len(names) >= MAX_CHECKS:
                    truncated = True
                    break
    reviews, tests = [], []
    for key in sorted(names):
        match = CHECK_NAME.fullmatch(key + '.json')
        family, kind, sha, _ = match.groups()
        review = family == 'reviewer'
        data = {}
        try:
            state = _json(fd, key + '.json')
            if state is None:
                status = _claim(fd, key + '.claim', now) or 'interrupted_unknown'
            else:
                data = state
                status = state.get('status')
                if state.get('patch_sha256') != sha or not review and state.get('kind') != kind:
                    status = 'interrupted_unknown'
                elif status == 'running':
                    age = _age(state.get('started_at'), now)
                    if age is None or age > CHECK_AGE:
                        status = 'interrupted_unknown'
                elif status not in ({'reviewed', 'failed', 'cancelled', 'stale', 'interrupted_unknown'}
                                    if review else {'passed', 'failed', 'failed_to_verify', 'cancelled', 'stale', 'interrupted_unknown'}):
                    status = 'interrupted_unknown'
        except (OSError, ValueError, TypeError):
            status = 'interrupted_unknown'
        # Full SHA, output excerpts, report, commands and usage stay out of Live.
        result = {'status': status, 'elapsed_seconds': _elapsed(data, now, status),
                  'freshness': 'not_rechecked' if status in {'reviewed', 'passed', 'failed'} else
                  ('stale' if status == 'stale' else None),
                  'recorded_verified': bool(data.get('verified') is True and status in {'passed', 'failed'}),
                  'recorded_at': _receipt_stamp(fd, key + '.json', now)}
        if review:
            reviews.append(result)
        else:
            tests.append(result | {'kind': kind})
    return reviews, tests, truncated


def _adoption(fd, now):
    try:
        state = _json(fd, 'adoption.json')
        if state is None:
            return {'status': 'not_started', 'verified': False, 'elapsed_seconds': None}
        status = state.get('status')
        if status == 'applying':
            age = _age(state.get('started_at'), now)
            status = 'running' if age is not None and age <= ADOPTION_AGE else 'needs_attention'
        elif status == 'applied' and state.get('verified') is not True:
            status = 'needs_attention'
        elif status not in {'applied', 'needs_attention'}:
            status = 'needs_attention'
        return {'status': status, 'verified': status == 'applied',
                'elapsed_seconds': _elapsed(state, now, status), 'recorded_at': _receipt_stamp(fd, 'adoption.json', now)}
    except (OSError, ValueError, TypeError):
        return {'status': 'needs_attention', 'verified': False, 'elapsed_seconds': None}


def _manifest(fd, root, jid):
    record = _json(fd, 'manifest.json', worktrees.MAX_GIT_OUTPUT)
    if record is None:
        return None
    plan = record['plan']
    manifest = plan['manifest']
    if (record['id'] != jid or record['workspace'] != str(root / jid / 'workspace') or
            worktrees.digest(manifest) != plan['fingerprint'] or not isinstance(manifest['repository'], str)):
        raise ValueError('Invalid manifest identity')
    return manifest


def _state(execution, binding, task_status, adoption, reviews, tests, truncated):
    ex, ad = execution['status'], adoption['status']
    # Active stages cannot be hidden behind a completed implementation.
    if ad == 'running':
        return 'adoption', 'running', None, adoption['elapsed_seconds']
    for stage, checks in (('reviewer', reviews), ('test', tests)):
        for check in checks:
            if check['status'] in ACTIVE:
                return stage, check['status'], None, check['elapsed_seconds']
    if ex in ACTIVE:
        return 'implementation', 'cancelling' if binding == 'cancelling' else ex, None, execution['elapsed_seconds']
    if ad == 'needs_attention':
        return 'adoption', ad, 'inspect_adoption', adoption['elapsed_seconds']
    if ad == 'applied':
        if binding == 'released' and task_status in ('pending', 'running'):
            return 'owner', 'awaiting_approval', 'record_task_result', None
        if task_status == 'awaiting_approval':
            return 'owner', 'awaiting_approval', 'approve_task', None
        return 'adoption', 'applied', None, adoption['elapsed_seconds']
    if binding in ('obsolete', 'released'):
        return 'owner', binding, 'inspect_obsolete' if binding == 'obsolete' else None, None
    if ex in ('interrupted_unknown', 'needs_attention', 'failed'):
        return 'implementation', ex, 'inspect_execution', execution['elapsed_seconds']
    if ex == 'cancelled':
        return 'implementation', ex, None, execution['elapsed_seconds']
    if truncated or any(c['status'] in ('interrupted_unknown', 'failed_to_verify', 'stale') for c in reviews + tests):
        return 'owner', 'needs_attention', 'inspect_checks', None
    if ex == 'review_required':
        return 'owner', 'needs_review', 'review_patch', execution['elapsed_seconds']
    if binding in ('preparing', 'running', 'cancelling'):
        return 'implementation', 'interrupted_unknown', 'inspect_execution', None
    if binding == 'failed':
        return 'implementation', 'failed', 'inspect_execution', None
    if binding == 'cancelled':
        return 'implementation', 'cancelled', None, None
    return 'implementation', 'prepared', 'start_execution', None


def _text_jobs(conn, now):
    """Current managed text requests, not external provider session guesses."""
    result=[];truncated=False
    for table, kind in (('provider_jobs','provider'),('local_jobs','local')):
        provider="j.provider" if kind=='provider' else "'local'"
        adopted="j.adopted_at" if kind=='provider' else "a.created_at"
        join="" if kind=='provider' else " LEFT JOIN local_adoptions a ON a.job_id=j.id"
        rows=conn.execute(f"""SELECT j.id,j.task_id,j.run_id,j.role,j.status,j.task_epoch,j.task_status,j.updated_at,j.lease_until,j.cancel_requested,
          {provider} AS provider,{adopted} AS adopted_at,t.attempt,t.status AS current_status,t.spec,p.id AS project_id,p.name AS project_name
          FROM {table} j JOIN tasks t ON t.id=j.task_id JOIN runs r ON r.id=j.run_id JOIN projects p ON p.id=r.project_id{join}
          WHERE j.status IN ('planned','queued','running','succeeded','failed') AND {adopted} IS NULL
          ORDER BY CASE WHEN j.status IN ('running','queued','planned') THEN 0 ELSE 1 END,j.updated_at DESC LIMIT 51""").fetchall()
        truncated|=len(rows)>50
        for row in rows[:50]:
            epoch=row['attempt']+(row['current_status']=='pending');current=epoch==row['task_epoch'] and row['current_status']==row['task_status'] and row['current_status'] in ('pending','running')
            status=row['status'];action=None
            if status=='running':
                if _number(row['lease_until']) is None or row['lease_until']<=now:status='interrupted_unknown';action='inspect_execution'
                elif row['cancel_requested'] or not current:status='cancelling'
            elif not current:continue
            elif status=='queued':status='starting'
            elif status=='planned':status='awaiting_approval';action='approve_execution'
            elif status=='succeeded':status='needs_review';action='review_draft'
            elif status=='failed':action='inspect_execution'
            if not isinstance(row['id'],str) or not re.fullmatch(r'[0-9a-f]{16}',row['id']):continue
            try:title=_label(json.loads(row['spec']).get('title'),'Workflow task')
            except (ValueError,TypeError,AttributeError):title='Workflow task'
            elapsed=None
            if status=='running':
                try:elapsed=_age(datetime.fromisoformat(row['updated_at']).timestamp(),now)
                except (ValueError,TypeError):pass
            result.append({'kind':kind,'id':row['id'],'project_id':row['project_id'],'project_name':_label(row['project_name'],'Registered project'),
                           'task_id':row['task_id'],'run_id':row['run_id'],'task_title':title,'role':_label(row['role'],'Specialist'),
                           'provider':row['provider'],'stage':'text','status':status,'elapsed_seconds':round(elapsed,1) if elapsed is not None else None,
                           'progress':{},'review':[],'tests':[],'pending_action':action,'href':None})
    return result,truncated


def snapshot(store, storage=None, *, clock=time.time, history=False):
    """Return JSON-safe managed job metadata, bounded and side-effect free."""
    now = clock()
    out = {'jobs': [], 'summary': dict.fromkeys(('running', 'attention', 'prepared', 'finished'), 0),
           'truncated': False, 'observed_at': datetime.fromtimestamp(now, timezone.utc).isoformat()}
    with store.connection() as conn:
        rows = conn.execute("""SELECT b.id,b.status,b.role,b.task_id,b.run_id,b.updated_at,b.task_epoch,
          t.spec,t.status AS task_status,t.attempt,r.project_id,p.name AS project_name,p.path
          FROM worktree_bindings b JOIN tasks t ON t.id=b.task_id
          JOIN runs r ON r.id=b.run_id JOIN projects p ON p.id=r.project_id
          ORDER BY CASE WHEN b.status IN ('running','cancelling','preparing','review_required') THEN 0 ELSE 1 END,
          b.updated_at DESC LIMIT ?""", (MAX_JOBS + 1,)).fetchall()
        out['truncated'] = len(rows) > MAX_JOBS
        bindings = {r['id']: r for r in rows[:MAX_JOBS] if worktrees.JOB.fullmatch(r['id'])}
        root = root_fd = None
        candidates = set(bindings)
        recent = []
        try:
            root = worktrees.private_root(storage or worktrees.default_root())
            root_fd = os.open(root, DIR_FLAGS)
            root_info = os.fstat(root_fd)
            if root_info.st_uid != os.getuid() or root_info.st_mode & 0o077:
                raise ValueError('Unsafe storage')
            with os.scandir(root_fd) as entries:
                for i, entry in enumerate(entries):
                    if i >= MAX_ROOT_ENTRIES:
                        out['truncated'] = True
                        break
                    if worktrees.JOB.fullmatch(entry.name) and entry.is_dir(follow_symlinks=False):
                        try:
                            recent.append((entry.stat(follow_symlinks=False).st_mtime, entry.name))
                        except OSError:
                            continue
        except (OSError, ValueError):
            if root_fd is not None:
                os.close(root_fd)
            root_fd = None
        # Bound costly receipt reads as well as directory enumeration. Prioritize
        # registered bindings and recently changed standalone jobs; receipt
        # atomic replacements update the job directory timestamp.
        available = max(0, MAX_JOBS - len(candidates))
        standalone = [jid for _, jid in sorted(recent, reverse=True) if jid not in candidates]
        out['truncated'] |= len(standalone) > available
        candidates.update(standalone[:available])
        try:
            for jid in sorted(candidates):
                row = bindings.get(jid)
                binding = row['status'] if row else None
                task_status = row['task_status'] if row else None
                if row and binding not in ('released', 'obsolete', 'cancelling'):
                    epoch = row['attempt'] + (task_status == 'pending')
                    if epoch != row['task_epoch'] or task_status not in ('pending', 'running'):
                        binding = 'obsolete'
                name = _label(row['project_name'], 'Registered project') if row else 'Unregistered project'
                project_id = row['project_id'] if row else None
                task_id = row['task_id'] if row else None
                task_title = None
                if row:
                    try:
                        task_title = _label(json.loads(row['spec']).get('title'), 'Workflow task')
                    except (ValueError, TypeError, AttributeError):
                        task_title = 'Workflow task'
                role = _label(row['role'], 'Implementation') if row else 'Implementation'
                prepared_at = None
                checks_truncated = False
                reviews, tests = [], []
                execution = {'status': 'interrupted_unknown', 'elapsed_seconds': None, 'progress': {}}
                adoption = {'status': 'not_started', 'verified': False, 'elapsed_seconds': None}
                try:
                    if root_fd is None:
                        raise ValueError('Unavailable storage')
                    fd = os.open(jid, DIR_FLAGS, dir_fd=root_fd)
                    try:
                        manifest = _manifest(fd, root, jid)
                        if manifest is None:
                            raise ValueError('Missing manifest')
                        if row and manifest['repository'] != row['path']:
                            raise ValueError('Project mismatch')
                        if not row:
                            project = conn.execute('SELECT id,name FROM projects WHERE path=?', (manifest['repository'],)).fetchone()
                            if project:
                                project_id, name = project['id'], _label(project['name'], 'Registered project')
                        if history:prepared_at = _receipt_stamp(fd, 'manifest.json', now)
                        execution = _execution(fd, now)
                        reviews, tests, checks_truncated = _checks(fd, now)
                        adoption = _adoption(fd, now)
                    finally:
                        os.close(fd)
                except (OSError, ValueError, TypeError, KeyError, AttributeError):
                    if not row:
                        continue
                    if binding in ('preparing', 'running', 'cancelling'):
                        try:
                            age = _age(datetime.fromisoformat(row['updated_at']).timestamp(), now)
                        except (ValueError, TypeError):
                            age = None
                        if binding == 'preparing' and age is not None and age <= HEARTBEAT_AGE:
                            execution['status'] = 'starting'
                if row and execution['status'] == 'prepared' and binding in ('preparing', 'running', 'cancelling'):
                    try:
                        age = _age(datetime.fromisoformat(row['updated_at']).timestamp(), now)
                    except (ValueError, TypeError):
                        age = None
                    if age is not None and age <= HEARTBEAT_AGE:
                        execution['status'] = 'starting'
                stage, status, action, elapsed = _state(execution, binding, task_status, adoption, reviews, tests, checks_truncated)
                out['truncated'] |= checks_truncated
                out['jobs'].append({'kind':'worktree','run_id':row['run_id'] if row else None,'id': jid, 'project_id': project_id, 'project_name': name,
                                    'task_id': task_id, 'task_title': task_title, 'role': role,
                                    'provider': 'local' if stage in ('test', 'adoption', 'owner') else 'codex',
                                    'stage': stage, 'status': status, 'execution_status': execution['status'],
                                    'binding_status': binding, 'adoption_status': adoption['status'],
                                    'elapsed_seconds': elapsed, 'progress': execution['progress'],
                                    'review': reviews, 'tests': tests, 'pending_action': action,
                                    'href': '/worktrees#job=' + jid})
                if history:
                    out['jobs'][-1]['receipt_history'] = [
                        {'stage':'prepared','status':'prepared','at':prepared_at},
                        {'stage':'implementation','status':execution['status'],'at':execution.get('recorded_at')},
                        *[{'stage':'reviewer','status':c['status'],'at':c.get('recorded_at'),'freshness':c['freshness']} for c in reviews],
                        *[{'stage':'test','status':c['status'],'at':c.get('recorded_at'),'freshness':c['freshness'],'verified':c['recorded_verified'],'test_kind':c['kind']} for c in tests],
                        {'stage':'adoption','status':adoption['status'],'at':adoption.get('recorded_at'),'verified':adoption['verified']},
                    ]
        finally:
            if root_fd is not None:
                os.close(root_fd)
        text_jobs,truncated=_text_jobs(conn,now)
        out['jobs'].extend(text_jobs);out['truncated']|=truncated
    def priority(job):
        s = job['status']
        return 0 if s in ACTIVE else 1 if s in ATTENTION else 2 if s == 'prepared' else 3
    out['jobs'].sort(key=lambda job: (priority(job), job['project_name'], job['id']))
    out['truncated'] |= len(out['jobs']) > MAX_JOBS
    out['jobs'] = out['jobs'][:MAX_JOBS]
    for job in out['jobs']:
        bucket = ('running', 'attention', 'prepared', 'finished')[priority(job)]
        out['summary'][bucket] += 1
    return out
