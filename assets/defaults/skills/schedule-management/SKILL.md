---
name: schedule-management
description: Use to inspect scheduled tasks and logs or to propose, revise, or withdraw pending tasks with harness-schedule.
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
- `harness-schedule delete <id> --yes`
- `harness-schedule logs <id> [--lines N]`
- Only pending agent proposals in the current trusted project can be edited or deleted. Proposals stay disabled until the owner reviews and approves them with `harness schedule approve <id>` or the Desktop Schedules tab.
- Ask the owner to manage approved tasks and global timers directly. Only the owner can enable, disable, approve, pause, resume, or sync schedules.

### Timing Flags (mutually exclusive)
- `--daily HH:MM`
- `--weekly DAYS@HH:MM` (e.g., `mon-fri@09:00`)
- `--every MINUTES`
- `--once YYYY-MM-DD@HH:MM`
- `--cron "M H D Mo Dow"`

### Execution Flags
- `--id <id>`, `--name <label>`
- `--prompt "<text>"` or `--prompt-file <path>` inside the current project
- `--dir <path>` (current trusted project only)
- `--stack <dual|team>`
- `--mode {local,api,cloud}`
- `--exec-mode {focused,parallel}`
- `--run-when {background,session_only}` (`background` runs anytime via OS timer; `session_only` runs only while a Harness interactive session is open)
- `--window {hidden,minimized,open}` (for `background` mode: headless logs only, open agent window minimized, or open visible agent window)
- `--local-model <id>`, `--api-profile <name>`
- `--timeout MINUTES` (default `20`), `--max-steps N` (default `30`)

### Safe Workflow & Output
- Prefer bounded defaults (`--timeout 20 --max-steps 30 --exec-mode focused`) and write clear, self-contained, non-interactive prompts.
- Run `harness-schedule list --json` before editing or deleting by name so you target the exact ID.
- Confirm ambiguous or name-matched deletes with the owner before passing `--yes`.
- After any change, report back the schedule **ID**, **human-readable schedule**, **project directory**, **stack/mode**, and **approval status**.
