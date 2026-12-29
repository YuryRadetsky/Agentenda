"""Consistent local SQLite snapshots; never initialize or replace a database."""
from __future__ import annotations

import errno
import json
import os
import sqlite3
import stat
import tempfile
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

_REQUIRED = frozenset({"settings", "agents", "projects", "workflows", "runs", "tasks", "handoffs", "events"})
_RECOVERY_TABLES = _REQUIRED | frozenset({
    "dynamic_agents", "execution_jobs", "local_jobs", "local_adoptions",
    "auto_runs", "auto_dispatches", "provider_jobs", "provider_auto_grants",
    "provider_auto_jobs", "worktree_bindings", "lifecycle_observations",
    "lifecycle_history", "workspace_agent_sources", "workspace_agent_entries",
})
_RECOVERY_OPTIONAL_METADATA = frozenset({"monitor_labels","adaptive_routes","adaptive_attempts","adaptive_grants"})
_SUFFIXES = ("", "-wal", "-shm", "-journal")


def _path(path: Path) -> Path:
    path = Path(os.path.abspath(Path(path).expanduser()))
    parent = path.parent
    # Require canonical directories (e.g. /private/tmp rather than a symlink
    # to it on macOS). Refuse aliases instead of silently following them.
    try:
        if parent.resolve(strict=True) != parent:
            raise ValueError("Database directory must not use symbolic links")
        info = parent.lstat()
    except (OSError, RuntimeError):
        raise ValueError("Cannot verify database directory") from None
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError("Database directory must be owned by you and not writable by other users")
    return path


def _directory_identity(path: Path):
    try:info = _path(path).parent.lstat()
    except OSError:raise ValueError("Cannot verify database directory") from None
    return info.st_dev, info.st_ino


def _source(path: Path, *, standalone: bool = False, expected=None):
    path = _path(path)
    directory = _directory_identity(path)
    identity = None
    for suffix in _SUFFIXES:
        candidate = Path(str(path) + suffix)
        for attempt in range(2):
            try:
                info = candidate.lstat()
            except FileNotFoundError:
                if not suffix:
                    raise ValueError("Source database does not exist") from None
                break
            except OSError:
                raise ValueError("Cannot verify database file metadata") from None
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError("Database and sidecars must be regular owner-only files with no aliases or hard links")
            # Like Store, tolerate only the SQLite unlink race: validate a
            # replacement inode afresh, never retry permission/owner failures.
            if suffix and info.st_nlink == 0 and attempt == 0:
                continue
            if info.st_nlink != 1:
                raise ValueError("Database and sidecars must have exactly one link")
            if standalone and suffix:
                raise ValueError("Restore source must be a standalone backup without SQLite sidecars")
            if not suffix:
                identity=(directory,info.st_dev,info.st_ino)
            break
    if expected is not None and identity != expected:
        raise ValueError("Source database was replaced during snapshot")
    return path,identity


def _target(path: Path, *, expected=None) -> Path:
    path = _path(path)
    if expected is not None and _directory_identity(path) != expected:
        raise ValueError("Snapshot destination directory was replaced")
    for suffix in _SUFFIXES:
        if os.path.lexists(str(path) + suffix):
            raise ValueError("Destination or one of its SQLite sidecars already exists; choose a different filename")
    return path


