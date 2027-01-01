# Audit remediation: Critical / High findings

Source: `copilot_audit_report.md` and the 57 reports in `scratch/copilot-audits/` (report numbers are shown as R##).
Date: 2027-01-01. **All changes are uncommitted.**

Status key: **Fixed** (confirmed against current code, then changed; not runtime-tested) · **Partial** · **Blocked** (confirmed, needs an owner decision or work not allowed here) · **Rejected** · **Downgraded**.

## Needs your attention

1. **F09 is still open.** Blender agents can run arbitrary Python as your user, through the MCP tool or `blender ... --python`.
2. **Another session edited the repo while this ran.** Around 13:58, SF3D/SPAR3D support appeared in `local_worker.py`, `setup_local_runtime.py`, the gen3d manifest and README, and `test_gen3d_plugin.py`. None of it is mine, and it was left in place. Review it separately.
3. **`plugins/genaudio` appears to share F01.** It was not covered by the audit and I did not change it. `resolveExecutionTarget` in `mcp/server.mjs` routes `auto` to BYO without reading `HARNESS_RUN_MODE`.
4. **No tests were run.**
5. **Installed plugins keep their old copies** until updated (`harness plugins update gen3d|blender|godot4`).

## Behavior changes

- Gen3D tool paths must be inside the project directory, or a folder listed in the new `GEN3D_EXTRA_PATH_ROOTS` setting. Image inputs must be real PNG/JPEG/WebP files.
- In Local Only mode, Gen3D uses a cloud (BYO) provider only when `GEN3D_BACKEND=byo`. With `auto` it no longer falls back.
- Godot shell access is limited to `--version` and the two `--path .` forms.
- A plugin's manifest tool list is now the ceiling for MCP grants.
- Plugins with absolute or `..` `edit_globs`, an escaping `assets_dir`, or colliding MCP keys are now rejected.
- Runtime setup now fails when its import probe fails.

## Findings

| ID | Finding | Sources | Status | Evidence / change |
|---|---|---|---|---|
| F01 | Local Only not enforced; `auto`/`byo` can upload (Critical) | R54, R39, R14 | Fixed | Routing never read `HARNESS_RUN_MODE`. `gen3d/mcp/server.mjs` now blocks BYO in local mode unless the setting is `byo`. |
| F02 | Arbitrary file upload via `image_path` | R01, R15, R28, R54 | Fixed | Paths were only `path.resolve`d. New `gen3d/mcp/paths.mjs`: root confinement, symlink resolution, image type check. |
| F03 | Arbitrary write via `output_path` | R01, R37, R54 | Fixed | Same module; also rejects symlink targets and non-mesh extensions. |
| F04 | API key and private-network access through provider-returned URLs | R02, R29, R54 | Fixed | `byo.mjs` `providerFetch`: credentials only to the configured origin; other hosts need HTTPS and a public address; each redirect re-checked. Residual: DNS can change between lookup and connect. |
| F05 | Timeout does not bound network calls | R02, R54 | Fixed | One deadline signal per job, passed to every fetch. |
| F06 | GPU release missed, ignored, or before the worker exits | R02, R19 | Fixed | One release path; ambiguous acquire is released; one retry, then a warning; cancel waits for the worker to exit. |
| F07 | GPU handoff route mismatch (`/acquire` vs `/gpu/acquire`) | R31, R37, R38 | Fixed | `gen3d/mcp/gpu_handoff.mjs`. |
| F08 | 60 s GPU lease shorter than generation | R31, R38 | Fixed | Lease is job timeout + 120 s; controller cap raised from 1800 to 2100 s. |
| F09 | Blender MCP executes arbitrary Python | R07, R29, R37, R55 | **Blocked** | Confirmed (`blender/mcp/server.mjs` `run_code`). This is the tool's purpose, and path checks cannot contain inline code. Options: per-call approval (breaks unattended runs), an OS sandbox, or accepting the risk. |
| F10 | Blender agents granted `blender *` | R07, R29 | **Partial** | Bare wildcard removed. The `--python *` forms remain because the skills need them, so this is not a containment boundary (see F09). |
| F11 | Blender GUI launches may auto-run `.blend` scripts | R07, R37, R55 | Fixed | `--disable-autoexec` on all GUI launches in the Blender server and gen3d bridge. |
| F12 | Godot shell wildcard | R08, R29, R56 | Fixed | Removed `godot4 *` and wildcard-path forms; updated agent and skill. Project GDScript still runs when Godot runs. |
| F13 | Gen3D generator/finisher share every MCP tool | R56 | Fixed | New per-agent `denied_tools` manifest field. Solo still gets all tools. |
| F14 | LOD files not wired into Godot | R56 | Fixed (docs) | Note added to `gen3d-game-assets` skill. |
| F15 | Windows `cmd.exe /c` argument injection | R05, R28, R51 | Fixed | `_argv` refuses shell metacharacters for `.cmd`/`.bat`. Not tested on Windows. The `%*` runtime wrapper is unchanged. |
| F16 | `assets_dir` escapes the plugin | R05, R27, R51 | Fixed | R28 rated it Medium; other reports High. Validated at manifest load and at grant time. |
| F17 | Versioned interpreters bypass the shell filter | R05, R28 | Fixed | R28 rated it Medium. Version and `.exe` suffixes are now stripped. |
| F18 | Discovered MCP tools bypass the allowlist | R27, R51 | Fixed | `_tools_for` intersects with the manifest list. |
| F19 | Failed update rollback can delete the old install | R27, R32, R37 | Fixed | Backup kept outside auto-cleaned staging; each rollback step guarded. |
| F20 | MCP server keys collide across plugins | R27 | Fixed | `_check_collisions` rejects duplicates. |
| F21 | Plugin `edit_globs` not confined | R25, R51, R15 | Fixed | Absolute, `~`, drive, and `..` globs rejected. |
| F22 | Broad `external_directory` grants not blocked | R44 | Fixed | Added to `_permission_blockers`. |
| F23 | Unreadable settings file gets overwritten | R17, R30 | Fixed | Read errors now propagate; undecodable bytes are preserved. |
| F24 | `bin/harness` needs GNU `readlink -f` | R17, R30 | Fixed | Portable symlink loop. Not tested on macOS. |
| F25 | Runtime installer QThread lifetime | R03, R23, R30 | Fixed (narrower) | Already retained by `_start_thread`; removed the premature `deleteLater`. |
| F26 | API probe thread can outlive its dialog | R23, R30 | Fixed | Now retained by `_start_thread`. |
| F27 | Download callbacks not generation-guarded | R48 | **Rejected** | `_busy()` allows one download at a time and each thread emits `finished_result` once, so no stale callback exists. |
| F28 | Probe errors can show API keys | R48 | Fixed | Redacted in the worker thread. |
| F29 | Launch does not guard unavailable plugins | R46 | Fixed (narrower) | Model pools already filter on enabled plugins. Added a launch warning for stack agents with no file. |
| F30 | Apple unified memory counted twice | R24, R30, R50 | Fixed | `evaluate_model` uses one pool. The static 70% available-RAM estimate is unchanged. |
| F31 | Split GGUF sized by first shard only | R24, R30 | Fixed | `read_gguf_metadata` sums shards; if any is missing, the catalog size applies. |
| F32 | No-terminal relaunch drops options | R22, R30 | Fixed | Forwards the whole command line. |
| F33 | Windows has no terminal relaunch | R45 | Fixed | Opens a new console. Not tested on Windows. |
| F34 | Windows sync overwrites or deletes tasks it does not own | R34 | Fixed | Only tasks whose command runs `harness_cli.py schedule run <id>` are touched. |
| F35 | Schedule stop can signal an unrelated process | R34 | Fixed | Exact argv match, rechecked before SIGKILL (Linux). |
| F36 | Developer/Worker/Solo have unrestricted shell and edit (rated Critical) | R13 | **Rejected** | Intended design per `AGENTS.md` and `SECURITY.md`. |
| F37 | Coordinators told they can enable/disable schedules | R13 | Fixed | Prompts now match the schedule skill (both agent copies). |
| F38 | Gen3D subagent names inconsistent | R13 | **Rejected** | The lead uses the real display names (`3D Generator` etc.), and grants cover both name and slug. |
| F39 | Plugin agents lack permission frontmatter | R13 | **Rejected** | Source files are prompts only; `_render`/`_agent_rules` generate deny-by-default frontmatter with secret denies. |
| F40 | Secret-deny gaps | R13 | **Downgraded** (Low), unchanged | Cargo and Terraform state are already denied. Home-directory history and cloud files are outside the workspace, with no `external_directory` grant for the read tools. Shell agents are covered by F36. |
| F41 | Security docs understate plugin risk | R14 | Fixed | `SECURITY.md`, `README.md`. |
| F42 | Gen3D `auto` cloud fallback undocumented | R14 | Fixed | `gen3d/README.md`. |
| F43 | Runtime installs from mutable sources | R57, R21 | **Partial** | Model repos pinned to the upstream HEADs read today (`git ls-remote`); they have not been reviewed or test-installed. Existing checkouts are not moved. PyPI packages are still unpinned: a tested lockfile needs installs, which were out of bounds. |
| F44 | Installer reports success despite failed probes | R57 | Fixed | `ok: false` and non-zero exit. Extra `stable-fast` modules still only warn. |
| F45 | Failed generation can destroy an existing output | R32, R38 | Fixed | Jobs write a temporary sibling file, renamed on success. |

## Already fixed before this work

- Plugin update discarding the runtime venv (R05, rated Medium): the existing uncommitted `_provision` change moves it across.

## Not addressed

Backlog "P0/P1" is a priority, not a severity. These had no Critical or High rating in their source reports and were left alone: plugin secret write and factory-reset races, corrupt plugin-secret and schedule stores, cgroup/macOS memory probing, orphan llama-server cleanup, server port race, combined-mode layer estimate, agent overrides without a command, partial plugin-settings save, and R39's Gen3D quality gaps (untextured Hunyuan output, SDXL offered as a mesh model, concept image dropped on BYO, ignored triangle/texture controls). Other Medium and Low items were not re-verified.

## Validation performed

- `node --check` on changed `.mjs`, Python AST parse on changed `.py`, `bash -n bin/harness`, JSON parse, `git diff --check`.
- `validate_manifest` on all four plugin manifests (pure function; nothing installed).
- A one-off check of the F22 pattern against sample paths.
- Read-only review of the diffs.

**Not verified:** any runtime behavior. No test suite, GUI, Blender, Godot, GPU generation, installer, Windows, or macOS run. The F02/F03 confinement assumes OpenCode starts MCP servers in the project directory; if it does not, Gen3D paths will be refused. Check this with one real generation.

## Test files

Existing tests were edited for the new behavior, with no new tests added by me:

- `tests/test_gen3d_plugin.py`: allow temp folders through `GEN3D_EXTRA_PATH_ROOTS`, and use a PNG header in the fixture.
- `tests/test_schedules.py`: answer the new Windows ownership query.

## Files changed by this work

- `bin/`: `harness`, `harness_cli.py`, `harness_gui.py`, `harness_hw.py`, `harness_plugins.py`, `harness_schedule.py`, `harness_setup.py`
- `plugins/gen3d/`: `README.md`, `harness-plugin.json`, `mcp/{server,gpu_handoff,blender_bridge,paths}.mjs`, `mcp/backends/{byo,local}.mjs`, `scripts/setup_local_runtime.py`, `skills/gen3d-game-assets/SKILL.md`
- `plugins/blender/`: `harness-plugin.json`, `mcp/server.mjs`
- `plugins/godot4/`: `harness-plugin.json`, `agents/godot4-dev.md`, `skills/godot4-development/SKILL.md`
- `assets/defaults/agents/` and `.opencode/agents/`: `chief-of-staff.md`, `dual-chief.md`
- `SECURITY.md`, `README.md`, `tests/test_gen3d_plugin.py`, `tests/test_schedules.py`, this file

Several of these already had uncommitted work, which was preserved.
