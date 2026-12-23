# Repo & Tool Gotchas

Verified lessons from this workspace (only add facts observed in sessions or direct inspection).

- **`bin/harness` auto-discovers agents:** Any `.md` file added under `.opencode/agents/` is picked up automatically for the selected local model in both `local` and `api` modes — no edit to `bin/harness` needed.
- **One `llama-server` at a time:** On the RTX 3060 (12 GB VRAM), never run two concurrent `llama-server` processes. Use parallel slots via `bin/llama-serve` or `qwen-parallel`.
- **`reviewer` has no `shell` tool:** It verifies changes with `read`, `glob`, and `grep` only (cannot run `git diff`). That is expected — inspect `git diff` externally before committing.
- **Desktop entry quoting:** `GLib.KeyFile` rejects `\"` in `.desktop` `Exec=` lines. Pass simple flags (like `--pause-on-error`) to the launcher script instead of nested shell quoting.
- **Env file protection:** `*.env` and `*.env.*` are denied across all agents; only `*.env.example` is readable.
