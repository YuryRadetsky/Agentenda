# Agentenda migration and compatibility

Agentenda, formerly AgentDesk, is the approved product name from alpha.27.
The name joins agent and agenda; pronunciation: AY-jent-EN-duh.
A public repository is available at [Agentenda](https://github.com/YuryRadetsky/Agentenda). Domain and trademark registration are not implied.

- The new distribution is `agentenda`. Use `python -m agentenda` or the
  installed `agentenda` command. The existing `agentdesk` entry point and
  engine import namespace remain supported so provider subprocesses and
  previous MCP configurations continue working.
- The source checkout remains at its existing path so local projects,
  editable virtual environments and active clients are not broken.
  The source database remains `data/agentdesk.sqlite3`. New installations
  use an Agentenda application-data folder. Existing installations with
  data, launcher/runtime or worktree state reuse their AgentDesk folder;
  no database, WAL, worktrees, provider configuration or credential file
  is moved or copied. If both roots contain state, select the intended
  database explicitly with `--db`; nothing is merged.
- The source checkout and new installations use only `Start Agentenda.command`.
  An existing legacy launcher in an older installation is left untouched for
  compatibility. The installer uses a new versioned runtime and retains
  prior runtimes and their database. It never replaces a release using the
  same version but a different checksum.
- The old browser storage keys, loopback origin/port, header
  `X-AgentDesk-Token`, MCP server/tool identifiers, and stored receipt
  format names stay stable. These are compatibility interfaces, not the
  public brand. Existing history is not rewritten. Existing Claude CLI
  profile paths and account authorization are not changed.
- No new public provider permissions, model calls, cloud service or
  third-party registration are involved.

Apache-2.0 applies to the project; optional third-party tools retain
their own terms. Preliminary name availability is not legal clearance.
