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
            lods.append(dict(
                lod=lod_name,
                path=str(lod_path),
                triangles=lod_tris,
                size_bytes=lod_path.stat().st_size if lod_path.is_file() else 0,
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

  const dir = await mkdtemp(path.join(tmpdir(), 'harness-gen3d-blender-'));
  let timer;
  try {
    const scriptPath = path.join(dir, 'postprocess.py');
    const cfgPath = path.join(dir, 'config.json');
    await writeFile(scriptPath, POSTPROCESS_SCRIPT, 'utf8');
    await writeFile(
      cfgPath,
      JSON.stringify({
        input_path: inputPath,
        output_path: outputPath,
        target_engine: targetEngine,
        target_height_m: opts.target_height_m ?? null,
        max_triangles: opts.max_triangles ?? null,
        generate_lods: Boolean(opts.generate_lods),
        format,
      }),
      'utf8'
    );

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

    const timeoutSec = opts.timeout_sec ?? 180;
    timer = setTimeout(() => {
      timedOut = true;
      try { child.kill('SIGKILL'); } catch {}
    }, timeoutSec * 1000);

    const [code] = await once(child, 'close');
    if (timedOut) throw Error(`Blender post-processing timed out after ${timeoutSec}s.`);

    const sIdx = stdout.lastIndexOf(BEGIN_MARK);
    const eIdx = sIdx >= 0 ? stdout.indexOf(END_MARK, sIdx) : -1;
    if (sIdx < 0 || eIdx < 0) {
      throw Error(`Blender exited (code ${code}) without structured output. ${stderr.trim().slice(-600)}`);
    }
    const payload = JSON.parse(stdout.slice(sIdx + BEGIN_MARK.length, eIdx));
    if (!payload.ok || code !== 0) {
      throw Error(payload.error || stderr.trim().slice(-600) || `Blender failed with code ${code}.`);
    }
    return { ...payload, blender_version: blender.version, warnings: [] };
  } finally {
    clearTimeout(timer);
    await rm(dir, { recursive: true, force: true }).catch(() => {});
  }
}

export async function openGeneratedInBlender(assetPath) {
  if (!assetPath || typeof assetPath !== 'string') {
    return { ok: false, reason: 'invalid_path', message: 'asset_path is required.' };
  }
  const resolved = path.resolve(assetPath);
  const st = await stat(resolved).catch(() => null);
  if (!st?.isFile()) {
    return { ok: false, reason: 'file_not_found', message: `Asset file not found: ${resolved}` };
  }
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

  let argv;
  let tempDir = null;
  if (ext === '.blend') {
    argv = [resolved];
  } else {
    tempDir = await mkdtemp(path.join(tmpdir(), 'harness-gen3d-open-'));
    const importPy = path.join(tempDir, 'open_generated.py');
    const pyCode = [
      'import os, shutil, bpy',
      `ASSET_PATH = ${JSON.stringify(resolved)}`,
      `ASSET_EXT = ${JSON.stringify(ext)}`,
      `TEMP_DIR = ${JSON.stringify(tempDir)}`,
      '',
      'def _frame_selected():',
      '    try:',
      '        wm = getattr(bpy.context, "window_manager", None)',
      '        if not wm:',
      '            return None',
      '        for win in wm.windows:',
      '            screen = win.screen',
      '            if not screen:',
      '                continue',
      '            for area in screen.areas:',
      '                if area.type == "VIEW_3D":',
      '                    region = next((r for r in area.regions if r.type == "WINDOW"), None)',
      '                    if region:',
      '                        with bpy.context.temp_override(window=win, area=area, region=region):',
      '                            bpy.ops.view3d.view_selected()',
      '                        area.tag_redraw()',
      '    except Exception:',
      '        pass',
      '    return None',
      '',
      'try:',
      '    default_cube = bpy.data.objects.get("Cube")',
      '    if default_cube is not None:',
      '        bpy.data.objects.remove(default_cube, do_unlink=True)',
      '    before = set(bpy.data.objects)',
      '    if ASSET_EXT in (".glb", ".gltf"):',
      '        bpy.ops.import_scene.gltf(filepath=ASSET_PATH)',
      '    elif ASSET_EXT == ".obj":',
      '        bpy.ops.wm.obj_import(filepath=ASSET_PATH)',
      '    elif ASSET_EXT == ".fbx":',
      '        bpy.ops.import_scene.fbx(filepath=ASSET_PATH)',
      '    elif ASSET_EXT == ".stl":',
      '        bpy.ops.wm.stl_import(filepath=ASSET_PATH)',
      '    imported_meshes = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]',
      '    if imported_meshes:',
      '        bpy.ops.object.select_all(action="DESELECT")',
      '        for obj in imported_meshes:',
      '            obj.select_set(True)',
      '        bpy.context.view_layer.objects.active = imported_meshes[0]',
      '    try:',
      '        bpy.app.timers.register(_frame_selected, first_interval=0.25)',
      '    except Exception:',
      '        _frame_selected()',
      'finally:',
      '    try:',
      '        shutil.rmtree(TEMP_DIR, ignore_errors=True)',
      '    except OSError:',
      '        pass',
      '',
    ].join('\n');
    await writeFile(importPy, pyCode, 'utf8');
    argv = ['--python', importPy];
  }

  const child = spawn(blender.binary, argv, {
    shell: false,
    windowsHide: false,
    stdio: 'ignore',
    detached: true,
  });
  try {
    await once(child, 'spawn');
    child.unref();
  } catch (err) {
    if (tempDir) await rm(tempDir, { recursive: true, force: true }).catch(() => {});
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
      argv = [assetPath];
    } else if (SUPPORTED_INPUT_EXTS.has(ext)) {
      tempDir = await mkdtemp(path.join(tmpdir(), 'harness-gen3d-live-'));
      const importPy = path.join(tempDir, 'import_preview.py');
      const pyCode = [
        'import bpy, json',
        `p = ${JSON.stringify(assetPath)}`,
        `ext = ${JSON.stringify(ext)}`,
        'if ext in (".glb", ".gltf"): bpy.ops.import_scene.gltf(filepath=p)',
        'elif ext == ".obj": bpy.ops.wm.obj_import(filepath=p)',
        'elif ext == ".fbx": bpy.ops.import_scene.fbx(filepath=p)',
        'elif ext == ".stl": bpy.ops.wm.stl_import(filepath=p)',
      ].join('\n');
      await writeFile(importPy, pyCode, 'utf8');
      argv = ['--python', importPy];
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
