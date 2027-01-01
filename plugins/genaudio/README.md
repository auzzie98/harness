# Audio Generator (`genaudio`)

Generate and finish game audio with local open-weight models, Harness GPU handoff, or five BYO providers. Stable Audio Open 1.0 is built in for 44.1 kHz stereo SFX/music; AudioLDM2 is the ungated default. Procedural UI synthesis needs no ML runtime or GPU.

## Requirements and setup

Node.js 18+; the MCP server has zero external npm dependencies. Python ML dependencies live in an isolated plugin runtime venv. Optional ffmpeg/ffprobe enable compressed formats, exact engine conversions and LUFS normalization. WAV inspection and PCM16 processing work without them.

```sh
harness plugins setup-runtime genaudio --profile core
harness plugins setup-runtime genaudio --profile stable-audio
harness plugins setup-runtime genaudio --profile kokoro
harness plugins setup-runtime genaudio --profile stable-audio-3
harness plugins setup-runtime genaudio --profile all
```

The GUI exposes the same profiles under Plugins → Audio Generator → Configure → Local Audio Python Runtime. Core installs MusicGen, AudioLDM2 and Bark support without nvcc. The installer supports `--device auto|cuda|cpu` and `--dry-run`, records runtime-info.json and saves `GENAUDIO_LOCAL_PYTHON`. The server also discovers `<GENAUDIO_RUNTIME_DIR>/venv/bin/python` (Windows: `Scripts/python.exe`). CPU inference is supported but diffusion models may be slow. Kokoro language support may need espeak-ng and first-use language resources.

Accept the Stable Audio Open license on Hugging Face and supply **HF_TOKEN** through the normal Harness model downloader before downloading its gated repository. Weights belong in `<HARNESS_MODELS_DIR>/plugins/audio-gen/<model-id>/`. Workers load installed weights locally; the runtime installer does not download weights. Review each model license before commercial use.

`stable-audio-3` installs into its own `venv-sa3` (torch 2.7.1, transformers 5), so `all` does not include it. Accept the terms for `stabilityai/stable-audio-3-small-sfx` on Hugging Face before downloading. It makes 44.1 kHz stereo up to 120 s, and ignores `negative_prompt` at its fixed guidance of 1.

## Local models

| Model | Task | GiB | VRAM | License | Gated |
| --- | --- | --- | --- | --- | --- |
| `stable-audio-open-1.0` | text-to-audio | 4.95 | ~8-12 GiB VRAM | Stability AI Community | Yes |
| `stable-audio-3-small-sfx` | text-to-sfx | 3.25 | ~2-4 GiB VRAM (CPU OK) | Stability AI Community + Gemma Terms | Yes |
| `audioldm2` | text-to-sfx | 4.17 | ~6-8 GiB VRAM | CC-BY-NC-SA-4.0 | No |
| `musicgen-stereo-small` | text-to-music | 1.14 | ~4-6 GiB VRAM | CC-BY-NC-4.0 | No |
| `kokoro-82m` | text-to-speech | 0.31 | ~1-2 GiB VRAM (CPU OK) | Apache-2.0 | No |
| `musicgen-small` | text-to-music | 2.21 | ~4-6 GiB VRAM | CC-BY-NC-4.0 | No |
| `bark-small` | text-to-speech | 1.57 | ~4-6 GiB VRAM | MIT | No |
| `audioldm2-music` | text-to-music | 4.17 | ~6-8 GiB VRAM | CC-BY-NC-SA-4.0 | No |
| `musicgen-medium` | text-to-music | 7.49 | ~10-12 GiB VRAM | CC-BY-NC-4.0 | No |

## Settings and providers

- `GENAUDIO_BACKEND`: default `auto`. 
- `GENAUDIO_BYO_PROVIDER`: default `elevenlabs`. 
- `GENAUDIO_BYO_BASE_URL`: default ``. 
- `GENAUDIO_DEFAULT_MODEL`: default `audioldm2`. 
- `GENAUDIO_DEFAULT_FORMAT`: default `wav`. 
- `GENAUDIO_GPU_HANDOFF`: default `true`. 
- `GENAUDIO_AUTO_PLAY`: default `false`. Play finished audio with the system audio player when enabled.
- `GENAUDIO_LOCAL_WORKER_URL`: default ``. 
- `GENAUDIO_LOCAL_PYTHON`: default ``. 

`GENAUDIO_DEFAULT_MODEL` lists Stable Audio first, one click away; its default remains `audioldm2`. When the default does not fit the requested task, selection prefers installed compatible weights, then a compatible starter. `text-to-audio` matches SFX and music. Auto prefers ready local execution, otherwise the configured available BYO provider. Explicit local never falls back to cloud.

