# Changelog

## Unreleased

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
