# Repo & Tool Gotchas

Verified lessons from this workspace (only add facts observed in sessions or direct inspection).

- **`bin/harness` auto-discovers agents:** Any `.md` file added under `.opencode/agents/` is picked up automatically for the selected local model in both `local` and `api` modes — no edit to `bin/harness` needed.
- **One `llama-server` at a time:** On the RTX 3060 (12 GB VRAM), never run two concurrent `llama-server` processes. Use parallel slots via `bin/llama-serve` or `qwen-parallel`.
- **`reviewer` has no `shell` tool:** It verifies changes with `read`, `glob`, and `grep` only (cannot run `git diff`). That is expected — inspect `git diff` externally before committing.
- **Desktop entry quoting:** `GLib.KeyFile` rejects `\"` in `.desktop` `Exec=` lines. Pass simple flags (like `--pause-on-error`) to the launcher script instead of nested shell quoting.
- **Env file protection:** `*.env` and `*.env.*` are denied across all agents; only `*.env.example` is readable.
- **Shell pipelines & scoped permissions:** OpenCode v2.6.7 parses every command in a pipeline or chain (`|`, `&&`, `;`) separately against `permissions`. Piping a whitelisted command (e.g., `bin/session-trace list 2>&1 | head -50`) triggers `Permission denied: shell` because `head` is denied. Call scoped scripts bare and use their own flags (`--limit`, `--max-tool-chars`).
- **Fresh `chief-of-staff` session on handoff:** Always paste `prompter`'s drafted prompt into a new `chief-of-staff` session. Switching primary agents mid-session after a long `prompter` thread carries compacted context and can cause `chief-of-staff` to skip tools and subagents.
- **External project `brain/` path:** When launched in an external project, `bin/harness_cli.py` dynamically rewrites `brain/index.md`, `brain/models.md`, and `brain/gotchas.md` in the temporary runtime copy of `prompter.md` to the resolved Harness workspace `brain/` path (and adds it to `external_directory`).
- **Never combine `--n-gpu-layers` with `--fit on` in `llama-server`:** Passing an explicit `--n-gpu-layers` (e.g. `999`) causes `llama.cpp`'s `common_fit_params` to abort immediately (`n_gpu_layers already set by user, abort`), leading to CUDA OOM when weights + full KV cache exceed VRAM. Use `--fit on --fit-target <MiB>` alone for auto-fit, or `--n-gpu-layers <N> --fit off` for exact splits.
