# Security and privacy

Agentenda is a local, single-user developer preview. It is not a hardened multi-user security boundary or a remote execution service.

## Local defaults

- The HTTP server binds to loopback, checks Host/Origin and a per-server session token for private API access, and serves local assets. Pages do not contain the token: it is only in the launch link printed in the terminal and changes on every start. Do not share that link. The browser keeps the current token in local storage. Do not expose it through a network tunnel or reverse proxy.
- Setup, registration, local planning and synthetic demos do not require model calls. Operator-selected import surfaces are bounded; imported instructions and provider outputs are untrusted.
- SQLite state and backups contain potentially sensitive paths, reports and workflow history. The data is not encrypted at rest. Programs running under the same OS user may be able to access it. Use filesystem protections; never publish local databases or provider configs.
- Monitoring reads available metadata and optional lifecycle observations. It does not guarantee visibility into all provider processes or authenticate the meaning of an external status.

## Optional integrations

- Provider capability checks use metadata commands in an isolated temporary configuration; this is not an authentication check. Read [Provider readiness](docs/PROVIDER_READINESS.md).
- A real task requires explicit approval of the provider, task/role and request scope. Optional automatic text delegation remains bounded to the authorized workflow, request count and deadline; it cannot silently widen tool access, retry or substitute another provider.
- A managed text request is designed not to include project source files. A separate experimental repository edit prepares a bounded committed snapshot. Review the file list and content before approval; filename checks alone cannot prove there are no secrets in committed files.
- Agentenda does not promise complete OS-enforced isolation from all same-user programs or provider behavior. Provider terms, data processing and billing apply to external calls.
- Model drafts, test results and owner decisions remain separate. Worktree editing, tests, independent review and patch application have separate approval boundaries. The application does not automatically merge or publish source code.
- Consistent backup and separate-file recovery preserve the original database and invalidate inherited execution authority. See [Backup and recovery](BACKUP_RECOVERY.md).

## Reporting an issue

Please avoid posting unredacted project data, API keys, credentials, local database files, or exploit details in public issues. Until a private reporting channel is established, contact the project maintainer privately through the maintainer's GitHub profile. Describe the affected version, relevant steps, expected behavior, and minimal redacted reproduction.

This preview has local automated tests, not an independent security audit. Production claims, remote exposure, and untrusted multi-tenant use are out of scope.
