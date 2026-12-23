# Harness — Multi-Agent Hierarchy (OpenCode)

**Workspace:** `/home/auzzie98/Desktop/projects/Agent Harness/qwen-team/`  
**Platform:** **OpenCode** (single platform to manage all agents, tools, permissions, and sessions).  
**Philosophy:** Minimal config and Markdown roles only. No over-engineered frameworks, no custom orchestration slop, **no unnecessary tests**.

## Project Scope

Build a practical **multi-agent hierarchy of command** managed on one platform (**OpenCode**) that starts **all-local** and scales cleanly to **more roles and hybrid subscription + local models**:

- **Phase 1 (Immediate POC — All Local):** 3 agent identities (**Chief of Staff**, **Developer**, **Reviewer**) running against **one** local `llama.cpp` server (`Qwen4-35B-A3B Q4_K_M`, `http://127.0.0.1:8080/v1`) with parallel inference slots.
- **Phase 2 (Expansion — Full Org + Hybrid Models):**
  - Add more specialist roles (e.g., Architect, Researcher, Documentation) simply by adding `.md` files under `.opencode/agents/`.
  - Mix **agentic subscriptions** (via OpenCode `/connect`, e.g., GitHub Copilot for Gemini/Claude/GPT or ChatGPT Plus/Pro — no pay-per-token API calls) with **local models** per role (e.g., subscription model as Chief of Staff + local Qwen4 workers).

## Architecture (Hierarchy of Command)

