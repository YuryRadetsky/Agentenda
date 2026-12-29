"""Bounded edit → offline quality checks → optional repair → owner review.

The owner authorizes a committed snapshot, original request, exact test
commands, one provider identity, at most two edit calls and one independent
review of a bounded generated diff. Only a verified failing test permits a
fresh repair attempt. No source writes, automatic adoption or retry on an
unknown provider outcome. All attempts have separate durable receipts.
"""
from __future__ import annotations

import os
import time

from . import quality_pipeline as quality, worktrees, worktree_runner as runner
from . import worktree_tests as tests, worktree_bindings as bindings
from . import worktree_reviewer as reviewer, worktree_adoption as adoption
from .provider_transport import binary_identity, discover, usage
from .safe_io import read_object


def paths(storage, jid):
    _, folder, _ = worktrees.load(storage, jid)
    return folder / 'route.json', folder / 'route.claim'


def protected_harness(files):
    """Existing test definitions and command manifests cannot be rewritten
    under an upfront automatic grant. New tests are allowed; this is a
    conservative guard, not a proof that a test suite is sufficient."""
    return sorted(path for path in files if
                  any(part.casefold() in ('test','tests','__tests__') for part in path.split('/')[:-1])
                  or path.rsplit('/',1)[-1].casefold() in ('package.json','package.swift','package.resolved'))


def preview(storage, jid, brief, timeout, max_edits, discovery=discover, context=None):
    if type(max_edits) is not int or max_edits not in (1, 2):
        raise ValueError('Choose one edit or one edit plus one repair')
    if not isinstance(brief, str) or len(brief.encode()) > 6500:
        raise ValueError('Brief exceeds bounded route limit')
    path, claim = paths(storage, jid)
    if path.exists() or claim.exists():
        raise ValueError('This route has already been attempted; no restart')
    record, _, _ = worktrees.load(storage, jid)
    baseline = record['plan']
    if worktrees.preview(baseline['manifest']['repository'])['fingerprint'] != baseline['fingerprint']:
        raise ValueError('Source HEAD changed; review a new snapshot')
    editor = runner.preview_run(storage, jid, brief, timeout, discovery, context)
    commands = [{'kind': x['id'], 'command': x['argv'],
                 'tool_identity': binary_identity(x['argv'][0])}
                for x in tests.options(storage, jid)]
    if not commands:
        raise ValueError('No supported offline tests on the approved baseline; use manual execution')
    manifest = {'route_id': jid, 'snapshot_fingerprint': baseline['fingerprint'],
                'base': baseline['manifest']['commit'], 'editor': editor,
                'test_commands': commands, 'protected_harness': protected_harness(baseline['manifest']['files']), 'max_edits': max_edits,
                'max_model_calls': max_edits + 1,
                'timeout_seconds': max_edits * (timeout + tests.TIMEOUT * len(commands)) + 150,
                'repair_policy': 'verified_nonzero_test_exit_only_fresh_original_snapshot',
                'repair_context': 'only_failed_command_id_and_exit_code_no_raw_logs_or_previous_diff',
                'review_policy': 'one_bounded_generated_text_diff_after_all_tests_pass',
                'network_for_tests': False, 'automatic_adoption': False,
                'retry_on_provider_failure': False}
    return {'manifest': manifest, 'fingerprint': worktrees.digest(manifest)}


def status(storage, jid):
    path, claim = paths(storage, jid)
    state = read_object(path, optional=True)
    if state is None:
        return {'status': 'interrupted_unknown' if claim.exists() else 'not_started',
                'route_id': jid, 'attempts': []}
    if state.get('route_id') != jid:
        raise ValueError('Route receipt identity mismatch')
    if state['status'] == 'running' and time.time() >= state['expires_at']:
        state.update(status='interrupted_unknown', error='Route deadline exceeded; inspect individual receipts')
    if state['status'] == 'awaiting_owner':
        try:
            if adoption.status(storage, state['final_job_id'])['status'] == 'applied':
                state.update(status='applied', stage='review')
            elif quality.status(storage, state['final_job_id'], state['final_patch_sha256'])['status'] != 'completed':
                state.update(status='needs_attention', stage='stopped', error='Final patch or check evidence is stale')
        except (ValueError, OSError, KeyError):
            state.update(status='needs_attention', stage='stopped', error='Final candidate unavailable')
    supplied = []
    for attempt in state.get('attempts', []):
        supplied.append(usage(attempt.get('edit_usage')))
        if attempt.get('review_requested'):
            supplied.append(usage(attempt.get('review_usage')))
    state['reported_tokens'] = {
        key: {'total': sum(x[key] for x in supplied if key in x),
              'reported_calls': sum(key in x for x in supplied)}
        for key in ('input_tokens', 'output_tokens', 'cached_input_tokens')
    }
    return state


