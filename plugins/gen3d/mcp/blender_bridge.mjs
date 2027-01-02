/**
 * Blender discovery, headless game-asset post-processing, and gated Live View.
 */

import { spawn, spawnSync } from 'node:child_process';
import { once } from 'node:events';
import { existsSync, readdirSync } from 'node:fs';
import { mkdtemp, rm, stat, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';

export const LIVE_VIEW_LOCAL_WARNING =
  'WARNING: Blender Live View is experimental and consumes extra GPU VRAM (~1-2 GiB) alongside local LLM/3D workloads. Recommended primarily with BYO API or 16+ GiB VRAM.';

export const SUPPORTED_INPUT_EXTS = new Set(['.glb', '.gltf', '.obj', '.fbx', '.stl']);
export const SUPPORTED_EXPORT_FORMATS = new Set(['glb', 'gltf', 'fbx', 'obj', 'stl', 'usd']);

const liveProcs = new Set();
// Resolved asset path -> { pid, launchedAt } for Blender windows launched by openGeneratedInBlender.
const openedAssets = new Map();
const pendingLaunches = new Map();
const WINDOWS_ALIVE_GRACE_MS = 20000;

function isPidAlive(pid, launchedAt = 0) {
  if (!pid) return false;
  if (process.platform === 'win32') return Date.now() - launchedAt < WINDOWS_ALIVE_GRACE_MS;
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
}

export function isBlenderLiveViewEnabled() {
  return (process.env.GEN3D_BLENDER_LIVE_VIEW || '').trim().toLowerCase() === 'true';
}

export function isAutoOpenOnCompleteEnabled() {
  const raw = (process.env.GEN3D_OPEN_ON_COMPLETE ?? 'true').trim().toLowerCase();
  if (raw === '') return true;
  return raw !== 'false' && raw !== '0';
}

export function getBlenderLiveViewWarnings() {
  const warnings = [];
  const isLocal = (process.env.HARNESS_RUN_MODE || '').trim().toLowerCase() === 'local';
  if (isBlenderLiveViewEnabled() && isLocal) {
    warnings.push(LIVE_VIEW_LOCAL_WARNING);
  }
  return warnings;
}

function findBlenderCandidates() {
  const candidates = [];
  if (process.env.BLENDER_PATH) candidates.push(process.env.BLENDER_PATH);
  candidates.push('blender');
  if (process.platform === 'linux') {
    candidates.push('/snap/bin/blender', '/usr/bin/blender', '/usr/local/bin/blender');
  } else if (process.platform === 'darwin') {
    candidates.push('/Applications/Blender.app/Contents/MacOS/Blender');
  } else if (process.platform === 'win32') {
    const pf = process.env['ProgramFiles'] || 'C:\\Program Files';
    const bfDir = path.join(pf, 'Blender Foundation');
    if (existsSync(bfDir)) {
      try {
        for (const entry of readdirSync(bfDir).sort().reverse()) {
          candidates.push(path.join(bfDir, entry, 'blender.exe'));
        }
      } catch {}
    }
  }
  return candidates;
}

export function discoverBlender() {
  for (const candidate of findBlenderCandidates()) {
    if (path.isAbsolute(candidate) && !existsSync(candidate)) continue;
    const probe = spawnSync(candidate, ['--version'], {
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore'],
      windowsHide: true,
      timeout: 5000,
    });
    if (probe.status === 0) {
      const firstLine = (probe.stdout || '').split(/\r?\n/)[0]?.trim() || 'Blender';
      return { available: true, binary: candidate, version: firstLine };
    }
  }
  return { available: false, binary: null, version: null };
}

const BEGIN_MARK = '<<<GEN3D_BLENDER_JSON>>>';
const END_MARK = '<<<END_GEN3D_BLENDER_JSON>>>';

const POSTPROCESS_SCRIPT = String.raw`
import bpy, json, math, os, sys, traceback
from pathlib import Path
from mathutils import Vector

with open(sys.argv[sys.argv.index("--") + 1], encoding="utf8") as f:
    cfg = json.load(f)

def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)

def import_mesh(filepath):
    ext = Path(filepath).suffix.lower()
    if ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=filepath)
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=filepath)
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=filepath)
    elif ext == ".stl":
        bpy.ops.wm.stl_import(filepath=filepath)
    else:
        raise ValueError(f"Unsupported input format: {ext}")

def mesh_objects():
    return [o for o in bpy.context.scene.objects if o.type == "MESH"]

def total_tris(objs):
    deps = bpy.context.evaluated_depsgraph_get()
    total = 0
    for o in objs:
        ev = o.evaluated_get(deps)
        mesh = ev.to_mesh()
        try:
            mesh.calc_loop_triangles()
            total += len(mesh.loop_triangles)
        finally:
            ev.to_mesh_clear()
    return total

def world_bbox(objs):
    bpy.context.view_layer.update()
    pts = []
    for o in objs:
        for corner in o.bound_box:
            pts.append(o.matrix_world @ Vector(corner))
    if not pts:
        return Vector((0, 0, 0)), Vector((0, 0, 0))
    mn = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    mx = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return mn, mx

def select_only(objs):
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    if objs:
        bpy.context.view_layer.objects.active = objs[0]

def apply_transforms(objs):
    select_only(objs)
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)

def normalize_scale_and_pivot(objs, target_height_m):
    apply_transforms(objs)
    mn, mx = world_bbox(objs)
    size = mx - mn
    if target_height_m and size.z > 1e-6:
        factor = float(target_height_m) / float(size.z)
        for o in objs:
            o.scale = o.scale * factor
            o.location = o.location * factor
        apply_transforms(objs)
        mn, mx = world_bbox(objs)
    cx = (mn.x + mx.x) * 0.5
    cy = (mn.y + mx.y) * 0.5
    cz = mn.z
    offset = Vector((-cx, -cy, -cz))
    for o in objs:
        o.location = o.location + offset
    bpy.context.view_layer.update()
    return world_bbox(objs)

def decimate_to(objs, max_tris):
    cur = total_tris(objs)
    if not max_tris or cur <= max_tris or cur <= 0:
        return cur
    ratio = max(0.02, min(0.99, float(max_tris) / float(cur)))
    for o in objs:
        mod = o.modifiers.new(name="Gen3D_Decimate", type="DECIMATE")
        mod.decimate_type = "COLLAPSE"
        mod.ratio = ratio
        select_only([o])
        bpy.ops.object.modifier_apply(modifier=mod.name)
    bpy.context.view_layer.update()
    return total_tris(objs)

def export_for_engine(out_path, fmt, engine):
    out_path = str(out_path)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    # Engine axis presets
    if engine in ("godot4", "unity", "generic"):
        yup, fwd, up = True, "-Z", "Y"
    elif engine == "unreal":
        yup, fwd, up = False, "X", "Z"
    else:  # arma3 / Z-up
        yup, fwd, up = False, "-Y", "Z"

    if fmt in ("glb", "gltf"):
        return bpy.ops.export_scene.gltf(
            filepath=out_path,
            export_format="GLB" if fmt == "glb" else "GLTF_SEPARATE",
            use_selection=True,
            export_apply=True,
            export_yup=yup,
        )
    if fmt == "fbx":
        return bpy.ops.export_scene.fbx(
            filepath=out_path,
            use_selection=True,
            use_mesh_modifiers=True,
            axis_forward=fwd,
            axis_up=up,
        )
    if fmt == "usd":
        opts = {}
        if yup and "convert_orientation" in bpy.ops.wm.usd_export.get_rna_type().properties:
            opts.update(
                convert_orientation=True,
                export_global_forward_selection="NEGATIVE_Z",
                export_global_up_selection="Y",
            )
        return bpy.ops.wm.usd_export(filepath=out_path, selected_objects_only=True, **opts)
    op = bpy.ops.wm.obj_export if fmt == "obj" else bpy.ops.wm.stl_export
    fwd_obj = "NEGATIVE_Z" if fwd == "-Z" else ("NEGATIVE_Y" if fwd == "-Y" else "X")
    return op(
        filepath=out_path,
        export_selected_objects=True,
        apply_modifiers=True,
        forward_axis=fwd_obj,
        up_axis=up,
    )

def main():
    clear_scene()
    import_mesh(cfg["input_path"])
    objs = mesh_objects()
    if not objs:
        raise RuntimeError("No mesh objects found in input file.")

    tris_before = total_tris(objs)
    mn_b, mx_b = world_bbox(objs)
    dims_before = [round(mx_b.x - mn_b.x, 4), round(mx_b.y - mn_b.y, 4), round(mx_b.z - mn_b.z, 4)]

    mn_a, mx_a = normalize_scale_and_pivot(objs, cfg.get("target_height_m"))
    max_tris = cfg.get("max_triangles")
    tris_after = decimate_to(objs, max_tris) if max_tris else tris_before
    dims_after = [round(mx_a.x - mn_a.x, 4), round(mx_a.y - mn_a.y, 4), round(mx_a.z - mn_a.z, 4)]

    # Export primary (LOD0)
    out_path = Path(cfg["output_path"])
    fmt = cfg["format"]
    engine = cfg["target_engine"]
    select_only(objs)
    export_for_engine(out_path, fmt, engine)
    if not out_path.is_file() or out_path.stat().st_size == 0:
        raise RuntimeError(f"Export failed or produced empty file: {out_path}")

    lods = [dict(lod="LOD0", path=str(out_path), triangles=tris_after, size_bytes=out_path.stat().st_size)]

    if cfg.get("generate_lods"):
        for lod_name, ratio in [("LOD1", 0.5), ("LOD2", 0.25)]:
            dups = []
            for o in objs:
                d = o.copy()
                d.data = o.data.copy()
                bpy.context.scene.collection.objects.link(d)
                dups.append(d)
            target = max(12, int(tris_after * ratio))
            lod_tris = decimate_to(dups, target)
            lod_path = out_path.with_name(f"{out_path.stem}_{lod_name}{out_path.suffix}")
            select_only(dups)
            export_for_engine(lod_path, fmt, engine)
            for d in dups:
                bpy.data.objects.remove(d, do_unlink=True)
            if not lod_path.is_file() or lod_path.stat().st_size == 0:
                raise RuntimeError(f"{lod_name} export failed or produced empty file: {lod_path}")
            lods.append(dict(
                lod=lod_name,
                path=str(lod_path),
                triangles=lod_tris,
                size_bytes=lod_path.stat().st_size,
            ))

    return dict(
        ok=True,
        input_path=cfg["input_path"],
        output_path=str(out_path),
        format=fmt,
        target_engine=engine,
        mesh_count=len(objs),
        triangles_before=tris_before,
        triangles_after=tris_after,
        dimensions_before_m=dims_before,
        dimensions_after_m=dims_after,
        pivot="base_center_z0",
        lods=lods,
    )

try:
    result = main()
except Exception:
    traceback.print_exc()
    result = dict(ok=False, error=traceback.format_exc())
print("\n${BEGIN_MARK}" + json.dumps(result, allow_nan=False) + "${END_MARK}", flush=True)
`;

export async function postprocessGameAsset(opts) {
  const blender = discoverBlender();
  if (!blender.available || !blender.binary) {
    throw Error('Blender was not found. Install Blender or set BLENDER_PATH to run postprocess_game_asset.');
  }
  const inputPath = path.resolve(opts.input_path);
  const inputStat = await stat(inputPath).catch(() => null);
  if (!inputStat?.isFile()) {
    throw Error(`Input mesh file not found: ${inputPath}`);
  }
  const inExt = path.extname(inputPath).toLowerCase();
  if (!SUPPORTED_INPUT_EXTS.has(inExt)) {
    throw Error(`Unsupported input format "${inExt}". Supported: ${[...SUPPORTED_INPUT_EXTS].join(', ')}.`);
  }

  const targetEngine = opts.target_engine || 'godot4';
  const defaultFmt = targetEngine === 'unreal' || targetEngine === 'unity' ? 'fbx' : 'glb';
  const format = (opts.format || (opts.output_path ? path.extname(opts.output_path).slice(1).toLowerCase() : '') || defaultFmt).toLowerCase();
  if (!SUPPORTED_EXPORT_FORMATS.has(format)) {
    throw Error(`Unsupported export format "${format}". Supported: ${[...SUPPORTED_EXPORT_FORMATS].join(', ')}.`);
  }

  const outputPath = path.resolve(
    opts.output_path || inputPath.replace(/\.[^.]+$/, '') + `.${targetEngine}.${format}`
  );

  const payload = await runBlenderScript(
    blender,
    POSTPROCESS_SCRIPT,
    {
      input_path: inputPath,
      output_path: outputPath,
      target_engine: targetEngine,
      target_height_m: opts.target_height_m ?? null,
      max_triangles: opts.max_triangles ?? null,
      generate_lods: Boolean(opts.generate_lods),
      format,
    },
    opts.timeout_sec ?? 180,
    'post-processing'
  );
  return { ...payload, blender_version: blender.version, warnings: [] };
}

async function runBlenderScript(blender, script, config, timeoutSec, what) {
  const dir = await mkdtemp(path.join(tmpdir(), 'harness-gen3d-blender-'));
  let timer;
  try {
    const scriptPath = path.join(dir, 'job.py');
    const cfgPath = path.join(dir, 'config.json');
    await writeFile(scriptPath, script, 'utf8');
    await writeFile(cfgPath, JSON.stringify(config), 'utf8');

    const child = spawn(
      blender.binary,
      ['--background', '--factory-startup', '--disable-autoexec', '--python-exit-code', '1', '--python', scriptPath, '--', cfgPath],
      { shell: false, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] }
    );
    let stdout = '';
    let stderr = '';
    let timedOut = false;
    child.stdout.setEncoding('utf8').on('data', c => { stdout = (stdout + c).slice(-4 * 1024 * 1024); });
    child.stderr.setEncoding('utf8').on('data', c => { stderr = (stderr + c).slice(-1024 * 1024); });

    timer = setTimeout(() => {
      timedOut = true;
      try { child.kill('SIGKILL'); } catch {}
    }, timeoutSec * 1000);

    const [code] = await once(child, 'close');
    if (timedOut) throw Error(`Blender ${what} timed out after ${timeoutSec}s.`);

    const sIdx = stdout.lastIndexOf(BEGIN_MARK);
    const eIdx = sIdx >= 0 ? stdout.indexOf(END_MARK, sIdx) : -1;
    if (sIdx < 0 || eIdx < 0) {
      throw Error(`Blender exited (code ${code}) without structured output. ${stderr.trim().slice(-600)}`);
    }
    const payload = JSON.parse(stdout.slice(sIdx + BEGIN_MARK.length, eIdx));
    if (!payload.ok || code !== 0) {
      throw Error(payload.error || stderr.trim().slice(-600) || `Blender failed with code ${code}.`);
    }
    return payload;
  } finally {
    clearTimeout(timer);
    await rm(dir, { recursive: true, force: true }).catch(() => {});
  }
}

