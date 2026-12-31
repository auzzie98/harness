# 3D Model Generator (`gen3d`)

Harness plugin for generating and finishing game-ready 3D assets from images or text prompts using either:

- **Local open-weight models** (with optional GPU handoff so `llama-server` releases VRAM during generation), via an external HTTP worker (`GEN3D_LOCAL_WORKER_URL`) or a Python venv (`GEN3D_LOCAL_PYTHON`).
- **BYO cloud APIs** (`tripo`, `meshy`, `fal`, `replicate`, or a `custom` HTTPS/loopback endpoint).

Includes headless Blender post-processing to normalize scale, place the mesh base at `Z=0`, decimate triangles, generate LODs (`LOD0`/`LOD1`/`LOD2`), and export for Godot 4, Unity, Unreal, Arma 3, or generic GLB/FBX/OBJ/STL/USD pipelines.

## Requirements

- **Node.js 18+** (zero external npm dependencies; pure ESM).
- Optional: **Blender** for `postprocess_game_asset` and gated `open_blender_live_view`.
- Optional: **Python + PyTorch/CUDA** isolated runtime installed right inside the plugin (`~/.config/opencode/harness-plugins/gen3d/.runtime/venv`) — no changes to Harness core.

### One-Click Isolated Local Runtime Installer

- **GUI:** **Settings → Plugins → 3D Model Generator → Configure… → Local 3D Python Runtime** → pick a profile → **Install / Repair Local Runtime**
- **CLI:**
  ```sh
  harness plugins setup-runtime gen3d --profile hunyuan3d   # recommended, no nvcc needed
  harness plugins setup-runtime gen3d --profile triposr     # fastest / lightest, no nvcc needed
  harness plugins setup-runtime gen3d --profile trellis     # full extensions require CUDA toolkit (nvcc)
  ```

The installer automatically saves `GEN3D_LOCAL_PYTHON`, and the MCP server also auto-discovers `<GEN3D_RUNTIME_DIR>/venv/bin/python` when `GEN3D_LOCAL_PYTHON` is unset. You can also point `GEN3D_LOCAL_WORKER_URL` at an external local HTTP worker.

## Backends & Settings

| Setting | Default | Description |
| --- | --- | --- |
| `GEN3D_BACKEND` | `auto` | `auto`, `local`, or `byo`. |
| `GEN3D_BYO_PROVIDER` | `tripo` | `tripo`, `meshy`, `fal`, `replicate`, or `custom`. |
| `GEN3D_BYO_BASE_URL` | `""` | Base URL for `custom` BYO provider (HTTPS or loopback only). |
| `GEN3D_DEFAULT_MODEL` | `hunyuan3d-2mini-turbo` | Default local model ID. |
| `GEN3D_GPU_HANDOFF` | `true` | Acquire/release GPU via `HARNESS_GPU_CONTROL_URL` during local generation. |
| `GEN3D_BLENDER_LIVE_VIEW` | `false` | Enables experimental interactive Blender GUI preview (extra ~1-2 GiB VRAM). |
| `GEN3D_OPEN_ON_COMPLETE` | `true` | Automatically launches Blender with the generated model after completion (and GPU handoff release) when Live View is off or unavailable. |
| `GEN3D_LOCAL_WORKER_URL` | `""` | Optional external local HTTP worker URL (HTTPS or loopback only). |
| `GEN3D_LOCAL_PYTHON` | `""` | Optional Python executable inside a venv with PyTorch/CUDA and 3D model libs. |

## Optional Secrets

- `TRIPO_API_KEY`
- `MESHY_API_KEY`
- `FAL_KEY`
- `REPLICATE_API_TOKEN`
- `GEN3D_CUSTOM_API_KEY`

API keys and `HARNESS_GPU_CONTROL_TOKEN` are never logged or returned by MCP tools.

## Included Local Model Manifest (Pool: `3d-gen`)

| Model ID | Task | Size | VRAM Hint | Starter | Gated | License |
| --- | --- | --- | --- | --- | --- | --- |
| `triposr` | image-to-3d | 1.56 GiB | ~4-6 GiB | Yes | No | MIT |
| `hunyuan3d-2mini-turbo` | image-to-3d | 3.94 GiB | ~6-8 GiB | Yes | No | Tencent Hunyuan3D Community |
| `trellis-image-large` | image-to-3d | 3.07 GiB | ~8-12 GiB | Yes | No | MIT |
| `trellis-text-large` | text-to-3d | 2.13 GiB | ~8-12 GiB | No | No | MIT |
| `hunyuan3d-2-turbo` | image-to-3d | 4.97 GiB | ~10-12 GiB | No | No | Tencent Hunyuan3D Community |
| `triposg` | image-to-3d | 7.40 GiB | ~12-16 GiB | No | No | MIT |
| `sf3d` | image-to-3d | 3.75 GiB | ~6-8 GiB | No | Yes | Stability AI Community |
| `spar3d` | image-to-3d | 6.82 GiB | ~10-12 GiB | No | Yes | Stability AI Community |

## MCP Tools

- `get_3d_capabilities`
- `list_3d_models`
- `start_image_to_3d`
- `start_text_to_3d`
- `get_job_status`
- `cancel_job`
- `postprocess_game_asset` (optional `open_in_blender: true` to open finished export in Blender)
- `open_blender_live_view` (strictly gated on `GEN3D_BLENDER_LIVE_VIEW=true`)
- `open_in_blender` (detached launch with any `.blend`/`.glb`/`.gltf`/`.obj`/`.fbx`/`.stl`; not gated on Live View)

## Stacks

- **`gen3d`** (`3D Model Generator`): `generator`, `prompter`, `session-trace`
- **`gen3d-game-team`** (`Game 3D Asset Pipeline`): `lead`, `gamedev`, `generator`, `finisher`, `reviewer`, `prompter`, `session-trace`

## Tips

- **2-stage text-to-3D:** For higher quality and stronger silhouette control, generate a clean neutral-background concept image first, then feed it into an image-to-3D model (`hunyuan3d-2mini-turbo`, `trellis-image-large`, or `triposg`).
- **VRAM safety:** Keep `GEN3D_GPU_HANDOFF=true` in local mode on GPUs with `<=16 GiB` VRAM, and leave `GEN3D_BLENDER_LIVE_VIEW=false` unless you have headroom or use a BYO API.

## License

MIT — see [LICENSE](LICENSE).
