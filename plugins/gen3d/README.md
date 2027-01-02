# 3D Model Generator (`gen3d`)

Harness plugin for generating and finishing game-ready 3D assets from images or text prompts using either:

- **Local open-weight models** (with optional GPU handoff so `llama-server` releases VRAM during generation), via an external HTTP worker (`GEN3D_LOCAL_WORKER_URL`) or a Python venv (`GEN3D_LOCAL_PYTHON`).
- **BYO cloud APIs** (`tripo`, `meshy`, `fal`, `replicate`, or a `custom` HTTPS/loopback endpoint).

Branded, labeled hard-surface props (cans, boxes, bottles, crates, signs) are built procedurally in headless Blender with `create_textured_prop_in_blender`.

Includes headless Blender post-processing to normalize scale, place the mesh base at `Z=0`, decimate triangles, generate LODs (`LOD0`/`LOD1`/`LOD2`), and export for Godot 4, Unity, Unreal, Arma 3, or generic GLB/FBX/OBJ/STL/USD pipelines.

## Requirements

- **Node.js 18+** (zero external npm dependencies; pure ESM).
- Optional: **Blender** for `postprocess_game_asset`, `create_textured_prop_in_blender`, and gated `open_blender_live_view`.
- Optional: **Python + PyTorch/CUDA** isolated runtime installed right inside the plugin (`~/.config/opencode/harness-plugins/gen3d/.runtime/venv`) — no changes to Harness core.

### Dependencies install with the model

**Where generation runs:** with the backend set to `auto` (the default), `gen3d` and `genaudio` can send your prompt or input files to a configured cloud provider when no local model is ready. Set the backend to `local` in the plugin settings to prevent that. Local Only mode also blocks cloud providers unless you set the backend to `byo`. Uninstalling a plugin removes its saved keys but keeps its other settings.

Downloading a 3D or audio model in Harness also installs the runtime that model needs. For models downloaded earlier:

```sh
harness plugins setup-runtime gen3d --downloaded
harness plugins setup-runtime genaudio --downloaded
```

Paths in this README use the Linux layout; on Windows the interpreter is `venv\Scripts\python.exe` instead of `venv/bin/python`.

Each 3D profile has its own environment (`.runtime/venv-<profile>`) because their torch and library versions conflict. TRELLIS uses Python 3.11, which `uv` provides. Expect several GB per profile.

### One-Click Isolated Local Runtime Installer

- **GUI:** **Settings → Plugins → 3D Model Generator → Configure… → Local 3D Python Runtime** → pick a profile → **Install / Repair Local Runtime**
- **CLI:**
  ```sh
  harness plugins setup-runtime gen3d --profile hunyuan3d    # recommended, no nvcc needed
  harness plugins setup-runtime gen3d --profile triposg      # TripoSG, no nvcc needed
  harness plugins setup-runtime gen3d --profile triposr      # fastest / lightest, no nvcc needed
  harness plugins setup-runtime gen3d --profile trellis      # full extensions require CUDA toolkit (nvcc)
  harness plugins setup-runtime gen3d --profile stable-fast  # SF3D + SPAR3D (requires nvcc + gated HF license/HF_TOKEN)
  ```

The installer automatically saves `GEN3D_LOCAL_PYTHON`, and the MCP server also auto-discovers `<GEN3D_RUNTIME_DIR>/venv/bin/python` when `GEN3D_LOCAL_PYTHON` is unset. You can also point `GEN3D_LOCAL_WORKER_URL` at an external local HTTP worker.

## Backends & Settings

