# Work Queue — Multi-Agent Hierarchy (OpenCode)

**Workspace:** `/home/auzzie98/Desktop/projects/Agent Harness/qwen-team/`  
**Current Phase:** Phase 1 — All-local 3-agent parallel-slot POC (**Chief of Staff**, **Developer**, **Reviewer**) on one `llama.cpp` server.

Check off only observed results. Keep this list short and strictly scoped.

## Phase 1 — All-Local 3-Agent POC

- [x] **1. Inspect local environment (read-only).** Check installed `opencode --version` (confirm v1 vs. v2 schema), read `~/.local/bin/qwen-server` for its exact current flags, and confirm the live model ID at `http://127.0.0.1:8080/v1/models` (`qwen4-35b`). *(Observed: `opencode v2.6.7`, `qwen-server` flags verified, and live `/v1/models` confirmed `id: "qwen4-35b"` with `n_ctx: 32768` per slot.)*
- [x] **2. Add parallel launcher profile (`qwen-parallel`).** Keep `~/.local/bin/qwen-server` untouched. Create an alternative launcher using `--ctx-size 65536 --parallel 2 --flash-attn on --cache-type-k q8_0 --cache-type-v q8_0 --fit on --fit-target 1024` on `http://127.0.0.1:8080/v1` (never run two servers at once). Confirm VRAM stays cleanly under 12 GB on the RTX 3060 (optionally test `--parallel 3` if headroom allows). *(Observed: `~/.local/bin/qwen-parallel` running cleanly with 2 slots × 32,768 context at `10,354 MiB / 12,288 MiB` VRAM on RTX 3060 — ~1.9 GiB headroom; `qwen-server` untouched.)*
- [x] **3. Create project-local OpenCode config (`opencode.jsonc`).** Point OpenCode strictly to `http://127.0.0.1:8080/v1` (`qwen4-35b`) using the installed OpenCode version's exact schema. All local, no cloud fallback, no global config changes.
- [x] **4. Create & verify the 3 agent definitions in `.opencode/agents/`.**
  - `chief-of-staff.md` (`mode: primary`, `qwen4-35b`, `temp: 0.4`, delegates scoped tasks, owns out-of-scope escalations).
  - `developer.md` (`mode: subagent`, `qwen4-35b`, `temp: 0.6`, autonomous inside scope, escalates up *only* for out-of-scope features, cannot spawn subagents, NO TESTS).
  - `reviewer.md` (`mode: subagent`, `qwen4-35b`, `temp: 0.2`, verify/fix runtime permissions denying edit, shell, and subagent delegation for the installed OpenCode version).
- [x] **5. Run one live 3-agent POC check.** With `qwen-parallel` running, launch OpenCode as Chief of Staff and delegate one real scoped edit to Developer: add the verified VS Code terminal launch commands (`qwen-parallel` + OpenCode) to `PROJECT.md`. Have Reviewer inspect the diff read-only and report back. One focused correction if Reviewer finds a concrete defect. *(Observed: Developer replaced the `## Launch & Usage` placeholder with both verified launch commands; Reviewer (fresh read-only session) reported `no blocking issue found` — no correction needed.)*

## Phase 2 — After POC Works (Not Active Yet)

- [ ] **Expand roles** as needed (e.g., Architect, Researcher) by adding `.md` files to `.opencode/agents/`.
- [ ] **Optional hybrid subscription routing:** Connect an agentic subscription in OpenCode (`/connect`, e.g., GitHub Copilot or ChatGPT Plus/Pro) and update `model:` on Chief of Staff (and/or Reviewer) while keeping local `qwen4-35b` on workers.

## Scope Limits

- **Zero custom executable code:** Native OpenCode config, Markdown agents, and `llama.cpp`'s `--parallel` flag only. No external frameworks, wrappers, schedulers, dashboards, or databases.
- **NO TESTS:** Do not write or run test suites, harnesses, or benchmarks. The live check in Step 5 is the only verification needed.
- **Git hygiene:** Protect unrelated edits; no commits or pushes unless requested.
