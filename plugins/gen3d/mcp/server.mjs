/**
 * Harness gen3d MCP server (pure Node 18+ ESM, zero external dependencies).
 * Implements JSON-RPC 2.0 over stdio with async job management, GPU handoff,
 * local/BYO 3D generation, headless Blender post-processing, and gated Live View.
 */

import { randomBytes } from 'node:crypto';
import { mkdir, readFile, rename, rm, stat } from 'node:fs/promises';
import path from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';
import { getByoAvailability, runByoGeneration } from './backends/byo.mjs';
import { checkModelInstalled, getLocalAvailability, runLocalGeneration } from './backends/local.mjs';
import {
  createTexturedProp,
  discoverBlender,
  getBlenderLiveViewWarnings,
  isAutoOpenOnCompleteEnabled,
  isBlenderLiveViewEnabled,
  openBlenderLiveView,
  openGeneratedInBlender,
  postprocessGameAsset,
  stopLiveViewInstances,
} from './blender_bridge.mjs';
import {
  acquireGpu,
  getGpuHandoffWarnings,
  getGpuStatus,
  releaseGpu,
} from './gpu_handoff.mjs';
import { confinePath } from './paths.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const MANIFEST_PATH = path.resolve(__dirname, '..', 'harness-plugin.json');

const str = { type: 'string', minLength: 1 };
const bool = { type: 'boolean' };
const int = { type: 'integer' };
const num = { type: 'number' };
const choice = (...values) => ({ type: 'string', enum: values });
const boundedInt = (min, max, def) => ({ type: 'integer', minimum: min, maximum: max, ...(def !== undefined ? { default: def } : {}) });

function tool(name, description, properties = {}, required = []) {
  return { name, description, inputSchema: { type: 'object', properties, required, additionalProperties: false } };
}

const TOOLS = [
  tool(
    'get_3d_capabilities',
    'Report effective 3D backend, BYO provider availability (booleans only, never keys), GPU handoff status, Blender availability/Live View state, local worker/Python status, and active safety warnings.'
  ),
  tool(
    'list_3d_models',
    'List 3D models from harness-plugin.json with local installation status under <HARNESS_MODELS_DIR>/plugins/3d-gen/<id>.',
    {
      task: choice('image-to-3d', 'text-to-3d', 'text-to-image'),
      installed_only: bool,
    }
  ),
  tool(
    'start_image_to_3d',
    'Start an asynchronous image-to-3D generation job (local or BYO). Returns job_id for polling with get_job_status.',
    {
      image_path: str,
      output_path: str,
      model_id: str,
      backend: choice('auto', 'local', 'byo'),
      provider: choice('tripo', 'meshy', 'fal', 'replicate', 'custom'),
      format: choice('glb', 'fbx', 'obj'),
      target_triangles: boundedInt(100, 500000),
      texture_size: boundedInt(256, 4096),
      seed: boundedInt(0, 2147483647),
      timeout_sec: boundedInt(30, 1800, 600),
    },
    ['image_path']
  ),
  tool(
    'start_text_to_3d',
    'Start an asynchronous text-to-3D generation job (local or BYO). Tip: 2-stage image-to-3D usually gives higher quality.',
    {
      prompt: str,
      negative_prompt: str,
      output_path: str,
      model_id: str,
      backend: choice('auto', 'local', 'byo'),
      provider: choice('tripo', 'meshy', 'fal', 'replicate', 'custom'),
      format: choice('glb', 'fbx', 'obj'),
      target_triangles: boundedInt(100, 500000),
      texture_size: boundedInt(256, 4096),
      seed: boundedInt(0, 2147483647),
      timeout_sec: boundedInt(30, 1800, 600),
      two_stage: bool,
      concept_image_path: str,
    },
    ['prompt']
  ),
  tool(
    'get_job_status',
    'Check status, progress, elapsed time, output_path, warnings, and errors for an async 3D generation job. Pass wait_sec (e.g. 15) to long-poll until the job finishes instead of polling in a tight loop.',
    { job_id: str, wait_sec: boundedInt(0, 30, 0) },
    ['job_id']
  ),
  tool(
    'cancel_job',
    'Cancel a running or queued 3D generation job and release GPU handoff if held.',
    { job_id: str },
    ['job_id']
  ),
  tool(
    'postprocess_game_asset',
    'Normalize a raw 3D mesh in headless Blender: metric height, Z=0 base pivot, applied transforms, optional decimation, optional LOD0/LOD1/LOD2, and target-engine axis export.',
    {
      input_path: str,
      output_path: str,
      target_engine: choice('godot4', 'unity', 'unreal', 'arma3', 'generic'),
      target_height_m: { ...num, exclusiveMinimum: 0, maximum: 1000 },
      max_triangles: boundedInt(12, 1000000),
      generate_lods: bool,
      format: choice('glb', 'gltf', 'fbx', 'obj', 'stl', 'usd'),
      open_in_blender: bool,
    },
    ['input_path']
  ),
  tool(
    'open_blender_live_view',
    'Open an asset in an interactive Blender GUI viewport. Strictly gated on GEN3D_BLENDER_LIVE_VIEW=true (adds ~1-2 GiB VRAM usage in local mode).',
    {
      asset_path: str,
    }
  ),
  tool(
    'open_in_blender',
    'Launch Blender detached with a generated or exported 3D asset (.blend, .glb, .gltf, .obj, .fbx, .stl). Not gated on Live View.',
    {
      asset_path: str,
    },
    ['asset_path']
  ),
  tool(
    'create_textured_prop_in_blender',
    'Build a crisp, exact-size, UV-mapped, branded/labeled hard-surface prop (can, box, bottle, crate, sign) in headless Blender with the label embedded. Use this instead of AI 3D generation when the prop needs readable text.',
    {
      shape: choice('cylinder_can', 'box_package', 'bottle', 'crate', 'sign_board'),
      output_path: str,
      brand_text: str,
      subtitle_text: str,
      primary_color: str,
      accent_color: str,
      text_color: str,
      label_image_path: str,
      height_m: { ...num, exclusiveMinimum: 0, maximum: 100 },
      radius_m: { ...num, exclusiveMinimum: 0, maximum: 100 },
      width_m: { ...num, exclusiveMinimum: 0, maximum: 100 },
      depth_m: { ...num, exclusiveMinimum: 0, maximum: 100 },
      target_engine: choice('godot4', 'unity', 'unreal', 'arma3', 'generic'),
      open_in_blender: bool,
    },
    ['shape', 'output_path']
  ),
];

