# Audit fix log

Started 2027-01-01, on branch `fix/genaudio-runtime-pip` at `36fad20`. Nothing here is committed.
Method for each item: verify the bug against current code, fix only if it reproduces, record it.

## Baseline

`python3 -m unittest discover -s tests` on the untouched tree: 276 tests, 3 failures, 6 skipped.
All 3 tests pass on `412516c~1` (before the audit work).

| # | Failure | Cause | Change |
|---|---|---|---|
| B1 | `test_stop_scheduled_task_cancels_live_runner...` | F35's exact argv match. The test's fake runner did not look like a real one. It also exposed a real gap: `schedule run --force <id>` was not recognised, so stop cleared the state and left the run alive. | `bin/harness_schedule.py` `_pid_matches_schedule_runner` accepts flags before the id. Test fake now mimics a real argv. |
| B2 | `test_master_pause_resume...all_backends` | F34 asks `schtasks /XML` before deleting; this test's mock returned the CSV list. | Test mock only (`tests/test_schedules.py`). |
| B3 | `test_stock_agents_deny_secrets_and_lint_clean` (26 != 10) | Counts the git-ignored `plg-*.md` files rendered by installed plugins. Not a product bug; those files lint clean. | Test filters `plg-*`. |

## GitHub issues

Retest method: drove `.opencode/plugins/harness-branding/index.ts` directly (stubbed `@opencode/plugin`) against
throwaway fixtures with fake secrets and a temporary HOME. Not a live OpenCode session or VM.

| Issue | Retest result | Change |
|---|---|---|
| #32 repo-supplied `bin/` tools (Critical) | Holds: 9 impostor spellings denied, bare `harness-doc` allowed. | none |
| #40 hardlinks / alternate secret files (Critical) | Holds: symlink, hardlink and all 10 listed files denied. | none |
| #41 recursive sweeps (High) | **Residual reproduced:** `scp -r`, `diff -r`, `bsdtar`, `gzip -r`, `git grep --no-index/--untracked` swept `.env`. | `index.ts` `checkRecursiveSweep` covers scp/diff/bsdtar/gzip; `checkGit` checks untracked and no-index searches. Clean folders still allowed. |
| #42 redaction forms (High) | **Residual reproduced** in all three redactors: attached `mysql -p`, `wget --http-password`, `redis-cli -a`, `7z -p`, `zip -P`, `openssl pass:`, npm `_auth`, `X-Amz-Signature`, netrc lines. | One shared pattern added to `index.ts`, `bin/harness_schedule.py`, `bin/session-trace`. |
| #45 writes outside the project (High) | Holds: 19 redirect/tee/`harness-doc` forms and edit/write/patch through links denied. | none |
| #46 readable secret stores (High) | **Residual reproduced:** Azure token caches, OpenCode `mcp-auth.json`, Hugging Face token, `.dockercfg`, containers `auth.json`, `.databrickscfg`, `.my.cnf`, doctl/netlify/hub configs were readable. | Added to `index.ts` and the scheduler's protected prompt-file list. |
| #11 permission hardening (High) | **Residual reproduced:** custom agents with `bash *`, `python3 *`, `sudo *`, `env *`, `node -e *`, `pwsh *`, `xargs *` passed the launch gate. | `bin/harness_cli.py` `_is_open_interpreter` blocks them (used by CLI and GUI). Grants naming a script or subcommand still pass; shipped plugin agents unaffected. |
| #12 model hash pinning (High) | **Residual confirmed:** all 53 built-in models downloaded from `main`. | Each now has `hf_revision` set to the commit seen today, after checking every listed file exists there with a published SHA-256 (`bin/harness_setup.py`). No catalog `sha256` added, on purpose: it would re-hash installed models in every process and mark older installs missing. Three entries resolved live; nothing was downloaded. Pins now need bumping to pick up upstream re-uploads. |
| #38 bug report symlink (Medium) | Holds: saved with atomic replace. | none |
| #47 schedule prompt-file / grant (High) | Holds: owner-only actions refused in agent mode; overwriting an owner schedule, `.env`, hardlinked and 200 MB prompt files refused. | none |
| #50 schedule runtime/cron (Medium) | Holds: 24 cron expressions compared with `systemd-analyze`; run path read through; existing tests pass. | none |
| #51 logs, sizes, extraction (Medium) | Holds: log caps present; setup and plugin extractors cap member count and size. | none |

