"""One explicitly authorized quality pipeline for an isolated patch.

Local tests run first. A failed, stale, interrupted or cancelled check prevents
the paid review. Every constituent attempt uses its own fingerprint and claim.
Nothing applies a patch, approves a workflow gate, retries or publishes.
"""
from __future__ import annotations

import os
import json
import re
import time

from . import worktree_tests, worktree_reviewer
from .safe_io import read_object
from .worktrees import load, inspect, digest
from .provider_transport import discover

SHA = re.compile(r"[0-9a-f]{64}\Z")


def paths(storage, jid, sha):
    if not isinstance(sha, str) or not SHA.fullmatch(sha):
        raise ValueError("Invalid quality pipeline patch identity")
    _, job, _ = load(storage, jid)
    return job / ("quality-" + sha + ".json"), job / ("quality-" + sha + ".claim")


def cancel_path(storage, jid, sha):
    path, _ = paths(storage, jid, sha)
    return path.with_suffix('.cancel.requested')


def cancel_requested(storage, jid, sha):
    path = cancel_path(storage, jid, sha)
    return path.exists() or path.is_symlink()


def cancel(storage, jid, sha, *, approved=False):
    """Record intent even when the approving controller is gone.

    This marker fences the next paid review as well as running local children.
    It does not claim that a disconnected worker has already stopped.
    """
    result = status(storage, jid, sha)
    if result['status'] == 'not_started' and not approved:
        raise ValueError('No matching approved quality pipeline')
    if result['status'] in ('not_started', 'running', 'interrupted_unknown'):
        try: fd = os.open(cancel_path(storage, jid, sha), os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        except FileExistsError: pass
        else:
            with os.fdopen(fd, 'w') as stream:
                json.dump({'at':time.time()}, stream);stream.flush();os.fsync(stream.fileno())
        return result | {'cancel_requested':True}
    return result


def preview(storage, jid, sha, discovery=discover):
    state, claim = paths(storage, jid, sha)
    if state.exists() or claim.exists():
        raise ValueError("A quality pipeline already exists for this patch; no automatic retry")
    options = worktree_tests.options(storage, jid)
    if not options:
        raise ValueError("No supported offline test command; use the manual review controls")
    tests = [worktree_tests.preview(storage, jid, sha, test["id"], discovery)
             for test in options]
    reviewer = worktree_reviewer.preview(storage, jid, sha, discovery)
    manifest = {
        "id": jid, "patch_sha256": sha,
        "tests": tests, "reviewer": reviewer, "max_model_calls": 1,
        "order": "offline_tests_then_independent_review",
        "on_test_failure": "stop_before_model_call",
        "automatic_retry": False, "automatic_adoption": False,
        "timeout_seconds": sum(t["manifest"]["timeout_seconds"] for t in tests)
                           + reviewer["manifest"]["timeout_seconds"],
    }
    return {"manifest": manifest, "fingerprint": digest(manifest)}


def status(storage, jid, sha):
    path, claim = paths(storage, jid, sha)
    state = read_object(path, optional=True)
    if state is None:
        return {"status": "interrupted_unknown" if claim.exists() else "not_started",
                "steps": [], "patch_sha256": sha, "cancel_requested":cancel_requested(storage,jid,sha)}
    if state.get("patch_sha256") != sha or state.get("id") != jid:
        raise ValueError("Quality receipt identity mismatch")
    state['cancel_requested'] = cancel_requested(storage,jid,sha)
    if state["status"] == "completed":
        try:
            current = inspect(storage, jid)["patch_sha256"]
        except (ValueError, OSError):
            current = None
        if current != sha:
            state.update(status="stale", error="Patch changed; results cannot be reused")
    elif state["status"] == "running" and time.time() > state["expires_at"]:
        state.update(status="interrupted_unknown", error="Outcome unknown; no automatic retry")
    return state


def execute(storage, jid, sha, expected, discovery=discover, stop_event=None,
            current=lambda: True):
    plan = preview(storage, jid, sha, discovery)
    if expected != plan["fingerprint"] or not current():
        raise ValueError("Quality plan or workflow changed; review again")
    manifest = plan["manifest"]
    path, claim = paths(storage, jid, sha)
    try:
        fd = os.open(claim, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
    except FileExistsError:
        raise ValueError("Quality pipeline already claimed; no retry") from None
    state = {"id": jid, "patch_sha256": sha, "fingerprint": expected,
             "status": "running", "steps": [
                 {"kind": t["manifest"]["kind"], "status": "pending"} for t in manifest["tests"]
             ] + [{"kind": "independent_review", "status": "pending"}],
             "started_at": time.time(), "expires_at": time.time() + manifest["timeout_seconds"] + 30,
             "review_requested": False, "automatic_adoption": False}
    save = lambda: worktree_tests.save(path, state)
    class PersistentStop:
        def is_set(self):
            return cancel_requested(storage,jid,sha) or stop_event is not None and stop_event.is_set()
    cancelled=PersistentStop()
    def check():
        if cancelled.is_set():
            raise InterruptedError("Cancelled")
        if not current() or inspect(storage, jid)["patch_sha256"] != sha:
            raise ValueError("Workflow or reviewed patch changed")
        if time.time() >= state["expires_at"]:
            raise ValueError("Quality pipeline deadline reached")
    save()
    try:
        for index, test in enumerate(manifest["tests"]):
            check()
            step = state["steps"][index]
            step["status"] = "running"
            save()
            receipt = worktree_tests.execute(storage, jid, sha, step["kind"],
                                             test["fingerprint"], discovery, cancelled)
            step["status"] = receipt["status"]
            step["verified"] = receipt.get("verified", False)
            step["exit_code"] = receipt.get("exit_code")
            save()
            if receipt["status"] == "cancelled":
                raise InterruptedError("Cancelled")
            if receipt["status"] != "passed" or not step["verified"] or step["exit_code"] != 0:
                state.update(status="needs_attention", error="Offline test did not pass; review not requested")
                return state
        check()
        step = state["steps"][-1]
        step["status"] = "running"
        save()
        # Verify the reviewed provider executable and prompt again before
        # requesting the sole model call, not after sending it.
        fresh = worktree_reviewer.preview(storage, jid, sha, discovery)
        if fresh["fingerprint"] != manifest["reviewer"]["fingerprint"]:
            raise ValueError("Reviewer plan changed")
        check()
        state["review_requested"] = True
        save()
        receipt = worktree_reviewer.execute(storage, jid, sha,
                                             manifest["reviewer"]["fingerprint"], discovery, cancelled)
        step["status"] = receipt["status"]
        if receipt["status"] == "cancelled":
            raise InterruptedError("Cancelled")
        check()
        state["status"] = "completed" if receipt["status"] == "reviewed" else "needs_attention"
        if state["status"] != "completed":
            state["error"] = "Independent review did not complete"
    except InterruptedError:
        state.update(status="cancelled", error="Quality pipeline cancelled; no retry")
    except (ValueError, OSError, TypeError, KeyError):
        state.update(status="needs_attention", error="Quality plan changed or a check could not start; no retry")
    finally:
        for step in state["steps"]:
            if step["status"] in ("pending", "running"):
                step["status"] = "not_completed"
        state["finished_at"] = time.time()
        save()
    return state