let manifestCache = null;
async function loadManifest() {
  if (!manifestCache) {
    manifestCache = JSON.parse(await readFile(MANIFEST_PATH, 'utf8'));
    manifestCache.models.push(...JSON.parse(process.env.HARNESS_CUSTOM_MODELS || '[]'));
    if (process.env.HARNESS_STACK_MODELS) {
      const allowed = process.env.HARNESS_STACK_MODELS.split(',');
      manifestCache.models = manifestCache.models.filter(model => allowed.includes(model.id));
    }
  }
  return manifestCache;
}

const jobRegistry = new Map();
let closing = false;

const TERMINAL_STATES = ['succeeded', 'failed', 'cancelled'];

function wakeWaiters(job) {
  for (const wake of [...job.waiters]) wake();
}

function getEffectiveBackendSetting() {
  const raw = (process.env.GEN3D_BACKEND || 'auto').trim().toLowerCase();
  return ['auto', 'local', 'byo'].includes(raw) ? raw : 'auto';
}

function getDefaultModelId() {
  return (process.env.GEN3D_DEFAULT_MODEL || 'hunyuan3d-2mini-turbo').trim() || 'hunyuan3d-2mini-turbo';
}

async function validateArgs(name, args) {
  const spec = TOOLS.find(t => t.name === name)?.inputSchema;
  if (!spec) throw Error(`Unknown tool: ${name}`);
  if (!args || typeof args !== 'object' || Array.isArray(args)) {
    throw Error('Arguments must be a JSON object.');
  }
  const clean = { ...args };
  for (const req of spec.required) {
    if (!Object.hasOwn(clean, req) || clean[req] === undefined || clean[req] === null || clean[req] === '') {
      throw Error(`Missing required argument: ${req}`);
    }
  }
  for (const [key, value] of Object.entries(clean)) {
    const prop = spec.properties[key];
    if (!prop) throw Error(`Unknown argument: ${key}`);
    if (prop.type === 'string') {
      if (typeof value !== 'string' || (prop.minLength && value.trim().length < prop.minLength)) {
        throw Error(`Invalid string argument: ${key}`);
      }
      if (prop.enum && !prop.enum.includes(value)) {
        throw Error(`Invalid value for ${key}: ${value}. Expected one of: ${prop.enum.join(', ')}`);
      }
    } else if (prop.type === 'boolean') {
      if (typeof value !== 'boolean') throw Error(`Invalid boolean argument: ${key}`);
    } else if (prop.type === 'integer') {
      if (!Number.isSafeInteger(value)) throw Error(`Invalid integer argument: ${key}`);
      if (prop.minimum !== undefined && value < prop.minimum) throw Error(`${key} must be >= ${prop.minimum}`);
      if (prop.maximum !== undefined && value > prop.maximum) throw Error(`${key} must be <= ${prop.maximum}`);
    } else if (prop.type === 'number') {
      if (typeof value !== 'number' || !Number.isFinite(value)) throw Error(`Invalid number argument: ${key}`);
      if (prop.exclusiveMinimum !== undefined && value <= prop.exclusiveMinimum) {
        throw Error(`${key} must be > ${prop.exclusiveMinimum}`);
      }
      if (prop.maximum !== undefined && value > prop.maximum) throw Error(`${key} must be <= ${prop.maximum}`);
    }
    if (key.endsWith('_path') && typeof value === 'string') {
      clean[key] = await confinePath(key, value);
    }
  }
  return clean;
}

