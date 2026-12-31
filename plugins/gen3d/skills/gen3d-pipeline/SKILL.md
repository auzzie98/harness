---
name: plg-gen3d-pipeline
description: Coordinate the end-to-end 3D game asset pipeline from spec through generation, GPU handoff, Blender finishing, and review.
---

# End-to-End 3D Game Asset Pipeline

Use this workflow to take a game asset idea from brief to verified, engine-ready export without wasting VRAM, overlapping edits, or leaving raw unscaled meshes in the project.

## Stage Gates

| Stage | Owner | Output | Gate to Advance |
| --- | --- | --- | --- |
| 1. Spec | `gamedev` (`plg-gen3d-gamedev`) | Asset spec (engine, height m, pivot, triangle budget, LODs, format, silhouette constraints) | Concrete target parameters locked |
| 2. Generate | `generator` (`plg-gen3d-generator`) | Raw mesh (`glb`/`fbx`/`obj`) + `job_id` + warnings | `get_job_status` reports `succeeded`, file exists and is non-empty |
| 3. Finish | `finisher` (`plg-gen3d-finisher`) | Normalized, decimated, engine-axis export + optional `LOD1`/`LOD2` | `postprocess_game_asset` succeeds; tris and dimensions match spec |
| 4. Review | `reviewer` | Read-only check of spec compliance, file sizes, warnings, and integration diffs | No critical defects or missing LODs |
| 5. Integrate | `gamedev` (or optional `plg-godot4-dev`) | Scene/code wiring referencing exported paths | Paths valid; unverified runtime checks noted |

## Optional Peer Collaboration

When these peer subagents are active in the session, you may hand off specialized work:
- `plg-godot4-dev`: Godot 4 scene/material/collision integration.
- `plg-blender-artist`: complex manual cleanup, UV repair, or kitbashing beyond automated decimation.
- `plg-blender-lookdev`: studio turntable previews, Principled BSDF baking, or lighting checks.

## Operational Safeguards

- **GPU handoff (local mode):** Keep `GEN3D_GPU_HANDOFF=true` so `llama-server` releases VRAM before local 3D generation and reloads afterward. If a tool reports `GEN3D_GPU_HANDOFF=false` in local mode, explicitly warn the user about OOM risk on `<=16 GiB` GPUs.
- **2-stage text-to-3D:** For higher quality, prefer generating a clean neutral-background reference image first and running `start_image_to_3d` instead of direct text-to-3D.
- **Blender Live View:** Disabled by default (`GEN3D_BLENDER_LIVE_VIEW=false`). Only request it if the user explicitly asks and understands the ~1-2 GiB extra VRAM overhead in local mode.
- **No blind retry loops:** On missing local PyTorch deps, gated Hugging Face repos (`sf3d`, `spar3d`), or missing BYO keys, report the exact actionable setup step and stop.

## Final Handoff Checklist

- Raw mesh path and final exported path(s) (including `LOD0`/`LOD1`/`LOD2` if generated)
- Backend (`local` / `byo`), provider or model ID, and seed (if used)
- Dimensions before/after (meters) and triangle counts before/after
- All active warnings (GPU handoff, Live View VRAM, or model fallback)
- Unverified checks (e.g., visual inspection in engine editor or runtime lighting)
