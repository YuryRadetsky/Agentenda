# Development guide

## Source checkout

The core has no third-party runtime dependencies. Python 3.11+ is required. From the repository directory:

```sh
python3.11 -m venv .venv
.venv/bin/python -m agentenda serve
```

For optional MCP tools or development packaging, install the relevant dependencies in your own environment (installation may access package indexes):

```sh
.venv/bin/python -m pip install -e '.[mcp]'
```

Use the task's MCP configuration preview, default read-only. Merge the reviewed entry into your selected client's configuration without replacing existing servers. The scope is bound to the selected task, assigned role and attempt. A separate option allows unverified reports or specialist proposals; those do not grant execution authority. Existing compatibility identifiers are documented in [REBRAND.md](../REBRAND.md).

## Tests and quality

```sh
.venv/bin/python -m unittest discover -s tests -q
node --expose-internals scripts/check_i18n.cjs
node --check agentdesk/static/app.js
```

The suite has synthetic projects, fake provider commands, real local filesystem and SQLite operations, and simulated workflow evidence. Optional MCP tests may skip without its SDK. Node's internal Acorn access may require a compatible Node release or the Acorn package; check output and do not infer success from a skipped check.

Do not insert actual project secrets, sign-in state or private paths into fixtures. Real provider checks consume allowance and must be explicitly approved; see [Provider readiness](PROVIDER_READINESS.md). Use a temporary database and different port for experiments. Never run two instances over the same workspace to test recovery.

## Offline macOS package

Use a Python 3.11+ interpreter with setuptools >=77 and wheel installed. Build from the reviewed committed tree, not the dirty working directory:

```sh
python3.11 scripts/build_release.py
```

The builder archives the approved source tree, creates a wheel without fetching runtime packages, validates assets and license notices, and produces an installer ZIP with a SHA-256 manifest. The installer is unsigned and has no external package fetch during normal installation. Never imply a checksum is a publisher signature. See [Quick Start](../release/QUICK_START.md).

## Technical references

- [Architecture](../ARCHITECTURE.md)
- [Security](../SECURITY.md)
- [Backup and recovery](../BACKUP_RECOVERY.md)
- [Name migration](../REBRAND.md)