function makeJobId() {
  return `gen3d-${Date.now().toString(36)}-${randomBytes(4).toString('hex')}`;
}

function serializeJob(job) {
  const end = job.finished_at ?? Date.now();
  const elapsedSec = Number(((end - job.created_at) / 1000).toFixed(2));
  return {
    ok: job.status !== 'failed',
    job_id: job.id,
    task: job.task,
    status: job.status,
    progress: Number(job.progress.toFixed(3)),
    message: job.message,
    backend: job.backend,
    provider: job.provider || null,
    model_id: job.model_id,
    elapsed_sec: elapsedSec,
    output_path: job.output_path || null,
    size_bytes: job.size_bytes ?? null,
    blender_launch: job.blender_launch ?? null,
    warnings: [...job.warnings],
    error: job.error || null,
  };
}

async function resolveExecutionTarget(requestedBackend, requestedProvider, task, modelId, twoStage = false) {
  const manifest = await loadManifest();
  if (process.env.HARNESS_STACK_MODELS) {
    const provider = process.env.HARNESS_STACK_PROVIDER;
    const cloud = requestedBackend === 'byo' || (!modelId && !manifest.models.length && provider);
    if (cloud) {
      if (!provider || modelId || (requestedProvider && requestedProvider !== provider))
        throw Error('Select the configured cloud provider assigned to this stack.');
      requestedProvider = provider;
      requestedBackend = 'byo';
    } else {
      // Text-to-3D can also run as SDXL Turbo concept image -> image-to-3D when both are assigned.
      const viaImage = task === 'text-to-3d' && (twoStage || manifest.models.some(m => m.id === 'sdxl-turbo'));
      const compatible = manifest.models.filter(m => m.task === task || (viaImage && m.task === 'image-to-3d'));
      if (viaImage && !twoStage) compatible.sort((a, b) => (b.task === task) - (a.task === task));
      modelId ||= compatible.find(m => m.id === getDefaultModelId() && (twoStage || m.task === task))?.id ||
        compatible[0]?.id;
      if (!compatible.some(m => m.id === modelId))
        throw Error('Add a matching model to this stack or use an image-to-3D task with a reference image.');
      requestedBackend = 'local';
    }
  }
  const effectiveBackend = requestedBackend || getEffectiveBackendSetting();
  const byo = getByoAvailability();
  const local = getLocalAvailability();
  const warnings = [...getGpuHandoffWarnings()];

  let model = manifest.models.find(m => m.id === modelId) || null;
  if (!model && !modelId) {
    model = manifest.models.find(m => m.id === getDefaultModelId()) || manifest.models[0];
  }
  const chosenModelId = modelId || model?.id || getDefaultModelId();
  const chosenProvider = requestedProvider || byo.default_provider;
  // Local Only: no cloud upload unless the owner set GEN3D_BACKEND=byo. A tool call cannot opt in.
  const byoBlocked = (process.env.HARNESS_RUN_MODE || '').trim().toLowerCase() === 'local' &&
    getEffectiveBackendSetting() !== 'byo';
  const providerAvailable = !byoBlocked && Boolean(byo.providers[chosenProvider]?.available);

  if (effectiveBackend === 'byo') {
    if (byoBlocked) {
      throw Error('BYO providers are disabled in Local Only mode. The owner can opt in by setting GEN3D_BACKEND=byo.');
    }
    if (!providerAvailable) {
      throw Error(
        `BYO provider "${chosenProvider}" is not configured. Set its API key (or GEN3D_BYO_BASE_URL for custom) in plugin settings.`
      );
    }
    return { backend: 'byo', provider: chosenProvider, model_id: chosenModelId, model, warnings };
  }

  if (model?.task === 'text-to-image' && task !== 'text-to-image' && effectiveBackend !== 'byo') {
    throw Error(`Model "${chosenModelId}" only makes concept images; choose a 3D model for ${task}.`);
  }

  const installInfo = model ? await checkModelInstalled(model) : { installed: false };
  const localCanRun = local.ready_via_worker || (local.ready_via_python && installInfo.installed);

  if (effectiveBackend === 'local') {
    if (!local.ready_via_worker && !local.ready_via_python) {
      throw Error(
        'Local 3D backend is not ready: set GEN3D_LOCAL_WORKER_URL or ensure Python is available via GEN3D_LOCAL_PYTHON.'
      );
    }
    if (!local.ready_via_worker && model && !installInfo.installed) {
      warnings.push(
        `Model "${chosenModelId}" appears incomplete or missing in ${installInfo.model_dir || '<HARNESS_MODELS_DIR>/plugins/3d-gen/' + chosenModelId}.`
      );
    }
    if (task === 'text-to-3d' && !twoStage && model && model.task !== 'text-to-3d') {
      warnings.push(
        `Model "${chosenModelId}" is primarily image-to-3d; consider trellis-text-large or a 2-stage image-to-3D workflow.`
      );
    }
    return { backend: 'local', provider: null, model_id: chosenModelId, model, warnings };
  }

  // auto mode: prefer local when ready, else fall back to BYO
  if (localCanRun) {
    if (task === 'text-to-3d' && !twoStage && model && model.task !== 'text-to-3d') {
      const txtModel = manifest.models.find(m => m.task === 'text-to-3d');
      if (txtModel && (await checkModelInstalled(txtModel)).installed) {
        return { backend: 'local', provider: null, model_id: txtModel.id, model: txtModel, warnings };
      }
      if (providerAvailable) {
        warnings.push(`No local text-to-3d model installed; auto-routing to BYO provider "${chosenProvider}".`);
        return { backend: 'byo', provider: chosenProvider, model_id: chosenModelId, model, warnings };
      }
    }
    return { backend: 'local', provider: null, model_id: chosenModelId, model, warnings };
  }

  if (providerAvailable) {
    warnings.push(`Local backend not ready; auto-routing to BYO provider "${chosenProvider}".`);
    return { backend: 'byo', provider: chosenProvider, model_id: chosenModelId, model, warnings };
  }

  // Check if any other BYO provider is configured when user didn't force one.
  if (!requestedProvider && !byoBlocked) {
    const firstAvail = Object.values(byo.providers).find(p => p.available);
    if (firstAvail) {
      warnings.push(`Local backend not ready; auto-routing to available BYO provider "${firstAvail.id}".`);
      return { backend: 'byo', provider: firstAvail.id, model_id: chosenModelId, model, warnings };
    }
  }

  throw Error(
    'No 3D generation backend is ready. Either download a local model + configure GEN3D_LOCAL_PYTHON/GEN3D_LOCAL_WORKER_URL, or configure a BYO API key (TRIPO_API_KEY, MESHY_API_KEY, FAL_KEY, REPLICATE_API_TOKEN, or GEN3D_BYO_BASE_URL).'
  );
}