def context_for(store, jid, expected_status):
    return bindings.get_context(store, jid, expected_status) if bindings.row(store, jid) else None


def execute(store, storage, jid, brief, timeout, max_edits, expected,
            discovery=discover, stop_event=None, on_attempt=lambda jid: None):
    context = context_for(store, jid, 'prepared')
    plan = preview(storage, jid, brief, timeout, max_edits, discovery, context)
    if plan['fingerprint'] != expected:
        raise ValueError('Route plan changed; approve it again')
    approved = plan['manifest']
    record, _, _ = worktrees.load(storage, jid)
    source = record['plan']['manifest']['repository']
    initial_context = worktrees.digest(context)
    provider = approved['editor']['manifest']['identity']
    path, claim = paths(storage, jid)
    try:
        fd = os.open(claim, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
    except FileExistsError:
        raise ValueError('Route already claimed; no restart') from None
    state = {'route_id': jid, 'fingerprint': expected, 'status': 'running',
             'stage': 'editing', 'attempts': [], 'current_job_id': jid,
             'max_model_calls': approved['max_model_calls'], 'reserved_model_calls': 0,
             'expires_at': time.time() + approved['timeout_seconds'],
             'started_at': time.time(), 'automatic_adoption': False}
    def save(): tests.save(path, state)
    def guard():
        if stop_event is not None and stop_event.is_set():
            raise InterruptedError('Cancelled')
        if time.time() >= state['expires_at']:
            raise ValueError('Route deadline exceeded')
        with store.connection() as conn:
            if not conn.execute('SELECT 1 FROM projects WHERE path=?',(source,)).fetchone():
                raise ValueError('Project removed from registry')
        if worktrees.preview(source)['fingerprint'] != approved['snapshot_fingerprint']:
            raise ValueError('Source snapshot changed')
        if discovery('codex')['identity'] != provider:
            raise ValueError('Provider executable changed')
    def reserve():
        if state['reserved_model_calls'] >= state['max_model_calls']:
            raise ValueError('Approved model call budget exhausted')
        state['reserved_model_calls'] += 1
        save()
    save()
    current_id = jid
    next_brief = brief
    try:
        for index in range(max_edits):
            guard()
            on_attempt(current_id)
            context = context_for(store, current_id, 'prepared')
            if worktrees.digest(context) != initial_context:
                raise ValueError('Workflow assignment changed')
            edit = runner.preview_run(storage, current_id, next_brief, timeout, discovery, context)
            if edit['manifest']['identity'] != provider or edit['manifest']['snapshot'] != approved['snapshot_fingerprint']:
                raise ValueError('Editor scope changed')
            if index == 0 and edit['fingerprint'] != approved['editor']['fingerprint']:
                raise ValueError('Initial editor plan changed')
            state['current_job_id'] = current_id
            attempt = {'job_id': current_id, 'number': index + 1, 'edit_status': 'running', 'checks': []}
            state['attempts'].append(attempt)
            state['stage'] = 'editing' if index == 0 else 'repairing'
            save()
            if context is not None:
                if bindings.begin(store, current_id) != context:
                    bindings.finish(store, current_id, 'failed')
                    raise ValueError('Workflow context changed at launch')
            try:
                reserve()
                result = runner.execute(storage, current_id, next_brief, edit['fingerprint'],
                                        timeout, discovery, stop_event, context,
                                        (lambda: bindings.current(store, current_id)) if context else None)
            except (ValueError, OSError):
                if context: bindings.finish(store, current_id, 'failed')
                raise
            if context: bindings.finish(store, current_id, result['status'])
            attempt['edit_status'] = result['status']
            attempt['edit_usage'] = result.get('usage', {})
            save()
            if result['status'] == 'cancelled':
                raise InterruptedError('Cancelled')
            if result['status'] != 'review_required':
                state.update(status='needs_attention', stage='stopped', error='Editor did not complete; no automatic retry')
                return state
            guard()
            report = worktrees.inspect(storage, current_id)
            if not report['changes']:
                state.update(status='needs_attention', stage='stopped', error='Editor produced no candidate patch')
                return state
            sha = report['patch_sha256']
            attempt['patch_sha256'] = sha
            if any(change['path'] in approved['protected_harness'] for change in report['changes']):
                state.update(status='needs_attention', stage='stopped',
                             error='Existing tests or test manifest changed; manual review required')
                return state
            check_plan = quality.preview(storage, current_id, sha, discovery)
            qm = check_plan['manifest']
            actual = [{'kind': t['manifest']['kind'], 'command': t['manifest']['command'],
                       'tool_identity': t['manifest']['tool_identity']} for t in qm['tests']]
            if actual != approved['test_commands'] or any(t['manifest']['sandbox_identity'] != provider for t in qm['tests']) or qm['reviewer']['manifest']['identity'] != provider:
                raise ValueError('Detected test commands or provider changed; separate approval required')
            state['stage'] = 'checking'
            save()
            def current():
                try:
                    guard()
                    return worktrees.digest(context_for(store, current_id, 'review_required')) == initial_context
                except (ValueError, OSError, InterruptedError): return False
            # Reserve the possible review call in advance; return it only when
            # the quality receipt proves that no reviewer request was made.
            reserve()
            receipt = quality.execute(storage, current_id, sha, check_plan['fingerprint'],
                                      discovery, stop_event, current)
            if not receipt['review_requested']:
                state['reserved_model_calls'] -= 1
            attempt['checks'] = receipt['steps']
            attempt['review_requested'] = receipt['review_requested']
            if receipt['review_requested']:
                try: attempt['review_usage'] = usage(reviewer.status(storage, current_id, sha).get('usage'))
                except (ValueError, OSError): attempt['review_usage'] = {}
            save()
            if receipt['status'] == 'cancelled' or stop_event is not None and stop_event.is_set():
                raise InterruptedError('Cancelled')
            if receipt['status'] == 'completed':
                state.update(status='awaiting_owner', stage='review', final_job_id=current_id,
                             final_patch_sha256=sha)
                return state
            failed = next((x for x in receipt['steps'] if x['status'] == 'failed' and
                           x.get('verified') is True and type(x.get('exit_code')) is int
                           and 1 <= x['exit_code'] <= 125 and x['kind'] in {t['kind'] for t in approved['test_commands']}), None)
            if receipt['review_requested'] or not failed or index + 1 >= max_edits:
                state.update(status='needs_attention', stage='stopped', error='Quality check did not pass; budget or safe repair conditions exhausted')
                return state
            guard()
            if not current(): raise ValueError('Workflow changed before repair')
            next_brief = brief.strip() + ("\n\nBounded repair attempt from the same original committed snapshot. "
                                         "The previous isolated candidate failed the approved offline check "
                                         + failed['kind'] + " with exit code " + str(failed['exit_code'])
                                         + ". Reproduce and correct the underlying issue; do not bypass, disable "
                                         "or weaken tests just to pass. No previous diff or raw logs are supplied.")
            state['stage'] = 'preparing_repair'
            save()
            if context is not None:
                # The previous candidate stays on disk but is no longer the
                # active workflow binding. A new task-bound snapshot is pinned.
                bindings.release(store, current_id)
                next_plan = bindings.preview(store, context['task_id'], context['role'])
                if next_plan['snapshot_fingerprint'] != approved['snapshot_fingerprint']:
                    raise ValueError('Source changed before repair')
                new = bindings.prepare(store, context['task_id'], context['role'], next_plan['fingerprint'], storage)
            else:
                new = worktrees.prepare(source, approved['snapshot_fingerprint'], storage)
            current_id = new['id']
            state['current_job_id'] = current_id
            save()
    except InterruptedError:
        state.update(status='cancelled', stage='stopped', error='Route cancelled; candidates retained')
    except (ValueError, OSError, TypeError, KeyError):
        state.update(status='needs_attention', stage='stopped',
                     error='Route plan, provider, test scope or workflow changed; no automatic retry')
    finally:
        if state['status'] == 'running':
            state.update(status='needs_attention', stage='stopped', error='Route stopped without a verified outcome')
        state['finished_at'] = time.time()
        save()
    return state
