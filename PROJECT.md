# Harness Architecture

Harness is a local-first multi-agent coding team running on **OpenCode v2** (agent runtime, permissions, sessions) and **llama.cpp** (local inference). Setup and usage are in [README.md](README.md).

## Design

- Agents and skills are Markdown files under `.opencode/`; providers and MCP servers are native OpenCode config (`opencode.jsonc`).
- A stdlib-Python layer handles launching and setup: `bin/harness_cli.py` (CLI, menus, server, runtime config), `bin/harness_setup.py` (installer and model catalog), `bin/harness_hw.py` (hardware detection and benchmarks), and `bin/harness_schedule.py` (OS-scheduled tasks via `systemd --user` timers/`crontab` on Linux and Task Scheduler on Windows).
- Optional Qt 6 desktop app: `bin/harness_gui.py` (`PySide6`, including the **Schedules** tab). Scoped wrappers: `bin/harness-doc` (document conversion) and `bin/harness-schedule` (agent-safe scheduling CLI that forbids `run`).
- Launchers: `bin/harness` and `start-linux.sh` (Linux); `Harness.bat` and `bin/harness.ps1` (Windows).

## Stacks and chain of command

```text
Solo:       Owner -> Solo

Dual:       Owner -> Dual Chief -> worker
                     (verifies)    (executes)

Full Team:  Owner -> Chief -> developer | reviewer | researcher | writer
```

`Prompter` (drafts delegation prompts) and `Session Trace` (audits past runs) are utility primary agents available in the stock stacks. Agents outside the selected stack are disabled. Subagents cannot spawn subagents.

## Roles and permissions

Every agent starts with `* -> deny` and whitelists only what its role needs. The agent files are the source of truth.

| Agent | File | Mode | Temp | Max out | Role and access |
| :--- | :--- | :--- | :---: | :---: | :--- |
| Solo | `solo.md` | primary | 0.4 | 8192 | End-to-end engineer: read, edit, shell, web; `schedule-management` / `harness-schedule` |
| Dual Chief | `dual-chief.md` | primary | 0.3 | 4096 | Scopes and verifies: read/search, delegate to `worker`, edit `TASKS.md`, `schedule-management` (`harness-schedule` shell exception) |
| worker | `worker.md` | subagent | 0.5 | 8192 | Executes: read, edit, shell, web |
| Chief | `chief-of-staff.md` | primary | 0.4 | 4096 | Coordinates: light read/search, delegate to the four specialists, edit `TASKS.md`, `schedule-management` (`harness-schedule` shell exception) |
| developer | `developer.md` | subagent | 0.6 | 8192 | Implements: read, edit, shell (no web) |
| reviewer | `reviewer.md` | subagent | 0.2 | 4096 | Read-only audits and diff review |
| researcher | `researcher.md` | subagent | 0.5 | 8192 | Read-only repo access plus web search and fetch |
| writer | `writer.md` | subagent | 0.4 | 8192 | Word/PDF documents: edits `.md`/`.typ` sources, scoped rendering commands |
| Prompter | `prompter.md` | primary | 0.3 | 4096 | Writes prompts for Chief: read-only |
| Session Trace | `session-trace.md` | primary | 0.3 | 4096 | Runs `session-trace` only; edits `brain/*.md` |

Shell-capable agents (`Solo`, `worker`, `developer`) can reach anything your user account can, so permission rules are guardrails rather than a sandbox.

## Local inference

- One `llama.cpp` server at `http://127.0.0.1:8080/v1` is shared by all local agents. Never run a second one: it duplicates memory use.
- Concurrency comes from llama.cpp slots. **Focused** mode uses one slot; **Parallel** mode requests two or more, subject to memory.
- Compute mode is `auto`, `gpu`, `combined` or `cpu`, based on the saved hardware profile.
- **No silent cloud fallback:** inference is local by default; agents send prompts to an external API only in opt-in `api` or `cloud` mode (or custom per-agent API routes).
- **Expected network activity:** Harness sends no background telemetry itself, but uses the network for the optional 24-hour startup update check (`git ls-remote origin`, disabled via Settings or `HARNESS_NO_UPDATE_CHECK=1`), initial tool installation, on-demand Hugging Face model downloads, and keyless `duckduckgo` and `fetch` MCP servers run through `uvx` (plus `webfetch`) when web-capable agents perform research.

## Models

The launcher assigns the selected local model (or API profile) to the active agents at run time. The built-in catalog is `BUILTIN_LOCAL_MODELS` in `bin/harness_setup.py`; private additions go in `~/.config/opencode/custom-models.json`.

## Session traces and notes

`bin/session-trace` is a read-only reader for OpenCode's session database:

```text
session-trace list   [--dir <path>] [--limit N] [--model <substr>] [--all]
session-trace search <keywords...>
session-trace stats  <session_id|latest>
session-trace show   <session_id|latest> [--no-children] [--max-tool-chars N] [--max-thinking-chars N] [--full-reads]
```

Lessons worth keeping go in `brain/` (`index.md`, `gotchas.md`, `models.md`).

## Constraints

- **Minimal code:** use existing tools, native OpenCode config and Markdown roles. No orchestration frameworks or speculative abstractions.
- **No tests:** agents do not generate test suites, harnesses or benchmarks; verify by inspection, real use and read-only review.
- **Least privilege:** audit all agents when adding an agent, tool, skill or MCP server; always deny `*.env` and `*.env.*`.
- **Protect existing work:** no commit, push, reset or discard without owner approval.
