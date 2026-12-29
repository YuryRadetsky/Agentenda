# Local backup & recovery

Agentenda stores workflow state and metadata in SQLite. A database may use a write-ahead log (WAL), so copying only the `.sqlite3` file with Finder while Agentenda is running can lose committed work. Use the SQLite backup interface instead. No provider, API, model, or project code is accessed.

## Save a backup

Choose a private, existing folder you own; it must not be writable by other users. For an installed macOS release, run the launcher runtime's `bin/python` with `-m agentenda` (or the installed `agentenda` command; legacy `agentdesk` still works). For a source checkout, use its activated virtual environment. Pass the exact database path used by that installation (upgrades may still use the legacy AgentDesk folder):

```sh
agentenda --db "$HOME/Library/Application Support/Agentenda/agentdesk.sqlite3" backup \
  --output "$HOME/Documents/Agentenda-backup-2026-12-29.sqlite3"
```

A successful command prints the absolute output path, size, and `integrity`/`foreign_keys` checks. It backs up committed data, including committed WAL changes, while a running application is reading/writing; uncommitted work is not included. It creates a standalone database, owner-readable/writable only, not a zip. The snapshot is consistent at the point the SQLite backup completes, not necessarily the instant the command starts. On large or busy databases, retry during lower activity if the copy times out. Backups are never overwritten, even if the existing path is a symlink.

## Recover safely

Use only a trusted snapshot you produced; integrity checks detect structural damage, not malicious or unauthorized data. Recover to an explicit **new** file, never to the live database or an existing file:

```sh
agentenda --db "$HOME/Library/Application Support/Agentenda/agentdesk.sqlite3" restore \
  --backup "$HOME/Documents/Agentenda-backup-2026-12-29.sqlite3" \
  --target "$HOME/Documents/Agentenda-recovered-2026-12-29.sqlite3"
```

The command keeps the backup and live DB unchanged. It validates the copy before publishing the new filename, does not migrate schema, and does not start agents, workers, or the server. Existing SQLite sidecars at the target are refused. The restore source must itself be a standalone backup without sidecars. Symbolic-link database paths or directory aliases (including `/tmp` or `/var` aliases on macOS) are refused; select the canonical folder (`pwd -P`). Hard-linked or non-owner-only database files are refused.

The backup is an exact snapshot of persisted state. The recovered DB preserves completed reports/history, but is deliberately **not an execution continuation**: active and paused grants are stopped, queued/planned/running jobs are cancelled and execution fences cleared, active worktree bindings are marked obsolete (files are not touched), proposed/approved temporary roles are retired and pending/running task attempts are invalidated. Running tasks become failed and must be explicitly retried. Owner-approval reports remain for review. Automatic discovery, passive monitors and lifecycle capture are disabled until re-enabled deliberately. Recovery actions are recorded in the local event log, and the CLI returns the counts. Unknown recovery schemas are refused rather than opened unsafely. Before opening it as an operational workspace, stop the old workspace and review pending jobs, approvals, provider-auto settings, local folder bindings and process ownership; active external processes are **not** backed up or rolled back. Use an isolated copy/port first if validating the recovery. Do not copy it over the live file while the application is open. Agentenda deliberately provides no automatic promotion/overwrite command.

Backup files include sensitive workspace paths, task data and settings. Store them in protected local storage; don't share them as logs. This is a local recovery artifact, not encrypted cloud backup, and it does not contain project source files, provider home directories, external worktrees, installed runtime, or third-party account credentials stored elsewhere. Keep a separate backup of projects and other important files. Preserve pre-upgrade backups; rollback to an older runtime may not support newer schemas. Test restore before relying on it.

Recovered workspaces also use a separate worktree storage directory next to the recovered database. Previously created worktree folders on the original machine are never automatically attached.