// Startup script for interactive Blender windows: import (unless a .blend is already loaded),
// smooth shading, vertex-color materials, frame the asset, and switch to Material Preview.
const VIEWER_SCRIPT = String.raw`
import math, shutil, bpy

def _import_asset():
    default_cube = bpy.data.objects.get("Cube")
    if default_cube is not None:
        bpy.data.objects.remove(default_cube, do_unlink=True)
    before = set(bpy.data.objects)
    if ASSET_EXT in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=ASSET_PATH)
    elif ASSET_EXT == ".obj":
        bpy.ops.wm.obj_import(filepath=ASSET_PATH)
    elif ASSET_EXT == ".fbx":
        bpy.ops.import_scene.fbx(filepath=ASSET_PATH)
    elif ASSET_EXT == ".stl":
        bpy.ops.wm.stl_import(filepath=ASSET_PATH)
    return [o for o in bpy.data.objects if o not in before and o.type == "MESH"]

def _smooth(mesh):
    try:
        for poly in mesh.polygons:
            poly.use_smooth = True
        if not getattr(mesh, "has_custom_normals", False) and hasattr(mesh, "set_sharp_from_angle"):
            mesh.set_sharp_from_angle(angle=math.radians(60))
        mesh.update()
    except Exception as exc:
        print("gen3d: smooth shading skipped:", exc)

def _color_layer_name(mesh):
    attrs = getattr(mesh, "color_attributes", None)
    if attrs is not None and len(attrs):
        active = getattr(attrs, "active_color", None)
        return (active or attrs[0]).name
    layers = getattr(mesh, "vertex_colors", None)
    if layers is not None and len(layers):
        return (layers.active or layers[0]).name
    return None

def _has_own_color(mat):
    if mat is None:
        return False
    tree = mat.node_tree
    if tree is None:
        return False
    if any(n.type == "TEX_IMAGE" and n.image for n in tree.nodes):
        return True
    bsdf = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    return bsdf is None or bsdf.inputs["Base Color"].is_linked

def _apply_vertex_colors(obj):
    mesh = obj.data
    layer = _color_layer_name(mesh)
    if not layer or any(_has_own_color(m) for m in mesh.materials):
        return
    mat = bpy.data.materials.new(name="Gen3D_VertexColor")
    try:
        mat.use_nodes = True
    except Exception:
        pass
    nodes = mat.node_tree.nodes
    bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        return
    vcol = nodes.new("ShaderNodeVertexColor")
    vcol.layer_name = layer
    mat.node_tree.links.new(vcol.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.55
    mesh.materials.clear()
    mesh.materials.append(mat)
    for poly in mesh.polygons:
        poly.material_index = 0

_attempts = [0]

def _setup_viewports():
    _attempts[0] += 1
    found = False
    try:
        wm = bpy.context.window_manager
        for win in (wm.windows if wm else []):
            screen = win.screen
            if not screen:
                continue
            for area in screen.areas:
                if area.type != "VIEW_3D":
                    continue
                found = True
                for space in area.spaces:
                    if space.type == "VIEW_3D":
                        try:
                            space.shading.type = "MATERIAL"
                            # Small props (cans, bottles) must not be clipped when zooming in.
                            space.clip_start = 0.005
                        except Exception:
                            pass
                region = next((r for r in area.regions if r.type == "WINDOW"), None)
                if region:
                    try:
                        with bpy.context.temp_override(window=win, area=area, region=region):
                            bpy.ops.view3d.view_selected()
                    except Exception:
                        pass
                area.tag_redraw()
    except Exception:
        pass
    return None if found or _attempts[0] >= 20 else 0.25

try:
    if ASSET_EXT == ".blend":
        meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    else:
        meshes = _import_asset()
        for obj in meshes:
            _smooth(obj.data)
            _apply_vertex_colors(obj)
    if meshes:
        for obj in bpy.context.view_layer.objects:
            obj.select_set(False)
        for obj in meshes:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = meshes[0]
    bpy.app.timers.register(_setup_viewports, first_interval=0.25)
finally:
    shutil.rmtree(TEMP_DIR, ignore_errors=True)
`;