| Provider | Secret | Supported routes |
| --- | --- | --- |
| ElevenLabs | ELEVENLABS_API_KEY | SFX, speech; default voice JBFqnCBsd6RMkjVDRZzb |
| fal | FAL_KEY | Stable Audio for SFX/music; Kokoro for speech |
| Replicate | REPLICATE_API_TOKEN | meta/musicgen or suno-ai/bark; provider_model accepts owner/model |
| OpenAI | OPENAI_API_KEY | Speech only, gpt-4o-mini-tts, voice alloy |
| custom | GENAUDIO_CUSTOM_API_KEY (optional) | POST GENAUDIO_BYO_BASE_URL/generate |

Custom/local HTTP endpoints must use HTTPS or loopback HTTP without embedded credentials. Custom responses support binary audio, b64_audio/b64_wav, audio_url/output_url/download_url or status_url/job_id polling. External local workers receive the generation request at `/generate`; they should return the same response contract. Polls and downloads are validated; redirects are rejected. Provider audio is converted to the requested format with ffmpeg, with WAV-only fallback when compatible. Availability reports never include API keys.

GPU handoff uses Harness control to pause and restore the resident LLM. Disabling it can cause CUDA OOM on GPUs with <=16 GiB. Local jobs are serialized; cancellation stops the worker and waits for cleanup. Control tokens are never exposed. Auto-play is off by default; enabled playback launches an available system player without blocking jobs.

## MCP tools (10)

- `get_audio_capabilities`
- `list_audio_models`
- `start_text_to_sfx`
- `start_text_to_music`
- `start_text_to_speech`
- `get_job_status`
- `cancel_job`
- `inspect_audio_asset`
- `postprocess_game_audio`
- `synthesize_ui_sfx`

Jobs progress through queued → acquiring_gpu → running → releasing_gpu → succeeded/failed/cancelled (BYO skips GPU phases). Always long-poll `get_job_status` with `wait_sec: 15`. Queued jobs can be cancelled. Timeout and shutdown abort jobs and release GPU ownership in finally blocks. Job state lives in memory for the current MCP session.

## Routing and finishing

- Crisp UI clicks, hover, confirm, cancel, error, chimes and retro effects: `synthesize_ui_sfx` (deterministic; no model needed).
- Organic SFX, foley, impacts and ambience: `start_text_to_sfx`; `audioldm2` is the ungated default, `stable-audio-open-1.0` provides 44.1 kHz stereo.
- Original music, BGM, stingers and loop material: `start_text_to_music` with `stable-audio-open-1.0`, `musicgen-stereo-small`, `musicgen-small`, `audioldm2-music` or `musicgen-medium`.
- Dialogue, NPC barks and narration: `start_text_to_speech`; `kokoro-82m` is fast and CPU-capable, `bark-small` is expressive.

```json
{"preset":"confirm","seed":42,"output_path":"audio/confirm.wav"}
```

The synth presets are click, hover, confirm, cancel, error, chime, powerup, laser, hit and coin. They use deterministic oscillators/noise, pitch sweeps, ADSR envelopes, harmonics and soft clipping. Optional duration_sec, sample_rate and gain_db control the output.

```json
{"input_path":"audio/raw.wav","target_engine":"godot4","audio_type":"music","loop":true,"loop_crossfade_sec":0.1,"loudness_lufs":-18,"output_path":"audio/bgm.ogg"}
```

Post-processing supports trim_silence, max_duration_sec, fade_in_sec, fade_out_sec, loudness_lufs, sample_rate, channels and wav/ogg/mp3/flac. It returns before/after measurements, warnings and processor (`ffmpeg` or `node-wav`). The WAV fallback reads PCM16/24/32 and float32, outputs PCM16, and approximates loudness through RMS; ffmpeg provides integrated LUFS normalization. Silence levels are reported as null dBFS. Listen to loop seams and output quality before shipping.

## Stacks and agents

- `genaudio`: Audio Generator + Audio Prompter + session-trace, one local slot.
- `genaudio-game-team`: Audio Pipeline Lead + Audio Game Dev + Audio Generator + Audio Finisher + stock reviewer + Audio Prompter + session-trace, one local slot.

The lead coordinates specs and declared specialists. Generator has read access plus audio MCP tools; finisher has scoped edits plus audio tools. Game dev handles integration. Prompter prepares descriptions. Harness generates deny-by-default permissions, including environment-file denials; no agent receives unrestricted shell access.

## Troubleshooting

Missing packages return missing_packages and install_hint: install/repair the appropriate profile. Download incomplete weights from Harness's Audio Generation pool. Gated failures require HF license acceptance and token access. Non-WAV formats without ffmpeg return an actionable error. No sound player or display does not fail successful jobs. No automated model download, API call or audio generation occurs at startup.

API references: [Diffusers Stable Audio](https://huggingface.co/docs/diffusers/api/pipelines/stable_audio), [Kokoro implementation](https://github.com/hexgrad/kokoro), [fal Kokoro API](https://fal.ai/models/fal-ai/kokoro/american-english/api).
