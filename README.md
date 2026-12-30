# Agentenda

**Give coding tasks to AI. Decide yourself what gets into your project.**

A local macOS workspace: describe a task, approve it once, then review the finished change before it touches your code.

Created by Yury Radetsky · Apache 2.0 · Developer alpha 0.1.0-alpha.31

[Русская версия](README.ru.md) · [Quick start](#quick-start) · [How it works](#how-it-works) · [Security](SECURITY.md)

> **Developer preview, not production-ready.** The full cycle is covered by tests with a stand-in for the AI, and has run once with a real local model on a small sample project. It has not yet been validated with cloud Codex or Claude Code.

![Home screen with one task waiting for a decision and one in progress](docs/images/home-en.png)

*Real interface, fictional projects. A scripted stand-in replaced Codex in all screenshots; no model was called.*

## Why use it

| Coding agent on its own | With Agentenda |
| --- | --- |
| Usually edits your working files | Edits a separate copy; your project changes only when you accept |
| Tests and review happen if you ask | Tests and a review are part of every code task |
| Hard to tell the cost in advance | The request and time limits are shown before the start |
| Several sessions in several windows | All tasks on one screen, sorted by what needs you |
| Code usually goes to the cloud | A small task can go to a model on your Mac |

**A good fit** if you often hand code changes to AI and want to check them before they reach your project.

**Probably not for you** if you ask AI for a change once a week, or prefer to edit together with it in a dialogue. Codex or Claude Code alone is enough for that.

## How it works

1. **Describe.** Choose a project and write what should change.
2. **Approve once.** One screen shows the steps, the request and time limits, the files, the exact request text and the test command. If something is missing, it explains why the start is blocked and lets you check again. Nothing runs before you agree.
3. **Let it work.** The AI edits a separate copy, then your project's tests run offline. If they fail, it gets one repair attempt. When they pass, a separate request reviews the change.
4. **Accept or reject.** Test results with their log, reviewer notes and the diff of each file are on one screen. Accepting puts the change into your project; you make the commit.

| Approve | Review and accept |
| --- | --- |
| ![Start screen with four steps, the limits and what the worker receives](docs/images/approve-en.png) | ![Review screen with passed tests, reviewer notes and the diff](docs/images/review-en.png) |

If something goes wrong, the task stops and explains why. An interrupted request is never repeated automatically, because it may already have been paid for.

## Continue a session in the other app

Hit a limit in Claude Code? Open a copy of the session in Codex with its conversation and project folder, or the other way round. The original session stays as it is, and you can close Agentenda afterwards.

![Sessions page with search and a button to continue in the other app](docs/images/sessions-en.png)

The **Sessions** page finds Claude Code and Codex sessions by title or project, shows the conversation and opens a session that already exists in both apps. Turn on session monitoring in Settings to see them. Nothing is sent to the other service until you write the first message there.

## Quick start

You need macOS and Python 3.11 or newer. The app itself needs no account, API key or extra Python packages.

1. Download or clone this repository.
2. Double-click **Start Agentenda.command**. The app opens in your browser.
3. Keep the Terminal window open while you work. Ctrl+C stops the app.

Or start it from the repository folder:

```sh
python3.11 -m agentenda serve --open
```

The printed link contains a private key that changes with every start. If the page did not open, use the full link.

### Your first code task

The project must be a Git repository with at least one commit and tests that Agentenda can run: Python `unittest` in `tests`, a Swift package, or `npm test`. Commit your own changes first.

You also need the [Codex CLI](https://github.com/openai/codex). Its sandbox runs the tests, so it must be installed even when Claude Code writes the change. With cloud Codex, sign in first; a code task makes up to three requests, which use your account's allowance. With Claude Code, sign in to Claude Code first: if you are not signed in, the start screen shows the command and stays blocked until you check again. Those requests use your Claude account's allowance, up to three per task.

Add the project, press **New task**, choose who does the work under **Who does the work** and start with one small change.

### Use a local model

Install [Ollama](https://ollama.com) and a model that supports tool calling, then choose it under **Who does the work** in the new task window. Agentenda lists only models that qualify.

- The Codex CLI is still required: it edits the files while the local model does the thinking. No Codex sign-in or allowance is used, and the code stays on your Mac.
- Expect it to be slower and weaker than cloud models. In our one full run, a 9B model fixed two small bugs in about 9 minutes.
- The same model writes and reviews the change, so read the diff yourself.
- If the model is unavailable, the task stops. It never switches to the cloud.

### Try it without a project

```sh
DEMO_DIR="$(mktemp -d)"
python3.11 -m agentenda --db "$DEMO_DIR/workspace.sqlite3" demo --name "Example Store"
python3.11 -m agentenda --db "$DEMO_DIR/workspace.sqlite3" serve --port 8766 --open
```

The demo contains fictional tasks, calls no model and opens no real repository.

An offline macOS installer can be built from this repository: see its [Quick Start](release/QUICK_START.md).

## What else is inside

- **Step-by-step plans** for design, research, releases and other work without code. The planner is local and does not call a model. You carry out each step yourself or approve a request.
- **Agent roles** imported from your Claude and Codex definitions. An imported role is a description, not a running agent.
- **Session monitoring** for Claude Code and Codex, based on local metadata. It can be out of date and does not prove that a session is active.
- **[Checked text requests](docs/ADAPTIVE.ru.md)** (guide in Russian): a request with a fixed JSON structure, a local check and your final decision.
- **[Backup and recovery](BACKUP_RECOVERY.md)** of the local database.

The interface is available in English and Russian.

## Current limits

- One code task runs at a time, and there are no completion notifications yet.
- A result can be accepted only while the project is on the commit the task started from and has no uncommitted changes.
- If the AI changes existing tests, the run stops. New tests must go into new files.
- Claude Code as the worker for a code task is not yet verified with the real service; so far it is covered only by tests with a stand-in.
- Continuing a session relies on internal log formats of Claude Code and Codex, so an update of either app can break it. Very long conversations open in Claude Code without their beginning.
- Passing tests and a model's review do not prove that a change is correct. The decision is yours.
- Agentenda limits the number of requests and the time. Claude Code also gets an estimated dollar limit per request; Codex has none.
- The app was tested on one physical Mac.

## Your data

Projects, tasks and history are stored in a local SQLite database, which is not encrypted. The server accepts connections only from your Mac. If you turn on session monitoring, Agentenda also reads the conversations in your Claude Code and Codex logs to show them and continue them in the other app; their text is not stored in the database. With cloud Codex or Claude Code, the approved request and the files it reads go to the provider under its own terms.

Agentenda is meant for one user and does not protect you from other programs running under your account. Do not expose it through tunnels or a reverse proxy. Details: [Security](SECURITY.md) and [Architecture](ARCHITECTURE.md).

## Development

```sh
python3.11 -m unittest discover -s tests -q
node --expose-internals scripts/check_i18n.cjs
```

Tests use fictional data and never call a model. See the [Development guide](docs/DEVELOPMENT_GUIDE.md) for optional dependencies, the installer and MCP. Suggestions are welcome as issues and pull requests.

## License

Created by **Yury Radetsky** under the [Apache License 2.0](LICENSE); see [NOTICE](NOTICE). Optional dependencies and external providers keep their own licenses and terms.
