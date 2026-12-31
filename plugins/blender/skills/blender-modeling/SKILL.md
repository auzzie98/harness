---
name: plg-blender-modeling
description: Build, inspect, validate, and export Blender 3D models and scenes using bpy/bmesh, approved Blender MCP tools, and headless execution.
---

# Blender 3D modeling

Start by listing existing `.blend` files and scripts and inspecting the scene before changing anything. Preserve naming, units, and working objects. Build iteratively — start with a compact working script (~150–300 lines), run Blender early to verify silhouette, scale, and materials, then layer detail rather than writing a giant monolithic script before the first test run. Save the build as a `.py` script next to the `.blend` so the result can be regenerated.

## Conventions

- **Scale:** 1 Blender unit = 1 meter. Model at real-world size (a chair seat is about 0.45 high).
- **Axes:** Z is up in Blender and the front of an asset faces -Y. Export GLB/glTF with `+Y Up` for Godot 4.
- **Origins:** props and characters at the base center, so they sit on the floor at Z = 0.
- **Names:** descriptive object, mesh, material, and collection names (`Chair_Seat`, not `Cube.003`).
- **Topology:** mostly quads where surfaces deform or subdivide, no duplicate vertices, loose geometry, or zero-area faces. State the polygon budget for game assets.

## Start a scene

```python
import bpy
import bmesh

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.unit_settings.system = "METRIC"

def make_object(name, bm, collection=None):
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    (collection or bpy.context.scene.collection).objects.link(obj)
    return obj

bm = bmesh.new()
bmesh.ops.create_cube(bm, size=1.0)
bmesh.ops.scale(bm, vec=(0.45, 0.45, 0.05), verts=bm.verts)
seat = make_object("Chair_Seat", bm)
seat.location.z = 0.45

bevel = seat.modifiers.new("Bevel", "BEVEL")
bevel.width = 0.008
bevel.segments = 3

bpy.ops.wm.save_as_mainfile(filepath=r"<project_dir>/chair.blend")
```

`read_factory_settings(use_empty=True)` discards the open scene, so use it only for a new file. Prefer `bpy.data` and `bmesh` over `bpy.ops`, which depend on selection and context. When an operator is required, set the selection and active object first:

```python
def select_only(obj):
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
```

Use modifiers (Mirror, Array, Bevel, Solidify, Subdivision Surface, Boolean) for non-destructive detail. Call `bpy.context.view_layer.update()` before reading `matrix_world` or `dimensions` after changing transforms.

## Blender 4.x / 5.x gotchas

- **Principled BSDF sockets were renamed.** Use `'Specular IOR Level'`, `'Coat Weight'`, `'Subsurface Weight'`, `'Transmission Weight'`, `'Sheen Weight'`, and `'Emission Color'`. Never use the 3.x names `'Specular'`, `'Clearcoat'`, `'Subsurface'`, `'Transmission'`, `'Sheen'`, or `'Emission'`.
- **Mix color nodes (`ShaderNodeMixRGB`):** legacy `ShaderNodeMixRGB` is deprecated/broken in Blender 5.x (links to `Principled BSDF` can fail silently, leaving meshes flat grey). Always use `ShaderNodeMix` with `mix.data_type = "RGBA"` (`mix.inputs[0]` Factor, `mix.inputs[6]` A, `mix.inputs[7]` B, `mix.outputs[2]` Result), or link `ShaderNodeTexImage.outputs["Color"]` directly to `bsdf.inputs["Base Color"]`.
- **EEVEE identifier:** `'BLENDER_EEVEE'` in 5.0+, `'BLENDER_EEVEE_NEXT'` in 4.2–4.5, `'BLENDER_EEVEE'` in 4.0–4.1. Check `bpy.app.version`, or use `'CYCLES'` on CPU for reliable headless previews.
- **Auto smooth:** `mesh.use_auto_smooth` was removed in 4.1. Use `bpy.ops.object.shade_smooth()` or the Smooth by Angle modifier.
- **OBJ export:** `bpy.ops.export_scene.obj` was removed in 4.0. Use `bpy.ops.wm.obj_export`.
- **STL export:** `bpy.ops.export_mesh.stl` was removed in 4.2. Use `bpy.ops.wm.stl_export`.
- **Animation:** `action.fcurves` was removed in 5.0 (actions are layered). Set keyframes with `obj.keyframe_insert()` instead of editing curves directly.

## Before export

