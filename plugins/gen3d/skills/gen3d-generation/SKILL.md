---
name: plg-gen3d-generation
description: Run local open-weight or BYO API 3D generation jobs, manage GPU handoff, pick models, and recover cleanly from missing deps or errors.
---

# 3D Model Generation Playbook

## 0. Route the Request

**Smart routing (decide before generating):**
- Branded or labeled hard-surface props with readable text (`can`, `bottle`, `box`, `crate`, `sign`) → **`create_textured_prop_in_blender`** (exact dimensions, real UVs, crisp embedded label; AI 3D cannot render legible text).
- Organic, sculptural, or complex shapes (characters, foliage, rocks, creatures, furniture, complex weapons) → **`start_image_to_3d`**, or 2-stage **`start_text_to_3d`** with `two_stage: true` (`sdxl-turbo` concept image, then `hunyuan3d-2mini-turbo` / `trellis-image-large`), or direct `trellis-text-large`.

### Labeled props: `create_textured_prop_in_blender`

Required: `shape` (`cylinder_can`, `box_package`, `bottle`, `crate`, `sign_board`) and `output_path` (`.glb`, `.gltf`, `.fbx`, `.obj`, `.blend`). Optional: `brand_text`, `subtitle_text`, `primary_color`, `accent_color`, `text_color`, `label_image_path`, `height_m`, `radius_m` (can/bottle), `width_m`/`depth_m` (box/crate/sign), `target_engine`, `open_in_blender`. It runs synchronously (no `job_id`) and needs no GPU handoff. Check `label_source` and `warnings`: `blender_text` means no Python with Pillow was found.

## 1. Preflight Always

Before starting any generation job:
1. Call `get_3d_capabilities` to inspect:
   - `configured_backend` (`auto`, `local`, or `byo`)
   - `byo.providers` (boolean availability only — never inspect or ask for raw secrets)
   - `local` readiness (`ready_via_worker`, `ready_via_python`, `models_root`)
   - `gpu_handoff` status and `warnings`
   - `blender` availability, `live_view_enabled`, and `auto_open_in_blender`
2. Call `list_3d_models` (optionally filtered by `task` or `installed_only`) to confirm which local weights are installed.

## 2. Picking the Right Model / Backend

| Model ID | Task | Size | VRAM Hint | Best For |
| --- | --- | --- | --- | --- |
| `triposr` | `image-to-3d` | 1.56 GiB | ~4-6 GiB | Fastest blockouts, low-VRAM GPUs, background props |
| `hunyuan3d-2mini-turbo` | `image-to-3d` | 3.94 GiB | ~6-8 GiB | Default balance of speed, mesh quality, and VRAM |
| `sdxl-turbo` | `text-to-image` | 6.46 GiB | ~6-8 GiB | Stage 1 of 2-stage text-to-3D (non-commercial research license) |
| `trellis-image-large` | `image-to-3d` | 3.07 GiB | ~8-12 GiB | High-detail hero props and rich geometry |
| `trellis-text-large` | `text-to-3d` | 2.13 GiB | ~8-12 GiB | Direct local text-to-3D when no reference image exists |
| `hunyuan3d-2-turbo` | `image-to-3d` | 4.97 GiB | ~10-12 GiB | Full Hunyuan3D 2 Turbo shape quality |
| `triposg` | `image-to-3d` | 7.40 GiB | ~12-16 GiB | Sharp hard-surface edges and clean SDF silhouettes |
| `sf3d` | `image-to-3d` | 3.75 GiB | ~6-8 GiB | Gated; fast UV-unwrapped meshes with baked PBR |
| `spar3d` | `image-to-3d` | 6.82 GiB | ~10-12 GiB | Gated; stronger backside consistency via point clouds |

**2-stage text-to-3D:** Whenever the user only has text and quality matters, call `start_text_to_3d` with `two_stage: true` (`sdxl-turbo` concept image, then image-to-3D; optional `concept_image_path` supplies an existing reference image and skips concept generation), or pass your own clean, centered, plain-background image to `start_image_to_3d`.

## 3. Running & Polling Jobs

1. Call `start_image_to_3d` (preferred when an image exists) or `start_text_to_3d` with explicit `output_path`, `format` (`glb`, `fbx`, or `obj`), and optional `seed` / `target_triangles` / `texture_size`.
2. Record the returned `job_id`, `backend`, `provider`, `model_id`, and any `warnings`.
3. Call `get_job_status` with **`wait_sec: 15`** (never a tight loop) until `status` is terminal:
   - Active states: `queued`, `acquiring_gpu`, `running`, `releasing_gpu`
   - Terminal states: `succeeded`, `failed`, `cancelled`
4. When `status` reaches `succeeded`, inspect `blender_launch` if present: when Live View is off and `GEN3D_OPEN_ON_COMPLETE=true` (default), Blender opens automatically in detached mode after GPU handoff is released (without failing the job if Blender or a display is unavailable). If `blender_launch.ok` is already `true`, never call `open_in_blender` again; otherwise you may call it for any `.blend`/`.glb`/`.gltf`/`.obj`/`.fbx`/`.stl` asset.
5. Use `cancel_job` if the user aborts or a job must stop early (releases GPU handoff cleanly).

## 4. Recovery & Common Issues

- **Missing local Python packages (`torch`, `hy3dgen`, `trellis`, `tsr`, etc.):** Relay the exact `missing_packages` and `install_hint` returned by the worker. Suggest either installing into the `GEN3D_LOCAL_PYTHON` venv, pointing `GEN3D_LOCAL_WORKER_URL` to a running worker, or switching `GEN3D_BACKEND=byo`.
- **Gated models (`sf3d`, `spar3d`):** Remind the user to accept the model license on Hugging Face before downloading.
- **GPU handoff warning (`GEN3D_GPU_HANDOFF=false` in local mode):** Surface it verbatim — keeping `llama-server` resident on `<=16 GiB` GPUs frequently causes CUDA OOM errors.
- **BYO key missing:** Tell the user which setting/secret name to configure in Harness plugin settings (`TRIPO_API_KEY`, `MESHY_API_KEY`, `FAL_KEY`, `REPLICATE_API_TOKEN`, or `GEN3D_BYO_BASE_URL` + optional `GEN3D_CUSTOM_API_KEY`). Never ask them to paste secrets into chat.
