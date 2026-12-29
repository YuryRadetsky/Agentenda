# Provider readiness and smoke tests

Agentenda's provider discovery is a local executable compatibility gate. It runs only version/help/feature-list commands with no interactive input, a fixed PATH, a new empty temporary HOME and a separate empty working directory. It sets only the selected provider's temporary config home and does not inherit API keys, custom endpoints, proxy configuration or credential-profile paths. The temporary probe files are deleted on exit, including failure. The selected dedicated Claude profile is validated separately using only directory ownership, type and permissions; its contents are not read. A real, explicitly approved request still uses the selected profile.

A successful preflight establishes that an executable exists and exposes the flags needed by the adapter. It **does not** prove a current login, remaining subscription quota, service availability, successful model response or OS-enforced isolation from all local files/network. Agentenda does not initiate a model request or login during discovery. Third-party CLI startup behavior is outside the compatibility gate's guarantees.

## Offline verification

Run `python -m unittest discover -s tests -p test_provider_discovery.py -v` to exercise real subprocesses using fake CLI executables. These subprocesses accept only the expected metadata arguments and assert isolation from a synthetic account profile. The tests cover the macOS Codex bundle fallback, blocked insecure Claude profiles, flag drift, probe cleanup, and unchanged real-request profile routing.

## Optional end-to-end live smoke test

Requires the owner to explicitly approve each model call. **Do not run this as an automated installation or CI step.**

1. Create a fresh virtual project with no local directory or source files.
2. Prepare a single synthetic text-only task: `Return READY and one sentence; do not use tools.` Inspect the exact preview, selected profile, provider, constraints and timeout (30 seconds if adequate).
3. Approve only one Claude call and later one Codex call. The approval is for the reviewed request, not unlimited future usage. The Claude CLI configured $0.10 estimated ceiling is not a guaranteed spend cap; Codex has no guaranteed monetary ceiling in this adapter. Both can consume subscription allowances or incur charges under the provider's billing configuration.
4. Observe the reported result, terminal state and available usage fields. Confirm that the draft remains subject to owner review. A rejected login, allowance limit, timeout, policy block or incompatible response fails the smoke test; do not retry automatically or silently switch providers.

Do not treat a synthetic result, successful capability probe or provider draft as evidence of actual code execution or verification.
