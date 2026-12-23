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
- Hardware audit (`bin/llama-serve`, `--kv-unified`): `64K` total ctx, ~10,845 MiB VRAM + partial RAM offload, ~26.1s load.

## `local/qwen3.8-27b-iq3`
- Session `ses_d5c412699ffeJ39QgLc9GCMdY7`: called `bin/session-trace` cleanly, but a 53 KB raw trace triggered compaction on a 32K local slot after ~4 min thinking. Fixed via tighter `bin/session-trace` defaults and `--kv-unified`.
- Hardware audit (`bin/llama-serve`, `--kv-unified`): `64K` total ctx, ~10,887 MiB VRAM, ~18.0s load.

## `local/gemma-4-e4b`
- Hardware audit (`bin/llama-serve`, `--kv-unified`): `128K` total ctx cleanly in GPU VRAM (~6,339 MiB VRAM, ~11.2s load).

## `local/qwen3.5-9b`
- Hardware audit (`bin/llama-serve`, `--kv-unified`): `128K` total ctx cleanly in GPU VRAM (~8,381 MiB VRAM, ~8.2s load).
- Session `ses_d5bcf704cffevKf7TM5pCup8wE` (`pip`): drifted out of `prompter` role (30+ reads/greps totaling ~225K input tokens, triggered compaction, re-read files, dropped earlier prompt requirements), hallucinated dead imports (`closing`/`uuid4` in `pip/core/memory/store.py` are used on lines 130 and 206), and missed `TurnFacts` assembly in `cognition.py`. When switched to `chief-of-staff` in the same polluted session, it ran 0 tool calls and 0 subagents. Better suited for fast, narrow tasks than multi-file orchestration or prompt drafting.

## `local/gemma-4-12b`
- Hardware audit (`bin/llama-serve`, `--kv-unified`): `128K` total ctx cleanly in GPU VRAM (~8,601 MiB VRAM, ~9.0s load).

## `local/ministral-3-14b`
- Hardware audit (`bin/llama-serve`, `--kv-unified`): capped at `64K` total ctx (~10,691 MiB VRAM, ~3.5 GiB RAM, ~5.0s load). Raising to `96K`/`128K` pushed RAM to ~5.4–7.4 GiB and slowed load to ~9–16s.

## `local/devstral-small-2-24b`
- Hardware audit (`bin/llama-serve`, `--kv-unified`): `64K` total ctx, ~10,867 MiB VRAM, ~14.2s load.
