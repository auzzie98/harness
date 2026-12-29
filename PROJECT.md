# Harness — Multi-Agent Hierarchy (OpenCode)

**Workspace:** `/home/auzzie98/Desktop/projects/Agent Harness/harness/`  
**Platform:** **OpenCode** (single platform to manage all agents, tools, permissions, and sessions).  
**Philosophy:** Minimal config and Markdown roles only. No over-engineered frameworks, no custom orchestration slop, **no unnecessary tests**.

## Project Scope

Build a practical **multi-agent hierarchy of command** managed on one platform (**OpenCode**) that starts **all-local** and scales cleanly to **more roles and hybrid subscription + local models**:

- **Phase 1 (Immediate POC — All Local):** 3 agent identities (**Chief of Staff**, **Developer**, **Reviewer**) running against **one** local `llama.cpp` server (active local model, `http://127.0.0.1:8080/v1`) with parallel inference slots.
- **Phase 2 (Expansion — Full Org + Hybrid Models):**
  - Add more specialist roles (e.g., Architect, Researcher, Documentation) simply by adding `.md` files under `.opencode/agents/`.
  - Mix **agentic subscriptions** (via OpenCode `/connect`, e.g., GitHub Copilot for Gemini/Claude/GPT or ChatGPT Plus/Pro — no pay-per-token API calls) with **local models** per role (e.g., subscription model as Chief of Staff + active local model workers).

## Architecture (Hierarchy of Command)

```text
Owner (Austin)
      │
      ▼
Prompter       [primary · draft + session audit · active local model · temp 0.3]
      │ drafts short prompt / audits past runs via bin/session-trace + brain/
      ▼
Chief of Staff  [primary · POC: active local model (temp 0.4) · Phase 2: optional subscription]
  ├── delegates web research ─► Researcher [subagent · read-only · active local model · temp 0.5]
  │                               └── keyless duckduckgo + fetch MCP + webfetch
  ├── delegates Word/PDF work ► Writer     [subagent · active local model · temp 0.4]
  ├── delegates scoped task ──► Developer  [subagent · active local model or optional user-configured API · temp 0.6]
  │       ▲                       └── autonomous inside scope · NO TESTS
  │       └── escalates UP only for out-of-scope work (e.g. new product features)
  └── delegates diff check ───► Reviewer   [subagent · read-only · active local model · temp 0.2]
                                  └── reports concrete defects or "no blocking issue found"
                                        │
                                        ▼
                    Single llama.cpp Server (http://127.0.0.1:8080/v1)
                    Shared Active Model Weights · Parallel Slots (2–3)
```

## Roles & Per-Agent Permissions