async function writeViewerScript(assetPath, ext) {
  const tempDir = await mkdtemp(path.join(tmpdir(), 'harness-gen3d-open-'));
  const scriptPath = path.join(tempDir, 'open_generated.py');
  const header = [
    `ASSET_PATH = ${JSON.stringify(assetPath)}`,
    `ASSET_EXT = ${JSON.stringify(ext)}`,
    `TEMP_DIR = ${JSON.stringify(tempDir)}`,
  ].join('\n');
  await writeFile(scriptPath, `${header}\n${VIEWER_SCRIPT}`, 'utf8');
  return { tempDir, scriptPath };
}

export async function openGeneratedInBlender(assetPath, opts = {}) {
  if (!assetPath || typeof assetPath !== 'string') {
    return { ok: false, reason: 'invalid_path', message: 'asset_path is required.' };
  }
  const resolved = path.resolve(assetPath);
  const st = await stat(resolved).catch(() => null);
  if (!st?.isFile()) {
    return { ok: false, reason: 'file_not_found', message: `Asset file not found: ${resolved}` };
  }
  if (opts.force !== true) {
    // A concurrent launch of the same asset (auto-open racing open_in_blender) must finish first.
    while (pendingLaunches.has(resolved)) await pendingLaunches.get(resolved).catch(() => {});
    const existing = openedAssets.get(resolved);
    if (existing && isPidAlive(existing.pid, existing.launchedAt)) {
      return {
        ok: true,
        already_open: true,
        pid: existing.pid,
        asset_path: resolved,
        message: 'Blender is already open with this asset.',
      };
    }
  }
  const launch = launchBlenderViewer(resolved);
  pendingLaunches.set(resolved, launch);
  try {
    return await launch;
  } finally {
    if (pendingLaunches.get(resolved) === launch) pendingLaunches.delete(resolved);
  }
}

