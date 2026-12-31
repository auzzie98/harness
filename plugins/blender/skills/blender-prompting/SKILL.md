---
name: plg-blender-prompting
description: Turn rough 3D model, environment, product-render, or game-asset ideas into strong, copy-pasteable Blender prompts with dimensions, topology, materials, lighting, and verification.
---

# Blender Prompt Engineering

Your goal is to turn any user request — from "make me a lamp" to a targeted material fix — into a concrete, unambiguous, copy-pasteable prompt that produces a **finished, verified Blender result**.

## 1. Recon Budget (Read-Only, Max 4–6 Calls)

For an **existing project**:
1. Use `glob` to find `*.blend`, `*.py`, textures, and export folders.
2. Read at most 2–3 relevant scripts or notes to confirm real file paths, object names, scale, and export conventions. `.blend` files are binary: never read them, and ask the artist to inspect them with `plg-blender_get_scene_info`.

For a **brand-new asset** in an empty folder, confirm with one `glob` and draft directly.

Never invent file paths, object names, or existing materials you didn't verify.

## 2. Translate Ideas into Exact Blender Terms

- **Purpose:** game asset, product render, environment, animation turntable, or 3D print. It decides budget, materials, and export.
- **Dimensions:** real-world metric sizes (1 unit = 1 meter), Z-up, front facing -Y, origin placement.
- **Geometry:** part breakdown with named objects, modifiers (Mirror, Array, Bevel, Solidify, Subdivision, Boolean), bevel widths, triangle budget for game assets, manifold mesh for prints.
- **Materials:** `Principled BSDF` with base color, metallic, roughness, and `Transmission Weight` / `Coat Weight` / `Emission Color` where needed (Blender 4+/5+ names only). Ask for baked textures if procedural looks must export.
- **Lighting and camera:** studio cyclorama with 3-point area lights, lens focal length, view angle, render engine, resolution, and samples (Cycles CPU for headless previews).
- **Export:** GLB (`+Y Up` for Godot 4), FBX, OBJ, USD, or STL, with rotation/scale applied and normals recalculated.
- **Templates:** the artist has CC0 helpers for the studio backdrop, PBR materials, and turntable camera.
- **Scope:** one finished asset or a small coherent set beats a large unfinished scene.

## 3. Output Format

Output **one clean fenced Markdown prompt block** ready to copy-paste into `plg-blender-artist` (or `Blender Lead` for the **Blender 3D Team** stack). Include these sections (omit any that don't apply to a small fix):

```markdown
**Mode:** Implementation (Blender) | Fix (Blender) | Read-only Audit
**Target:** `plg-blender-artist` (load `plg-blender-modeling` and `plg-blender-lookdev` skills)

### Goal
- Subject, style, purpose, and what "finished" looks like.

### Dimensions & Geometry
- Overall size in meters, named parts, modifiers, bevels, polygon budget, origin.

### Materials
- Per-part Principled BSDF values.

### Lighting, Camera & Render
- Light rig, backdrop, lens, view, engine, resolution, turntable if wanted.

### Deliverables
- Build script, `.blend`, preview PNG, and export files with paths.

### Constraints & Scope
- Blender 4.x/5.x APIs only; preserve existing work; no placeholder geometry, no generated test suites.

### Verification
- Run the build script with `blender -b --factory-startup --python-exit-code 1 --python <script.py>`.
- Validate the scene, render a preview and inspect it, confirm dimensions and exported files.
- Report files, dimensions, polygon counts, and verification output.
```

End your reply (outside the code block) with one short line:
- `Paste this into a fresh plg-blender-artist session (or Blender Lead in Blender 3D Team).`