Known residuals, deliberately not chased (a shell agent has user authority, so these are guardrail limits):
`cat $(find ...)`, `for`/`while read` loops over `find`, `ls | xargs cat`, `cpio`, `pax` still reach `.env`.
Redaction still misses Slack webhook URLs, XML `<password>` elements, table cells and free prose.
Shell history files and `.oci/config` stay readable (history was downgraded as F40).

GitHub was not modified: no comments, label changes or closures. #52 is an informational notice, not a bug.

Check after the changes above: `python3 -m unittest discover -s tests` from the repo root: 276 tests, OK, 6 skipped.

## Audit Medium / Low findings (IDs from report 33)

| ID | Verification | Change |
|---|---|---|
| P1-05 secret updates overwritten | Confirmed by code: update wrote back secrets read before a long build. | `bin/harness_plugins.py`: re-read and merge under the secrets lock; rollback restores only if it wrote. |
| P1-06 factory reset races | Confirmed by code: removed lock files and held no store lock. | Holds settings and secrets locks; lock files are kept. |
| P1-07 corrupt stores replaced | **Reproduced:** corrupt secrets file was silently overwritten. | New `_read_store`: corrupt file is moved to `*.corrupt-<ns>`; unreadable file raises on write. Schedules and registry were already safe. |
| P1-11 memory overestimate | Confirmed: no cgroup handling. | `bin/harness_hw.py` `_cgroup_memory_gib` (v2). Checked inside a `MemoryMax=4G` scope: reports 4.0 GiB. macOS 70% estimate unchanged (no Mac). |
| P1-13 orphan cleanup kills strangers | Confirmed by code: any own llama process with the same port matched. | Only the spawn token matches now. |
| P1-21 port race | Confirmed by code: readiness accepted any server on 8080. | Direct launches need a live child serving the requested model. Launcher-script behavior unchanged. |
| P1-22 combined layer estimate | Confirmed by code: forced a 20% GPU minimum. | Floor removed; a computed 0 no longer becomes 0.5. |
| P1-16 unsupported local model/task | Mostly already handled (worker fails clearly). Gap: `sdxl-turbo` could be passed as a mesh model. | `plugins/gen3d/mcp/server.mjs` rejects text-to-image models for 3D tasks. |
| P1-18 live Blender timeout replay | Confirmed by code: any bridge error re-ran the action headless. | `plugins/blender/mcp/server.mjs`: once a request was sent, it errors and is not retried. Headless fallback remains for connection failures. Not run against a live Blender. |
| P1-20 overrides ignored without command | **Confirmed.** | `harness --agents ...` with no run command now errors. Checked. |
| P1-23 partial plugin-settings save | Confirmed by code. | GUI says settings were saved when only secrets failed. |
| P2-02 PowerShell Python version | Confirmed: accepted any Python. | `bin/harness.ps1` requires 3.10+ like `Harness.bat`. Not run (no `pwsh` here). |
| P2-03 Windows `uv.exe` fallback | Confirmed: candidates lacked `.exe`. | `setup_local_runtime.py`. Not run on Windows. |
| P2-04 POSIX paths in README | Confirmed. | One note in `plugins/gen3d/README.md`. |
| P2-12 uncapped provider responses | Confirmed. | `byo.mjs` `readCapped` (512 MiB) for JSON and downloads. Local worker responses left as is (trusted, local). |
| P2-17 partial outputs | Already covered by F45. | none |
| P2-18 LOD success with missing file | Confirmed. | `blender_bridge.mjs` fails the export. Not run in Blender. |
| P2-19 job registry growth | Confirmed (minor). | Finished jobs pruned beyond 200. |
| P2-20 temp dirs | Viewer dir is removed on spawn failure and by the script itself. | none |
| P2-21 non-atomic registration | Confirmed for `runtime-info.json`. | Temp file then replace. |
| P2-31 checkout validation | Confirmed: any existing commit was accepted. | Warns when an existing checkout differs from the pin; does not modify it. |
| P2-06 broad Godot edit globs | Intentional: the Godot dev agent edits project data and docs. | none |
| P2-07 Godot version floor | Skill text already conditions 4.3+ APIs. | none |
| P2-08 platform wording | Unsupported platforms fail with "set GODOT_PATH". | none |
| P2-09 checksum fails open | Confirmed. | `bin/harness_plugins.py`: Godot install now fails if the checksum list cannot be fetched. |
| P2-10 exporters under factory startup | Not reproduced; export errors already surface. | none |
| P2-11 unbounded `.blend` listing | Confirmed. | `blender/mcp/server.mjs`: caps at 500 files / 50k entries (`truncated: true`), skips unreadable subfolders. |
| P2-13, P2-14 MCP negotiation / cancellation | Real but low value with OpenCode as the only client; cancellation needs new plumbing. | skipped |
| P2-15 ignored generation controls | Confirmed. | `gen3d/mcp/server.mjs` adds a job warning when the chosen model ignores `target_triangles` or `texture_size`. |
| P2-26 probe results for a changed endpoint | Confirmed by code. | `bin/harness_gui.py` discards results if the URL changed. Not exercised in the GUI. |
| P2-27 probe exception leaves UI disabled | Not reproduced: the thread catches the probe's exceptions and always reports back. | none |
| P2-28 runtime-only plugin has no Configure | Confirmed by code. | Button also shows when the plugin has a runtime installer. Not exercised in the GUI. |

