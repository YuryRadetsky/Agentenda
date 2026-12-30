"""Bounded read-only metadata projection of managed isolated executions.

No Git, provider, test runner, prompt, patch, or transcript calls are made.
Receipts describe observed outcomes, not current patch validity. Review/adoption
actions must still perform their own fresh checks.
"""
from __future__ import annotations

import hashlib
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


def _checks(fd, now, *, historical=False):
    names = set()
    truncated = False
    # Match exact receipt/claim filenames; ignore logs and workspaces.
    with os.scandir(fd) as entries:
        for i, entry in enumerate(entries):
            if not historical and i >= MAX_JOB_ENTRIES:
                truncated = True
                break
            match = CHECK_NAME.fullmatch(entry.name)
            if match:
                key = entry.name.rsplit('.', 1)[0]
                names.add(key)
                if not historical and len(names) >= MAX_CHECKS:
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
                    data = {}
                elif status == 'running':
                    age = _age(state.get('started_at'), now)
                    limit = state.get('timeout_seconds')
                    if age is None or age > (limit + 15 if type(limit) is int and 0 < limit <= 300 else CHECK_AGE):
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
        if historical:
            from .provider_transport import usage,MODEL_NAME
            # These private join keys never reach the graph response. The
            # receipt filename and validated payload identify one exact diff.
            result['_patch'] = sha
            result['tokens'] = usage(data.get('usage')) if review else {}
            model=data.get('requested_model')
            result['requested_model']=_label(model,'inherit') if isinstance(model,str) and MODEL_NAME.fullmatch(model) else 'inherit'
            code = data.get('exit_code')
            result['recorded_verified'] = bool(result['recorded_verified'] and type(code) is int and
                                               ((status == 'passed' and code == 0) or
                                                (status == 'failed' and 1 <= code <= 125)))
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


