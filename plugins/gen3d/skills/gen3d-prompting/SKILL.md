---
name: plg-gen3d-prompting
description: Craft high-signal text-to-3D and 2-stage reference-image-to-3D prompts tailored to game props, characters, and hard-surface assets.
---

# Prompting for High-Quality 3D Generation

3D generators reconstruct volume from visual cues. Prompts that work great for illustrations (dramatic lighting, smoke, cluttered backgrounds, extreme foreshortening) produce broken, melted, or floating 3D geometry.

## 1. Choose the Right Workflow

- **2-Stage Image-to-3D (Recommended for quality):**
  1. Generate a clean concept/reference image (using any image generator or supplied art).
  2. Feed that image to `start_image_to_3d` with `hunyuan3d-2mini-turbo` (balanced default), `trellis-image-large` (hero detail), or `triposg` (sharp hard-surface).
- **Direct Text-to-3D:**
  - Best for quick blockouts or when no image step is available (`trellis-text-large` locally, or BYO text-to-3d providers).

## 2. Reference Image / 3D Prompt Formula

Include these exact elements:
1. **Single isolated subject:** one complete object, nothing else in frame, uncropped with margin.
2. **Viewpoint:** `3/4 front view`, neutral eye-level or slightly elevated angle, grounded pose.
3. **Background:** `plain solid neutral light-grey background` (no floor clutter, no sky, no vignette).
4. **Lighting:** `even diffuse studio lighting, soft flat illumination` (strong directional shadows bake dark blobs onto albedo textures).
5. **Form & silhouette:** clear chunky proportions, readable bevels, closed watertight feel (avoid wispy hair, smoke, thin floating wires, or heavy transparency).
6. **Materials & finish:** specific PBR descriptors (`matte weathered oak`, `brushed anodized steel`, `worn stitched leather`, `glazed ceramic`).
7. **Style:** `realistic game asset`, `stylized low-poly game prop`, `hand-painted fantasy`, etc.

### Example Reference Prompt (Game Prop)
> Single isolated medieval wooden treasure chest with forged iron corner straps and brass padlock, closed lid, centered full object with margin, 3/4 front view, plain solid neutral light-grey background, even diffuse studio lighting, no harsh shadows, stylized realistic game asset, crisp bevels, matte weathered oak planks and worn brushed iron, PBR materials.

### Example Negative Prompt
> background scenery, ground debris, multiple objects, cropped edges, dramatic shadows, lens flare, smoke, dust, particles, motion blur, extreme perspective, text, watermark, floating detached parts.

## 3. Recommended Spec Pairing

Always attach a quick suggested `postprocess_game_asset` spec matching the prompt (target engine, `target_height_m`, `max_triangles`, `generate_lods`, `format`) so the user can move smoothly from generation to engine import.
