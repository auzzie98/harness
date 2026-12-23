# Observed Model Behavior

Keyed by exact `provider/model` ID from `bin/session-trace`. Only record behaviors observed in real sessions — never guess.

## `local/qwen4-35b`
- Default local coordinator/worker model (`qwen-server` 1×64K / `qwen-parallel` 2×32K, ~10.3 GiB VRAM on RTX 3060).

## `local/muse-glimmer-1.5-30b`
- Completed the `prompter.md` v1 coordination and read-only `reviewer` pass cleanly with short, direct prompt bullets (~10.6 GiB VRAM + partial RAM offload, ~27s load).

## `tokenlab/DeepSeek-V4.1-Flash`
- Completed the `prompter.md` v1 `developer` buildout cleanly on the first pass, respecting least-privilege permissions and scope boundaries with zero unrequested edits or tests.

## `local/qwen3.8-27b-q4`
- Session `ses_d5c489540ffeDkL1bGzSgIbFyy`: appended `2>&1 | head -50` to `bin/session-trace list` (triggering OpenCode's pipeline permission denial), then second-guessed retrying the bare command and inspected `.opencode/agents/prompter.md` instead. Keep scoped shell instructions explicit about zero pipes/redirects.
