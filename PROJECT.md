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
  ├── delegates scoped task ──► Developer  [subagent · active local model or TokenLab API · temp 0.6]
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
| **Prompter** (`.opencode/agents/prompter.md`) | `primary` | `0.3` | `4096` | **Draft + session audit/reflect.** Whitelist: `read`, `glob`, `grep`, `question`, `shell` on `bin/session-trace` only, and `edit` on `brain/*.md` only (no code edits, arbitrary shell, subagents, web, or MCP). Reads repo + `brain/` notes before drafting short prompts, and audits `opencode.db` traces by `provider/model`. |
| **Chief of Staff** (`.opencode/agents/chief-of-staff.md`) | `primary` | `0.4` | `4096` | Single owner interface. Whitelist: `read`, `glob`, `grep`, `subagent` (`developer`, `reviewer`, `researcher` only — built-in `general`/`explore` blocked), `question`, `edit` on `TASKS.md` only. Audits permissions when adding new agents/tools and resolves blocked-capability escalations. |
| **Developer** (`.opencode/agents/developer.md`) | `subagent` | `0.6` | `8192` | **Autonomous inside scope.** Whitelist: `read`, `glob`, `grep`, `edit`, `shell` (no `subagent`, no web/MCP). Runs on the active local model (default `local/qwen4-35b`) or TokenLab API (`DeepSeek-V4.1-Flash` / `Gemma-4-31B-IT`). Escalates out-of-scope features or blocked capabilities up to Chief of Staff. |
| **Reviewer** (`.opencode/agents/reviewer.md`) | `subagent` | `0.2` | `4096` | **Fresh read-only session.** Whitelist: `read`, `glob`, `grep` only (no edits, shell, subagents, web, or MCP). Reports concrete defects (`file`, `location`, `consequence`) or `no blocking issue found`. Escalates denied-capability needs up to Chief of Staff. |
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

- **Workspace:** `/home/auzzie98/Desktop/projects/Agent Harness/qwen-team/`
- **Single-command launcher (`harness`, symlinked from `bin/harness`; `qwen-harness` kept as a compatibility symlink):** Starts the selected local model server if none is running, refuses to reuse port `8080` if a different model is loaded, waits until `127.0.0.1:8080` is ready, dynamically applies the selected local model across all agents in `.opencode/agents/*.md`, launches OpenCode in `--standalone` mode inside your chosen project directory (loading Harness's agents, `opencode.jsonc`, `AGENTS.md`, and `~/.config/opencode/` preferences via a temporary config directory when working outside `qwen-team`), and stops any server it spawned on exit to free GPU VRAM.
  - Interactive three-step menu (pick project → pick local model → pick Local / DeepSeek / Gemma harness): `harness`
  - Launch directly inside a project directory (skips the project menu in interactive mode): `harness --dir <path>` (alias `--project <path>`)
  - 100% local mode (parallel slots, API disabled): `harness [--dir <path>] local`
  - API coder mode (`DeepSeek-V4.1-Flash` + local team): `harness [--dir <path>] api`
  - API coder mode (`Gemma-4-31B-IT` + local team): `harness [--dir <path>] gemma`
  - Settings (API key, Base URL, default local model, projects folder — saved atomically with `chmod 600` in `~/.config/opencode/cloud-coder.env`): `harness settings`
  - Override local model for one run: `harness --local-model <id> [--dir <path>] [local|api|gemma]`
- **Installed local models (managed models run via `bin/llama-serve` with `--kv-unified --slot-prompt-similarity 0.5` and per-family sampling flags; `qwen4-35b` keeps `qwen-server` / `qwen-parallel`):**
  - `gemma-4-e4b` — `Gemma-4-E4B Q6` (6.95 GiB, `128K` ctx, ~6.2 GiB VRAM, ~11s load; `--top-p 0.95 --top-k 64 --min-p 0.0`)
  - `qwen3.5-9b` — `Qwen3.5-9B Q4` (5.56 GiB, `128K` ctx, ~8.2 GiB VRAM, ~8s load; `--top-p 0.95 --top-k 20 --min-p 0.0 --repeat-penalty 1.0`)
  - `gemma-4-12b` — `Gemma-4-12B QAT Q4` (6.26 GiB, `128K` ctx, ~8.4 GiB VRAM, ~9s load; `--top-p 0.95 --top-k 64 --min-p 0.0`)
  - `ministral-3-14b` — `Ministral-3-14B Q4` (7.79 GiB, `64K` ctx, ~10.4 GiB VRAM, ~5s load; `--top-p 0.95 --min-p 0.01 --repeat-penalty 1.0`; capped at 64K to avoid RAM spill)
  - `qwen4-35b` — `Qwen4-35B-A3B Q4_K_M` (default; `qwen-server` / `qwen-parallel`, `64K` ctx, ~10.3 GiB VRAM)
  - `devstral-small-2-24b` — `Devstral-Small-2-24B IQ3` (8.76 GiB, `64K` ctx, ~10.6 GiB VRAM, ~14s load; `--top-p 0.95 --min-p 0.01 --repeat-penalty 1.0`)
  - `qwen3.8-27b-iq3` — `Qwen3.8-27B IQ3_XXS` (10.18 GiB, `64K` ctx, ~10.6 GiB VRAM, ~18s load; `--top-p 0.95 --top-k 20 --min-p 0.0 --repeat-penalty 1.0`)
  - `muse-glimmer-1.5-30b` — `Muse-Glimmer-1.5-30B Q4` (14.61 GiB, `64K` ctx, ~10.5 GiB VRAM + partial RAM offload, ~27s load; `--reasoning-effort high`)
  - `qwen3.8-27b-q4` — `Qwen3.8-27B Q4_K_M` (15.43 GiB, `64K` ctx, ~10.6 GiB VRAM + partial RAM offload, ~26s load; `--top-p 0.95 --top-k 20 --min-p 0.0 --repeat-penalty 1.0`)
- **Adding future local models:** Append one `id|label|single_launcher|parallel_launcher|single_ctx|parallel_ctx|speed|reasoning|orch|review|extra_flags` entry to `LOCAL_MODELS` at the top of `bin/harness` (either launcher scripts or `.gguf` paths, which automatically use `bin/llama-serve`). Harness automatically displays it in the menu table and configures every agent in `.opencode/agents/*.md` for it.
- **Session trace & memory (`bin/session-trace`, `brain/`):** Read-only stdlib Python reader over `~/.local/share/opencode/opencode.db` used by `prompter` to audit past prompts, `[THINKING]`, tool calls/errors, and child subagents tagged by `provider/model` (filters to the active project directory by default via `--dir`):
  - List recent sessions (optionally filtered by model): `session-trace list [--dir <path>] [--limit N] [--model <substr>] [--all]`
  - Inspect full trace: `session-trace show <session_id|latest> [--dir <path>] [--no-children] [--max-tool-chars 300] [--full-reads]` (completed `read` bodies are summarized by default to prevent 32K compaction)
  - Durable notes: `brain/index.md`, `brain/gotchas.md`, and `brain/models.md` (observed per-model behavior).
- **Manual two-terminal option (still available):**
  - Terminal 1: `~/.local/bin/qwen-parallel` (2 slots × 32K) or `~/.local/bin/qwen-server` (1 slot × 64K)
  - Terminal 2: `cd "/home/auzzie98/Desktop/projects/Agent Harness/qwen-team" && ~/.opencode/bin/opencode`