P0 and most P1 items are the F-findings already closed in `CLAUDE_AUDIT_REMEDIATION.md`.

P1-13, P1-21 and P1-22 were not exercised against a real `llama-server`.

## Audit Medium / Low findings (continued)

| ID | Verdict | Change | How checked |
| --- | --- | --- | --- |
| P2-22 (setup) | Confirmed: `harness setup` without a terminal skipped everything but exited 0 | `harness_cli.py`: exits 1 | Code read |
| P2-22 (model menu, redirected stdout) | Not changed: piped input is usable and EOF just leaves the menu | none | Code read |
| P2-23 | Confirmed: blank `--dir` ran in the current folder except for wipe-traces; `--yes` help understated its scope | Blank `--dir`/`--project` rejected for all commands; help text names destructive actions | Temp-HOME run: rc=1 |
| P2-24 | Confirmed: unreadable settings silently became defaults, and the next save overwrote the file; plugin model list errors hidden | `update_env_vars` refuses to save over an unreadable file; warnings added in both env readers and the model menu | Temp HOME, mode 000: save refused, key kept |
| P2-34 | Confirmed (both) | `--agent-model` override resolves `api:active` to the saved active profile; legacy API migrates in the same call that quarantines a corrupt profile file | Temp HOME: route became `api:<id>`, profile migrated |
| P2-25 | Partly confirmed: a removed launch stack fell back to the first entry (Solo). The plugin-pool selection part no longer exists (replaced by the explicit media picker, which lists enabled plugins only) | `harness_gui.py`: falls back to the configured default stack | Code read; GUI not run live |
| P2-30 | Icon conversion confirmed to break on a path containing an apostrophe. Windows schedule preview already exists. Refusal of shell metacharacters for `.cmd` launchers is deliberate | `build-windows-exe.ps1`: paths passed as arguments | Code read; not run on Windows |
| P2-32 | Test coverage item | Skipped (project rule: no new tests) | n/a |
| P2-33 | Confirmed: llama-bench admission used total VRAM | `harness_hw.py`: admission and split layers use free VRAM | Code read; not run on a busy GPU |
| P2-29 | Confirmed gaps (plugin subprocess authority was already documented) | `README.md`, `plugins/gen3d/README.md`: `auto` cloud routing and local-only control, what uninstall removes, factory reset removes plugins, `--yes` scope, `--compute` | Compared with `server.mjs` routing and `uninstall`/`factory_reset_plugins` |

P3 items (architecture and refactor suggestions) were not changed: the project rules exclude opportunistic refactors.

Check after the P2-22..P2-34 changes: `python3 -m unittest discover -s tests`, 276 tests, OK, 6 skipped. Final run after the GUI, hardware, PowerShell and docs edits: 276 tests, OK, 6 skipped.

## Reports 34-57 (written after the consolidated backlog)