Apply rotation and scale and recalculate normals. Without this, exported assets arrive with wrong sizes, skewed bevels, or inverted faces.

```python
for obj in [o for o in bpy.context.scene.objects if o.type == "MESH"]:
    select_only(obj)
    if obj.data.users > 1:
        obj.data = obj.data.copy()
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(obj.data)
    bm.free()
```

| Format | Use | Operator |
| --- | --- | --- |
| GLB | Godot 4, web, general real-time | `bpy.ops.export_scene.gltf(filepath=..., export_format="GLB", export_yup=True, export_apply=True)` |
| FBX | Unity, Unreal, DCC exchange | `bpy.ops.export_scene.fbx(filepath=...)` |
| OBJ | Static mesh exchange | `bpy.ops.wm.obj_export(filepath=...)` |
| USD | Scene pipelines | `bpy.ops.wm.usd_export(filepath=...)` |
| STL | 3D printing (check units in the slicer) | `bpy.ops.wm.stl_export(filepath=...)` |

Exclude backdrops, lights, and cameras from asset exports. Procedural node textures do not survive GLB/FBX export: use flat Principled values or bake to image textures.

## CC0 templates

The helpers in `${ASSETS_DIR}/templates/` (read-only access is granted) cover studio setup, materials, and turntables. Import them from a project script:

```python
import sys
sys.dont_write_bytecode = True
sys.path.append(r"${ASSETS_DIR}/templates")

import pbr_materials
import studio_backdrop
import turntable_camera
```

## Approved Blender MCP workflow

Use the session's argument schemas and the intended project folder.

1. Check `plg-blender_get_blender_version`. Find scenes with `plg-blender_list_blend_files` and inspect one with `plg-blender_get_scene_info`.
2. Start a new scene with `plg-blender_create_blend_file`. Build and edit with `plg-blender_execute_blender_code`, saving the file when the script changes it.
3. Check the result with `plg-blender_validate_scene` and `plg-blender_render_preview`.
4. Export with `plg-blender_export_model`.
5. Open the scene for the user with `plg-blender_open_in_blender`, and close the instance you started with `plg-blender_stop_blender`.

## Live watch mode (optional)

Headless execution is the default. When the user wants to watch the scene update live in Blender:

- Call `plg-blender_open_in_blender` with `live: true` (optional `blend_path`, `shading: "MATERIAL" | "SOLID" | "RENDERED" | "WIREFRAME"`, `watch_file: true`).
- Run edits through `plg-blender_execute_blender_code` using `code` or `script_path` (`.py`) — changes execute on Blender's main UI thread and redraw the viewport immediately.
- External headless saves to the watched `.blend` file auto-reload while `watch_file` is enabled; `plg-blender_render_preview` and `plg-blender_export_model` remain headless so renders never freeze the window.
- Pass `headless: true` on a call to bypass the live window, or call `plg-blender_stop_blender` to close it and return to headless mode. Users can also start Harness with `BLENDER_LIVE_WATCH=1` to auto-open a live window on the first scene edit.

If MCP cannot start, check reported Node and BLENDER_PATH errors. Continue with allowed file edits and shell checks. Never expand permissions or substitute unapproved commands.

## Verification

Run these as **separate, bare `blender` shell commands** (do NOT wrap them in `cd ... &&`, pipes `|`, `2>&1`, or full binary paths — `blender` is already on `PATH` in your session, and shell wrappers will be rejected by the allowlist):

```sh
blender --version
blender -b --factory-startup --python-exit-code 1 --python <build_script.py>
blender -b <scene.blend> --python-exit-code 1 --python <check_script.py>
```

Blender exits with status 0 after a Python error unless `--python-exit-code` precedes `--python`, so read the output for tracebacks too. Confirm object names, dimensions, polygon counts, material assignments, and that exported files exist. Keep the project folder clean: prefer `plg-blender_get_scene_info`, `plg-blender_validate_scene`, and `plg-blender_execute_blender_code` over creating throwaway `_probe*.py` or `qa_*.py` files; remove any temporary check scripts or debug renders before handoff. Use direct observation and file review only. Do not create test suites, test harnesses, or benchmarks.

## Handoff

Blender is already installed by the Harness plugin at `${BLENDER_PATH}`. Never tell the user to download or install Blender. Always give the exact copy-pasteable terminal command so it works outside Harness's `PATH`:

```sh
"${BLENDER_PATH}" <scene.blend>
```

Report files, dimensions, polygon counts, materials, export paths, verification results, and any unresolved issues.