function defaultOutputPath(task, format, sourcePath) {
  const stamp = new Date().toISOString().replace(/[:.]/g, '-');
  const dir = sourcePath && !path.basename(path.dirname(sourcePath)).startsWith('harness-references-')
    ? path.dirname(sourcePath) : process.cwd();
  const base = sourcePath ? path.basename(sourcePath, path.extname(sourcePath)) : task;
  return path.join(dir, `${base}.${stamp}.${format}`);
}

async function runAsyncJob(job, params, target) {
  const controller = job.abortController;
  const onProgress = (progress, message) => {
    if (controller.signal.aborted) return;
    if (typeof progress === 'number') job.progress = Math.max(0, Math.min(0.99, progress));
    if (message) job.message = String(message);
  };

  // One deadline covers every request, poll, and download; cancellation aborts the same signal.
  const timeoutSec = params.timeout_sec ?? 600;
  const runController = new AbortController();
  const forwardAbort = () => runController.abort();
  controller.signal.addEventListener('abort', forwardAbort, { once: true });
  let timedOut = false;
  let deadline = null;
  // Backends write here, so a failed or cancelled job never damages an existing output.
  const ext = path.extname(job.output_path);
  const partial = path.join(path.dirname(job.output_path), `.${path.basename(job.output_path, ext)}.partial-${job.id}${ext}`);

  let needsRelease = false;
  // The terminal status is published only after GPU release and Blender launch, so that a
  // long-polling caller never sees "succeeded" without blender_launch.
  let outcome = null;
  job.started_at = Date.now();
  try {
    if (target.backend === 'local') {
      job.status = 'acquiring_gpu';
      job.message = 'Acquiring GPU handoff...';
      // An aborted or failed acquire is ambiguous: the controller may already hold the lease.
      needsRelease = job.gpuHeld = true;
      const gpuRes = await acquireGpu(job.id, {
        model_id: target.model_id,
        reason: `gen3d-${job.task}`,
        signal: controller.signal,
        timeout_sec: 60,
        lease_sec: timeoutSec + 120,
      });
      needsRelease = job.gpuHeld = Boolean(gpuRes.acquired);
      if (Array.isArray(gpuRes.warnings)) {
        for (const w of gpuRes.warnings) if (!job.warnings.includes(w)) job.warnings.push(w);
      }
    }

    if (controller.signal.aborted) throw Error('Job cancelled.');

    job.status = 'running';
    job.progress = Math.max(job.progress, 0.05);
    job.message = target.backend === 'local'
      ? `Running local generation (${target.model_id})...`
      : `Running BYO generation (${target.provider})...`;
    deadline = setTimeout(() => {
      timedOut = true;
      runController.abort();
    }, timeoutSec * 1000);
    await mkdir(path.dirname(job.output_path), { recursive: true });

    const result =
      target.backend === 'byo'
        ? await runByoGeneration({
            task: job.task,
            provider: target.provider,
            model_id: target.model_id,
            image_path: params.image_path,
            prompt: params.prompt,
            negative_prompt: params.negative_prompt,
            output_path: partial,
            format: params.format || 'glb',
            target_triangles: params.target_triangles,
            texture_size: params.texture_size,
            seed: params.seed,
            timeout_sec: params.timeout_sec ?? 600,
            signal: runController.signal,
            onProgress,
          })
        : await runLocalGeneration({
            two_stage: params.two_stage,
            concept_image_path: params.concept_image_path,
            task: job.task,
            model_id: target.model_id,
            model_backend: target.model?.backend || 'auto',
            image_path: params.image_path,
            prompt: params.prompt,
            negative_prompt: params.negative_prompt,
            output_path: partial,
            format: params.format || 'glb',
            target_triangles: params.target_triangles,
            texture_size: params.texture_size,
            seed: params.seed,
            timeout_sec: params.timeout_sec ?? 600,
            signal: runController.signal,
            onProgress,
          });

    if (controller.signal.aborted) throw Error('Job cancelled.');
    const concept = file => path.join(path.dirname(file), `${path.basename(file, ext)}.concept.png`);
    // The two-stage worker saves its concept image beside the output it was given.
    await rename(concept(partial), concept(job.output_path)).catch(() => {});
    if (await stat(partial).catch(() => null)) await rename(partial, job.output_path);
    else job.output_path = result.output_path || job.output_path;
    job.size_bytes = result.size_bytes ?? null;
    job.progress = 1.0;
    job.completed = true;
    outcome = { status: 'succeeded', message: '3D asset generated successfully.' };
  } catch (err) {
    if (controller.signal.aborted) {
      outcome = { status: 'cancelled', message: 'Job cancelled.' };
    } else {
      job.error = timedOut ? `Generation timed out after ${timeoutSec}s.` : err?.message || String(err);
      outcome = { status: 'failed', message: 'Generation failed.' };
    }
  } finally {
    clearTimeout(deadline);
    controller.signal.removeEventListener('abort', forwardAbort);
    await rm(partial, { force: true }).catch(() => {});
    if (needsRelease) {
      job.status = 'releasing_gpu';
      job.message = 'Releasing GPU handoff...';
      let released = await releaseGpu(job.id);
      if (released.ok === false) released = await releaseGpu(job.id);
      job.gpuHeld = released.ok === false;
      if (job.gpuHeld) {
        job.warnings.push(`GPU handoff release failed (${released.error}); the controller restores the model server when the lease expires.`);
      }
    }
    // Launch Blender ONLY after generation succeeds AND GPU handoff is fully released.
    if (
      job.completed && job.output_path && !job.blenderLaunchAttempted &&
      !closing && !isBlenderLiveViewEnabled() && isAutoOpenOnCompleteEnabled()
    ) {
      job.blenderLaunchAttempted = true;
      try {
        job.blender_launch = await openGeneratedInBlender(job.output_path);
      } catch (err) {
        job.blender_launch = {
          ok: false,
          reason: 'launch_error',
          message: err?.message || String(err),
        };
      }
    }
    if (outcome) {
      job.status = outcome.status;
      job.message = outcome.message;
    }
    job.finished_at = Date.now();
    wakeWaiters(job);
  }
}