def _text_jobs(conn, now, *, run_id=None):
    """Live is bounded and actionable. A run graph reads the whole durable queue."""
    historical = run_id is not None
    persisted = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='adaptive_attempts'").fetchone()
    result=[];truncated=False
    for table, kind in (('provider_jobs','provider'),('local_jobs','local')):
        provider="j.provider" if kind=='provider' else "'local'"
        adopted="j.adopted_at" if kind=='provider' else "a.created_at"
        join="" if kind=='provider' else " LEFT JOIN local_adoptions a ON a.job_id=j.id"
        # Text job quotas are per run. Do not apply a global recency cutoff to a permalink.
        if historical:
            clause = 'WHERE j.run_id=? ORDER BY j.created_at,j.rowid'
        else:
            clause = f"""WHERE j.status IN ('planned','queued','running','succeeded','failed') AND {adopted} IS NULL
                ORDER BY CASE WHEN j.status IN ('running','queued','planned') THEN 0 ELSE 1 END,j.updated_at DESC LIMIT 51"""
        rows=conn.execute(f"""SELECT j.model,substr(j.usage,1,4096) AS token_usage,
          j.id,j.task_id,j.run_id,j.role,j.status,j.task_epoch,j.task_status,j.updated_at,j.lease_until,j.cancel_requested,
          j.created_at,t.ordinal,{provider} AS provider,{adopted} AS adopted_at,t.attempt,
          t.status AS current_status,t.spec,p.id AS project_id,p.name AS project_name,
          CASE WHEN j.status='failed' AND (instr(lower(j.error),'outcome unknown')>0 OR j.error='Provider lease expired; no retry') THEN 1 ELSE 0 END AS unknown_outcome
          FROM {table} j JOIN tasks t ON t.id=j.task_id AND t.run_id=j.run_id JOIN runs r ON r.id=j.run_id
          JOIN projects p ON p.id=r.project_id{join} {clause}""",(run_id,) if historical else ()).fetchall()
        if not historical:
            truncated |= len(rows)>50
            rows=rows[:50]
        for row in rows:
            epoch=row['attempt']+(row['current_status']=='pending');current=epoch==row['task_epoch'] and row['current_status']==row['task_status'] and row['current_status'] in ('pending','running')
            status=row['status'];action=None
            if status=='running':
                if _number(row['lease_until']) is None or row['lease_until']<=now:status='interrupted_unknown';action='inspect_execution'
                elif row['cancel_requested'] or not current:status='cancelling'
            elif not historical and not current:continue
            elif row['adopted_at']:status='adopted'
            elif status=='succeeded' and not current:status='obsolete'
            elif status=='queued':status='starting'
            elif status=='planned':status='awaiting_approval';action='approve_execution'
            elif status=='succeeded':status='needs_review';action='review_draft'
            elif status=='failed':
                action='inspect_execution'
                if kind=='provider' and row['unknown_outcome']:status='interrupted_unknown'
            if not isinstance(row['id'],str) or not re.fullmatch(r'[0-9a-f]{16}',row['id']):continue
            try:title=_label(json.loads(row['spec']).get('title'),'Workflow task')
            except (ValueError,TypeError,AttributeError):title='Workflow task'
            elapsed=None
            if status=='running':
                try:elapsed=_age(datetime.fromisoformat(row['updated_at']).timestamp(),now)
                except (ValueError,TypeError):pass
            from .provider_transport import usage
            try:
                tokens = usage(json.loads(row['token_usage'] or '{}'))
            except (TypeError, ValueError, RecursionError):
                tokens = {}
            benchmark = checks = adaptive = parent = answer_value = budget = None
            if kind=='provider' and row['provider']=='codex':
                try:
                    spec = json.loads(row['spec'])
                    key = spec.get('benchmark')
                except (TypeError, ValueError, AttributeError):
                    key = None
                if key in ('buttons','events','assignment','structured'):
                    from .adaptive import validate_result
                    benchmark = key
                    if row['status']=='succeeded':
                        answer = conn.execute('SELECT result FROM provider_jobs WHERE id=?',(row['id'],)).fetchone()[0]
                        try:
                            checks = validate_result(spec,answer)
                        except (TypeError,KeyError,AttributeError,ValueError):
                            checks = None
                    if spec.get('adaptive') in ('simple','medium','complex'):
                        adaptive = spec['adaptive']
                        rec = conn.execute('SELECT j.manifest,r.snapshot FROM provider_jobs j JOIN runs r ON r.id=j.run_id WHERE j.id=?',(row['id'],)).fetchone()
                        try:
                            source = json.loads(rec['manifest']).get('escalated_from')
                            if isinstance(source,str) and re.fullmatch('[a-f0-9]{16}',source):
                                parent = source
                            limit = json.loads(rec['snapshot'])['route']['max_calls']
                            if type(limit) is int and limit in (1,2,3,4):
                                budget = limit
                            if checks and key=='events':
                                value = json.loads(answer).get('tokens')
                                if type(value) is int and abs(value)<10**9:
                                    answer_value = value
                        except (ValueError,TypeError,KeyError,AttributeError,RecursionError):
                            pass
            if adaptive and persisted:
                record=conn.execute('SELECT parent_id,checks FROM adaptive_attempts WHERE job_id=? AND run_id=?',
                                    (row['id'],row['run_id'])).fetchone()
                if record:
                    parent=record['parent_id']
                    # Preserve the original decision even if today's validator differs.
                    try:
                        saved=json.loads(record['checks'] or 'null')
                    except (TypeError,ValueError,RecursionError):
                        saved=None
                    checks=saved if isinstance(saved,list) and saved and all(type(v) is bool for v in saved) else None
            result.append({'kind':kind,'benchmark':benchmark,'checks':checks,
                           'adaptive':adaptive,'escalated_from':parent,'answer_value':answer_value,'call_budget':budget,
                           'model':_label(row['model'],'inherit'),'tokens':tokens,'id':row['id'],'project_id':row['project_id'],'project_name':_label(row['project_name'],'Registered project'),
                           'task_id':row['task_id'],'run_id':row['run_id'],'task_title':title,'role':_label(row['role'],'Specialist'),
                           'provider':row['provider'],'stage':'text','status':status,'elapsed_seconds':round(elapsed,1) if elapsed is not None else None,
                           'progress':{},'review':[],'tests':[],'pending_action':action,'href':None})
            if historical:
                result[-1].update(created_at=row['created_at'],ordinal=row['ordinal'],epoch=row['task_epoch'],
                                  execution_status=row['status'],adopted=bool(row['adopted_at']))
    return result,truncated


def _step(route):
    """The step a code task is on, or the one where it stopped."""
    if route['status'] == 'awaiting_owner':
        return 'decision'
    if route['stage'] != 'stopped':
        return 'tests' if route['stage'] == 'checking' else 'edit'
    last = route['attempts'][-1] if route['attempts'] else {}
    checks = last.get('checks')
    for check in checks or []:
        if check['status'] not in ('passed', 'reviewed'):
            return 'review' if check['kind'] == 'independent_review' else 'tests'
    if checks:
        return 'review'
    # An edit without a patch failed itself; otherwise the checks never started.
    edited = last.get('edit_status') == 'review_required' and route.get('error') != 'Editor produced no candidate patch'
    return 'tests' if edited else 'edit'


