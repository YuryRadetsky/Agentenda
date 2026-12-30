# Agentenda · macOS preview

**Your AI agents. One workspace.** Created by Yury Radetsky.

1. Install Python 3.11 or newer if it is not already available.
2. Extract the entire release ZIP, then double-click **Install Agentenda.command**. It installs the bundled wheel locally, without downloading Python packages, asking for sudo, or changing provider credentials. If Finder does not allow an unsigned downloaded script, trust only an archive you obtained from the author; you can inspect the script and run `bash "Install Agentenda.command"` from its extracted folder.
3. Open **Start Agentenda.command** at the path printed by the installer (`~/Library/Application Support/Agentenda/Start Agentenda.command`). Your browser opens to localhost with a private session key. To open Agentenda in another browser, use the full link printed in Terminal. Keep its Terminal window open; Ctrl+C stops the server.
4. Select a project or a folder of projects. In Finder, select the folder and press Option+Command+C to copy its path; paste the path into Agentenda. You can also skip setup, create a virtual task, and explore before connecting anything.
5. Optionally connect Claude Code or Codex after installing and authorizing the corresponding CLI. The app does not download providers or use your allowance during setup. Real requests still need your approval. Git is required for isolated repository execution; it is not required for the manual workspace.

Data stays in the installation folder, in `agentdesk.sqlite3`. New installs use `~/Library/Application Support/Agentenda`; upgrades reuse the legacy `AgentDesk` folder. Installing a new version switches only the launcher pointer; previous runtimes and databases are not removed. To start on a different port, set `AGENTENDA_PORT=8766` when running the launcher from the printed installation path (the old AGENTDESK_PORT still works).

This is an alpha developer preview, not a signed/notarized native `.app`. The included SHA-256 checksum detects damaged files but is not a publisher signature. Provider execution and platform compatibility beyond the documented smoke tests remain experimental.

## Backup and recovery

Before upgrading, export a consistent SQLite snapshot, including committed WAL changes. Use the installed runtime (replace `VERSION` with the value in the installation's `current` file):

```sh
root="$HOME/Library/Application Support/Agentenda"
# For a legacy installation, use the actual AgentDesk root instead.
IFS= read -r VERSION < "$root/current"
"$root/runtime/$VERSION/bin/python" -I -m agentenda --db "$root/agentdesk.sqlite3" backup \
  --output "$HOME/Documents/Agentenda-backup.sqlite3"
```

Choose a **new filename** in a private folder you own. Backups contain workspace reports and paths; they do not contain project source files, provider credentials or runtime files. Keep them private.

Recover only into a different, new database file:

```sh
"$root/runtime/$VERSION/bin/python" -I -m agentenda --db "$root/agentdesk.sqlite3" restore \
  --backup "$HOME/Documents/Agentenda-backup.sqlite3" \
  --target "$HOME/Documents/Agentenda-recovered.sqlite3"
```

Recovery does not overwrite your live workspace. Review the recovered database before using it as an operational workspace. Never reuse old authorizations or resume an interrupted task without reviewing its state.

## License

Apache License 2.0. The release includes LICENSE and NOTICE; optional external tools and dependencies have their own terms.