async function handleGetCapabilities() {
  const byo = getByoAvailability();
  const local = getLocalAvailability();
  const gpu = await getGpuStatus();
  const blender = discoverBlender();
  const liveViewEnabled = isBlenderLiveViewEnabled();
  const liveViewWarnings = getBlenderLiveViewWarnings();
  const warnings = [...new Set([...(gpu.warnings || []), ...liveViewWarnings])];

  return {
    ok: true,
    configured_backend: getEffectiveBackendSetting(),
    default_model: getDefaultModelId(),
    run_mode: (process.env.HARNESS_RUN_MODE || 'unknown').trim() || 'unknown',
    byo,
    local,
    gpu_handoff: gpu,
    blender: {
      ...blender,
      live_view_enabled: liveViewEnabled,
      live_view_warnings: liveViewWarnings,
      auto_open_in_blender: isAutoOpenOnCompleteEnabled(),
    },
    active_jobs: [...jobRegistry.values()].filter(j =>
      ['queued', 'acquiring_gpu', 'running', 'releasing_gpu'].includes(j.status)
    ).length,
    warnings,
  };
}

async function handleListModels(args) {
  const manifest = await loadManifest();
  const defaultModel = getDefaultModelId();
  const models = [];
  for (const m of manifest.models || []) {
    if (args.task && m.task !== args.task) continue;
    const status = await checkModelInstalled(m);
    if (args.installed_only && !status.installed) continue;
    models.push({
      id: m.id,
      label: m.label || m.name,
      task: m.task,
      backend: m.backend,
      hf_repo: m.hf_repo,
      size_gib: m.size_gib,
      vram_hint: m.vram_hint,
      min_vram_gib: m.min_vram_gib,
      starter: Boolean(m.starter),
      gated: Boolean(m.gated),
      license: m.license,
      role: m.role,
      is_default: m.id === defaultModel,
      installed: status.installed,
      model_dir: status.model_dir,
      missing_files: status.missing_files,
    });
  }
  return { ok: true, default_model: defaultModel, count: models.length, models };
}