| Setting | Default | Description |
| --- | --- | --- |
| `GEN3D_BACKEND` | `auto` | `auto`, `local`, or `byo`. `auto` prefers local and may otherwise send prompts and reference images to a configured BYO provider, except in Harness Local Only mode, where BYO is used only if this setting is explicitly `byo`. |
| `GEN3D_BYO_PROVIDER` | `tripo` | `tripo`, `meshy`, `fal`, `replicate`, or `custom`. |
| `GEN3D_BYO_BASE_URL` | `""` | Base URL for `custom` BYO provider (HTTPS or loopback only). |
| `GEN3D_DEFAULT_MODEL` | `hunyuan3d-2mini-turbo` | Default local model ID. |
| `GEN3D_GPU_HANDOFF` | `true` | Acquire/release GPU via `HARNESS_GPU_CONTROL_URL` during local generation. |
| `GEN3D_BLENDER_LIVE_VIEW` | `false` | Enables experimental interactive Blender GUI preview (extra ~1-2 GiB VRAM). |
| `GEN3D_OPEN_ON_COMPLETE` | `true` | Automatically launches Blender with the generated model after completion (and GPU handoff release) when Live View is off or unavailable. |
| `GEN3D_LOCAL_WORKER_URL` | `""` | Optional external local HTTP worker URL (HTTPS or loopback only). |
| `GEN3D_EXTRA_PATH_ROOTS` | `""` | Extra directories (`:` separated, `;` on Windows) that tool file paths may use besides the project directory. |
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
| `sdxl-turbo` | text-to-image (stage 1 of 2-stage) | 6.46 GiB | ~6-8 GiB | No | No | Stability AI Non-Commercial Research |
| `trellis-image-large` | image-to-3d | 3.07 GiB | ~8-12 GiB | Yes | No | MIT |
| `trellis-text-large` | text-to-3d | 2.13 GiB | ~8-12 GiB | No | No | MIT |
| `hunyuan3d-2-turbo` | image-to-3d | 4.97 GiB | ~10-12 GiB | No | No | Tencent Hunyuan3D Community |
| `triposg` | image-to-3d | 7.40 GiB | ~12-16 GiB | No | No | MIT |
| `sf3d` | image-to-3d | 3.75 GiB | ~6-8 GiB | No | Yes | Stability AI Community |
| `spar3d` | image-to-3d | 6.82 GiB | ~10-12 GiB | No | Yes | Stability AI Community |

## MCP Tools (10)

- `get_3d_capabilities`
- `list_3d_models`
- `start_image_to_3d`
- `start_text_to_3d` (optional `two_stage`, `concept_image_path`)
- `get_job_status` (optional `wait_sec`, 0-30: long-polls and returns as soon as the job finishes; use `15`)
- `cancel_job`
- `postprocess_game_asset` (optional `open_in_blender: true` to open finished export in Blender)
- `open_blender_live_view` (strictly gated on `GEN3D_BLENDER_LIVE_VIEW=true`)
- `open_in_blender` (detached launch with any `.blend`/`.glb`/`.gltf`/`.obj`/`.fbx`/`.stl`; not gated on Live View)
- `create_textured_prop_in_blender` (exact-size, UV-mapped, labeled props)

Blender windows open in Material Preview with smooth shading, and vertex-colored meshes get a material automatically. A file that is already open is not opened a second time (the result has `already_open: true`), so after overwriting it, reopen it in Blender or use a new output path.

## Choosing a Workflow

| Request | Use |
| --- | --- |
| Can, bottle, box, crate, or sign with readable text | `create_textured_prop_in_blender` |
| Characters, foliage, rocks, creatures, furniture, complex weapons | `start_image_to_3d`, or `start_text_to_3d` with `two_stage: true` |

## Labeled Props

```json
{"shape": "cylinder_can", "output_path": "assets/fringles.glb", "brand_text": "FRINGLES", "subtitle_text": "ORIGINAL"}
```

Shapes: `cylinder_can` (default 0.23 m tall, 0.038 m radius), `box_package`, `bottle`, `crate`, `sign_board` (the post's base disk can be deeper than `depth_m`). Pivot is the base center at `Z=0`. The 2048x1024 label is rendered with Pillow from `GEN3D_LOCAL_PYTHON`, the managed runtime venv, or system Python; without Pillow, Blender 3D text is used instead. `label_image_path` supplies your own artwork. Textures are embedded in `.glb` and `.blend`.

## 2-Stage Text-to-3D (`sdxl-turbo`)

Call `start_text_to_3d` with `two_stage: true`: `sdxl-turbo` renders a 2D concept image, which an image-to-3D model (`hunyuan3d-2mini-turbo` or `trellis-image-large`) turns into the mesh. `concept_image_path` supplies an existing reference image instead, skipping concept generation. `sdxl-turbo` must be downloaded unless you supply that image, and its license is non-commercial research.

## Stacks

- **`gen3d`** (`3D Model Generator`): `generator`, `prompter`, `session-trace`
- **`gen3d-game-team`** (`Game 3D Asset Pipeline`): `lead`, `gamedev`, `generator`, `finisher`, `reviewer`, `prompter`, `session-trace`

## Tips

- **Your own reference art:** A clean neutral-background concept image passed to `start_image_to_3d` (`hunyuan3d-2mini-turbo`, `trellis-image-large`, or `triposg`) gives strong silhouette control.
- **VRAM safety:** Keep `GEN3D_GPU_HANDOFF=true` in local mode on GPUs with `<=16 GiB` VRAM, and leave `GEN3D_BLENDER_LIVE_VIEW=false` unless you have headroom or use a BYO API.

## License

MIT — see [LICENSE](LICENSE).