async function launchBlenderViewer(resolved) {
  const ext = path.extname(resolved).toLowerCase();
  if (ext !== '.blend' && !SUPPORTED_INPUT_EXTS.has(ext)) {
    return {
      ok: false,
      reason: 'unsupported_format',
      message: `Unsupported Blender asset format "${ext}". Use .blend, .glb, .gltf, .obj, .fbx, or .stl.`,
    };
  }
  if (process.platform === 'linux' && !process.env.DISPLAY && !process.env.WAYLAND_DISPLAY) {
    return {
      ok: false,
      reason: 'no_display',
      message: 'No GUI display detected (DISPLAY/WAYLAND_DISPLAY unset); skipping Blender launch.',
    };
  }
  const blender = discoverBlender();
  if (!blender.available || !blender.binary) {
    return {
      ok: false,
      reason: 'blender_missing',
      message: 'Blender was not found. Install Blender or set BLENDER_PATH to open generated models.',
    };
  }

  const { tempDir, scriptPath } = await writeViewerScript(resolved, ext);
  const argv = ext === '.blend' ? ['--disable-autoexec', resolved, '--python', scriptPath] : ['--disable-autoexec', '--python', scriptPath];

  const child = spawn(blender.binary, argv, {
    shell: false,
    windowsHide: false,
    stdio: 'ignore',
    detached: true,
  });
  child.once('close', () => {
    // The viewer script removes this itself unless Blender died before reaching it.
    rm(tempDir, { recursive: true, force: true }).catch(() => {});
    if (openedAssets.get(resolved)?.pid === child.pid) openedAssets.delete(resolved);
  });
  try {
    await once(child, 'spawn');
    openedAssets.set(resolved, { pid: child.pid, launchedAt: Date.now() });
    child.unref();
  } catch (err) {
    await rm(tempDir, { recursive: true, force: true }).catch(() => {});
    return {
      ok: false,
      reason: 'spawn_failed',
      message: `Failed to launch Blender: ${err.message}`,
    };
  }
  return {
    ok: true,
    pid: child.pid,
    blender_version: blender.version,
    asset_path: resolved,
    detached: true,
  };
}

export async function openBlenderLiveView(opts = {}) {
  if (!isBlenderLiveViewEnabled()) {
    return {
      ok: false,
      disabled: true,
      message:
        'Blender Live View is disabled. Enable GEN3D_BLENDER_LIVE_VIEW=true in plugin settings to launch an interactive Live View session (uses ~1-2 GiB extra VRAM in local mode). Use open_in_blender or leave GEN3D_OPEN_ON_COMPLETE=true to automatically open finished models in Blender after GPU handoff completes.',
    };
  }
  const warnings = getBlenderLiveViewWarnings();
  if (process.platform === 'linux' && !process.env.DISPLAY && !process.env.WAYLAND_DISPLAY) {
    return {
      ok: false,
      message: 'No GUI display detected (DISPLAY/WAYLAND_DISPLAY unset); cannot open Blender Live View. When a display is available, open_in_blender can be used instead.',
      warnings,
      fallback: 'open_in_blender',
    };
  }
  const blender = discoverBlender();
  if (!blender.available || !blender.binary) {
    return {
      ok: false,
      message: 'Blender was not found. Install Blender or set BLENDER_PATH to use Live View (or open_in_blender).',
      warnings,
      fallback: 'open_in_blender',
    };
  }

  let argv = [];
  let tempDir = null;
  if (opts.asset_path) {
    const assetPath = path.resolve(opts.asset_path);
    const st = await stat(assetPath).catch(() => null);
    if (!st?.isFile()) {
      return { ok: false, message: `Asset file not found: ${assetPath}`, warnings };
    }
    const ext = path.extname(assetPath).toLowerCase();
    if (ext === '.blend') {
      argv = ['--disable-autoexec', assetPath];
    } else if (SUPPORTED_INPUT_EXTS.has(ext)) {
      const viewer = await writeViewerScript(assetPath, ext);
      tempDir = viewer.tempDir;
      argv = ['--disable-autoexec', '--python', viewer.scriptPath];
    } else {
      return {
        ok: false,
        message: `Unsupported Live View asset format "${ext}". Use .blend, .glb, .gltf, .obj, .fbx, or .stl.`,
        warnings,
      };
    }
  }

  const child = spawn(blender.binary, argv, {
    shell: false,
    windowsHide: false,
    stdio: 'ignore',
    detached: false,
  });
  liveProcs.add(child);
  child.once('close', () => {
    liveProcs.delete(child);
    if (tempDir) rm(tempDir, { recursive: true, force: true }).catch(() => {});
  });
  try {
    await once(child, 'spawn');
  } catch (err) {
    liveProcs.delete(child);
    if (tempDir) await rm(tempDir, { recursive: true, force: true }).catch(() => {});
    return {
      ok: false,
      message: `Failed to launch Blender Live View: ${err.message}. You can fall back to open_in_blender / openGeneratedInBlender.`,
      warnings,
      fallback: 'open_in_blender',
    };
  }
  return {
    ok: true,
    pid: child.pid,
    blender_version: blender.version,
    asset_path: opts.asset_path ? path.resolve(opts.asset_path) : null,
    warnings,
  };
}

export async function stopLiveViewInstances() {
  const procs = [...liveProcs];
  await Promise.allSettled(
    procs.map(async child => {
      if (child.exitCode !== null || child.signalCode !== null) return;
      const exited = once(child, 'exit');
      try { child.kill('SIGTERM'); } catch {}
      const timer = setTimeout(() => {
        try { child.kill('SIGKILL'); } catch {}
      }, 2500);
      try { await exited; } finally { clearTimeout(timer); }
    })
  );
}

export const PROP_SHAPES = ['cylinder_can', 'box_package', 'bottle', 'crate', 'sign_board'];
const PROP_FORMATS = new Set(['glb', 'gltf', 'fbx', 'obj', 'blend']);
const PROP_DEFAULTS = {
  cylinder_can: { height_m: 0.23, radius_m: 0.038 },
  box_package: { height_m: 0.28, width_m: 0.2, depth_m: 0.07 },
  bottle: { height_m: 0.3, radius_m: 0.035 },
  crate: { height_m: 0.5, width_m: 0.5, depth_m: 0.5 },
  sign_board: { height_m: 1.5, width_m: 0.6, depth_m: 0.04 },
};

// Physical width/height of the surface the label covers (must match the Blender geometry below).
function labelLayout(shape, d) {
  const { height_m: h, radius_m: r, width_m: w, depth_m: dp } = d;
  if (shape === 'cylinder_can') {
    const tube = Math.min(0.047 * r, 0.02 * h);
    const lid = Math.min(0.21 * r, 0.05 * h);
    return { aspect: (2 * Math.PI * r) / (h - lid - tube), wrap: true };
  }
  if (shape === 'bottle') return { aspect: (2 * Math.PI * r) / (0.32 * h), wrap: true };
  if (shape === 'box_package') {
    const bevel = 0.03 * Math.min(w, h, dp);
    return { aspect: (w - 2 * bevel) / (h - 2 * bevel), wrap: false };
  }
  if (shape === 'crate') return { aspect: (0.68 * w) / (0.42 * h), wrap: false };
  const board = Math.min(0.62 * w, 0.5 * h);
  const frame = 0.07 * Math.min(w, board);
  return { aspect: (w - 2 * frame) / (board - 2 * frame), wrap: false };
}

