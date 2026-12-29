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

Use Python 3.11+ with pip, setuptools >=77 and wheel installed. Review the inputs in `release/sources.txt`, including new modules, tests and instructions. The default uses the committed tree at HEAD.

```sh
python3.11 scripts/build_release.py
```

For a preview before committing, or to rebuild from the extracted source ZIP, run in the source directory with a fresh output directory.

```sh
python3.11 scripts/build_release.py --workspace --output dist/preview
```

Workspace mode reads only the listed files and leaves Git metadata untouched. It rejects symlinked inputs and populated pilot CSVs. Keep personal notes and local data out of the reviewed source list. A new runtime with different bytes requires an increased version in both pyproject.toml and agentdesk/__init__.py.

The builder checks package files, licenses and SHA-256, installs the ZIP under a disposable HOME and verifies the installed command, adaptive imports, local HTTP route/assets, SQLite, persistent graph and demo persistence without contacting providers. Run the tests above on the clean source copy. Repeat builds with the same Python, setuptools and wheel versions for byte comparisons. The separate source ZIP includes tests and development instructions. The macOS ZIP is unsigned. A checksum alone cannot verify publisher identity. See [Quick Start](../release/QUICK_START.md).

## Technical references

- [Architecture](../ARCHITECTURE.md)
- [Security](../SECURITY.md)
- [Backup and recovery](../BACKUP_RECOVERY.md)
- [Name migration](../REBRAND.md)
