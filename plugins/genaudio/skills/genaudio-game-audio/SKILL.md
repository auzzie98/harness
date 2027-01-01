---
name: plg-genaudio-game-audio
description: Game Audio Finishing.
---

# Game Audio Finishing

Inspect first, choose target_engine and audio_type, set loudness_lufs and sample_rate as needed. Use loop: true with loop_crossfade_sec for loop tails. ffmpeg provides LUFS normalization and compressed formats. Node WAV fallback approximates loudness with RMS and reports that limitation.

- Crisp UI clicks, hover, confirm, cancel, error, chimes and retro effects: `synthesize_ui_sfx` (deterministic; no model needed).
- Organic SFX, foley, impacts and ambience: `start_text_to_sfx`; `audioldm2` is the ungated default, `stable-audio-open-1.0` provides 44.1 kHz stereo.
- Original music, BGM, stingers and loop material: `start_text_to_music` with `stable-audio-open-1.0`, `musicgen-stereo-small`, `musicgen-small`, `audioldm2-music` or `musicgen-medium`.
- Dialogue, NPC barks and narration: `start_text_to_speech`; `kokoro-82m` is fast and CPU-capable, `bark-small` is expressive.

Check `get_audio_capabilities` and `list_audio_models` before generation. Use installed task-compatible models; accept the Stable Audio license and configure `HF_TOKEN` before downloading gated weights. Cloud use requires configured BYO settings. Never request or reveal API keys or GPU control tokens.

Start jobs with an explicit output path and format. Always pass **`wait_sec: 15`** to `get_job_status`; never use tight polling loops. Report terminal status, output path, model/provider, warnings and missing-package install hints. Cancel through `cancel_job`; GPU release completes before terminal status.

Use `postprocess_game_audio` for loudness, sample rate, loop crossfades, fades and engine formats. Inspect outputs with `inspect_audio_asset`. Listen when available; measured levels alone do not establish perceptual quality. Godot 4 uses 44.1 kHz OGG for music/loops and WAV for short effects; Unity uses 44.1 kHz WAV, Unreal uses 48 kHz WAV. Preserve source files and write separate finished exports.