def _verify(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA trusted_schema=OFF")
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not _REQUIRED <= tables:
        raise ValueError("Not an Agentenda database: required tables are missing")
    if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite integrity check failed")
    if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ValueError("SQLite foreign key check failed")


def _known_recovery_columns():
    # Build only an in-memory schema from our own code, never open the live
    # workspace or launch a worker. Missing historical feature tables and
    # additive columns are supported; unrecognized future authority columns
    # are not silently restored.
    from .store import (SCHEMA, EXECUTION_SCHEMA, LOCAL_SCHEMA, LIFECYCLE_SCHEMA,
                        DISPATCH_SCHEMA, PROVIDER_SCHEMA, WORKTREE_SCHEMA, PROVIDER_AUTO_SCHEMA)
    from .source_catalog import SCHEMA_SOURCES,SCHEMA_ENTRIES
    with closing(sqlite3.connect(":memory:")) as schema:
        schema.executescript(SCHEMA+EXECUTION_SCHEMA+LOCAL_SCHEMA+LIFECYCLE_SCHEMA+DISPATCH_SCHEMA+
                             PROVIDER_SCHEMA+WORKTREE_SCHEMA+PROVIDER_AUTO_SCHEMA)
        schema.execute(SCHEMA_SOURCES)
        schema.execute(SCHEMA_ENTRIES)
        schema.execute("ALTER TABLE tasks ADD COLUMN quality_verdict TEXT NOT NULL DEFAULT ''")
        schema.execute("ALTER TABLE local_jobs ADD COLUMN dependencies TEXT NOT NULL DEFAULT '[]'")
        names=[row[0] for row in schema.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        return {name:{row[1] for row in schema.execute(f"PRAGMA table_xinfo({name})")} for name in names}


def _fence_recovery(conn: sqlite3.Connection) -> dict:
    """Revoke inherited execution authority in the unpublished recovery copy."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    known=_known_recovery_columns()
    invalid=not _REQUIRED <= tables or tables - _RECOVERY_TABLES - _RECOVERY_OPTIONAL_METADATA
    invalid=invalid or tables-known.keys() or conn.execute("SELECT 1 FROM sqlite_master WHERE type IN ('view','trigger') OR upper(sql) LIKE 'CREATE VIRTUAL TABLE%' LIMIT 1").fetchone()
    if not invalid:
        invalid=any({row[1] for row in conn.execute(f"PRAGMA table_xinfo({table})")}-known[table] for table in tables)
    if invalid:
        raise ValueError("Unrecognized Agentenda recovery schema; use a compatible recovery tool")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    note = "Recovery fence: prior execution authorization invalidated; review and authorize again"
    report = {}
    conn.execute("PRAGMA foreign_keys=ON")
    with conn:
        for table, active, terminal, extra in (
            ("execution_jobs", "planned,queued,running", "cancelled", "fence='',lease_until=0,not_before=0,"),
            ("local_jobs", "planned,queued,running", "cancelled", "fence='',lease_until=0,cancel_requested=1,"),
            ("provider_jobs", "planned,queued,running", "cancelled", "fence='',lease_until=0,cancel_requested=1,"),
            ("worktree_bindings", "preparing,prepared,running,cancelling,review_required", "obsolete", ""),
            ("dynamic_agents", "proposed,approved", "retired", ""),
        ):
            if table not in tables:
                report[table]=0
                continue
            states = active.split(',')
            where = "status IN (" + ','.join('?' for _ in states) + ')'
            rows = conn.execute(f"SELECT id,run_id,task_id,status FROM {table} WHERE {where}", states).fetchall()
            report[table] = len(rows)
            conn.execute(f"UPDATE {table} SET status=?,{extra}updated_at=? WHERE {where}", [terminal, now, *states])
            for id_, run, task, old in rows:
                _recovery_event(conn, run, task, now, {"table": table, "id": id_, "from": old, "to": terminal})
        if "adaptive_routes" in tables:
            rows=conn.execute("SELECT run_id,state FROM adaptive_routes WHERE state IN ('active','awaiting_owner')").fetchall()
            report["adaptive_routes"]=len(rows)
            for run,old in rows:
                terminal='interrupted_unknown' if old=='active' else 'stopped'
                conn.execute("UPDATE adaptive_routes SET state=?,deadline=0 WHERE run_id=?",(terminal,run))
                _recovery_event(conn,run,None,now,{"table":"adaptive_routes","from":old,"to":terminal})
        if "adaptive_grants" in tables:
            rows=conn.execute("SELECT run_id FROM adaptive_grants WHERE automatic=1").fetchall()
            report["adaptive_grants"]=len(rows)
            conn.execute("UPDATE adaptive_grants SET automatic=0 WHERE automatic=1")
            for (run,) in rows:
                _recovery_event(conn,run,None,now,{"table":"adaptive_grants","from":"automatic","to":"disabled"})
        # Paused grants are resumable, so stop them too. Clear the expiration
        # of provider grants and preserve their original manifest for audit.
        for table, extra in (("auto_runs", ""), ("provider_auto_grants", "expires_at=0,")):
            if table not in tables:
                report[table]=0
                continue
            rows = conn.execute(f"SELECT run_id,state FROM {table} WHERE state IN ('active','paused')").fetchall()
            report[table] = len(rows)
            conn.execute(f"UPDATE {table} SET state='stopped',{extra}note=?,updated_at=? WHERE state IN ('active','paused')", (note, now))
            for run, old in rows:
                _recovery_event(conn, run, None, now, {"table": table, "from": old, "to": "stopped"})
        # Bump both running and pending task epochs: old handoffs and scoped
        # MCP connections cannot become valid again after retrying a task.
        rows = conn.execute("SELECT id,run_id,status,attempt FROM tasks WHERE status IN ('pending','running')").fetchall()
        report["task_epochs_invalidated"] = len(rows)
        conn.execute("UPDATE tasks SET status=CASE WHEN status='running' THEN 'failed' ELSE status END,attempt=attempt+1,updated_at=? WHERE status IN ('pending','running')", (now,))
        for task, run, old, attempt in rows:
            _recovery_event(conn, run, task, now, {"table": "tasks", "from": old, "to": "failed" if old == "running" else old, "old_attempt": attempt, "new_attempt": attempt + 1})
        # No passive provider reads or folder discovery until the owner
        # checks settings on the recovered machine. Keep paths for review.
        row = conn.execute("SELECT value FROM settings WHERE key='workspace'").fetchone()
        # Legacy workspaces had no workspace row; write a disabled one
        # rather than permitting Store.initialize() to activate discovery
        # from a legacy inventory on its first opening.
        ws = json.loads(row[0]) if row else {"version":1,"initialized":False,"roots":[],"excluded_projects":[]}
        if not isinstance(ws, dict) or ws.get('version') != 1 or not isinstance(ws.get('roots'), list):
            raise ValueError("Unknown workspace settings; recovery refused")
        ws['monitors'] = {'claude': False, 'codex': False}
        ws['lifecycle_capture'] = {'claude': False, 'codex': False}
        ws['lifecycle_since'] = {}
        ws['system_monitor'] = False
        for root in ws['roots']:
            if not isinstance(root, dict):
                raise ValueError("Unknown workspace root; recovery refused")
            root['auto'] = False
        conn.execute("INSERT INTO settings (key,value) VALUES ('workspace',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(ws, ensure_ascii=False),))
        conn.execute("INSERT INTO settings (key,value) VALUES ('recovery_fence',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps({'at': now, 'revoked': report, 'note': note}),))
    return report


def _recovery_event(conn, run, task, now, detail):
    conn.execute("INSERT INTO events(run_id,task_id,action,actor,detail,at) VALUES (?,?,?,?,?,?)", (run, task, "recovery_fence", "recovery", json.dumps(detail), now))


def _sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            os.fsync(fd)
        except OSError as exc:
            # Some filesystems (including macOS variants) reject directory
            # fsync. The database content itself is synced before publishing.
            if exc.errno not in (errno.EINVAL, errno.ENOTSUP):
                raise
    finally:
        os.close(fd)


def _copy(source: Path, target: Path, *, standalone: bool) -> dict:
    source, source_identity = _source(source, standalone=standalone)
    target = _target(target)
    target_directory = _directory_identity(target)
    try:fd, temp_name = tempfile.mkstemp(prefix=".agentdesk-snapshot-", suffix=".sqlite3", dir=target.parent)
    except OSError:raise ValueError("Cannot create protected temporary snapshot") from None
    info=os.fstat(fd)
    temp_identity=(target_directory,info.st_dev,info.st_ino)
    os.close(fd)  # mkstemp uses O_EXCL and mode 0600.
    temp = Path(temp_name)
    deadline = time.monotonic() + 60

    def progress(status, remaining, total):
        if time.monotonic() > deadline:
            raise ValueError("SQLite backup exceeded 60 seconds; try again when database activity is lower")

    fence_report = None
    try:
        # Read-only SQLite connection, not Store(): no schema migration,
        # provider execution, workspace initialization or database creation.
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=5)) as src:
            _source(source,standalone=standalone,expected=source_identity)
            src.execute("PRAGMA trusted_schema=OFF")
            _source(temp,expected=temp_identity)
            with closing(sqlite3.connect(temp.as_uri()+"?mode=rw",uri=True,timeout=5)) as dest:
                _source(temp,expected=temp_identity)
                src.backup(dest, pages=128, progress=progress, sleep=0.05)
                mode = dest.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
                if mode.lower() != "delete":
                    raise ValueError("Could not create standalone SQLite snapshot")
                _verify(dest)
                if standalone:
                    fence_report = _fence_recovery(dest)
                    _verify(dest)
                _source(source,standalone=standalone,expected=source_identity)
        _source(temp,standalone=True,expected=temp_identity)
        if any(os.path.lexists(str(temp) + suffix) for suffix in _SUFFIXES[1:]):
            raise ValueError("Unexpected SQLite sidecars in backup")
        # Reopen the finished database to verify independently of the copy
        # connection. Never publish an unverified or partial file.
        with closing(sqlite3.connect(temp.as_uri() + "?mode=ro", uri=True, timeout=5)) as check:
            _verify(check)
        with temp.open("rb") as f:
            os.fsync(f.fileno())
        _source(temp,standalone=True,expected=temp_identity)
        _target(target,expected=target_directory)
        os.link(temp, target, follow_symlinks=False)  # Atomic, fails if target exists.
        size = temp.stat().st_size
        temp.unlink()
        _sync_directory(target.parent)
        result = {"path": str(target), "bytes": size, "integrity": "ok", "foreign_keys": "ok"}
        if fence_report is not None:
            result["recovery_fence"] = fence_report
        return result
    except sqlite3.Error:
        raise ValueError("SQLite snapshot failed; check integrity and concurrent access") from None
    except OSError:
        raise ValueError("Snapshot filesystem operation failed; check destination and permissions") from None
    finally:
        # Never unlink a foreign replacement in a directory that changed
        # identity. A failed operation may leave the original renamed temp
        # behind, but does not touch the new directory's contents.
        try:
            if _directory_identity(temp)==target_directory:
                info=temp.lstat()
                if (info.st_dev,info.st_ino)==temp_identity[1:]:
                    for suffix in _SUFFIXES:
                        Path(str(temp)+suffix).unlink(missing_ok=True)
        except (ValueError,OSError):
            pass


def backup(source: Path, target: Path) -> dict:
    """Export a consistent snapshot, including committed WAL data."""
    return _copy(source, target, standalone=False)


def restore(backup_file: Path, target: Path, *, live_db: Path) -> dict:
    """Recover only to an explicit new file; never modify the live database."""
    clean_target = _path(target)
    live_path = Path(os.path.abspath(Path(live_db).expanduser()))
    if clean_target == live_path.resolve(strict=False):
        raise ValueError("Restore destination must be separate from the configured live database")
    return _copy(backup_file, clean_target, standalone=True)
