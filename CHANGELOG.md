# Changelog

## Unreleased

- Choose Claude Code under Who does the work for a code task, next to Codex and local Ollama models. It edits a separate copy with file tools only (no shell or web), Agentenda runs the tests and allows one repair, and a separate request reviews the diff. Each task makes up to three requests on your Claude account, with a Claude Code budget cap of about 2 USD per edit and 0.5 USD per review; these are estimates, not billing guarantees. Sign-in is checked before the plan is shown, and the chosen worker never switches to another one. Codex must still be installed, because its sandbox runs the tests. The real service path is not yet verified; only tests with a stand-in cover it.
- Start provider, editor, test, review and hook processes from a source checkout without installing the package.
- Reject duplicate keys, non-finite numbers and mistyped nested values when validating JSON answers.
- Run offline tests on a clean copy of the base plus the reviewed patch, so ignored workspace files cannot affect the evidence. The copy has no Git metadata.
- Stop background processes left in the process group before inspecting changes or recording evidence.
- Keep a paid answer and its reported usage while another local writer holds the database; a busy database no longer stops an approved route.
- Let the owner free a task after a power loss, restart or server crash once its process has provably exited. Partial changes are kept and nothing is retried.
- Stop serving the session token in web pages, where any local account could read it. Open the link printed at startup; the plain address no longer grants access.
- List a new task on the home screen as soon as it is created, with its next step, instead of only after its first run.
- Start a code task from one window with one approval: the plan shows the exact files, request text, tests, request limit and time limit before anything is created. The approved cycle edits a separate copy, runs offline tests, repairs once at most and reviews the diff. Repeating the approval never starts it again.
- List a repaired result under decisions on the home screen; it was hidden among finished work.
- Follow a code task in one home-screen row under its own title, with the current step, requests used and a Stop button. Review the diff, tests and reviewer notes, then accept or reject the result in one window; acceptance stages the patch and leaves the commit to the owner. A stopped task explains why and can be refined.
- Choose an installed Ollama model instead of Codex for a code task. Codex edits the copy through its local mode with an empty profile, so no account usage is spent. A missing, replaced or remote model stops the task; it never falls back to the cloud. The same model reviews the diff, and the result window says so.
- Accept a result when project files were saved again or copied without content changes; this used to be reported as a conflict.
- Open the browser when the source checkout is started with `Start Agentenda.command`, and explain a busy port instead of printing only a system error.
- Continue a Claude Code session in Codex, or a Codex session in Claude Code, from the home screen or History. The project folder is found from the edited files, the conversation can be read first, and the original session is not changed.
- Show only the working, finished or stuck agents on the team map: press a status above it, press again for everyone.
- See every subagent on the team map: it follows the size of the team and the window, and cards no longer drift away from their lines in Safari.
- See on a session card that the Claude or Codex limit ran out and when it returns.
- Get a browser notification when a code task needs your decision or has stopped; clicking it opens that task. Turn it on from a running task or in Settings.
- Find Claude Code and Codex sessions on a new Sessions page by title or project, read them, continue them in the other app, or open one that already exists in both.
- Approve a code task on its own screen. When the start is blocked, for example because Claude Code is not signed in, it still shows the files, tests and limits, and can be checked again.
- Review a result on its own screen, with the test log and a diff for each file. If the project moved to another commit or the copy changed after review, the result cannot be accepted and the screen says why.
- List projects in one compact, searchable and sortable page.
- Write the watchdog report in one step, so it can no longer be read while still empty.
- Show subagents of Claude Code sessions whose project folder has an underscore in its name.
- Show every code task on the home screen as four steps (edit, tests, review, decision) with a plain explanation, requests used and, if it stopped, the step and the reason. Decisions come first; other Claude Code and Codex sessions have their own block, except those waiting for the owner. An empty screen offers the task form at once. The zero counters and their status filters are gone.
- Keep an unsent task description when its window is closed, and warn before typing that another task is still running.
- Show the same steps on the Tasks page, which used to call a finished task ready to start.
- Keep clicks that coincide with an automatic refresh of the page. Previously, the attempt history link could ignore them.

## 0.1.0-alpha.31 — P0 reliability developer preview

- One durable adaptive text engine for CLI and the local web workspace, with exact preview approval, atomic reservations, persistent attempt lineage, bounded handoff, and explicit owner acceptance of validated results.
- Idempotent confirmations and interruption/cancellation handling. Unknown provider outcomes and restored backup grants are never automatically replayed.
- Persistent run graphs for text and bound coding workflows, separate validation and acceptance evidence, and reported token coverage across attempts.
- Harden local SQLite ownership/identity checks and concurrent initialization; verify migration, backup and recovery without relaxing file permissions.
- Reproducible offline source and installer archives, with the installed HTTP entry points and demo graph exercised without model requests.

## 0.1.0-alpha.30 — developer preview (candidate)

- Build a reviewed workspace snapshot with a separate source ZIP and verify the installed runtime, demo and graph assets in a temporary home.
- Adaptive text workflows and a model comparison graph show reported token usage and local validation results.

- Optional coding route with an approved snapshot and request budget: isolate implementation, validate offline, repair at most once after a verified test failure, independently review the final diff and wait for owner acceptance. Reported token coverage is visible; no automatic adoption. An explicit owner decision can close review and verification tasks using current receipts after patch application.
- Bounded automated quality pipeline: run approved offline tests first, then at most one independent Codex review of the same patch. No retry or automatic adoption.
- Independent ready text stages no longer wait for sibling draft acceptance; dependent stages still require reviewed output and requests remain serial.
- Local synthetic workflow and HTTP tests cover failed checks, cancellation, stale inputs, invalid approval and provider drift. Live-provider validation remains outstanding.

## 0.1.0-alpha.29 — initial public developer preview (candidate)

- Local project registration, role catalog and deterministic goal-to-team planning.
- Persisted workflows, dependency and owner-approval gates, and review/rework history.
- Live metadata observations kept distinct from managed work; stale evidence labeled.
- Experimental scoped text requests, MCP tools, isolated repository execution and patch review/apply.
- Local backup and separate-file recovery; offline macOS installer; English and Russian UI.
- Apache 2.0 license, public documentation, synthetic demo and verification tests.

Known limitations: live-provider repository editing and independent model review still require validation; external observation is not a liveness guarantee; the application is unsigned and has no independent security audit. No production or cross-platform guarantees.