All listed roles enforce **deny-all-first (`* -> deny`) + explicit whitelists** (with `*.env` and `*.env.*` denied and OpenCode's built-in `general`/`explore` subagents blocked):

| Role | Mode | Temp | Max Out | Responsibility & Boundaries |
| :--- | :--- | :---: | :---: | :--- |
| **Prompter** (`.opencode/agents/prompter.md`) | `primary` | `0.3` | `4096` | **Draft + session trace review.** Whitelist: `read`, `glob`, `grep`, `question`, `shell` on `session-trace` / `bin/session-trace` only, `external_directory` on `*/harness/brain*`, and `edit` on `brain/*.md` only. Never audits code or implements fixes; drafts executive delegation briefs knowing `chief-of-staff` delegates to `reviewer`/`developer`/`researcher`/`writer`. |
| **Chief of Staff** (`.opencode/agents/chief-of-staff.md`) | `primary` | `0.4` | `4096` | Single owner interface (CEO: **scoping, reasoning, decisions, delegation, and synthesis only** — never audits, reviews code, edits code, or searches/fetches the web). Whitelist: `read`, `glob`, `grep` (light orientation only), `subagent` (`developer`, `reviewer`, `researcher`, `writer` only — built-in `general`/`explore` blocked), `question`, `edit` on `TASKS.md` only. Denies blocked-capability escalations lacking concrete context. |
| **Developer** (`.opencode/agents/developer.md`) | `subagent` | `0.6` | `8192` | **Autonomous inside scope.** Whitelist: `read`, `glob`, `grep`, `edit`, `shell` (no `subagent`, no web/MCP). Runs on the active local model or an optional user-configured OpenAI-compatible API (BYO-API via `harness settings`). Escalates out-of-scope features or blocked capabilities (with concrete context) up to Chief of Staff. |
| **Reviewer** (`.opencode/agents/reviewer.md`) | `subagent` | `0.2` | `4096` | **Fresh read-only reviewer & codebase auditor.** Whitelist: `read`, `glob`, `grep` only (no edits, shell, subagents, web, or MCP). Reports concrete verified findings/defects (`file`, `location`, `consequence`) or `no blocking issue found`. Escalates denied-capability needs up to Chief of Staff with concrete context. |
| **Writer** (`.opencode/agents/writer.md`) | `subagent` | `0.4` | `8192` | Generates Word and PDF reports using `document-generation` and `harness-doc`. No delegation or web tools. |
| **Researcher** (`.opencode/agents/researcher.md`) | `subagent` | `0.5` | `8192` | **Local read-only web/doc researcher.** Whitelist: `read`, `glob`, `grep`, `websearch`, `webfetch`, `duckduckgo_*`, `fetch_*` (no edits, shell, or subagents). Active local model lookup returning concise findings with source URLs. |
| **Writer** (`.opencode/agents/writer.md`) | `subagent` | `0.4` | `8192` | **Formatted Word (`.docx`) & PDF document specialist.** Whitelist: `read`, `glob`, `grep`, `edit` (`*.env`/`*.env.*` denied), scoped `shell` (`bin/harness-doc`, `pandoc`, `typst`, `pdftoppm`, `soffice`), and `document-generation` skill (bundled `reference.docx`, `report.typ`, `docx_helpers.py`). No web access or subagent spawning. |

## Hardware & Local Parallel Inference

- **Workstation:** RTX 3060 (12 GB VRAM), 16 GB System RAM, Ryzen 7 5800X.
- **Model:** Active local model (e.g., Q4_K_M quant sized for available VRAM).
- **One loaded model + parallel slots (never multiple `llama.cpp` servers):** Launching separate `llama.cpp` processes duplicates GPU allocations and will OOM/thrash on 12 GB VRAM + 16 GB RAM. All local agents share **one** server at `http://127.0.0.1:8080/v1`; `llama.cpp` assigns incoming requests to slots and queues extra requests automatically (zero custom scheduler).
- **Launch profiles (only one server runs at a time; preserve existing `qwen-server` untouched):**
  - `qwen-server` (existing): 1 slot, full 65,536 context.
  - `qwen-parallel` (POC default): `--ctx-size 65536 --parallel 2 --flash-attn on --cache-type-k q8_0 --cache-type-v q8_0 --fit on --fit-target 1024` → **2 concurrent 32,768-token slots** (3rd agent queues or runs non-inference tools).
  - Optional 3-slot stretch (`--parallel 3`, ~21,845 tokens/slot) only if `--parallel 2` leaves clean VRAM/RAM headroom.

## Non-Negotiable Constraints

- **Zero custom orchestration code:** Native OpenCode config (`opencode.jsonc`) and Markdown agents only. No CrewAI, LangGraph, AutoGen, MetaGPT, Agno, custom schedulers, wrappers, dashboards, or databases.
- **NO TESTS:** Do not generate test suites, harnesses, or boilerplate tests. Verify via direct inspection, real-task observation, and read-only review.
- **Explicit model routing:** No silent cloud fallback. Phase 1 is 100% local; Phase 2 subscription models are assigned explicitly per role.
- **Least-privilege permissions & capability escalation:** Every agent starts with `* -> deny` and explicitly whitelists only the tools its role needs (with `*.env` and `*.env.*` denied). Chief of Staff whitelists only approved custom subagents (blocking built-in `general` and `explore`). Adding any new agent, tool, or MCP server requires auditing both new and existing agents. Workers needing a denied capability escalate to Chief of Staff to route, deny + redirect, or ask the owner.
- **Git hygiene:** Protect existing work and unrelated edits. Never reset, discard, commit, or push without owner approval.

## Launch & Usage

- **Cross-platform launcher (`bin/harness` / `start-linux.sh` on Linux; `Harness.bat` / `bin/harness.ps1` on Windows; backed by stdlib Python `bin/harness_cli.py` + `bin/harness_setup.py` + `bin/harness_hw.py`, plus optional standalone Qt 6 desktop app `bin/harness_gui.py` via `PySide6-Essentials` and document wrapper `bin/harness-doc`):** On first run on a fresh machine, automatically runs the built-in hardware tester (CPU / GPU / Combined detection + micro-benchmark, plus live `llama-bench` comparison when available; persisted in `~/.config/opencode/hardware.json`), launches the setup wizard (outside of agents) to install `OpenCode v2`, `llama.cpp`, `uv`/`uvx`, `pandoc`, and `typst` standard, automatically creates OS shortcuts (including OneDrive-redirected Windows Desktop + Start Menu with `assets/harness.ico`, shell icon refresh, and UTF-8 console icon/title), and offers on-demand Hugging Face downloads tailored to the machine. Projects speed ratings (`tok/s`), recommended mode (`GPU`/`Combined`/`CPU`), and safe context/slot limits dynamically on the main menu; launches `llama-server` with compute-mode-appropriate flags (`--n-gpu-layers 0` for CPU, `--fit on --fit-target 1024` for GPU/Combined auto-fit, or exact `--n-gpu-layers <N> --fit off` for tuned splits).
  - Interactive menu (auto-runs hardware test + first-run setup if needed; switchable between CLI and standalone Qt desktop GUI in Settings): `harness` (or `./start-linux.sh` / `Harness.bat`)
  - Tests & Benchmarks menu (hardware test + single/batch downloaded-model speed tests measuring gen `tok/s`, prompt `tok/s`, and 512-token TTFT across CPU / Combined / GPU; measured speeds replace `~` projections on the main menu): `harness test` (also right on the opening screen)
  - Run/re-run hardware tester (or speed-test one installed model with `--local-model <id>`): `harness bench [--local-model <id>]` (aliases: `test-hw`, `hardware`)
  - Run/re-run environment & model installer: `harness setup`
  - Browse & download local models from Hugging Face (40 models, tiered tabs + Tree API fallback): `harness models`
  - Environment, hardware profile & model readiness diagnostics: `harness doctor`
  - Launch directly inside a project directory: `harness --dir <path>` (alias `--project <path>`)
  - Selectable agent stacks (`--stack solo|dual|team`, persisted in `AGENT_STACK` and switchable from the model menu, launch menu, or Settings):
    - `solo`: `Solo` (`.opencode/agents/solo.md` + `solo-execution` skill) with all tools (read/glob/grep/edit/shell/web, still denying `*.env` / `*.env.*`), 1 local slot for max context.
    - `dual`: `Dual Chief` (`.opencode/agents/dual-chief.md` + `dual-verification` skill, scopes & verifies read-only) + `worker` (`.opencode/agents/worker.md` + `dual-worker` skill, edits/shell/web); hybrid API routes `worker` to API and `Dual Chief` local.
    - `team` (default): `Chief` + `developer` + `reviewer` + `researcher` + `writer`.
  - 100% local mode (1 slot in `solo`, parallel slots in `dual`/`team` when RAM/VRAM allows, API disabled): `harness [--dir <path>] [--stack solo|dual|team] local`
  - Hybrid BYO-API mode (saved OpenAI-compatible API agent for `developer`/`worker` + local team; full API in `solo`): `harness [--dir <path>] [--stack solo|dual|team] [--api-profile <name>] [--api-model <id>] api`
  - Full BYO-API mode (all active stack agents on a saved API profile, no local server needed): `harness [--dir <path>] [--stack solo|dual|team] [--api-profile <name>] [--api-model <id>] cloud`
  - Settings (manage multiple saved API agents that appear as pre-loaded agents on login, connection test, compute mode `auto`/`gpu`/`combined`/`cpu`, interface mode `cli`/`frontend` for the standalone Qt desktop app, hardware re-test, default local model, projects & models folders — saved atomically with `chmod 600` in `~/.config/opencode/api-profiles.json` and `~/.config/opencode/cloud-coder.env`, never inside the repo): `harness settings`
  - Override local model for one run: `harness --local-model <id> [--dir <path>] [local|api]`
- **On-demand local model catalog (40 models via Hugging Face, none pre-packaged):**
  - **Tiny (1B–2B):** `llama-3.2-1b`, `lfm2-1.2b`, `qwen3-1.7b`, `aion-1.0-instruct` *(2.3B)*
  - **Small (3B–4B):** `qwen2.5-coder-3b`, `gemma-4-e2b`, `phi-4-mini`, `qwen3-4b`, `gemma-4-e4b`
  - **Medium (7B–8B):** `qwen2.5-coder-7b`, `deepseek-r1-qwen-7b`, `deepseek-r1-0528-qwen3-8b`, `deepseek-r1-llama-8b`, `llama-3.1-8b`, `qwen3-8b`
  - **Mid (9B–16B):** `qwen3.5-9b`, `ornith-1.5-9b`, `mimo-v2.6-9b`, `gemma-4-12b`, `gemma-3-12b`, `mistral-nemo-12b`, `ministral-3-14b`, `qwen2.5-coder-14b`, `qwen3-14b`, `phi-4-14b`, `deepseek-r1-qwen-14b`, `deepseek-coder-v2-lite`
  - **Large (20B–35B):** `gpt-oss-20b`, `codestral-22b`, `devstral-small-2-24b`, `mistral-small-3.1-24b`, `gemma-4-26b-a4b`, `inkling-2-mini`, `qwen3.8-27b-iq3`, `qwen3.8-27b-q4`, `qwen3-coder-30b-a3b`, `muse-glimmer-1.5-30b`, `gemma-4-31b`, `deepseek-r1-qwen-32b`, `qwen4-35b` (`qwen-server` / `qwen-parallel` on Linux workstation)
- **Adding future local models:** Append one entry to `LOCAL_MODELS` in `bin/harness_setup.py` (include `params_b`, `active_b`, `tier`, `size_gib`, `hf_repo`, `hf_file`). Harness automatically evaluates fit/speed for the user's hardware, offers Hugging Face download, and configures every agent in `.opencode/agents/*.md` for it.
- **Session trace & memory (`bin/session-trace`, `brain/`):** Read-only stdlib Python reader over `~/.local/share/opencode/opencode.db` used by `prompter` to audit past prompts, `[THINKING]`, tool calls/errors, and child subagents tagged by `provider/model` (`list` and `show latest` filter to `--dir`/cwd by default; `search` scans all directories by default):
  - List recent sessions (optionally filtered by model): `session-trace list [--dir <path>] [--limit N] [--model <substr>] [--all]`
  - Search sessions across projects by keywords (titles, project names, models, user prompts): `session-trace search <keywords...> [--dir <path>] [--limit N] [--model <substr>] [--all]`
  - Compact parent+child scorecard (duration, tokens, tool counts, errors, thinking lengths, output-limit cutoffs): `session-trace stats <session_id|latest> [--dir <path>]`
  - Inspect full trace: `session-trace show <session_id|latest> [--dir <path>] [--no-children] [--max-tool-chars 300] [--max-thinking-chars 1200] [--full-reads]` (completed `read` bodies and long `[THINKING]` blocks are summarized by default to prevent 32K compaction; `--no-children` prints a child subagent summary table)
  - Durable notes: `brain/index.md`, `brain/gotchas.md`, and `brain/models.md` (observed per-model behavior).
- **Manual two-terminal option (still available):**
  - Terminal 1: `~/.local/bin/qwen-parallel` (2 slots × 32K) or `~/.local/bin/qwen-server` (1 slot × 64K)
  - Terminal 2: `cd "/home/auzzie98/Desktop/projects/Agent Harness/harness" && ~/.opencode/bin/opencode`