async function startGenerationJob(task, args) {
  if (closing) throw Error('Server is shutting down.');
  if (task === 'image-to-3d') {
    const info = await stat(args.image_path).catch(() => null);
    if (!info?.isFile()) throw Error(`Input image not found: ${args.image_path}`);
  }
  const twoStage = task === 'text-to-3d' && Boolean(args.two_stage || args.concept_image_path);
  const target = await resolveExecutionTarget(args.backend, args.provider, task, args.model_id, twoStage);
  const format = args.format || 'glb';
  // Only some local models apply these; say so instead of dropping them silently.
  const localBackend = target.backend === 'local' ? target.model?.backend : null;
  for (const [key, honored] of [['target_triangles', ['sf3d', 'spar3d', 'triposg']], ['texture_size', ['sf3d', 'spar3d', 'trellis']]]) {
    if (localBackend && args[key] !== undefined && !honored.includes(localBackend)) {
      target.warnings.push(`${key} is ignored by ${target.model_id}; use postprocess_game_asset to control the final mesh.`);
    }
  }
  if (twoStage && target.backend === 'byo') {
    target.warnings.push('two_stage and concept_image_path only apply to local generation; the cloud provider receives the text prompt only.');
  }
  const outputPath = args.output_path || defaultOutputPath(task, format, args.image_path);

  const id = makeJobId();
  const job = {
    id,
    task,
    status: 'queued',
    progress: 0,
    message: 'Job queued.',
    backend: target.backend,
    provider: target.provider,
    model_id: target.model_id,
    output_path: outputPath,
    size_bytes: null,
    blender_launch: null,
    warnings: [...target.warnings],
    error: null,
    created_at: Date.now(),
    started_at: null,
    finished_at: null,
    abortController: new AbortController(),
    gpuHeld: false,
    completed: false,
    blenderLaunchAttempted: false,
    waiters: new Set(),
    promise: null,
  };
  // Keep the registry bounded in long sessions; the oldest finished jobs go first.
  for (const [oldId, old] of jobRegistry) {
    if (jobRegistry.size < 200) break;
    if (old.finished_at) jobRegistry.delete(oldId);
  }
  jobRegistry.set(id, job);
  // Start asynchronously; never block the MCP response.
  job.promise = runAsyncJob(job, { ...args, format }, target);

  return {
    ok: true,
    job_id: job.id,
    status: job.status,
    backend: job.backend,
    provider: job.provider,
    model_id: job.model_id,
    output_path: job.output_path,
    warnings: [...job.warnings],
  };
}