| Report / item | Verdict | Change | How checked |
| --- | --- | --- | --- |
| 35: session-trace crashes on unencodable text | **Reproduced** (`PYTHONIOENCODING=ascii`) | `bin/session-trace`: `backslashreplace` on stdout | Rerun prints escaped text |
| 44: `--agents` adds local agents to a fully API-routed stack | Confirmed by code | Uses the existing `_inherited_route` rule | Code read |
| 44: custom stack shadows plugin stack ID | Not a bug: creation rejects existing IDs; later plugin installs yield to the user's stack | none | Code read |
| 49: resume preflight counts partial bytes twice | Confirmed | `harness_setup.py` subtracts the `.part` size | Code read |
| 50: env read failure erases settings | Already fixed in `_save_harness_env_key_locked` | none | Code read |
| 50: zero free VRAM treated as total | Confirmed (`or` fallback) | `harness_hw.py`: four fallbacks now test for `None` | Code read |
| 51: interpreter denylist bypass | Versioned names already covered; backslash paths were not | `harness_plugins.py` splits on `\` too | Code read |
| 51: MCP permission-name collision | Confirmed: `a.b` and `a_b` map to one action | Manifest with both is rejected | Code read |
| 52: concept image stage has no dependency check | Confirmed | `local_worker.py` checks SDXL packages when a concept model is used | AST parse; not run on GPU |
| 52: silent background-removal failure | Confirmed | Emits a warning progress message | AST parse; not run |
| 54: provider-supplied URLs not origin-restricted | Not changed: credentials are already pinned to the configured origin; providers serve assets from other hosts | none | Code read |
| 55: live-watch misses an older mtime | Confirmed by code | Watcher reloads on any mtime change | `node --check`; not run in Blender |
| 55: bridge recovery leaves the old Blender running | Not changed: killing a visible Blender could lose unsaved work | none | n/a |
| 53: viewer temp folder left after a Blender crash | Confirmed by code | `blender_bridge.mjs` removes it when the process closes | `node --check` |
| 53: Windows duplicate viewer after 20 s | Not changed: cannot be verified here and the grace period looks deliberate | none | Code read |
| 36, 37, 38 | Items are test coverage, by-design probing, or already closed as F06, F08, F11, F19, F21, P1-05, P1-06 in the earlier records | none | Compared with the remediation doc |
| 43, 45, 46, 47, 48, 55-57 (rest) | Not changed: port race handled under P1-21; HF 401/403 already classified; masked-key reveal and secret trimming are intended; the saved-default picker case no longer exists; installer hardening, Godot pipeline notes, narrow OOM matching and PID reuse are enhancements | none | Code read or report review |
| 34: month names in cron, missed-run catch-up | Not changed: feature requests; `Persistent=false` is set deliberately | none | Code read |
| 44: query strings in endpoint URLs | Not changed: user-supplied URL, and some providers require query parameters | none | Code read |

## Live runs and follow-ups (after commit 36afd2c)

Live runs used a temporary home folder, on Linux with an RTX 3060.

| Area | Result |
| --- | --- |
| Desktop app (offscreen) | Starts without errors; a removed launch stack falls back to the configured default (P2-25). Settings dialogs and buttons were not clicked through. |
| Model server (`harness serve`, port 18080, qwen3.5-9b) | Hardware test and llama-bench ran on free VRAM (P2-33), a chat request was answered, Ctrl+C freed the port. Direct-launch paths of P1-13/21 beyond this and Combined-mode layer estimates (P1-22) were not forced. |
| Blender 5.3.1 headless | Create, run code, list files, postprocess with LOD export (P2-11, P2-18 success path). Failure paths and live view not run. |
| Local 3D generation | Hunyuan3D image-to-3D produced a GLB, including background removal. Text-to-3D stopped with a clear message: `sd_xl_turbo_1.0_fp16.safetensors` is missing from the local `sdxl-turbo` folder. |
| Windows | Not run: no Windows machine. |

| Follow-up | Change | How checked |
| --- | --- | --- |
| R39: concept image dropped on cloud providers | `gen3d/mcp/server.mjs` warns that `two_stage`/`concept_image_path` are local only | `node --check` |
| Redaction gaps: Slack webhooks, XML credential elements | Added to all three redactors | Fake values through each pattern |

## F09: Blender plugin disabled (owner decision)

The Blender plugin runs arbitrary Python as the user. The owner chose to disable it until that is contained.

- `assets/plugin-catalog.json`: the `blender` entry has a `disabled` reason. Delete that line to offer the plugin again.
- `bin/harness_plugins.py`: `load_catalog` hides disabled entries; installing or updating one by ID fails with the reason.
- `SECURITY.md`, `plugins/blender/README.md`: state that it is disabled.
- Not covered: existing installs stay enabled until their owner disables them, and the source in `plugins/blender` can still be installed by path as a custom plugin.
- `gen3d` is unaffected: it uses fixed Blender scripts, not agent-written code.