const LABEL_SCRIPT = String.raw`
import json, os, sys
from PIL import Image, ImageDraw, ImageFont

with open(sys.argv[1], encoding="utf8") as f:
    cfg = json.load(f)

def rgb(value):
    v = value.lstrip("#")
    if len(v) == 3:
        v = "".join(c * 2 for c in v)
    return tuple(int(v[i:i + 2], 16) for i in (0, 2, 4))

FONT_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
    "/usr/share/fonts/liberation-sans/LiberationSans-Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/Library/Fonts/Arial Bold.ttf",
    "DejaVuSans-Bold.ttf",
    "arialbd.ttf",
]

def load_font(size):
    for candidate in FONT_PATHS:
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()

def fit_font(draw, text, max_w, max_h):
    size = max(8, int(max_h))
    while True:
        font = load_font(size)
        stroke = max(1, size // 18)
        box = draw.textbbox((0, 0), text, font=font, stroke_width=stroke)
        if (box[2] - box[0] <= max_w and box[3] - box[1] <= max_h) or size <= 8:
            return font, stroke
        size = int(size * 0.94)

def centered(draw, text, cx, cy, max_w, max_h, fill, outline):
    font, stroke = fit_font(draw, text, max_w, max_h)
    draw.text((cx, cy), text, font=font, fill=fill, anchor="mm", stroke_width=stroke, stroke_fill=outline)

primary, accent, ink = rgb(cfg["primary_color"]), rgb(cfg["accent_color"]), rgb(cfg["text_color"])
dark = tuple(int(c * 0.55) for c in primary)

# Draw on a canvas with the true surface aspect so circles and glyphs are not distorted.
H = 1024
W = max(256, min(8192, int(round(H * cfg["aspect"]))))
img = Image.new("RGB", (W, H), primary)

shade = Image.new("L", (1, H))
for y in range(H):
    shade.putpixel((0, y), int(95 * abs(y / (H - 1) - 0.42) ** 1.4))
img.paste(Image.new("RGB", (W, H), (0, 0, 0)), (0, 0), shade.resize((W, H)))

draw = ImageDraw.Draw(img)
band = int(H * 0.085)
pin = int(H * 0.014)
for y0 in (0, H - band):
    draw.rectangle([0, y0, W, y0 + band], fill=accent)
draw.rectangle([0, band + pin, W, band + 2 * pin], fill=accent)
draw.rectangle([0, H - band - 2 * pin, W, H - band - pin], fill=accent)

def panel(pw):
    layer = Image.new("RGBA", (pw, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    brand, sub = cfg.get("brand_text") or "", cfg.get("subtitle_text") or ""
    cx = pw / 2
    bw, bh = pw * 0.96, min(H * 0.46, pw * 0.8)
    cy = H * (0.43 if sub else 0.5)
    d.ellipse([cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2], fill=dark, outline=accent, width=max(6, int(H * 0.018)))
    main = brand or sub
    words = main.split()
    if len(words) > 1 and len(main) > 9:
        split = min(range(1, len(words)), key=lambda i: max(len(" ".join(words[:i])), len(" ".join(words[i:]))))
        centered(d, " ".join(words[:split]), cx, cy - bh * 0.17, bw * 0.76, bh * 0.3, ink, (0, 0, 0))
        centered(d, " ".join(words[split:]), cx, cy + bh * 0.17, bw * 0.76, bh * 0.3, ink, (0, 0, 0))
    else:
        centered(d, main, cx, cy, bw * 0.86, bh * 0.55, ink, (0, 0, 0))
    if brand and sub:
        sy = H * 0.76
        d.rounded_rectangle([cx - pw * 0.4, sy - H * 0.065, cx + pw * 0.4, sy + H * 0.065], radius=int(H * 0.06), fill=dark, outline=accent, width=max(3, int(H * 0.008)))
        centered(d, sub, cx, sy, pw * 0.7, H * 0.085, ink, (0, 0, 0))
    return layer

if cfg["wrap"]:
    # Front copy at u=0.5, back copy centred on the seam (split across u=0 / u=1).
    pw = max(64, int(W * 0.46))
    art = panel(pw)
    for center in (W // 2, 0, W):
        img.paste(art, (center - pw // 2, 0), art)
else:
    pw = max(64, int(W * 0.94))
    art = panel(pw)
    img.paste(art, ((W - pw) // 2, 0), art)

img.resize((2048, 1024), Image.LANCZOS).save(cfg["output_path"], "PNG")
`;

function runProcess(command, args, options, timeoutMs) {
  return new Promise(resolve => {
    let stderr = '';
    let child;
    try {
      child = spawn(command, args, { ...options, shell: false, windowsHide: true, stdio: ['ignore', 'ignore', 'pipe'] });
    } catch (err) {
      return resolve({ code: -1, stderr: err.message });
    }
    const timer = setTimeout(() => { try { child.kill('SIGKILL'); } catch {} }, timeoutMs);
    child.stderr.setEncoding('utf8').on('data', c => { stderr = (stderr + c).slice(-4096); });
    child.once('error', err => {
      clearTimeout(timer);
      resolve({ code: -1, stderr: err.message });
    });
    child.once('close', code => {
      clearTimeout(timer);
      resolve({ code, stderr });
    });
  });
}

async function findPilPython() {
  const candidates = [];
  const configured = (process.env.GEN3D_LOCAL_PYTHON || '').trim();
  if (configured) candidates.push(configured);
  const runtimeDir = (process.env.GEN3D_RUNTIME_DIR || '').trim();
  if (runtimeDir) {
    const rel = process.platform === 'win32' ? ['venv', 'Scripts', 'python.exe'] : ['venv', 'bin', 'python'];
    candidates.push(path.join(path.resolve(runtimeDir), ...rel));
  }
  candidates.push(...(process.platform === 'win32' ? ['python', 'python3'] : ['python3', 'python']));
  for (const candidate of candidates) {
    if (path.isAbsolute(candidate) && !existsSync(candidate)) continue;
    const probe = await runProcess(candidate, ['-c', 'from PIL import Image, ImageDraw, ImageFont'], {}, 15000);
    if (probe.code === 0) return candidate;
  }
  return null;
}

async function renderLabelPng(dir, outputPath, config, warnings) {
  const python = await findPilPython();
  if (!python) {
    warnings.push('No Python with Pillow (PIL) found; used Blender 3D text on a solid packaging material instead.');
    return null;
  }
  const scriptPath = path.join(dir, 'label.py');
  const cfgPath = path.join(dir, 'label.json');
  await writeFile(scriptPath, LABEL_SCRIPT, 'utf8');
  await writeFile(cfgPath, JSON.stringify({ ...config, output_path: outputPath }), 'utf8');
  const run = await runProcess(python, [scriptPath, cfgPath], { cwd: dir }, 60000);
  if (run.code === 0 && existsSync(outputPath)) return outputPath;
  warnings.push(`Label rendering failed; used Blender 3D text instead. ${run.stderr.trim().slice(-300)}`);
  return null;
}