async function handleGetJobStatus(args) {
  const job = jobRegistry.get(args.job_id);
  if (!job) throw Error(`Unknown job_id: ${args.job_id}`);
  const waitSec = args.wait_sec ?? 0;
  if (waitSec > 0 && !TERMINAL_STATES.includes(job.status)) {
    await new Promise(resolve => {
      const done = () => {
        clearTimeout(timer);
        job.waiters.delete(done);
        resolve();
      };
      const timer = setTimeout(done, waitSec * 1000);
      job.waiters.add(done);
    });
  }
  return serializeJob(job);
}

async function handleCancelJob(args) {
  const job = jobRegistry.get(args.job_id);
  if (!job) throw Error(`Unknown job_id: ${args.job_id}`);
  // Generation already finished and only Blender launch / GPU release remain.
  if (job.completed) await job.promise;
  if (TERMINAL_STATES.includes(job.status)) {
    return { ...serializeJob(job), already_finished: true };
  }
  job.message = 'Cancellation requested.';
  job.abortController.abort();
  // runAsyncJob owns cleanup: it waits for the worker, releases the GPU once, then publishes the status.
  await job.promise;
  return serializeJob(job);
}

async function callTool(name, rawArgs) {
  const args = await validateArgs(name, rawArgs);
  switch (name) {
    case 'get_3d_capabilities':
      return handleGetCapabilities();
    case 'list_3d_models':
      return handleListModels(args);
    case 'start_image_to_3d':
      return startGenerationJob('image-to-3d', args);
    case 'start_text_to_3d':
      return startGenerationJob('text-to-3d', args);
    case 'get_job_status':
      return handleGetJobStatus(args);
    case 'cancel_job':
      return handleCancelJob(args);
    case 'postprocess_game_asset': {
      const result = await postprocessGameAsset(args);
      if (args.open_in_blender && result?.output_path) {
        try {
          result.blender_launch = await openGeneratedInBlender(result.output_path);
        } catch (err) {
          result.blender_launch = { ok: false, reason: 'launch_error', message: err?.message || String(err) };
        }
      }
      return result;
    }
    case 'create_textured_prop_in_blender': {
      const result = await createTexturedProp(args);
      const openRequested = args.open_in_blender ?? (!isBlenderLiveViewEnabled() && isAutoOpenOnCompleteEnabled());
      if (openRequested && result?.output_path) {
        try {
          result.blender_launch = await openGeneratedInBlender(result.output_path);
          if (result.blender_launch.already_open) {
            result.warnings.push('Blender already had this file open; that window still shows the previous version until it is reopened.');
          }
        } catch (err) {
          result.blender_launch = { ok: false, reason: 'launch_error', message: err?.message || String(err) };
        }
      }
      return result;
    }
    case 'open_blender_live_view':
      return openBlenderLiveView(args);
    case 'open_in_blender':
      return openGeneratedInBlender(args.asset_path);
    default:
      throw Error(`Unknown tool: ${name}`);
  }
}