```text
Owner (Austin)
      │
      ▼
Prompter       [primary · draft + session audit · active local model · temp 0.3]
      │ drafts short prompt / audits past runs via bin/session-trace + brain/
      ▼
Chief of Staff  [primary · POC: active local model (default qwen4-35b, temp 0.4) · Phase 2: optional subscription]
  ├── delegates web research ─► Researcher [subagent · read-only · active local model · temp 0.5]
  │                               └── keyless duckduckgo + fetch MCP + webfetch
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

All 5 roles enforce **deny-all-first (`* -> deny`) + explicit whitelists** (with `*.env` and `*.env.*` denied and OpenCode's built-in `general`/`explore` subagents blocked):

| Role | Mode | Temp | Max Out | Responsibility & Boundaries |
| :--- | :--- | :---: | :---: | :--- |
| **Prompter** (`.opencode/agents/prompter.md`) | `primary` | `0.3` | `4096` | **Draft + session trace review.** Whitelist: `read`, `glob`, `grep`, `question`, `shell` on `session-trace` / `bin/session-trace` only, `external_directory` on `*/qwen-team/brain*`, and `edit` on `brain/*.md` only. Never audits code or implements fixes; drafts executive delegation briefs knowing `chief-of-staff` delegates to `reviewer`/`developer`/`researcher`. |
| **Chief of Staff** (`.opencode/agents/chief-of-staff.md`) | `primary` | `0.4` | `4096` | Single owner interface (CEO: **scoping, reasoning, decisions, delegation, and synthesis only** — never audits, reviews code, edits code, or searches/fetches the web). Whitelist: `read`, `glob`, `grep` (light orientation only), `subagent` (`developer`, `reviewer`, `researcher` only — built-in `general`/`explore` blocked), `question`, `edit` on `TASKS.md` only. Denies blocked-capability escalations lacking concrete context. |
| **Developer** (`.opencode/agents/developer.md`) | `subagent` | `0.6` | `8192` | **Autonomous inside scope.** Whitelist: `read`, `glob`, `grep`, `edit`, `shell` (no `subagent`, no web/MCP). Runs on the active local model (default `local/qwen4-35b`) or an optional user-configured OpenAI-compatible API (BYO-API via `harness settings`). Escalates out-of-scope features or blocked capabilities (with concrete context) up to Chief of Staff. |
| **Reviewer** (`.opencode/agents/reviewer.md`) | `subagent` | `0.2` | `4096` | **Fresh read-only reviewer & codebase auditor.** Whitelist: `read`, `glob`, `grep` only (no edits, shell, subagents, web, or MCP). Reports concrete verified findings/defects (`file`, `location`, `consequence`) or `no blocking issue found`. Escalates denied-capability needs up to Chief of Staff with concrete context. |
| **Researcher** (`.opencode/agents/researcher.md`) | `subagent` | `0.5` | `8192` | **Local read-only web/doc researcher.** Whitelist: `read`, `glob`, `grep`, `websearch`, `webfetch`, `duckduckgo_*`, `fetch_*` (no edits, shell, or subagents). Active local model lookup returning concise findings with source URLs. |

## Hardware & Local Parallel Inference

- **Workstation:** RTX 3060 (12 GB VRAM), 16 GB System RAM, Ryzen 7 5800X.
- **Model:** `Qwen4-35B-A3B Q4_K_M` (~10.3 GiB VRAM observed for one server).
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

- **Cross-platform launcher (`bin/harness` / `start-linux.sh` on Linux; `Harness.bat` / `bin/harness.ps1` on Windows; backed by stdlib Python `bin/harness_cli.py` + `bin/harness_setup.py`):** On first run on a fresh machine, automatically launches the setup wizard (outside of agents) to install `OpenCode v2`, `llama.cpp`, and optional `uv`/`uvx`, create OS shortcuts, and download a pre-picked starter Qwen or Gemma GGUF model directly from Hugging Face. Starts the selected local model server if none is running, refuses to reuse port `8080` if a different model is loaded, waits until `127.0.0.1:8080` is ready, dynamically applies the selected local model across all agents in `.opencode/agents/*.md`, launches OpenCode in `--standalone` mode inside your chosen project directory (using a temporary copied config directory with resolved `brain/` paths when working outside Harness), and stops any server it spawned on exit to free GPU VRAM.
  - Interactive menu (auto-runs first-run setup if tools or models are missing): `harness` (or `./start-linux.sh` / `Harness.bat`)
  - Run/re-run environment & starter model installer: `harness setup`
  - Browse & download starter models from Hugging Face: `harness models`
  - Environment & model readiness diagnostics: `harness doctor`
  - Launch directly inside a project directory: `harness --dir <path>` (alias `--project <path>`)
  - 100% local mode (parallel slots, API disabled): `harness [--dir <path>] local`
  - Hybrid BYO-API mode (user-configured OpenAI-compatible API for Developer + local team): `harness [--dir <path>] [--api-model <id>] api`
  - Settings (guided BYO-API setup, API key/Base URL/Model ID, connection test, default local model, projects & models folders — saved atomically with `chmod 600` in `~/.config/opencode/cloud-coder.env`, never inside the repo): `harness settings`
  - Override local model for one run: `harness --local-model <id> [--dir <path>] [local|api]`
- **Beta starter models (direct resumable Hugging Face download via `harness models`):**
  - `gemma-4-e4b` — `Gemma-4-E4B Q6` (`unsloth/gemma-4-E4B-it-GGUF`, ~6.95 GiB, `128K` ctx, ~6.2 GiB VRAM)
  - `qwen3.5-9b` — `Qwen3.5-9B Q4` (`unsloth/Qwen3.5-9B-GGUF`, ~5.56 GiB, `128K` ctx, ~8.2 GiB VRAM)
  - `gemma-4-12b` — `Gemma-4-12B QAT Q4` (`unsloth/gemma-4-12B-it-qat-GGUF`, ~6.26 GiB, `128K` ctx, ~8.4 GiB VRAM)
- **Additional auto-detected local models (shown automatically when already installed locally):**
  - `ministral-3-14b`, `qwen4-35b` (`qwen-server` / `qwen-parallel`), `devstral-small-2-24b`, `qwen3.8-27b-iq3`, `muse-glimmer-1.5-30b`, `qwen3.8-27b-q4`
- **Adding future local models:** Append one entry to `LOCAL_MODELS` in `bin/harness_setup.py`. Harness automatically detects it when installed (and offers Hugging Face download when `starter: True` with `hf_repo`/`hf_file`) and configures every agent in `.opencode/agents/*.md` for it.
- **Session trace & memory (`bin/session-trace`, `brain/`):** Read-only stdlib Python reader over `~/.local/share/opencode/opencode.db` used by `prompter` to audit past prompts, `[THINKING]`, tool calls/errors, and child subagents tagged by `provider/model` (`list` and `show latest` filter to `--dir`/cwd by default; `search` scans all directories by default):
  - List recent sessions (optionally filtered by model): `session-trace list [--dir <path>] [--limit N] [--model <substr>] [--all]`
  - Search sessions across projects by keywords (titles, project names, models, user prompts): `session-trace search <keywords...> [--dir <path>] [--limit N] [--model <substr>] [--all]`
  - Compact parent+child scorecard (duration, tokens, tool counts, errors, thinking lengths, output-limit cutoffs): `session-trace stats <session_id|latest> [--dir <path>]`
  - Inspect full trace: `session-trace show <session_id|latest> [--dir <path>] [--no-children] [--max-tool-chars 300] [--max-thinking-chars 1200] [--full-reads]` (completed `read` bodies and long `[THINKING]` blocks are summarized by default to prevent 32K compaction; `--no-children` prints a child subagent summary table)
  - Durable notes: `brain/index.md`, `brain/gotchas.md`, and `brain/models.md` (observed per-model behavior).
- **Manual two-terminal option (still available):**
  - Terminal 1: `~/.local/bin/qwen-parallel` (2 slots × 32K) or `~/.local/bin/qwen-server` (1 slot × 64K)
  - Terminal 2: `cd "/home/auzzie98/Desktop/projects/Agent Harness/qwen-team" && ~/.opencode/bin/opencode`
