# Agentenda architecture

Agentenda is a local single-user workflow control desk. The core is independent of model providers.

## Components and trust boundaries

```text
Browser UI ── loopback HTTP ── Store / workflow state machine ── SQLite
                       │            │
                       │            ├── role catalog and local planner
                       │            ├── workflow snapshots, dependencies, attempts
                       │            ├── review decisions, history and recovery
                       │            └── job claims, bounded grants and receipts
                       │
                       ├── opt-in local provider metadata readers
                       ├── scoped MCP tools (optional)
                       └── explicit execution approval
                                ├── manual / local text / provider adapters
                                └── isolated committed Git snapshot
                                        ├── edit
                                        ├── independent review / offline tests
                                        └── explicit patch application
```

- **UI:** server-served HTML, CSS and JavaScript. No remote fonts or application server required.
- **Persistence:** SQLite transactions and foreign keys; workflow runs snapshot the plan so subsequent imports cannot silently redefine existing work.
- **Planning:** `orchestration.py` classifies a goal with rules and matches available role definitions and scope. Manual alternatives are explicit. It does not use a model to make the default plan.
- **Configuration:** selected source definitions are read as metadata; global and project roles remain distinct. Digest and source identity pin approved instructions. A changed or ambiguous definition is rejected rather than silently substituted.
- **Monitoring:** `live.py`, `codex_monitor.py`, `lifecycle.py` distinguish recorded external metadata from internally managed job status. A fresh record is not proof of process liveness.
- **Execution:** local and provider adapters, separate job claims, bounded grants, cancellation and ownership fencing. A text request is not permission for code execution. Imported role definitions do not acquire extra privileges.
- **Recovery:** the backup interface produces a consistent snapshot; recovery creates a separate file and invalidates inherited execution permissions.

## Workflow state

Dependencies are a directed acyclic graph. An implementation's result may feed independent review and verification tasks; acceptance depends on the required quality gates. Task reports, test evidence, patch hashes and owner decisions are different records. Rework invalidates the appropriate task attempt; it is not an automatic model retry.

New bounded text-route grants dispatch ready independent stages without waiting for sibling draft acceptance; dependent stages still require owner-reviewed reports. The provider worker stays serial to avoid unexpected simultaneous quota usage.

An isolated patch can optionally use a single quality-pipeline approval. Each detected supported offline test is planned and fingerprinted in advance. Only if every test returns fresh, verified exit code zero does the pipeline request one independent Codex review of the same diff. Failures, cancellation, stale inputs or interruption stop the pipeline; there is no automatic retry or adoption. The owner still makes the final judgment.

Provider drafts are untrusted. A report that says “tests passed” is not equivalent to a recorded test command. Actual isolated tests and review evidence are bound to the reviewed diff; application of a patch still requires separate consent, clean expected source and matching approval.

## External interfaces

- CLI: `python -m agentenda` / `agentenda`; AgentDesk compatibility names remain documented in [REBRAND.md](REBRAND.md).
- Local HTTP: loopback only, expected Host/Origin checks and session token for private reads and writes.
- MCP: optional stdio interface for a specifically scoped task and role. Default read-only; optional reporting/specialist proposals need separate authority.
- Provider adapters: optional Claude Code/Codex executable. CLI discovery checks capabilities, not account validity or model quality.
- Isolated code work: explicit committed snapshot and approval for editing, for independent review and testing (individually or as one bounded quality pipeline), and separately for applying a patch.

See [Security](SECURITY.md), [Provider readiness](docs/PROVIDER_READINESS.md) and [Backup and recovery](BACKUP_RECOVERY.md) for boundaries and limitations.