const longPolls = new Set();

function send(message) {
  process.stdout.write(JSON.stringify({ jsonrpc: '2.0', ...message }) + '\n');
}

async function handleLine(line) {
  let req;
  try {
    req = JSON.parse(line);
  } catch {
    return send({ id: null, error: { code: -32700, message: 'Parse error' } });
  }
  if (req?.jsonrpc !== '2.0' || typeof req.method !== 'string') {
    return send({ id: null, error: { code: -32600, message: 'Invalid request' } });
  }
  const { id, method, params } = req;
  if (id === undefined || method === 'notifications/initialized') return;

  switch (method) {
    case 'initialize':
      return send({
        id,
        result: {
          protocolVersion: params?.protocolVersion ?? '2025-06-18',
          capabilities: { tools: {} },
          serverInfo: { name: 'harness-gen3d-mcp', version: '1.0.0' },
        },
      });
    case 'ping':
      return send({ id, result: {} });
    case 'tools/list':
      return send({ id, result: { tools: TOOLS } });
    case 'tools/call': {
      const respond = async () => {
        try {
          const value = await callTool(params?.name, params?.arguments ?? {});
          return send({
            id,
            result: {
              content: [{ type: 'text', text: JSON.stringify(value) }],
              isError: Boolean(value?.ok === false && !value?.disabled && value?.status !== 'cancelled'),
            },
          });
        } catch (err) {
          return send({
            id,
            result: {
              content: [{ type: 'text', text: JSON.stringify({ ok: false, error: err?.message || String(err) }) }],
              isError: true,
            },
          });
        }
      };
      // Long-polls must not block later requests (e.g. cancel_job) on the same pipe.
      if (params?.name === 'get_job_status' && params?.arguments?.wait_sec > 0) {
        const pending = respond().finally(() => longPolls.delete(pending));
        longPolls.add(pending);
        return;
      }
      return respond();
    }
    default:
      return send({ id, error: { code: -32601, message: 'Method not found' } });
  }
}

const input = createInterface({ input: process.stdin, crlfDelay: Infinity });

async function shutdown() {
  if (closing) return;
  closing = true;
  input.close();
  process.stdin.pause();
  const active = [...jobRegistry.values()].filter(j =>
    ['queued', 'acquiring_gpu', 'running', 'releasing_gpu'].includes(j.status)
  );
  for (const job of active) {
    job.status = 'cancelled';
    job.abortController.abort();
    wakeWaiters(job);
  }
  await Promise.race([
    Promise.allSettled(active.map(j => j.promise).filter(Boolean)),
    new Promise(r => setTimeout(r, 4000)),
  ]);
  await Promise.allSettled(
    active.filter(j => j.gpuHeld).map(async j => {
      await releaseGpu(j.id);
      j.gpuHeld = false;
    })
  );
  await stopLiveViewInstances();
}

process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);

for await (const line of input) {
  if (closing) break;
  if (line.trim()) await handleLine(line);
}
await shutdown();
await Promise.allSettled([...longPolls]);