const PROP_SCRIPT = String.raw`
import bpy, bmesh, json, math, sys, traceback
from pathlib import Path
from mathutils import Vector

with open(sys.argv[sys.argv.index("--") + 1], encoding="utf8") as f:
    cfg = json.load(f)

SEG = 64
SHAPE = cfg["shape"]
H = float(cfg["height_m"])
R = float(cfg.get("radius_m") or 0)
W = float(cfg.get("width_m") or 0)
D = float(cfg.get("depth_m") or 0)

def linear(hex_value, scale=1.0):
    v = hex_value.lstrip("#")
    if len(v) == 3:
        v = "".join(c * 2 for c in v)
    out = []
    for i in (0, 2, 4):
        c = int(v[i:i + 2], 16) / 255.0
        c = c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
        out.append(min(1.0, c * scale))
    return (out[0], out[1], out[2], 1.0)

def material(name, color, metallic=0.0, roughness=0.5, alpha=1.0, transmission=0.0, image=None):
    mat = bpy.data.materials.new(name)
    try:
        mat.use_nodes = True
    except Exception:
        pass
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = color
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Alpha"].default_value = alpha
    socket = bsdf.inputs.get("Transmission Weight") or bsdf.inputs.get("Transmission")
    if socket is not None:
        socket.default_value = transmission
    if alpha < 1.0 and hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED"
    mat.diffuse_color = (color[0], color[1], color[2], alpha)
    if image is not None:
        tex = mat.node_tree.nodes.new("ShaderNodeTexImage")
        tex.image = image
        mat.node_tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    return mat

def finish(name, mesh, mats):
    for m in mats:
        mesh.materials.append(m)
    for poly in mesh.polygons:
        poly.use_smooth = True
    if hasattr(mesh, "set_sharp_from_angle"):
        mesh.set_sharp_from_angle(angle=math.radians(40))
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj

def lathe(name, profile, mat, v_range=None):
    # profile: (radius, z) pairs ordered so that faces point outward. u=0 is the seam at +Y,
    # u=0.5 faces the front (-Y).
    zs = [z for _, z in profile]
    v0, v1 = v_range or (min(zs), max(zs))
    span = (v1 - v0) or 1.0
    verts, rings, faces, uvs = [], [], [], []
    for radius, z in profile:
        if radius <= 1e-9:
            rings.append([len(verts)] * SEG)
            verts.append((0.0, 0.0, z))
            continue
        ring = []
        for i in range(SEG):
            a = -math.pi + 2.0 * math.pi * i / SEG
            ring.append(len(verts))
            verts.append((radius * math.sin(a), -radius * math.cos(a), z))
        rings.append(ring)
    for k in range(len(profile) - 1):
        lo, hi = rings[k], rings[k + 1]
        va, vb = (profile[k][1] - v0) / span, (profile[k + 1][1] - v0) / span
        for i in range(SEG):
            j = (i + 1) % SEG
            corners = [(lo[i], i / SEG, va), (lo[j], (i + 1) / SEG, va), (hi[j], (i + 1) / SEG, vb), (hi[i], i / SEG, vb)]
            unique, seen = [], set()
            for c in corners:
                if c[0] not in seen:
                    seen.add(c[0])
                    unique.append(c)
            if len(unique) < 3:
                continue
            faces.append([c[0] for c in unique])
            uvs.append([(c[1], c[2]) for c in unique])
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    layer = mesh.uv_layers.new(name="UVMap")
    for poly, face_uv in zip(mesh.polygons, uvs):
        for loop_index, uv in zip(poly.loop_indices, face_uv):
            layer.data[loop_index].uv = uv
    return finish(name, mesh, [mat])

def torus(name, major, minor, z, mat, steps=12):
    profile = []
    for i in range(steps + 1):
        t = -math.pi / 2 + 2.0 * math.pi * i / steps
        profile.append((major + minor * math.cos(t), z + minor * math.sin(t)))
    return lathe(name, profile, mat)

def box(name, size, center, mat, bevel=None, front=None, back=None, top=None):
    sx, sy, sz = size
    if bevel is None:
        bevel = 0.08 * min(size)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(sx, sy, sz), verts=bm.verts)
    if bevel > 0:
        bmesh.ops.bevel(bm, geom=list(bm.edges), offset=bevel, segments=2, affect="EDGES", profile=0.5, clamp_overlap=True)
    bm.normal_update()
    mats = [mat]
    for extra in (front, back, top):
        if extra is not None and extra not in mats:
            mats.append(extra)
    layer = bm.loops.layers.uv.new("UVMap")
    hx, hz = max(1e-9, sx - 2 * bevel), max(1e-9, sz - 2 * bevel)
    for face in bm.faces:
        n = face.normal
        chosen, label = mat, None
        if n.y < -0.99:
            chosen, label = front or mat, "front" if front else None
        elif n.y > 0.99:
            chosen, label = back or mat, "back" if back else None
        elif abs(n.z) > 0.99 and top is not None:
            chosen = top
        face.material_index = mats.index(chosen)
        for loop in face.loops:
            co = loop.vert.co
            if label == "front":
                uv = (co.x / hx + 0.5, co.z / hz + 0.5)
            elif label == "back":
                uv = (-co.x / hx + 0.5, co.z / hz + 0.5)
            elif abs(n.x) >= abs(n.y) and abs(n.x) >= abs(n.z):
                uv = (co.y / sy + 0.5, co.z / sz + 0.5)
            elif abs(n.y) >= abs(n.z):
                uv = (co.x / sx + 0.5, co.z / sz + 0.5)
            else:
                uv = (co.x / sx + 0.5, co.y / sy + 0.5)
            loop[layer].uv = uv
    bmesh.ops.translate(bm, vec=Vector(center), verts=bm.verts)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    return finish(name, mesh, mats)

def text_object(text, mat, width, height, surface_y=None, radius=None, z=0.0, back=False):
    curve = bpy.data.curves.new("LabelText", "FONT")
    curve.body = text
    curve.align_x = "CENTER"
    curve.align_y = "CENTER"
    curve.size = 1.0
    tmp = bpy.data.objects.new("LabelTextCurve", curve)
    bpy.context.scene.collection.objects.link(tmp)
    mesh = bpy.data.meshes.new_from_object(tmp.evaluated_get(bpy.context.evaluated_depsgraph_get()))
    bpy.data.objects.remove(tmp, do_unlink=True)
    bm = bmesh.new()
    bm.from_mesh(mesh)
    if not bm.verts:
        bm.free()
        return
    if radius is not None:
        bmesh.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=4, use_grid_fill=True)
    xs = [v.co.x for v in bm.verts]
    ys = [v.co.y for v in bm.verts]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    scale = min(width / max(1e-6, max(xs) - min(xs)), height / max(1e-6, max(ys) - min(ys)))
    for v in bm.verts:
        x, up = (v.co.x - cx) * scale, (v.co.y - cy) * scale + z
        if radius is None:
            v.co = Vector((x, surface_y, up))
        else:
            a = x / radius
            v.co = Vector((radius * math.sin(a), -radius * math.cos(a), up))
        if back:
            v.co.x, v.co.y = -v.co.x, -v.co.y
    bm.to_mesh(mesh)
    bm.free()
    finish("LabelText", mesh, [mat])

def build():
    image = None
    if cfg.get("label_path"):
        image = bpy.data.images.load(cfg["label_path"])
        image.pack()
    primary = material("Packaging", linear(cfg["primary_color"]), roughness=0.42)
    accent = material("Accent", linear(cfg["accent_color"]), roughness=0.38)
    label = material("Label", linear(cfg["primary_color"]), roughness=0.42, image=image) if image else None
    aluminum = material("Aluminum", (0.78, 0.79, 0.8, 1.0), metallic=1.0, roughness=0.28)
    # spots: where fallback 3D text goes: dict(z, width, height, radius|y)
    spot = None

    if SHAPE == "cylinder_can":
        tube = min(0.047 * R, 0.02 * H)
        lid_h = min(0.21 * R, 0.05 * H)
        rim_major = R - tube * 0.65
        body_top = H - lid_h
        lathe("CanBody", [(R, tube), (R, body_top)], label or primary)
        torus("CanRimBottom", rim_major, tube, tube, aluminum)
        torus("CanRimTop", rim_major, tube, body_top, aluminum)
        recess = tube * 2.2
        lathe("CanBottom", [(0.0, recess), (R - 2.6 * tube, recess), (R - 1.6 * tube, tube)], aluminum)
        lathe("CanSeal", [(R - tube, body_top), (0.0, body_top + tube * 0.3)], aluminum)
        lid_r = R + 0.03 * R
        lip = lid_h * 0.2
        plastic = material("LidPlastic", (0.82, 0.85, 0.88, 1.0), roughness=0.45, alpha=0.55)
        lathe("CanLid", [
            (lid_r, body_top), (lid_r, H - lip), (lid_r - lip, H), (R * 0.92, H),
            (R * 0.88, H - lip), (0.0, H - lip),
        ], plastic)
        spot = dict(z=(tube + body_top) / 2, radius=R * 1.004, width=R * 1.9, height=(body_top - tube) * 0.22)

    elif SHAPE == "bottle":
        glass = material("BottleBody", linear(cfg["primary_color"]), roughness=0.08, transmission=0.2)
        lathe("BottleBody", [
            (0.0, 0.025 * H), (0.6 * R, 0.012 * H), (0.82 * R, 0.0), (0.95 * R, 0.008 * H), (R, 0.035 * H),
            (R, 0.58 * H), (0.97 * R, 0.63 * H), (0.82 * R, 0.69 * H), (0.55 * R, 0.76 * H),
            (0.4 * R, 0.82 * H), (0.36 * R, 0.9 * H), (0.36 * R, 0.93 * H),
        ], glass)
        cap = material("Cap", linear(cfg["accent_color"]), roughness=0.22)
        lathe("BottleCap", [
            (0.0, 0.91 * H), (0.44 * R, 0.91 * H), (0.46 * R, 0.918 * H), (0.43 * R, 0.928 * H),
            (0.43 * R, 0.988 * H), (0.39 * R, H), (0.0, H),
        ], cap)
        z0, z1 = 0.19 * H, 0.51 * H
        lathe("BottleLabel", [(R * 1.006, z0), (R * 1.006, z1)], label or accent)
        spot = dict(z=(z0 + z1) / 2, radius=R * 1.012, width=R * 1.9, height=(z1 - z0) * 0.4)

    elif SHAPE == "box_package":
        bevel = 0.03 * min(W, H, D)
        box("Carton", (W, D, H), (0, 0, H / 2), primary, bevel=bevel, front=label, back=label, top=accent)
        spot = dict(z=H / 2, y=-D / 2 - 0.0005, width=W * 0.82, height=H * 0.2)

    elif SHAPE == "crate":
        wood = material("CratePlank", linear(cfg["primary_color"]), roughness=0.7)
        wood_alt = material("CratePlankAlt", linear(cfg["primary_color"], 0.78), roughness=0.74)
        frame = material("CrateFrame", linear(cfg["primary_color"], 0.45), roughness=0.66)
        steel = material("CrateSteel", (0.22, 0.23, 0.25, 1.0), metallic=0.9, roughness=0.4)
        m = 0.012 * min(W, D, H)
        iw, idp, ih = W - 2 * m, D - 2 * m, H - 2 * m
        t = 0.1 * min(iw, idp, ih)
        zc = H / 2
        for sx in (-1, 1):
            for sy in (-1, 1):
                box("CratePost", (t, t, ih), (sx * (iw - t) / 2, sy * (idp - t) / 2, zc), frame)
        for z in (m + t / 2, H - m - t / 2):
            for s in (-1, 1):
                box("CrateRailX", (iw - 2 * t, t * 0.8, t), (0, s * (idp - t * 0.8) / 2, z), frame)
                box("CrateRailY", (t * 0.8, idp - 2 * t, t), (s * (iw - t * 0.8) / 2, 0, z), frame)
        planks = 4
        inset, thick = t * 0.3, t * 0.35
        ph = (ih - 2 * t) / planks
        for i in range(planks):
            z = m + t + ph * (i + 0.5)
            mat = wood if i % 2 == 0 else wood_alt
            for s in (-1, 1):
                box("CratePlankX", (iw - 1.6 * t, thick, ph * 0.94), (0, s * (idp / 2 - inset - thick / 2), z), mat)
                box("CratePlankY", (thick, idp - 1.6 * t, ph * 0.94), (s * (iw / 2 - inset - thick / 2), 0, z), mat)
        pw = (iw - 1.6 * t) / 5
        for i in range(5):
            x = -(iw - 1.6 * t) / 2 + pw * (i + 0.5)
            mat = wood if i % 2 == 0 else wood_alt
            for z in (m + inset + thick / 2, H - m - inset - thick / 2):
                box("CrateDeck", (pw * 0.94, idp - 1.6 * t, thick), (x, 0, z), mat)
        for sx in (-1, 1):
            for sy in (-1, 1):
                for top_side in (False, True):
                    z = H - t * 0.65 if top_side else t * 0.65
                    box("CrateCorner", (t * 1.3, t * 1.3, t * 1.3), (sx * (W / 2 - t * 0.65), sy * (D / 2 - t * 0.65), z), steel, bevel=t * 0.18)
        face_y = idp / 2 - inset + thick * 0.15
        if label:
            for s in (-1, 1):
                box("CrateSign", (0.68 * W, thick * 0.3, 0.42 * H), (0, s * face_y, zc), frame, bevel=0.0,
                    front=label if s < 0 else None, back=label if s > 0 else None)
        spot = dict(z=zc, y=-face_y - thick * 0.2, width=W * 0.6, height=H * 0.18)

    elif SHAPE == "sign_board":
        board = min(0.62 * W, 0.5 * H)
        bar = 0.07 * min(W, board)
        z0 = H - board
        zc = z0 + board / 2
        panel_d = D * 0.6
        box("SignPanel", (W - 2 * bar, panel_d, board - 2 * bar), (0, 0, zc), primary, bevel=0.0, front=label, back=label)
        for z in (z0 + bar / 2, H - bar / 2):
            box("SignFrameH", (W, D, bar), (0, 0, z), accent)
        for s in (-1, 1):
            box("SignFrameV", (bar, D, board - 2 * bar), (s * (W - bar) / 2, 0, zc), accent)
        post = material("SignPost", (0.12, 0.09, 0.07, 1.0), roughness=0.65)
        pr = max(D * 0.55, W * 0.03)
        lathe("SignPost", [(0.0, 0.0), (pr, 0.0), (pr, z0 + bar * 0.5), (0.0, z0 + bar * 0.5)], post)
        lathe("SignBase", [(0.0, 0.0), (pr * 2.6, 0.0), (pr * 2.6, pr * 0.5), (pr * 2.0, pr * 0.9), (0.0, pr * 0.9)], aluminum)
        lathe("SignCollar", [(0.0, z0 - pr), (pr * 1.35, z0 - pr), (pr * 1.35, z0), (0.0, z0)], aluminum)
        spot = dict(z=zc, y=-panel_d / 2 - 0.0005, width=(W - 2 * bar) * 0.85, height=(board - 2 * bar) * 0.35)
    else:
        raise ValueError(f"Unknown shape: {SHAPE}")

    if cfg.get("text_fallback") and spot:
        ink = material("LabelInk", linear(cfg["text_color"]), roughness=0.45)
        brand, sub = cfg.get("brand_text"), cfg.get("subtitle_text")
        both_sides = SHAPE != "crate"
        for back in ((False, True) if both_sides else (False,)):
            kw = dict(radius=spot.get("radius"), surface_y=spot.get("y"), back=back)
            text_object(brand or sub, ink, spot["width"], spot["height"], z=spot["z"], **kw)
            if brand and sub:
                text_object(sub, ink, spot["width"] * 0.7, spot["height"] * 0.4, z=spot["z"] - spot["height"] * 0.9, **kw)

def export(out_path, fmt, engine):
    out_path = str(out_path)
    if engine == "unreal":
        yup, fwd, up = False, "X", "Z"
    elif engine == "arma3":
        yup, fwd, up = False, "-Y", "Z"
    else:
        yup, fwd, up = True, "-Z", "Y"
    bpy.ops.file.pack_all()
    if fmt == "blend":
        bpy.ops.wm.save_as_mainfile(filepath=out_path, check_existing=False)
    elif fmt in ("glb", "gltf"):
        bpy.ops.export_scene.gltf(filepath=out_path, export_format="GLB" if fmt == "glb" else "GLTF_SEPARATE",
                                  use_selection=True, export_apply=True, export_yup=yup)
    elif fmt == "fbx":
        bpy.ops.export_scene.fbx(filepath=out_path, use_selection=True, axis_forward=fwd, axis_up=up,
                                 path_mode="COPY", embed_textures=True)
    else:
        fwd_obj = {"-Z": "NEGATIVE_Z", "-Y": "NEGATIVE_Y", "X": "X"}[fwd]
        bpy.ops.wm.obj_export(filepath=out_path, export_selected_objects=True, forward_axis=fwd_obj,
                              up_axis=up, path_mode="COPY")

def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    build()
    bpy.context.view_layer.update()
    objs = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    bpy.ops.object.select_all(action="DESELECT")
    points, triangles = [], 0
    for o in objs:
        o.select_set(True)
        o.data.calc_loop_triangles()
        triangles += len(o.data.loop_triangles)
        points.extend(o.matrix_world @ v.co for v in o.data.vertices)
    bpy.context.view_layer.objects.active = objs[0]
    dims = [round(max(p[i] for p in points) - min(p[i] for p in points), 4) for i in range(3)]
    out_path = Path(cfg["output_path"])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    export(out_path, cfg["format"], cfg["target_engine"])
    if not out_path.is_file() or out_path.stat().st_size == 0:
        raise RuntimeError(f"Export failed or produced empty file: {out_path}")
    return dict(ok=True, output_path=str(out_path), format=cfg["format"], shape=SHAPE,
                target_engine=cfg["target_engine"], dimensions_m=dims, triangles=triangles,
                mesh_count=len(objs), size_bytes=out_path.stat().st_size, pivot="base_center_z0")

try:
    result = main()
except Exception:
    traceback.print_exc()
    result = dict(ok=False, error=traceback.format_exc())
print("\n${BEGIN_MARK}" + json.dumps(result, allow_nan=False) + "${END_MARK}", flush=True)
`;