def _route(fd, jid, now, active_route):
    """Read only bounded receipt fields. Candidate verification stays in worktrees."""
    from .provider_transport import MODEL_NAME, usage
    try:
        r = _json(fd, 'route.json')
        if r is None:
            return None
        limit, used = r['max_model_calls'], r['reserved_model_calls']
        attempts, deadline = r['attempts'], _number(r['expires_at'])
        if (r['route_id'] != jid or type(limit) is not int or limit not in (2, 3)
                or type(used) is not int or not 0 <= used <= limit or deadline is None
                or not isinstance(attempts, list) or len(attempts) > limit - 1
                or r['stage'] not in ('editing','repairing','preparing_repair','checking','review','stopped')
                or r['status'] not in ('starting','running','awaiting_owner','cancelled','needs_attention')):
            return None
        reports = [usage(a.get(key)) for a in attempts for key in ('edit_usage','review_usage')
                   if key == 'edit_usage' or a.get('review_requested') is True]
        status = r['status']
        if status in ('starting','running'):
            if active_route != ('route', jid) or deadline <= now:status='interrupted_unknown'
            elif _entry(fd,'route.cancel.requested') is not None:status='cancelling'
        current = r.get('current_job_id')
        if not isinstance(current, str) or not worktrees.JOB.fullmatch(current):
            current = None
        local = r.get('local_model')
        return {'local_model': local if isinstance(local, str) and MODEL_NAME.fullmatch(local) else None,
                'agent': 'claude' if r.get('agent') == 'claude' else None,
                'step': _step(r), 'error': _label(r.get('error'), None),
                'stage': r['stage'], 'status': status, 'reserved': used, 'limit': limit, 'job_id': current,
                'seconds_left': int(max(0, deadline-now)) if status == 'running' else None,
                'tokens': {k: sum(x[k] for x in reports if k in x)
                           for k in ('input_tokens','output_tokens','cached_input_tokens')
                           if any(k in x for x in reports)}}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None


def _graph_route(fd, jid, now, active_route):
    """Route evidence for a specific bound root, not an extra model call."""
    projection = _route(fd, jid, now, active_route)
    if projection is None:
        if _entry(fd,'route.claim') is not None:
            return dict(route_id=jid,kind='worktree',status='interrupted_unknown',stage='stopped',reserved=None,limit=None,deadline=None,final_job_id=None),[]
        return None, []
    try:
        raw = _json(fd, 'route.json')
        choices=[]
        for item in raw['attempts']:
            if not isinstance(item,dict) or not worktrees.JOB.fullmatch(item.get('job_id','')):
                raise ValueError('Invalid attempt ID')
            choices.append(item)
        if len({a['job_id'] for a in choices}) != len(choices):
            raise ValueError('Duplicate route attempt')
        final=raw.get('final_job_id')
        result={k:projection[k] for k in ('stage','status','reserved','limit')}
        result.update(route_id=jid,kind='worktree',deadline=raw['expires_at'],
                      final_job_id=final if isinstance(final,str) and worktrees.JOB.fullmatch(final) else None)
        return result, choices
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        return None, []


def _merge_usage(primary, fallback):
    """Mirrored route/operation receipts represent the SAME request."""
    from .provider_transport import usage
    # Prefer the individual operation, supplement its missing fields from its
    # own route copy, never sum the two copies of the same counters.
    return usage(fallback) | usage(primary)


