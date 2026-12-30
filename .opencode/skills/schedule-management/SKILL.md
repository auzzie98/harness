---
name: schedule-management
description: Use when the owner asks to create, list, inspect, edit, enable, disable, delete, sync, or check logs for OS-scheduled Harness tasks via harness-schedule.
---

### Shell Rules
- Always run plain **`harness-schedule`** (never `harness_schedule`, never a repo-relative `bin/` path).
- Run bare with **NO** pipes, redirects, or chained commands (`|`, `>`, `2>&1`, `&&`, `;`).
- `harness-schedule` intentionally forbids `run` to prevent recursive agent loops — do not try to trigger a schedule run immediately.

### Subcommands
- `harness-schedule list [--json]`
- `harness-schedule show <id> [--json]`
- `harness-schedule add <timing-flag> [execution-flags]`
- `harness-schedule edit <id> [timing-flag] [execution-flags]`
- `harness-schedule enable <id>`
- `harness-schedule disable <id>`
- `harness-schedule delete <id> --yes`
- `harness-schedule logs <id> [--lines N]`
- `harness-schedule sync`
- `harness-schedule pause` (turn off all OS timers without deleting saved schedules)
- Note: Agent-created or agent-edited schedules are always saved **disabled and pending owner approval**. After creating or editing a schedule, tell the owner to approve and enable it via `harness schedule approve <id>` or in the Desktop **Schedules** tab. `resume` is owner-only.

### Timing Flags (mutually exclusive)
- `--daily HH:MM`
- `--weekly DAYS@HH:MM` (e.g., `mon-fri@09:00`)
- `--every MINUTES`
- `--once YYYY-MM-DD@HH:MM`
- `--cron "M H D Mo Dow"`

### Execution Flags
- `--id <id>`, `--name <label>`
- `--prompt "<text>"` or `--prompt-file <path>`
- `--dir <path>` (default to the current working directory unless the owner specifies another project)
- `--stack <solo|dual|team|custom-id>`
- `--mode {local,api,cloud}`
- `--exec-mode {focused,parallel}`
- `--run-when {background,session_only}` (`background` runs anytime via OS timer; `session_only` runs only while a Harness interactive session is open)
- `--window {hidden,minimized,open}` (for `background` mode: headless logs only, open agent window minimized, or open visible agent window)
- `--local-model <id>`, `--api-profile <name>`
- `--timeout MINUTES` (default `20`), `--max-steps N` (default `30`)
- `--disabled` (on `add`), `--enable` / `--disable` (on `edit`)

### Safe Workflow & Output
- Prefer bounded defaults (`--timeout 20 --max-steps 30 --exec-mode focused`) and write clear, self-contained, non-interactive prompts.
- Run `harness-schedule list --json` before editing or deleting by name so you target the exact ID.
- Confirm ambiguous or name-matched deletes with the owner before passing `--yes`.
- After any change, report back the schedule **ID**, **human-readable schedule**, **project directory**, **stack/mode**, and **OS backend sync result**.
