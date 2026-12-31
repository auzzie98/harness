import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp, readdir, rm, stat, writeFile } from 'node:fs/promises';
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
const formats = ['glb', 'gltf', 'fbx', 'obj', 'stl', 'usd'];
function tool(name, description, properties, required = []) {
  return { name, description, inputSchema: { type: 'object', properties, required, additionalProperties: false } };
}

const tools = [
  tool('get_blender_version', 'Report Blender binary, version and registered render engines.', {}),
  tool('list_blend_files', 'Find .blend files below a directory (default current directory).', {
    directory: string, max_depth: { ...integer, minimum: 0 },
  }),
  tool('get_scene_info', 'Inspect scenes, objects, materials, render settings and missing files.', blend, ['blend_path']),
  tool('create_blend_file', 'Save a new .blend file. Defaults to a studio setup.', {
    ...output, preset: choice('empty', 'studio', 'turntable', 'game_asset'), overwrite: boolean,
  }, ['output_path']),
  tool('execute_blender_code', 'Run trusted Python with full user privileges. Save only with save_path or save=true.', {
    code: string, ...blend, save_path: string, save: boolean, timeout_sec: bounded(120, 300),
  }, ['code']),
  tool('render_preview', 'Render a PNG without saving scene changes. Auto uses CPU Cycles.', {
    ...blend, ...output, engine: choice('auto', 'CYCLES', 'EEVEE', 'WORKBENCH'),
    width: bounded(800, 2048), height: bounded(600, 2048), samples: bounded(16, 128),
    view: choice('camera', 'iso', 'front', 'side', 'top'), frame: integer,
  }, ['blend_path']),
  tool('export_model', 'Export the scene or selected objects in the given format (default from extension).', {
    ...blend, ...output, format: choice(...formats), objects: { type: 'array', items: string, minItems: 1 },
    collection: string, apply_modifiers: boolean, yup: boolean,
  }, ['blend_path', 'output_path']),
  tool('validate_scene', 'Check scale, geometry, textures, camera, lights and polygon counts.', blend, ['blend_path']),
  tool('open_in_blender', 'Launch a tracked Blender GUI instance.', blend),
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
  if (args.save && !args.save_path && !args.blend_path) throw Error('Saving requires save_path or blend_path');
  if (name === 'render_preview') args.output_path ??= args.blend_path.replace(/\.blend$/i, '') + '.preview.png';
  if (name === 'export_model') {
    args.format ??= path.extname(args.output_path).slice(1).toLowerCase();
    if (!formats.includes(args.format)) throw Error('Unsupported export format');
  }
  const extension = name === 'render_preview' ? 'png' : args.format || 'blend';
  for (const key of ['blend_path', 'save_path', 'output_path']) {
    const ext = key === 'output_path' ? extension : 'blend';
    if (args[key] && path.extname(args[key]).toLowerCase() !== '.' + ext) throw Error(key + ' must end in .' + ext);
  }
  return args;
}

async function listFiles({ directory = '.', max_depth = Infinity }) {
  const root = path.resolve(directory);
  const skip = new Set(['.git', 'node_modules', '.venv', '__pycache__', '.runtime']);
  const files = [];
  async function walk(dir, depth) {
    for (const entry of await readdir(dir, { withFileTypes: true })) {
      const file = path.join(dir, entry.name);
      if (entry.isDirectory() && depth < max_depth && !skip.has(entry.name)) await walk(file, depth + 1);
      if (entry.isFile() && /\.blend$/i.test(entry.name)) {
        const { size, mtime } = await stat(file);
        files.push({ path: path.relative(root, file), size, mtime });
      }
    }
  }
  await walk(root, 0);
  return { directory: root, files };
}

const begin = '<<<HARNESS_BLENDER_JSON>>>';
const end = '<<<END_HARNESS_BLENDER_JSON>>>';
const script = String.raw`
import bpy, bmesh, mathutils
import json, math, os, sys, traceback
from pathlib import Path
from mathutils import Vector

with open(sys.argv[sys.argv.index("--") + 1], encoding="utf8") as f:
    action, a = json.load(f)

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

def create(s):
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

def save(file):
    Path(file).parent.mkdir(parents=True, exist_ok=True)
    if "FINISHED" not in bpy.ops.wm.save_as_mainfile(filepath=file, check_existing=False):
        raise RuntimeError("Could not save " + file)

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
        scope = dict(bpy=bpy, mathutils=mathutils, bmesh=bmesh, __name__="__main__")
        exec(compile(a["code"], "<blender-code>", "exec"), scope)
        bpy.context.view_layer.update()
        saved = a.get("save_path") or (a.get("blend_path") if a.get("save") else None)
        if saved:
            save(saved)
        return dict(saved_path=saved, objects=objects())
    out = Path(a["output_path"])
    if action == "create_blend_file":
        if out.exists() and not a.get("overwrite"):
            raise FileExistsError(str(out))
        create(s)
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

const gui = new Map();
const jobs = new Set();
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
  if (child.exitCode !== null || child.signalCode !== null || !child.pid) return;
  const exited = once(child, 'exit');
  child.kill('SIGTERM');
  const force = setTimeout(() => child.kill('SIGKILL'), 3000);
  try {
    await exited;
  } finally {
    clearTimeout(force);
  }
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
    return { stopped: children.map(child => child.pid) };
  }
  if (args.blend_path && !(await stat(args.blend_path)).isFile()) throw Error('Expected a .blend file');
  if (name === 'open_in_blender') {
    const argv = args.blend_path ? [args.blend_path] : [];
    const child = launch(argv, false);
    await once(child, 'spawn');
    return { pid: child.pid, command: [binary, ...argv] };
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
  await Promise.allSettled([...gui.values(), ...jobs].map(stop));
}
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
for await (const line of input) {
  if (closing) break;
  if (line.trim()) await handle(line);
}
await shutdown();