export async function createTexturedProp(opts) {
  const { shape } = opts;
  if (!PROP_SHAPES.includes(shape)) throw Error(`shape must be one of: ${PROP_SHAPES.join(', ')}.`);
  if (!opts.output_path) throw Error('output_path is required.');
  const outputPath = path.resolve(opts.output_path);
  const format = path.extname(outputPath).slice(1).toLowerCase();
  if (!PROP_FORMATS.has(format)) {
    throw Error(`Unsupported output format "${format}". Use .glb, .gltf, .fbx, .obj, or .blend.`);
  }
  const colors = {
    primary_color: opts.primary_color || '#D62828',
    accent_color: opts.accent_color || '#F7C948',
    text_color: opts.text_color || '#FFFFFF',
  };
  for (const [key, value] of Object.entries(colors)) {
    if (!/^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i.test(value)) throw Error(`${key} must be a hex color like #D62828.`);
  }
  const dims = { ...PROP_DEFAULTS[shape] };
  for (const key of Object.keys(dims)) if (opts[key] !== undefined) dims[key] = opts[key];

  const blender = discoverBlender();
  if (!blender.available || !blender.binary) {
    throw Error('Blender was not found. Install Blender or set BLENDER_PATH to run create_textured_prop_in_blender.');
  }

  const brand = (opts.brand_text || '').trim();
  const subtitle = (opts.subtitle_text || '').trim();
  const warnings = [];
  const dir = await mkdtemp(path.join(tmpdir(), 'harness-gen3d-label-'));
  try {
    let labelPath = null;
    let labelSource = 'none';
    if (opts.label_image_path) {
      const candidate = path.resolve(opts.label_image_path);
      if ((await stat(candidate).catch(() => null))?.isFile()) {
        labelPath = candidate;
        labelSource = 'provided';
      } else {
        warnings.push(`label_image_path not found: ${candidate}`);
      }
    }
    if (!labelPath && (brand || subtitle)) {
      const stem = path.basename(outputPath, path.extname(outputPath));
      labelPath = await renderLabelPng(
        dir,
        path.join(dir, `${stem}_label.png`),
        { ...colors, ...labelLayout(shape, dims), brand_text: brand, subtitle_text: subtitle },
        warnings
      );
      labelSource = labelPath ? 'generated' : 'blender_text';
    }
    const payload = await runBlenderScript(
      blender,
      PROP_SCRIPT,
      {
        shape,
        output_path: outputPath,
        format,
        target_engine: opts.target_engine || 'godot4',
        ...dims,
        ...colors,
        brand_text: brand,
        subtitle_text: subtitle,
        label_path: labelPath,
        text_fallback: labelSource === 'blender_text',
      },
      opts.timeout_sec ?? 180,
      'prop build'
    );
    return { ...payload, label_source: labelSource, blender_version: blender.version, warnings };
  } finally {
    await rm(dir, { recursive: true, force: true }).catch(() => {});
  }
}
