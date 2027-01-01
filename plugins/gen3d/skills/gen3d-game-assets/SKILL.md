---
name: plg-gen3d-game-assets
description: Define game-ready asset specs and post-process raw generated meshes with headless Blender into normalized, decimated, LOD-ready engine exports.
---

# Game-Ready 3D Assets & Post-Processing

Raw AI-generated meshes almost never match engine scale, pivot, triangle budgets, or axis conventions. Use this checklist for both spec creation (`gamedev`) and headless Blender finishing (`finisher`).

## 1. Asset Spec Checklist

- **Target engine & format:**
  - `godot4`: `glb` (or `gltf`), `+Y Up`, `-Z` forward.
  - `unity`: `fbx` (or `glb`), `+Y Up`, `-Z` forward.
  - `unreal`: `fbx`, `Z` up, `X` forward.
  - `arma3`: `fbx` or `obj`, `Z` up, `-Y` forward.
  - `generic`: `glb`, `+Y Up`.
- **Metric height (`target_height_m`):** 1 unit = 1 meter (e.g., wooden crate `0.9`, door `2.1`, chair `0.95`, human character `1.75`, rifle `0.95`, tree `5.0–12.0`).
- **Pivot convention:** Default `base_center_z0` (horizontal center at `X=0, Y=0`, bottom resting at `Z=0`) so grounded props snap directly onto terrain/floors.
- **Triangle budgets (starting guidance):**
  - Small props / clutter: `1,000–3,500` tris
  - Standard furniture / crates / weapons: `3,500–12,000` tris
  - Hero props / vehicles / creatures: `12,000–40,000` tris
- **LODs:** Set `generate_lods: true` to export sibling `LOD0` (100%), `LOD1` (~50%), and `LOD2` (~25%) meshes.
- **Godot LOD wiring:** sibling `LOD1`/`LOD2` files are not switched automatically. Godot generates its own mesh LOD on import, so import `LOD0` and rely on that, or explicitly build a scene that places the siblings with visibility ranges.

## 2. Running `postprocess_game_asset`

Call `postprocess_game_asset` with:
- `input_path`: raw generated `.glb` / `.gltf` / `.obj` / `.fbx` / `.stl`
- `output_path`: final asset path (optional; defaults beside input)
- `target_engine`: `godot4` | `unity` | `unreal` | `arma3` | `generic`
- `target_height_m`: real-world height in meters
- `max_triangles`: decimation ceiling (`COLLAPSE` modifier applied cleanly)
- `generate_lods`: `true` or `false`
- `format`: `glb` | `gltf` | `fbx` | `obj` | `stl` | `usd`

Always inspect the response:
- Confirm `triangles_after` fits budget (note: aggressive decimation can collapse very thin parts like handles or straps).
- Confirm `dimensions_after_m` matches `target_height_m`.
- Confirm every LOD entry exists with non-zero `size_bytes`.

## 3. Blender Live View Caveats

`open_blender_live_view` is **strictly gated** on `GEN3D_BLENDER_LIVE_VIEW=true` (default `false`):
- When disabled, the tool returns `disabled: true` — do NOT retry. Explain how the user can toggle it in plugin settings if desired.
- When enabled in local run mode (`HARNESS_RUN_MODE=local`), expect **~1–2 GiB extra GPU VRAM** alongside local LLM/3D workloads. Recommend BYO API or `16+ GiB` VRAM if running interactively.
