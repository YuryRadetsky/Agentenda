# Agentenda

**Your AI agents. One workspace.**

A local-first workspace for planning, supervising, and reviewing AI coding-agent work.

Created by Yury Radetsky · Apache 2.0 · Developer alpha 0.1.0-alpha.31

[Русская версия](README.ru.md) · [Quick start](#quick-start) · [How it works](#how-it-works) · [Security](SECURITY.md)

> **Developer preview, not production-ready.** The workspace, manual workflows, and offline installation have been tested locally. Automated model execution, in particular repository edits and independent model review, remains experimental and requires additional live-provider validation.

![Agentenda task workspace showing a fictional checkout-retry workflow](docs/images/workflow-preview.png)

*Actual alpha interface with a fictional, manually planned project. No model was called.*

## Why Agentenda exists

A coding agent is good at completing a task. Managing several agents across several projects is a different problem.

Imagine that you have Claude Code investigating a bug, Codex implementing a fix, and another agent reviewing changes. Each has its own instructions, terminal, session history, and result. Now add a second project. You need to answer:

- Which agent is responsible for what?
- Is it actually working, waiting for approval, or just showing an old session?
- What has to happen before the next task can start?
- Did the implementation pass a real test, or did an agent simply report that it did?
- What has been approved to access the project or use a provider?

Agentenda puts those questions in one workspace without replacing your existing coding tools.

**Think of it as a control tower for your AI team.** The agents are the pilots. Their own tools still do the work. Agentenda organizes the flight plan, shows available evidence, and keeps the final clearance with you. It does not magically create proof that an external agent is running or that its result is correct.

## What changes in practice?

| Without Agentenda | With Agentenda |
| --- | --- |
| Multiple terminals and separate chat histories | A project-based workspace and available session observations |
| Repeating agent instructions for each new task | A catalog of reusable roles and a proposed team for the task |
| Manually tracking what must be done first | Tasks with explicit dependencies and approval gates |
| Treating a model's report as a finished feature | Separate draft, verification evidence and owner acceptance |
| Unsure what an integration will send | Preview of the scope and exact approved request |

Agentenda is not another LLM, chat client, or agent framework. It works alongside Claude Code and Codex. You can also use its manual workflow without an AI account.

### Verified structured text routes

The **Adaptive routing** workspace (`/adaptive`) lets you review an exact structured-text task, selected models, time limit and maximum number of requests before authorizing it. A virtual project does not share repository files. A local validator checks the required JSON fields and, if supplied, reference values; these checks do not prove general factual correctness. The queue and attempt history are persisted locally. Identical confirmations return the same run, a lost provider outcome is not automatically replayed, and the final checked response remains a draft until the owner accepts it. The history graph records attempts, validation and adoption separately, including incomplete reported usage. See [the guide](docs/ADAPTIVE.ru.md).

## How it works

The default planner is deterministic and local. It classifies a goal, finds matching roles from the selected project and catalog, and constructs a proposed workflow. It does not call an LLM simply to create a plan.

```mermaid
flowchart TD
    G["You describe a goal"] --> P["Local planner proposes team and workflow"]
    P --> O{"Owner reviews plan"}
    O -->|"Approve"| E["Manual handoff or explicitly approved execution"]
    E --> D["Draft or evidence"]
    D --> R{"Owner reviews result"}
    R -->|"Needs work"| E
    R -->|"Accept"| N{"More eligible tasks?"}
    N -->|"Yes"| E
    N -->|"No"| F["Workflow complete"]
    O -->|"Revise"| P
```

1. **Projects:** select a folder or create a virtual project. The tool does not move your source files.
2. **Roles:** optionally import definitions from selected Claude Markdown and Codex TOML catalogs. An imported role is a definition, not automatically a running or natively installed agent.
3. **Goal:** describe an outcome. Review the proposed team, tasks, dependencies, and deliverables.
4. **Work:** carry out the task manually, or preview and authorize an experimental bounded provider request. External observations and Agentenda-managed work are displayed separately.
5. **Review:** inspect the draft, available test or diff evidence, and limitations. Approve the result or request rework. Dependencies unlock according to the persisted workflow.

An optional isolated repository path can prepare a snapshot of committed Git files for separately approved Codex editing, independent review, local tests, and controlled patch application. It is not an autonomous merge or deployment system.

## Example: fix a checkout retry bug

Suppose your app retries a failed request and occasionally submits an order twice. You want a fix with an explicit regression test rather than a confident chat answer.

Create a task with the goal:

```text
Fix the duplicate-order bug when a checkout request retries.
Keep the existing API contract. Demonstrate that retries are idempotent.
Do not publish or merge anything.
```

The proposed debug workflow can look like this:

| Stage | Suggested role | Expected result |
| --- | --- | --- |
| Plan | Engineer / planner | Reproduction, hypothesis, acceptance criteria |
| Implementation | Engineer | Minimal change and affected components |
| Independent review | Reviewer | Risks, correctness and regression findings |
| Verification | Tester | Reproducible checks and their actual results |
| Acceptance | You | Approve the result or request revision |

Review and verification depend on the implementation; acceptance depends on both. In an isolated worktree, the optional automated quality check runs supported offline tests first, then requests one independent Codex review only if every test passes. You approve the exact patch and commands before any checks run; review output remains a draft, and applying changes is a separate decision. Missing suitable provider roles fall back to manual work rather than silently selecting a different provider. This illustrative scenario is not a recorded successful AI coding run.

For an approved isolated snapshot with a supported test command, choose **Prepare automated workflow** to authorize an edit, offline tests, and at most one independent review of the generated text diff. Optionally authorize exactly one fresh repair if a verified test fails. This consumes at most three model requests, preserves failed candidates, and pauses for human acceptance. Model requests can consume your provider allowance; no token or price guarantee is implied. Review findings and any unsupported build/test commands still require human judgment. After applying an exact, verified patch, the owner can explicitly record review and test evidence in both workflow quality gates; final owner acceptance remains separate. Only Codex repository execution is implemented in this route; Claude text workflows remain separate.

### Other useful scenarios

- **Several projects at once:** inspect available external session metadata and managed work by project, without assuming all observed sessions are active.
- **Design a feature:** plan UX requirements, design, independent review, and usability checks using a design-oriented workflow.
- **Release readiness:** track a documented checklist, require independent review and verification, and leave the actual release decision to the developer.

## Quick start

Requirements: macOS and Python 3.11 or newer. The local core needs no external Python runtime dependencies, backend account, API key, or paid service. Git is needed for isolated repository work. Providers and optional integrations have their own prerequisites and costs.

### Try a fictional workspace

From the repository directory, use an isolated database and port. The `--db` option belongs before the subcommand.

```sh
DEMO_DIR="$(mktemp -d)"
python3.11 -m agentenda --db "$DEMO_DIR/workspace.sqlite3" demo --name "Example Store"
python3.11 -m agentenda --db "$DEMO_DIR/workspace.sqlite3" serve --port 8766
```

Open the link printed in the terminal. It contains a private session key, which changes each time the server starts. The demo contains fictional tasks. Nothing calls a model or opens a real repository. Stop the server with Ctrl+C. To use the demo again, reuse its database path.

### Start your own workspace

```sh
python3.11 -m agentenda serve
```

Open the link printed in the terminal, or add `--open` to open it automatically. The address without the key works only in a browser that has already opened the current link.

In the dashboard, add a project folder or explore a virtual task. Select **New task**, enter a goal, and inspect the resulting plan. Use manual handoffs first; connect provider CLIs only when needed. English and Russian are supported.

For the macOS offline installer built from this repository, follow [the bundled Quick Start](release/QUICK_START.md). This is an unsigned developer preview, not a notarized native Mac application. Use a release provided by the author or build it locally; no public package download is required for the source checkout.

## What is available in this alpha?

| Capability | Current scope |
| --- | --- |
| Manual projects, roles and workflows | Implemented and exercised with fictional projects |
| Live and history | Managed jobs and best-effort local provider metadata; stale records are not verified liveness |
| Optional text requests | Exact scoped preview, explicit authorization, bounded jobs, persisted drafts; synthetic-provider tested |
| Code worktrees, review and tests | Experimental isolated path with separate permissions; real-provider edit/review validation outstanding |
| Backup and recovery | Consistent local SQLite snapshot and recovery into a separate database |
| macOS offline packaging | Clean build and upgrade verified on one physical Mac; a separate-machine check remains |

A Claude/Codex login and usable allowance are separate from an executable compatibility check. A provider call can consume a subscription allowance or incur charges. Local automation enforces request count/deadline limits, not guaranteed provider billing.

## Architecture and data boundaries

```text
Browser UI (localhost)
    │
    ├── Projects and role catalog
    ├── Goal planner → workflow state machine
    ├── Live observations and review history
    └── Explicit approval → bounded execution adapters
                                  │
                        Optional provider CLI / worktree
    │
SQLite — local state, not a cloud service
```

The browser communicates with a loopback HTTP server. SQLite persists projects, workflow snapshots, task states, decisions and available evidence. Data stays on the machine for the core workflow. Optional provider requests send the previewed context to the requested provider; their own data handling and billing rules apply.

This is single-user software, not a hardened isolation boundary against other programs running under your account. SQLite is not encrypted at rest. Do not expose the dashboard through tunnels or reverse proxies. See [Security](SECURITY.md), [Architecture](ARCHITECTURE.md), and [backup and recovery](BACKUP_RECOVERY.md).

## Development

Python 3.11+, optional MCP dependency, and Node with access to Acorn for localization validation. See [Development guide](docs/DEVELOPMENT_GUIDE.md) for installing extras, testing, building the offline ZIP, and integrating MCP.

```sh
python3.11 -m unittest discover -s tests -q
node --expose-internals scripts/check_i18n.cjs
```

Tests use fictional data and fake provider responses. They do not authenticate with model services or prove the quality of actual provider responses. The initial preview focuses on predictable workflow behavior, privacy boundaries, and recoverable local state.

## License and author

Created by **Yury Radetsky**. Distributed under the [Apache License 2.0](LICENSE); see [NOTICE](NOTICE). Optional dependencies and external providers retain their own licenses and terms.
