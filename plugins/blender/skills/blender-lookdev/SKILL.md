---
name: plg-blender-lookdev
description: Shade, light, frame, render, and quality-check Blender 3D scenes with Principled BSDF materials, studio lighting, and Cycles/EEVEE previews.
---

# Blender look development

Inspect the scene with `plg-blender_get_scene_info` first. Keep existing geometry, cameras, and lights unless the task replaces them. Judge every change from a rendered image.

## Templates

```python
import sys
sys.dont_write_bytecode = True
sys.path.append(r"${ASSETS_DIR}/templates")

import bpy
import pbr_materials
import studio_backdrop
import turntable_camera

obj = bpy.data.objects["Chair_Seat"]
pbr_materials.assign(obj, pbr_materials.stylized_wood())
studio_backdrop.create_studio_setup(target=(0.0, 0.0, 0.45), size=0.9, floor_z=0.0)
turntable_camera.create_turntable([obj], frames=120, orbit="subject")
```

Use `orbit="subject"` with a backdrop so the wall and lights stay behind the model. `orbit="camera"` suits scenes that look complete from every side.

## Materials

| Look | Metallic | Roughness | Notes |
| --- | --- | --- | --- |
| Brushed metal | 1.0 | 0.3–0.45 | Anisotropy shows in Cycles |
| Matte ceramic | 0.0 | 0.6–0.8 | Light coat for glaze |
| Frosted glass | 0.0 | 0.25–0.45 | `Transmission Weight` 1.0, IOR 1.45 |
| Rubber | 0.0 | 0.85 | Dark, never pure black |
| Emissive accent | 0.0 | 0.5 | `Emission Color` + `Emission Strength` |

Keep base colors within about 0.02–0.9 and metallic at 0 or 1. Color textures are sRGB; roughness, metallic, and normal maps are Non-Color.

## Lighting and camera

- **3-point rig:** key about 45° to one side and above, fill on the other side at a quarter to half the key energy, rim behind and above to separate the silhouette.
- Area light energy is in watts and falls off with distance squared, so scale it with the scene. Soften shadows by enlarging the light.
- Use a 50–85 mm lens for products and 24–35 mm for environments. Frame with a small margin and keep clip planes around the subject.
- Set color management deliberately: `AgX` (default in 4.0+) for realism, `Standard` when flat colors must match exactly.

## Blender 4.x / 5.x gotchas

- **Principled BSDF sockets were renamed.** Use `'Specular IOR Level'`, `'Coat Weight'`, `'Subsurface Weight'`, `'Transmission Weight'`, `'Sheen Weight'`, and `'Emission Color'`. Never use the 3.x names `'Specular'`, `'Clearcoat'`, `'Subsurface'`, `'Transmission'`, `'Sheen'`, or `'Emission'`. Check `if name in bsdf.inputs` before assigning.
- **Mix color nodes (`ShaderNodeMixRGB`):** legacy `ShaderNodeMixRGB` is deprecated/broken in Blender 5.x (links to `Principled BSDF` can fail silently, leaving meshes flat grey). Always use `ShaderNodeMix` with `mix.data_type = "RGBA"` (`mix.inputs[0]` Factor, `mix.inputs[6]` A, `mix.inputs[7]` B, `mix.outputs[2]` Result), or link `ShaderNodeTexImage.outputs["Color"]` directly to `bsdf.inputs["Base Color"]`, and verify `bsdf.inputs["Base Color"].is_linked` when using textures.
- **EEVEE identifier:** `'BLENDER_EEVEE'` in 5.0+, `'BLENDER_EEVEE_NEXT'` in 4.2–4.5, `'BLENDER_EEVEE'` in 4.0–4.1. EEVEE also needs a working GPU, so use `'CYCLES'` on CPU for reliable headless previews.
- **Auto smooth:** `mesh.use_auto_smooth` was removed in 4.1. Use `bpy.ops.object.shade_smooth()` or the Smooth by Angle modifier.
- **Export operators:** `bpy.ops.export_scene.obj` (removed in 4.0) is now `bpy.ops.wm.obj_export`; `bpy.ops.export_mesh.stl` (removed in 4.2) is now `bpy.ops.wm.stl_export`.
- **Before export:** apply rotation/scale with `bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)` and recalculate normals with `bmesh.ops.recalc_face_normals`.
- **Scale and axes:** 1 unit = 1 meter, Z-up in Blender, `+Y Up` when exporting GLB/glTF for Godot 4.

## Preview render

```python
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 48
scene.cycles.use_denoising = True
scene.render.resolution_x = 960
scene.render.resolution_y = 540
scene.render.image_settings.file_format = "PNG"
scene.render.filepath = "//renders/preview.png"
bpy.ops.render.render(write_still=True)
```

`//` paths resolve against the saved `.blend`, so save first or use an absolute output path. Set the resolution before creating the turntable camera, which frames to the current aspect ratio. Prefer `plg-blender_render_preview` for previews.

From the shell, use separate bare commands (no `cd`, `&&`, `|`, `2>&1`, or full binary paths):

```sh
blender --version
blender -b <scene.blend> --python-exit-code 1 --python <render_script.py>
```

## Scene QA

Run `plg-blender_validate_scene`, then confirm by inspection:

- An active camera exists and the subject is fully in frame.
- Every visible mesh has a material and no missing image textures.
- Scale is applied, normals face outward, and objects sit on the floor without intersecting.
- No blown highlights, crushed shadows, or heavy noise in the render.

Avoid blind pixel-probing spirals (do not create repeated `_probe*.py` or `qa_*.py` scripts). If a render looks wrong or cannot be viewed directly, check `bsdf.inputs["Base Color"].is_linked`, node links, camera bounds, and `plg-blender_validate_scene` directly, fix the root cause, re-render, and clean up any temporary files.

Never generate test suites, harnesses, or benchmarks. Blender is already installed at `${BLENDER_PATH}`; never tell the user to install it. To open a scene: `"${BLENDER_PATH}" <scene.blend>`, or use `plg-blender_open_in_blender` during the session.
