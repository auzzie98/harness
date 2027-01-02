import { spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { once } from 'node:events';
import { chmod, mkdtemp, readdir, readFile, rm, stat, writeFile } from 'node:fs/promises';
import net from 'node:net';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { createInterface } from 'node:readline';

const binary = process.env.BLENDER_PATH || 'blender';
const string = { type: 'string', minLength: 1 };
const boolean = { type: 'boolean' };
const integer = { type: 'integer' };
const choice = (...values) => ({ type: 'string', enum: values });
const bounded = (value, maximum) => ({ ...integer, default: value, minimum: 1, maximum });
const blend = { blend_path: string };
const output = { output_path: string };
const headlessOpt = { headless: boolean };
const formats = ['glb', 'gltf', 'fbx', 'obj', 'stl', 'usd'];
const liveShadings = ['SOLID', 'MATERIAL', 'RENDERED', 'WIREFRAME'];
const liveActions = new Set(['create_blend_file', 'execute_blender_code', 'get_scene_info', 'validate_scene']);
const liveEnv = ['1', 'true'].includes((process.env.BLENDER_LIVE_WATCH || '').trim().toLowerCase());

function tool(name, description, properties, required = []) {
  return { name, description, inputSchema: { type: 'object', properties, required, additionalProperties: false } };
}

const tools = [
  tool('get_blender_version', 'Report Blender binary, version and registered render engines.', {}),
  tool('list_blend_files', 'Find .blend files below a directory (default current directory).', {
    directory: string, max_depth: { ...integer, minimum: 0 },
  }),
  tool('get_scene_info', 'Inspect scenes, objects, materials, render settings and missing files.', {
    ...blend, ...headlessOpt,
  }, ['blend_path']),
  tool('create_blend_file', 'Save a new .blend file. Defaults to a studio setup.', {
    ...output, preset: choice('empty', 'studio', 'turntable', 'game_asset'), overwrite: boolean, ...headlessOpt,
  }, ['output_path']),
  tool('execute_blender_code', 'Run trusted Python (inline code or script_path) with full user privileges. Save with save_path or save=true.', {
    code: string, script_path: string, ...blend, save_path: string, save: boolean,
    timeout_sec: bounded(120, 300), ...headlessOpt,
  }),
  tool('render_preview', 'Render a PNG without saving scene changes. Auto uses CPU Cycles.', {
    ...blend, ...output, engine: choice('auto', 'CYCLES', 'EEVEE', 'WORKBENCH'),
    width: bounded(800, 2048), height: bounded(600, 2048), samples: bounded(16, 128),
    view: choice('camera', 'iso', 'front', 'side', 'top'), frame: integer,
  }, ['blend_path']),
  tool('export_model', 'Export the scene or selected objects in the given format (default from extension).', {
    ...blend, ...output, format: choice(...formats), objects: { type: 'array', items: string, minItems: 1 },
    collection: string, apply_modifiers: boolean, yup: boolean,
  }, ['blend_path', 'output_path']),
  tool('validate_scene', 'Check scale, geometry, textures, camera, lights and polygon counts.', {
    ...blend, ...headlessOpt,
  }, ['blend_path']),
  tool('open_in_blender', 'Launch a tracked Blender GUI instance (set live=true to watch edits update in real time).', {
    ...blend, live: boolean, watch_file: boolean, shading: choice(...liveShadings),
  }),
  tool('stop_blender', 'Stop one or all Blender GUI instances launched by this session.', { pid: integer }),
];

function argumentsFor(name, args) {
  const schema = tools.find(t => t.name === name)?.inputSchema;
  if (!schema) throw Error('Unknown tool ' + name);
  if (!args || typeof args !== 'object' || Array.isArray(args)) throw Error('Expected an arguments object');
  for (const key of schema.required) if (!Object.hasOwn(args, key)) throw Error('Missing ' + key);
  for (const [key, value] of Object.entries(args)) {
    const spec = schema.properties[key];
    if (!Object.hasOwn(schema.properties, key)) throw Error('Unknown argument ' + key);
    let valid = typeof value === spec.type && value !== '';
    if (spec.type === 'integer') valid = Number.isSafeInteger(value) && value >= (spec.minimum ?? -Infinity);
    if (spec.type === 'array') valid = Array.isArray(value) && value.length && value.every(v => typeof v === 'string' && v);
    if (!valid || (spec.enum && !spec.enum.includes(value))) throw Error('Invalid ' + key);
    if (spec.maximum) args[key] = Math.min(value, spec.maximum);
    if (key.endsWith('_path')) args[key] = path.resolve(value);
  }
  if (name === 'execute_blender_code' && !args.code && !args.script_path) {
    throw Error('Provide code or script_path');
  }
  if (args.save && !args.save_path && !args.blend_path && !liveSession) {
    throw Error('Saving requires save_path or blend_path');
  }
  if (name === 'render_preview') args.output_path ??= args.blend_path.replace(/\.blend$/i, '') + '.preview.png';
  if (name === 'export_model') {
    args.format ??= path.extname(args.output_path).slice(1).toLowerCase();
    if (!formats.includes(args.format)) throw Error('Unsupported export format');
  }
  const extension = name === 'render_preview' ? 'png' : args.format || 'blend';
  for (const key of ['blend_path', 'save_path', 'output_path', 'script_path']) {
    const ext = key === 'output_path' ? extension : key === 'script_path' ? 'py' : 'blend';
    if (args[key] && path.extname(args[key]).toLowerCase() !== '.' + ext) throw Error(key + ' must end in .' + ext);
  }
  return args;
}

async function listFiles({ directory = '.', max_depth = Infinity }) {
  const root = path.resolve(directory);
  const skip = new Set(['.git', 'node_modules', '.venv', '__pycache__', '.runtime']);
  const files = [];
  let budget = 50000;
  let truncated = false;
  async function walk(dir, depth) {
    let entries;
    try {
      entries = await readdir(dir, { withFileTypes: true });
    } catch (err) {
      if (depth === 0) throw err;
      return; // One unreadable folder must not fail the whole listing.
    }
    for (const entry of entries) {
      if (budget-- <= 0 || files.length >= 500) {
        truncated = true;
        return;
      }
      const file = path.join(dir, entry.name);
      if (entry.isDirectory() && depth < max_depth && !skip.has(entry.name)) await walk(file, depth + 1);
      if (entry.isFile() && /\.blend$/i.test(entry.name)) {
        const { size, mtime } = await stat(file);
        files.push({ path: path.relative(root, file), size, mtime });
      }
    }
  }
  await walk(root, 0);
  return { directory: root, files, ...(truncated ? { truncated } : {}) };
}

const begin = '<<<HARNESS_BLENDER_JSON>>>';
const end = '<<<END_HARNESS_BLENDER_JSON>>>';
const sharedHelpers = String.raw`
import bpy, bmesh, mathutils
import json, math, os, sys, traceback
from pathlib import Path
from mathutils import Vector

def objects():
    return [dict(name=o.name, type=o.type, location=list(o.location),
                 rotation_euler=list(o.rotation_euler), scale=list(o.scale), dimensions=list(o.dimensions),
                 vertices=len(o.data.vertices) if o.type == "MESH" else None,
                 polygons=len(o.data.polygons) if o.type == "MESH" else None,
                 modifiers=[dict(name=m.name, type=m.type) for m in o.modifiers],
                 materials=[m.material.name if m.material else None for m in o.material_slots])
            for o in bpy.context.scene.objects]

def missing_images():
    return [im.filepath or im.name for im in bpy.data.images
            if im.source in {"FILE", "MOVIE", "SEQUENCE", "TILED"} and not im.packed_files
            and (not im.has_data and not im.size[0] or
                 (im.source != "TILED" and not Path(bpy.path.abspath(im.filepath, library=im.library)).is_file()))]

def info(s):
    paths = bpy.utils.blend_paths(absolute=True, packed=False)
    return dict(version=bpy.app.version_string, scenes=list(bpy.data.scenes.keys()), scene=s.name,
                collections=list(bpy.data.collections.keys()), objects=objects(),
                active_camera=s.camera.name if s.camera else None,
                lights=[o.name for o in s.objects if o.type == "LIGHT"],
                render_engine=s.render.engine, resolution=[s.render.resolution_x, s.render.resolution_y],
                frame_range=[s.frame_start, s.frame_end],
                missing_files=sorted({p for p in paths if p and "<UDIM>" not in p and not os.path.exists(p)}
                                     | set(missing_images())))

def validate(s):
    errors, warnings = [], []
    meshes = [o for o in s.objects if o.type == "MESH"]
    for o in meshes:
        if max(o.scale) - min(o.scale) > 1e-5:
            warnings.append(o.name + ": non-uniform scale")
        if min(o.scale) < 0:
            warnings.append(o.name + ": negative scale")
        if not o.data.polygons:
            errors.append(o.name + ": empty or zero-face mesh")
        if len(o.data.polygons) > 100000:
            warnings.append(o.name + ": over 100000 polygons")
    errors.extend("Missing or broken image: " + p for p in missing_images())
    if not s.camera:
        warnings.append("No active camera")
    if not any(o.type == "LIGHT" for o in s.objects):
        warnings.append("No lights")
    return dict(ok=not errors, errors=errors, warnings=warnings,
                stats=dict(objects=len(s.objects), meshes=len(meshes),
                           polygons=sum(len(o.data.polygons) for o in meshes)))

def camera(s, target, direction, distance):
    bpy.ops.object.camera_add(location=target + direction.normalized() * distance)
    cam = s.camera = bpy.context.object
    cam.rotation_euler = (-direction).to_track_quat("-Z", "Y").to_euler()
    return cam

def create(s, a):
    preset = a.get("preset", "studio")
    for o in list(s.objects):
        bpy.data.objects.remove(o, do_unlink=True)
    if preset == "empty":
        return
    s.unit_settings.system = "METRIC"
    if preset == "game_asset":
        s.render.film_transparent = True
        return
    s.world = bpy.data.worlds.new("Studio")
    s.world.color = (0.12, 0.14, 0.18)
    bpy.ops.mesh.primitive_plane_add(size=30)
    floor = bpy.context.object
    floor.name = "Floor"
    material = bpy.data.materials.new("Matte grey")
    material.diffuse_color = (0.28, 0.3, 0.34, 1)
    floor.data.materials.append(material)
    center = Vector((0, 0, 1))
    for name, pos, energy in [("Key", (4,-4,6), 750), ("Fill", (-4,-2,3), 350), ("Rim", (1,4,5), 600)]:
        bpy.ops.object.light_add(type="AREA", location=pos)
        light = bpy.context.object
        light.name, light.data.energy, light.data.size = name, energy, 4
        light.rotation_euler = (center - light.location).to_track_quat("-Z", "Y").to_euler()
    cam = camera(s, center, Vector((4,-6,3)), 9)
    if preset == "turntable":
        bpy.ops.object.empty_add()
        pivot = bpy.context.object
        pivot.name = "Camera Orbit"
        cam.parent = pivot
        s.frame_start, s.frame_end = 1, 120
        for frame, angle in [(1, 0), (121, math.tau)]:
            pivot.rotation_euler.z = angle
            pivot.keyframe_insert(data_path="rotation_euler", frame=frame)
        s.frame_set(1)

def save(file):
    Path(file).parent.mkdir(parents=True, exist_ok=True)
    if "FINISHED" not in bpy.ops.wm.save_as_mainfile(filepath=file, check_existing=False):
        raise RuntimeError("Could not save " + file)

def run_code(a):
    scope = dict(bpy=bpy, mathutils=mathutils, bmesh=bmesh, __name__="__main__")
    if a.get("script_path"):
        sp = a["script_path"]
        src = Path(sp).read_text(encoding="utf8")
        scope["__file__"] = sp
        exec(compile(src, sp, "exec"), scope)
    if a.get("code"):
        exec(compile(a["code"], "<blender-code>", "exec"), scope)
    bpy.context.view_layer.update()
    target_save = a.get("save_path")
    if not target_save and a.get("save"):
        target_save = a.get("blend_path") or (bpy.data.filepath if bpy.data.filepath else None)
    if target_save:
        save(target_save)
    return dict(saved_path=target_save, objects=objects())
`;

const script = sharedHelpers + String.raw`
with open(sys.argv[sys.argv.index("--") + 1], encoding="utf8") as f:
    action, a = json.load(f)

def frame_camera(s, view):
    directions = {"front": (0,-1,0), "side": (1,0,0), "top": (0,0,1)}
    direction = Vector(directions.get(view, (1,-1,0.8)))
    graph = bpy.context.evaluated_depsgraph_get()
    points = []
    for o in s.objects:
        if o.type == "MESH" and not o.hide_render and o.visible_get():
            obj = o.evaluated_get(graph)
            points.extend(obj.matrix_world @ Vector(v) for v in obj.bound_box)
    if not points:
        points = [Vector((-1,-1,-1)), Vector((1,1,1))]
    center = Vector([(min(axis)+max(axis))/2 for axis in zip(*points)])
    radius = max(0.01, max((v-center).length for v in points))
    cam = camera(s, center, direction, radius*3)
    cam.data.type = "ORTHO"
    aspect = s.render.resolution_x / s.render.resolution_y
    cam.data.ortho_scale = radius * 2.2 * max(aspect, 1/aspect)
    cam.data.clip_start, cam.data.clip_end = radius*0.01, radius*6

def render(s, out):
    r = s.render
    s.frame_set(a.get("frame", s.frame_current))
    r.resolution_x, r.resolution_y, r.resolution_percentage = a.get("width", 800), a.get("height", 600), 100
    r.pixel_aspect_x = r.pixel_aspect_y = 1
    r.use_border = r.use_sequencer = r.use_compositing = r.use_multiview = False
    view = a.get("view", "camera")
    if view != "camera" or not s.camera:
        frame_camera(s, view)
    eevee = "BLENDER_EEVEE_NEXT" if (4,2) <= bpy.app.version < (5,0) else "BLENDER_EEVEE"
    r.engine = {"EEVEE": eevee, "WORKBENCH": "BLENDER_WORKBENCH"}.get(a.get("engine"), "CYCLES")
    samples = a.get("samples", 16)
    if r.engine == "CYCLES":
        s.cycles.device, s.cycles.samples = "CPU", samples
        try:
            s.cycles.denoiser = "OPENIMAGEDENOISE"
            s.cycles.use_denoising = True
        except (AttributeError, TypeError, RuntimeError):
            if hasattr(s.cycles, "use_denoising"):
                s.cycles.use_denoising = False
    elif hasattr(getattr(s, "eevee", None), "taa_render_samples"):
        s.eevee.taa_render_samples = samples
    r.filepath, r.image_settings.file_format = str(out), "PNG"
    try:
        return bpy.ops.render.render(write_still=True)
    except RuntimeError as exc:
        if r.engine != "CYCLES" or "denois" not in str(exc).lower():
            raise
        s.cycles.use_denoising = False
        return bpy.ops.render.render(write_still=True)

def export(s, out):
    fmt = a["format"]
    selected = "objects" in a or "collection" in a
    if selected:
        pool = bpy.data.collections[a["collection"]].all_objects if "collection" in a else s.objects
        names = set(a.get("objects", pool.keys()))
        if not names or names.difference(pool.keys()):
            raise ValueError("Empty selection or unknown object in export scope")
        bpy.ops.object.select_all(action="DESELECT")
        for name in names:
            pool[name].select_set(True)
        if names != {o.name for o in bpy.context.selected_objects}:
            raise ValueError("Could not select all requested objects")
    apply, yup = a.get("apply_modifiers", True), a.get("yup", True)
    file = str(out)
    if fmt in ("glb", "gltf"):
        return bpy.ops.export_scene.gltf(filepath=file, export_format="GLB" if fmt == "glb" else "GLTF_SEPARATE",
                                         use_selection=selected, export_apply=apply, export_yup=yup)
    if fmt == "fbx":
        return bpy.ops.export_scene.fbx(filepath=file, use_selection=selected, use_mesh_modifiers=apply,
                                        axis_forward="-Z" if yup else "-Y", axis_up="Y" if yup else "Z")
    if fmt == "usd":
        if not apply:
            for obj in bpy.context.selected_objects if selected else s.objects:
                for modifier in obj.modifiers:
                    modifier.show_render = False
        options = {}
        if yup and "convert_orientation" in bpy.ops.wm.usd_export.get_rna_type().properties:
            options.update(convert_orientation=True, export_global_forward_selection="NEGATIVE_Z",
                           export_global_up_selection="Y")
        return bpy.ops.wm.usd_export(filepath=file, selected_objects_only=selected, **options)
    op = bpy.ops.wm.obj_export if fmt == "obj" else bpy.ops.wm.stl_export
    return op(filepath=file, export_selected_objects=selected, apply_modifiers=apply,
              forward_axis="NEGATIVE_Z" if yup else "NEGATIVE_Y", up_axis="Y" if yup else "Z")

def main():
    if action == "get_blender_version":
        engines = []
        candidates = {"BLENDER_EEVEE", "BLENDER_EEVEE_NEXT", "BLENDER_WORKBENCH", "CYCLES"}
        candidates.update(t.bl_idname for t in bpy.types.RenderEngine.__subclasses__() if hasattr(t, "bl_idname"))
        for name in sorted(candidates):
            try:
                bpy.context.scene.render.engine = name
                engines.append(name)
            except TypeError:
                pass
        return dict(binary_path=bpy.app.binary_path, version=bpy.app.version_string,
                    version_tuple=bpy.app.version, render_engines=engines)
    if "blend_path" in a:
        if "FINISHED" not in bpy.ops.wm.open_mainfile(filepath=a["blend_path"], load_ui=False, use_scripts=False):
            raise RuntimeError("Could not open blend file")
    s = bpy.context.scene
    if action == "get_scene_info":
        return info(s)
    if action == "validate_scene":
        return validate(s)
    if action == "execute_blender_code":
        return run_code(a)
    out = Path(a["output_path"])
    if action == "create_blend_file":
        if out.exists() and not a.get("overwrite"):
            raise FileExistsError(str(out))
        create(s, a)
        save(str(out))
        return dict(output_path=str(out), **info(s))
    out.parent.mkdir(parents=True, exist_ok=True)
    before = out.stat().st_mtime_ns if out.exists() else None
    status = render(s, out) if action == "render_preview" else export(s, out)
    if "FINISHED" not in status or not out.is_file() or not out.stat().st_size or out.stat().st_mtime_ns == before:
        raise RuntimeError("No new output at " + str(out))
    return dict(output_path=str(out), size=out.stat().st_size)

try:
    result = main()
except Exception:
    traceback.print_exc()
    result = dict(error=traceback.format_exc())
print("\n${begin}" + json.dumps(result, allow_nan=False).replace("<", r"\u003c") + "${end}", flush=True)
`;

const liveBridgeScript = sharedHelpers + String.raw`
import contextlib, hmac, io, queue, socket, threading, time

_cfg_path = sys.argv[sys.argv.index("--") + 1]
try:
    with open(_cfg_path, encoding="utf8") as _f:
        _cfg = json.load(_f)
finally:
    try:
        os.unlink(_cfg_path)
    except OSError:
        pass

_token = str(_cfg["token"])
_ready_path = Path(_cfg["ready_path"])
_state = {
    "watch_file": bool(_cfg.get("watch_file", True)),
    "shading": _cfg.get("shading") or "MATERIAL",
    "shading_applied": False,
    "watched_path": _cfg.get("blend_path") or (os.path.abspath(bpy.data.filepath) if bpy.data.filepath else None),
    "last_mtime_ns": None,
    "last_check": 0.0,
}

def _record_mtime(file_path):
    if not file_path:
        return
    p = os.path.abspath(file_path)
    _state["watched_path"] = p
    try:
        _state["last_mtime_ns"] = os.stat(p).st_mtime_ns
    except OSError:
        _state["last_mtime_ns"] = None

_record_mtime(_state["watched_path"])

def _refresh_viewports(apply_shading=False, frame_all=False):
    wm = getattr(bpy.context, "window_manager", None)
    if not wm:
        return
    shading = _state["shading"]
    for win in wm.windows:
        screen = win.screen
        if not screen:
            continue
        for area in screen.areas:
            if area.type == "VIEW_3D":
                if apply_shading and shading:
                    for space in area.spaces:
                        if space.type == "VIEW_3D":
                            space.shading.type = shading
                if frame_all:
                    region = next((r for r in area.regions if r.type == "WINDOW"), None)
                    if region:
                        try:
                            with bpy.context.temp_override(window=win, area=area, region=region):
                                bpy.ops.view3d.view_all()
                        except Exception:
                            pass
            area.tag_redraw()

def _open_if_needed(blend_path, force=False):
    if not blend_path:
        return
    target = os.path.abspath(blend_path)
    current = os.path.abspath(bpy.data.filepath) if bpy.data.filepath else ""
    if force or current != target:
        if "FINISHED" not in bpy.ops.wm.open_mainfile(filepath=target, load_ui=False, use_scripts=False):
            raise RuntimeError("Could not open blend file: " + target)
        _record_mtime(target)
        _refresh_viewports(apply_shading=True, frame_all=True)

def _handle(req):
    action = req.get("action")
    a = req.get("args") or {}
    if action == "open_blend":
        if "watch_file" in a:
            _state["watch_file"] = bool(a["watch_file"])
        if a.get("shading"):
            _state["shading"] = a["shading"]
            _state["shading_applied"] = False
        _open_if_needed(a.get("blend_path"), force=False)
        _refresh_viewports(apply_shading=not _state["shading_applied"], frame_all=bool(a.get("blend_path")))
        _state["shading_applied"] = True
        return dict(mode="live", blend_path=bpy.data.filepath or None, watch_file=_state["watch_file"], shading=_state["shading"])
    if action == "get_scene_info":
        _open_if_needed(a.get("blend_path"))
        return dict(mode="live", **info(bpy.context.scene))
    if action == "validate_scene":
        _open_if_needed(a.get("blend_path"))
        return dict(mode="live", **validate(bpy.context.scene))
    if action == "create_blend_file":
        out = Path(a["output_path"])
        if out.exists() and not a.get("overwrite"):
            raise FileExistsError(str(out))
        create(bpy.context.scene, a)
        save(str(out))
        _record_mtime(str(out))
        _refresh_viewports(apply_shading=True, frame_all=True)
        _state["shading_applied"] = True
        return dict(mode="live", output_path=str(out), **info(bpy.context.scene))
    if action == "execute_blender_code":
        had_meshes = any(o.type == "MESH" for o in bpy.context.scene.objects)
        _open_if_needed(a.get("blend_path"))
        out_buf, err_buf = io.StringIO(), io.StringIO()
        err_text = None
        res = dict(saved_path=None, objects=[])
        try:
            with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                res = run_code(a)
        except Exception:
            traceback.print_exc(file=err_buf)
            err_text = traceback.format_exc()
        saved = res.get("saved_path") or (os.path.abspath(bpy.data.filepath) if bpy.data.filepath else None)
        if res.get("saved_path"):
            _record_mtime(res["saved_path"])
        elif bpy.data.filepath and not _state["watched_path"]:
            _record_mtime(bpy.data.filepath)
        has_meshes = any(o.type == "MESH" for o in bpy.context.scene.objects)
        _refresh_viewports(apply_shading=not _state["shading_applied"], frame_all=(not had_meshes and has_meshes))
        _state["shading_applied"] = True
        out = dict(mode="live", saved_path=res.get("saved_path"), objects=res.get("objects") or objects(),
                   exit_code=1 if err_text else 0, stdout=out_buf.getvalue(), stderr=err_buf.getvalue())
        if err_text:
            out["error"] = err_text
        return out
    raise ValueError("Unsupported live action: " + str(action))

_jobs = queue.Queue()

def _poll_queue():
    try:
        while True:
            req, done, box = _jobs.get_nowait()
            try:
                box["response"] = _handle(req)
            except Exception:
                box["response"] = dict(error=traceback.format_exc())
            finally:
                done.set()
    except queue.Empty:
        pass
    if _state["watch_file"] and _state["watched_path"]:
        now = time.monotonic()
        if now - _state["last_check"] >= 1.0:
            _state["last_check"] = now
            wp = _state["watched_path"]
            try:
                st = os.stat(wp)
                if st.st_size > 0 and _state["last_mtime_ns"] is not None and st.st_mtime_ns != _state["last_mtime_ns"]:
                    bpy.ops.wm.open_mainfile(filepath=wp, load_ui=False, use_scripts=False)
                    _state["last_mtime_ns"] = st.st_mtime_ns
                    _refresh_viewports(apply_shading=False, frame_all=False)
            except Exception:
                pass
    return 0.05

_server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
_server.bind(("127.0.0.1", 0))
_server.listen(8)
_port = _server.getsockname()[1]

def _accept_loop():
    while True:
        try:
            conn, _ = _server.accept()
        except OSError:
            break
        with conn:
            conn.settimeout(310)
            data = b""
            try:
                while b"\n" not in data and len(data) < 16 * 1024 * 1024:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                line = data.split(b"\n", 1)[0]
                req = json.loads(line.decode("utf8"))
                if not hmac.compare_digest(str(req.get("token", "")), _token):
                    reply = dict(error="Unauthorized")
                else:
                    done = threading.Event()
                    box = {}
                    _jobs.put((req, done, box))
                    if done.wait(300):
                        reply = box["response"]
                    else:
                        reply = dict(error="Timed out waiting for Blender main thread")
            except Exception as exc:
                reply = dict(error=str(exc))
            try:
                conn.sendall((json.dumps(reply, allow_nan=False) + "\n").encode("utf8"))
            except OSError:
                pass

threading.Thread(target=_accept_loop, daemon=True).start()
bpy.app.timers.register(_poll_queue, first_interval=0.05, persistent=True)
_refresh_viewports(apply_shading=True, frame_all=bool(_state["watched_path"]))
_state["shading_applied"] = True

_tmp_ready = _ready_path.with_suffix(".tmp")
_tmp_ready.write_text(json.dumps(dict(port=_port, pid=os.getpid())), encoding="utf8")
os.replace(_tmp_ready, _ready_path)
`;

const gui = new Map();
const jobs = new Set();
let liveSession = null;
let closing = false;

function launch(args, headless) {
  if (closing) throw Error('Server shutting down');
  const child = spawn(binary, args, {
    shell: false, windowsHide: true, stdio: headless ? ['ignore', 'pipe', 'pipe'] : 'ignore',
  });
  if (headless) jobs.add(child);
  else if (child.pid) gui.set(child.pid, child);
  child.once('close', () => {
    jobs.delete(child);
    gui.delete(child.pid);
  });
  return child;
}

async function stop(child) {
  if (!child || child.exitCode !== null || child.signalCode !== null || !child.pid) return;
  const exited = once(child, 'exit');
  child.kill('SIGTERM');
  const force = setTimeout(() => child.kill('SIGKILL'), 3000);
  try {
    await exited;
  } finally {
    clearTimeout(force);
  }
}

function sendBridge(session, action, args, timeoutSec = 120) {
  return new Promise((resolve, reject) => {
    const socket = net.createConnection({ host: '127.0.0.1', port: session.port });
    let buffer = '';
    let settled = false;
    let sent = false;
    const finish = (err, value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      socket.destroy();
      if (err) reject(Object.assign(err, { sent }));
      else resolve(value);
    };
    const timer = setTimeout(() => finish(Error('Live Blender bridge timed out after ' + timeoutSec + ' seconds')), timeoutSec * 1000);
    socket.on('error', err => finish(err));
    socket.on('connect', () => {
      sent = true;
      socket.write(JSON.stringify({ token: session.token, action, args }) + '\n');
    });
    socket.setEncoding('utf8').on('data', chunk => {
      buffer += chunk;
      const idx = buffer.indexOf('\n');
      if (idx >= 0) {
        try {
          finish(null, JSON.parse(buffer.slice(0, idx)));
        } catch (err) {
          finish(err);
        }
      }
    });
    socket.on('end', () => {
      if (!settled) finish(Error('Live Blender bridge closed unexpectedly'));
    });
  });
}

async function clearLiveSession(session) {
  if (liveSession === session) liveSession = null;
  if (session?.dir) await rm(session.dir, { recursive: true, force: true });
}

async function startLiveSession({ blend_path, watch_file = true, shading = 'MATERIAL' } = {}) {
  if (process.platform === 'linux' && !process.env.DISPLAY && !process.env.WAYLAND_DISPLAY) {
    throw Error('No GUI display detected (DISPLAY/WAYLAND_DISPLAY unset); cannot start live watch mode.');
  }
  if (liveSession && liveSession.child.exitCode === null && liveSession.child.signalCode === null) {
    try {
      await sendBridge(liveSession, 'open_blend', { blend_path, watch_file, shading }, 30);
      if (blend_path) liveSession.blendPath = blend_path;
      return {
        pid: liveSession.pid, port: liveSession.port, live: true, reused: true,
        blend_path: liveSession.blendPath || null, watch_file, shading,
      };
    } catch {
      await clearLiveSession(liveSession);
    }
  }
  const dir = await mkdtemp(path.join(tmpdir(), 'harness-blender-live-'));
  await chmod(dir, 0o700);
  const bridgePath = path.join(dir, 'live_bridge.py');
  const configPath = path.join(dir, 'config.json');
  const readyPath = path.join(dir, 'ready.json');
  const token = randomBytes(32).toString('hex');
  await writeFile(bridgePath, liveBridgeScript, { mode: 0o600 });
  await writeFile(configPath, JSON.stringify({
    token, ready_path: readyPath, watch_file, shading, blend_path: blend_path || null,
  }), { mode: 0o600 });
  const argv = ['--disable-autoexec', ...(blend_path ? [blend_path] : []), '--python', bridgePath, '--', configPath];
  const child = launch(argv, false);
  let exitedEarly = false;
  let exitCode = null;
  const session = { child, pid: child.pid, port: null, token, dir, blendPath: blend_path || null };
  child.once('close', code => {
    exitedEarly = true;
    exitCode = code;
    clearLiveSession(session).catch(() => {});
  });
  try {
    await once(child, 'spawn');
    session.pid = child.pid;
    const deadline = Date.now() + 20000;
    while (Date.now() < deadline) {
      if (exitedEarly) throw Error(`Blender exited early (code ${exitCode}) before live bridge started`);
      try {
        const info = JSON.parse(await readFile(readyPath, 'utf8'));
        if (Number.isInteger(info.port) && info.port > 0) {
          session.port = info.port;
          liveSession = session;
          return {
            pid: session.pid, port: session.port, live: true, reused: false,
            blend_path: blend_path || null, watch_file, shading, command: [binary, ...argv],
          };
        }
      } catch {
        // Ready file not written yet.
      }
      await new Promise(r => setTimeout(r, 100));
    }
    throw Error('Timed out waiting for Blender live watch bridge to become ready');
  } catch (err) {
    await stop(child);
    await rm(dir, { recursive: true, force: true });
    throw err;
  }
}

async function callLive(name, args) {
  const session = liveSession;
  const timeoutSec = args.timeout_sec ?? 120;
  let reply;
  try {
    reply = await sendBridge(session, name, args, timeoutSec);
  } catch (err) {
    // Blender may still run a request it received; running it again here could apply it twice.
    if (err.sent) {
      throw Error(`${err.message}. The live Blender may still be running this request, so it was not retried; `
        + 'check the scene before sending it again, or call stop_blender if it is stuck.');
    }
    process.stderr.write(`[blender-mcp] live bridge unavailable (${err.message}); falling back to headless.\n`);
    await clearLiveSession(session);
    return run(name, args);
  }
  if (name === 'execute_blender_code') return reply;
  if (reply.error) throw Error(reply.error);
  return reply;
}

async function run(name, args) {
  const dir = await mkdtemp(path.join(tmpdir(), 'harness-blender-'));
  let timer;
  try {
    const source = path.join(dir, 'command.py');
    const payload = path.join(dir, 'arguments.json');
    await writeFile(source, script);
    await writeFile(payload, JSON.stringify([name, args]));
    const child = launch(['--background', '--factory-startup', '--disable-autoexec',
      '--python-exit-code', '1', '--python', source, '--', payload], true);
    let stdout = '', stderr = '', timedOut = false;
    child.stdout.setEncoding('utf8').on('data', chunk => { stdout = (stdout + chunk).slice(-16 * 1024 ** 2); });
    child.stderr.setEncoding('utf8').on('data', chunk => { stderr = (stderr + chunk).slice(-(1024 ** 2)); });
    const seconds = args.timeout_sec ?? 120;
    timer = setTimeout(() => {
      timedOut = true;
      child.kill('SIGKILL');
    }, seconds * 1000);
    const [code] = await once(child, 'close');
    const start = stdout.lastIndexOf(begin);
    const finish = stdout.indexOf(end, start);
    const data = start >= 0 && finish > start ? JSON.parse(stdout.slice(start + begin.length, finish)) : {};
    if (start >= 0 && finish > start) stdout = stdout.slice(0, start) + stdout.slice(finish + end.length);
    if (timedOut) data.error = 'Blender timed out after ' + seconds + ' seconds';
    if (code !== 0 || start < 0 || finish < 0) data.error ??= stderr || stdout || 'Blender exited without a result';
    if (name === 'execute_blender_code') {
      return { saved_path: null, objects: [], ...data, exit_code: code || (data.error ? 1 : 0), stdout, stderr };
    }
    if (data.error) throw Error(data.error);
    return data;
  } finally {
    clearTimeout(timer);
    await rm(dir, { recursive: true, force: true });
  }
}

async function call(name, input) {
  const args = argumentsFor(name, input);
  if (name === 'list_blend_files') return listFiles(args);
  if (name === 'stop_blender') {
    if (args.pid !== undefined && !gui.has(args.pid)) throw Error('Unknown Blender PID');
    const children = args.pid === undefined ? [...gui.values()] : [gui.get(args.pid)];
    await Promise.all(children.map(stop));
    if (liveSession && (args.pid === undefined || args.pid === liveSession.pid)) {
      await clearLiveSession(liveSession);
    }
    return { stopped: children.map(child => child.pid) };
  }
  if (args.blend_path && !(await stat(args.blend_path)).isFile()) throw Error('Expected a .blend file');
  if (args.script_path && !(await stat(args.script_path)).isFile()) throw Error('Expected a .py file');
  if (name === 'open_in_blender') {
    if (args.live) return startLiveSession(args);
    const argv = ['--disable-autoexec', ...(args.blend_path ? [args.blend_path] : [])];
    const child = launch(argv, false);
    await once(child, 'spawn');
    return { pid: child.pid, live: false, command: [binary, ...argv] };
  }
  if (liveEnv && !liveSession && !args.headless && (name === 'create_blend_file' || name === 'execute_blender_code')) {
    try {
      await startLiveSession({ blend_path: args.blend_path });
    } catch (err) {
      process.stderr.write(`[blender-mcp] BLENDER_LIVE_WATCH disabled for this call (${err.message}).\n`);
    }
  }
  if (liveSession && !args.headless && liveActions.has(name)) {
    return callLive(name, args);
  }
  return run(name, args);
}

function send(message) {
  process.stdout.write(JSON.stringify({ jsonrpc: '2.0', ...message }) + '\n');
}

async function handle(line) {
  let request;
  try {
    request = JSON.parse(line);
  } catch {
    return send({ id: null, error: { code: -32700, message: 'Parse error' } });
  }
  if (request?.jsonrpc !== '2.0' || typeof request.method !== 'string') {
    return send({ id: null, error: { code: -32600, message: 'Invalid request' } });
  }
  const { id, method, params } = request;
  if (id === undefined || method === 'notifications/initialized') return;
  switch (method) {
    case 'initialize':
      return send({ id, result: { protocolVersion: params?.protocolVersion ?? '2025-06-18',
        capabilities: { tools: {} }, serverInfo: { name: 'harness-blender-mcp', version: '1.0.0' } } });
    case 'ping': return send({ id, result: {} });
    case 'tools/list': return send({ id, result: { tools } });
    case 'tools/call': {
      try {
        const value = await call(params?.name, params?.arguments ?? {});
        return send({ id, result: { content: [{ type: 'text', text: JSON.stringify(value) }], isError: !!value.error } });
      } catch (error) {
        return send({ id, result: { content: [{ type: 'text', text: error.message }], isError: true } });
      }
    }
    default: send({ id, error: { code: -32601, message: 'Method not found' } });
  }
}

const input = createInterface({ input: process.stdin, crlfDelay: Infinity });
async function shutdown() {
  if (closing) return;
  closing = true;
  input.close();
  process.stdin.pause();
  const activeLive = liveSession;
  await Promise.allSettled([...gui.values(), ...jobs].map(stop));
  await clearLiveSession(activeLive);
}
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
for await (const line of input) {
  if (closing) break;
  if (line.trim()) await handle(line);
}
await shutdown();