def worktree_graph(conn, run_id, storage, now, active_route=None):
    """One stable run permalink. Read exact DB-bound worktrees, not Live's
    recency window. Private receipts supply evidence; a missing receipt is
    unknown, never proof that a model finished or that it was not charged.
    """
    rows=conn.execute("""SELECT b.*,t.spec,t.ordinal,t.attempt,t.status AS task_status,
                         p.id AS project_id,p.name AS project_name,p.path
                         FROM worktree_bindings b JOIN tasks t ON t.id=b.task_id AND t.run_id=b.run_id
                         JOIN runs r ON r.id=b.run_id JOIN projects p ON p.id=r.project_id
                         WHERE b.run_id=? ORDER BY t.ordinal,b.task_epoch,b.created_at,b.rowid""",(run_id,)).fetchall()
    if not rows:return [], []
    valid={r['id']:r for r in rows if worktrees.JOB.fullmatch(r['id'])}
    events={}
    for event in conn.execute("""SELECT action,json_extract(detail,'$.job_id') jid
          FROM events WHERE run_id=? AND action IN ('worktree_running','worktree_owner_recorded')""",(run_id,)):
        if event['jid'] in valid:events.setdefault(event['jid'],set()).add(event['action'])
    receipts={}; routes=[]; mirrored={}; parents={}; root_fd=None
    try:
        root=worktrees.private_root(storage or worktrees.default_root())
        root_fd=os.open(root,DIR_FLAGS)
        info=os.fstat(root_fd)
        if info.st_uid!=os.getuid() or info.st_mode & 0o077:raise ValueError('Unsafe storage')
        for jid,row in valid.items():
            try:
                fd=os.open(jid,DIR_FLAGS,dir_fd=root_fd)
                try:
                    info=os.fstat(fd)
                    if info.st_uid!=os.getuid() or info.st_mode & 0o077:raise ValueError('Unsafe worktree directory')
                    manifest=_manifest(fd,root,jid)
                    if not manifest or manifest['repository']!=row['path']:raise ValueError('Manifest mismatch')
                    ex=_execution(fd,now)
                    try:execution_data=_json(fd,'execution.json') or {}
                    except (OSError,ValueError,TypeError):execution_data={}
                    reviews,tests,_=_checks(fd,now,historical=True)
                    adoption=_adoption(fd,now)
                    try:adoption_data=_json(fd,'adoption.json') or {}
                    except (OSError,ValueError,TypeError):adoption_data={}
                    route,attempts=_graph_route(fd,jid,now,active_route)
                    if route:
                        # A foreign task cannot contaminate this run's graph.
                        if (all(a['job_id'] in valid and valid[a['job_id']]['task_id']==row['task_id']
                                and valid[a['job_id']]['task_epoch']==row['task_epoch'] for a in attempts)
                            and (not attempts or attempts[0]['job_id']==jid)):
                            route['task_id']=row['task_id']
                            if route.get('final_job_id') not in {a['job_id'] for a in attempts}:route['final_job_id']=None
                            routes.append(route)
                            for i,a in enumerate(attempts):
                                mirrored.setdefault(a['job_id'],a)
                                if i:parents.setdefault(a['job_id'],attempts[i-1]['job_id'])
                    # If a process stops after persisting review_requested but
                    # before writing a reviewer claim/receipt, preserve that
                    # possibly sent request as unknown. Do not invent a call
                    # from quality's temporary budget reservation alone.
                    requested=set(); approved_reviews=set(); approved_tests=set(); approved_quality=set()
                    with os.scandir(fd) as entries:
                        for entry in entries:
                            # Approval records alone are not evidence of a
                            # paid call. Preserve their uncertain dispatch
                            # separately from requests known to have started.
                            approved=re.fullmatch(r'web-(reviewer|quality)-([0-9a-f]{64})\.approval\.json',entry.name)
                            if approved:
                                (approved_reviews if approved[1]=='reviewer' else approved_quality).add(approved[2]);continue
                            approved_test=re.fullmatch(r'web-test-([0-9a-f]{64})-(python-unittest|swift-package|npm-test)\.approval\.json',entry.name)
                            if approved_test:
                                approved_tests.add((approved_test[1],approved_test[2]));continue
                            m=re.fullmatch(r'quality-([0-9a-f]{64})\.json',entry.name)
                            if not m:continue
                            try:
                                q=_json(fd,entry.name)
                                if (q and q.get('id')==jid and q.get('patch_sha256')==m[1]
                                    and q.get('review_requested') is True):requested.add(m[1])
                            except (OSError,ValueError,TypeError):pass
                    receipts[jid]=dict(ex=ex,execution=execution_data,reviews=reviews,tests=tests,adoption=adoption,
                                       adoption_data=adoption_data,requested=requested,approved_reviews=approved_reviews,
                                       approved_quality=approved_quality,approved_tests=approved_tests,
                                       approved_editor=_entry(fd,'web-editor.approval.json') is not None,
                                       has_claim=_entry(fd,'execution.claim') is not None,
                                       has_execution=_entry(fd,'execution.json') is not None)
                finally:os.close(fd)
            except (OSError,ValueError,TypeError,KeyError,AttributeError):continue
    except (OSError,ValueError):pass
    finally:
        if root_fd is not None:os.close(root_fd)
    out=[]
    for row in rows:
        jid=row['id']
        if jid not in valid:continue
        receipt=receipts.get(jid); mirror=mirrored.get(jid,{})
        ex=(receipt or {}).get('ex',{'status':'interrupted_unknown','elapsed_seconds':None})
        invoked=(bool(mirror) or 'worktree_running' in events.get(jid,set()) or
                 bool(receipt and (receipt['has_claim'] or receipt['has_execution'])) or
                 row['status'] in ('running','cancelling','review_required'))
        unknown_dispatch=bool(not invoked and receipt and receipt['approved_editor'])
        if not invoked:
            status='interrupted_unknown' if unknown_dispatch else (row['status'] if row['status'] in ('prepared','preparing','failed','released','cancelled','obsolete') else 'interrupted_unknown')
        else:
            status={'review_required':'needs_review','interrupted':'interrupted_unknown'}.get(ex['status'],ex['status'])
            if status=='prepared':status='interrupted_unknown'
        observed=(receipt or {}).get('execution',{})
        adoption=(receipt or {}).get('adoption',{})
        if adoption.get('status')=='applied':status='applied'
        elif invoked and status=='needs_review' and row['status']=='released':status='released'
        elif invoked and status=='needs_review' and row['status']=='obsolete':status='obsolete'
        elif invoked and status=='needs_review' and row['status']=='cancelled':status='cancelled'
        # The model parameter is unavailable in legacy worktree receipts. Do
        # not infer it from today's agent registry or silently label it Astra.
        from .provider_transport import MODEL_NAME
        model=observed.get('requested_model') or mirror.get('requested_model') or mirror.get('model')
        model=_label(model,'inherit') if isinstance(model,str) and MODEL_NAME.fullmatch(model) else 'inherit'
        try: task_title=_label(json.loads(row['spec']).get('title'),'Workflow task')
        except (ValueError,TypeError,AttributeError):task_title='Workflow task'
        common=dict(kind='worktree',project_id=row['project_id'],project_name=_label(row['project_name'],'Registered project'),
                    run_id=row['run_id'],task_id=row['task_id'],task_title=task_title,role=_label(row['role'],'Implementation'),
                    provider='codex',model=model,ordinal=row['ordinal'],epoch=row['task_epoch'],created_at=row['created_at'],
                    adaptive=None,call_budget=None,benchmark=None,answer_value=None,progress={},pending_action=None,
                    href='/worktrees#job='+jid,worktree_id=jid,adopted=False,final=False)
        tests=list((receipt or {}).get('tests',[]));reviews=(receipt or {}).get('reviews',[])
        # A durable route summary is a mirror of the check receipts. Preserve
        # its evidence if the exact individual receipt is unavailable, but
        # never count both copies or assume an unchecked result is verified.
        patch=mirror.get('patch_sha256') or (receipt or {}).get('adoption_data',{}).get('patch_sha256')
        if not isinstance(patch,str) or not re.fullmatch('[a-f0-9]{64}',patch):patch=None
        if patch and isinstance(mirror.get('checks'),list):
            recorded={(c['_patch'],c['kind']) for c in tests}
            for check in mirror['checks']:
                if not isinstance(check,dict):continue
                kind,status_=check.get('kind'),check.get('status')
                if kind not in ('python-unittest','npm-test','swift-package') or (patch,kind) in recorded:continue
                code=check.get('exit_code');verified=check.get('verified') is True and type(code) is int and ((status_=='passed' and code==0) or (status_=='failed' and 1<=code<=125))
                tests.append(dict(_patch=patch,kind=kind,status=status_ if status_ in ('passed','failed','cancelled','stale','failed_to_verify') else 'interrupted_unknown',
                                  elapsed_seconds=None,freshness='not_rechecked' if verified else None,recorded_verified=verified))
                recorded.add((patch,kind))
        known_checks={(c['_patch'],c['kind']) for c in tests}
        for sha,kind in sorted((receipt or {}).get('approved_tests',set())):
            if (sha,kind) not in known_checks:
                tests.append(dict(_patch=sha,kind=kind,status='interrupted_unknown',elapsed_seconds=None,freshness=None,recorded_verified=False))
        # Manual checks may have been executed for multiple revisions of the
        # same workspace. Only count checks tied to a known candidate diff;
        # if there is exactly one historical diff, its evidence is unambiguous.
        hashes={c['_patch'] for c in tests+reviews}|(receipt or {}).get('approved_reviews',set())
        if patch is None and len(hashes)==1:patch=next(iter(hashes))
        chosen=[c for c in tests if c['_patch']==patch and c['recorded_verified']]
        # Keep distinct test evidence, but an independent model's report is
        # never interpreted as an objective passed check.
        tests_public=[{k:c[k] for k in ('kind','status','elapsed_seconds','freshness','recorded_verified')}
                      | {'candidate':c['_patch']==patch} for c in tests]
        owner_recorded='worktree_owner_recorded' in events.get(jid,set())
        out.append(common | dict(id=jid,stage='implementation',status=status,model_call=invoked,
                                 execution_status='succeeded' if ex['status']=='review_required' else ex['status'],
                                 tokens=_merge_usage(observed.get('usage'),mirror.get('edit_usage')),
                                 elapsed_seconds=ex.get('elapsed_seconds'),checks=[c['status']=='passed' for c in chosen] or None,
                                 tests=tests_public,review=[],escalated_from=parents.get(jid),
                                 adoption_status=adoption.get('status','unknown'),owner_recorded=owner_recorded,
                                 binding_status=row['status'],unknown_dispatch=unknown_dispatch,
                                 checks_unknown=sum(not c['recorded_verified'] for c in tests if c['_patch']==patch) if patch else len(tests),
                                 task_accepted=bool(owner_recorded and row['task_status']=='done' and row['attempt']==row['task_epoch'])))
        wanted={x['_patch']:x for x in reviews}
        requested=set((receipt or {}).get('requested',set()))
        if mirror.get('review_requested') is True and patch:requested.add(patch)
        for sha in requested:
            wanted.setdefault(sha,{'_patch':sha,'status':'interrupted_unknown','tokens':{},'elapsed_seconds':None,'freshness':None})
        for sha in (receipt or {}).get('approved_reviews',set()):
            wanted.setdefault(sha,{'_patch':sha,'status':'interrupted_unknown','tokens':{},'elapsed_seconds':None,'freshness':None,'unknown_dispatch':True})
        for sha,check in sorted(wanted.items(),key=lambda item:(item[1].get('recorded_at') or '',item[0])):
            # Stable, opaque node ID, not an extra count for the summary copy.
            node=hashlib.sha256((jid+':review:'+sha).encode()).hexdigest()[:32]
            out.append(common | dict(id=node,stage='reviewer',role='Independent review',status={'reviewed':'needs_review'}.get(check['status'],check['status']),
                                     execution_status=check['status'],model_call=not check.get('unknown_dispatch',False),
                                     unknown_dispatch=bool(check.get('unknown_dispatch')),
                                     model=(check.get('requested_model') or mirror.get('review_model') or 'inherit') if isinstance(check.get('requested_model') or mirror.get('review_model') or 'inherit',str) and MODEL_NAME.fullmatch(check.get('requested_model') or mirror.get('review_model') or 'inherit') else 'inherit',
                                     tokens=_merge_usage(check.get('tokens'),mirror.get('review_usage') if sha==patch else None),
                                     elapsed_seconds=check.get('elapsed_seconds'),checks=None,tests=[],review=[],
                                     escalated_from=None,review_of=jid,review_candidate=sha==patch,
                                     freshness=check.get('freshness'),checks_unknown=0))
    return out,routes


def snapshot(store, storage=None, *, clock=time.time, history=False, active_route=None):
    """Return JSON-safe managed job metadata, bounded and side-effect free."""
    now = clock()
    from . import task_start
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
                route = None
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
                        route = _route(fd, jid, now, active_route)
                        if route:
                            route['one_approval'] = bool(row) and row['run_id'] == task_start.identity(jid, 'run')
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
                if route and route['status'] in ('starting','running','cancelling','interrupted_unknown') and status not in ('released','applied','obsolete','cancelling'):
                    status = route['status']
                out['truncated'] |= checks_truncated
                out['jobs'].append({'kind':'worktree','run_id':row['run_id'] if row else None,'id': jid, 'project_id': project_id, 'project_name': name,
                                    'task_id': task_id, 'task_title': task_title, 'role': role,
                                    'provider': 'local' if stage in ('test', 'adoption', 'owner') else 'codex',
                                    'stage': stage, 'status': status, 'execution_status': execution['status'],
                                    'binding_status': binding, 'adoption_status': adoption['status'],
                                    'route': route, 'elapsed_seconds': elapsed, 'progress': execution['progress'],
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
