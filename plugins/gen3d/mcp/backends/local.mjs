/**
 * Local 3D generation backend.
 * Supports either:
 *   1. External HTTP worker at GEN3D_LOCAL_WORKER_URL (HTTPS or loopback HTTP)
 *   2. Python subprocess running mcp/local_worker.py via GEN3D_LOCAL_PYTHON (or python3)
 */

import { spawn, spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { mkdir, readFile, rm, stat, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';
import { validateEndpointUrl } from './byo.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const LOCAL_WORKER_SCRIPT = path.resolve(__dirname, '..', 'local_worker.py');

export function getModelsRoot() {
  const base = (process.env.HARNESS_MODELS_DIR || '').trim();
  if (!base) return null;
  return path.join(path.resolve(base), 'plugins', '3d-gen');
}

export function resolveModelDir(modelId) {
  const root = getModelsRoot();
  if (!root || !modelId) return null;
  return path.join(root, modelId);
}

export async function checkModelInstalled(model) {
  const modelDir = resolveModelDir(model.id);
  const expectedFiles = model.hf_files || model.files || [];
  if (!modelDir || !existsSync(modelDir)) {
    return { installed: false, model_dir: modelDir, missing_files: expectedFiles };
  }
  const missing = [];
  for (const rel of expectedFiles) {
    const abs = path.join(modelDir, rel);
    try {
      const info = await stat(abs);
      if (!info.isFile() || info.size <= 0) missing.push(rel);
    } catch {
      missing.push(rel);
    }
  }
  return { installed: missing.length === 0, model_dir: modelDir, missing_files: missing };
}

const BACKEND_PROFILES = {
  hunyuan3d: 'hunyuan3d', triposr: 'triposr', trellis: 'trellis', triposg: 'triposg',
  sf3d: 'stable-fast', spar3d: 'stable-fast',
};

// Each runtime profile has its own venv; `venv` is the shared one from earlier installs.
function getManagedVenvPython(backend) {
  const runtimeDir = (process.env.GEN3D_RUNTIME_DIR || '').trim();
  if (!runtimeDir) return null;
  const rel = process.platform === 'win32' ? path.join('Scripts', 'python.exe') : path.join('bin', 'python');
  const python = (venv) => path.join(path.resolve(runtimeDir), venv, rel);
  const own = BACKEND_PROFILES[backend] && python(`venv-${BACKEND_PROFILES[backend]}`);
  return own && existsSync(own) ? own : python('venv');
}

function findPython(backend) {
  const configured = (process.env.GEN3D_LOCAL_PYTHON || '').trim();
  const runtimeDir = (process.env.GEN3D_RUNTIME_DIR || '').trim();
  // The installer saves its own venv in this setting; only a user's Python overrides the per-model choice.
  const managedSetting = configured && runtimeDir && path.resolve(configured).startsWith(path.resolve(runtimeDir) + path.sep);
  if (configured && !(managedSetting && backend)) {
    const ok = existsSync(configured);
    return { command: configured, configured: true, managed: false, available: ok };
  }
  const managed = getManagedVenvPython(backend);
  if (managed && existsSync(managed)) {
    return { command: managed, configured: false, managed: true, available: true };
  }
  const candidates = process.platform === 'win32' ? ['python', 'python3'] : ['python3', 'python'];
  for (const candidate of candidates) {
    const probe = spawnSync(candidate, ['--version'], { stdio: 'ignore', windowsHide: true, timeout: 4000 });
    if (probe.status === 0) {
      return { command: candidate, configured: false, managed: false, available: true };
    }
  }
  return { command: null, configured: false, managed: false, available: false };
}

export function getLocalAvailability() {
  const rawWorker = (process.env.GEN3D_LOCAL_WORKER_URL || '').trim();
  let workerValid = false;
  let workerError = null;
  if (rawWorker) {
    try {
      validateEndpointUrl(rawWorker, 'GEN3D_LOCAL_WORKER_URL');
      workerValid = true;
    } catch (err) {
      workerError = err.message;
    }
  }
  // Without a model in hand, report whichever managed venv exists.
  const runtimeDir = (process.env.GEN3D_RUNTIME_DIR || '').trim();
  const backend = Object.keys(BACKEND_PROFILES).find((b) => runtimeDir && getManagedVenvPython(b) !== getManagedVenvPython());
  const python = findPython(backend);
  const managedVenvPath = getManagedVenvPython(backend);
  const modelsRoot = getModelsRoot();
  return {
    worker_url_present: Boolean(rawWorker),
    worker_url_valid: workerValid,
    worker_url_error: workerError,
    python_configured: python.configured,
    python_managed: python.managed,
    python_available: python.available,
    python_command: python.command,
    managed_venv_path: managedVenvPath,
    managed_venv_installed: Boolean(managedVenvPath && existsSync(managedVenvPath)),
    setup_command: 'harness plugins setup-runtime gen3d --profile hunyuan3d',
    models_root: modelsRoot,
    worker_script_present: existsSync(LOCAL_WORKER_SCRIPT),
    ready_via_worker: workerValid,
    ready_via_python: python.available && existsSync(LOCAL_WORKER_SCRIPT),
  };
}

function sleep(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(Error('Job cancelled.'));
    const timer = setTimeout(() => {
      if (signal) signal.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(Error('Job cancelled.'));
    };
    if (signal) signal.addEventListener('abort', onAbort, { once: true });
  });
}

async function runViaHttpWorker(rawUrl, opts) {
  const baseUrl = validateEndpointUrl(rawUrl, 'GEN3D_LOCAL_WORKER_URL');
  const endpoint = baseUrl.endsWith('/generate') ? baseUrl : `${baseUrl}/generate`;
  const { task, model_id, model_backend, image_path, prompt, negative_prompt, output_path, format, seed, target_triangles, texture_size, onProgress, signal, timeout_sec } = opts;
  const payload = {
    task,
    model_id,
    backend: model_backend,
    model_dir: resolveModelDir(model_id),
    ...(opts.concept_model_dir ? { two_stage: true, concept_model_dir: opts.concept_model_dir } : {}),
    format,
    output_path,
    ...(Number.isInteger(seed) ? { seed } : {}),
    ...(Number.isInteger(target_triangles) ? { target_triangles } : {}),
    ...(Number.isInteger(texture_size) ? { texture_size } : {}),
  };
  if (task === 'image-to-3d') {
    const imgBytes = await readFile(image_path);
    payload.image_path = image_path;
    payload.image_base64 = imgBytes.toString('base64');
  } else {
    payload.prompt = prompt;
    if (negative_prompt) payload.negative_prompt = negative_prompt;
  }

  onProgress?.(0.15, 'Sending generation request to local HTTP worker...');
  const res = await fetch(endpoint, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json, model/gltf-binary, application/octet-stream' },
    body: JSON.stringify(payload),
    signal,
  });
  if (!res.ok) {
    const errText = await res.text().catch(() => '');
    throw Error(`Local HTTP worker error (${res.status}): ${errText.slice(0, 300) || 'unknown error'}`);
  }
  const contentType = (res.headers.get('content-type') || '').toLowerCase();
  if (!contentType.includes('application/json')) {
    const buf = Buffer.from(await res.arrayBuffer());
    if (!buf.length) throw Error('Local HTTP worker returned an empty mesh.');
    await mkdir(path.dirname(output_path), { recursive: true });
    await writeFile(output_path, buf);
    const info = await stat(output_path);
    return { ok: true, backend: 'local', mode: 'http-worker', output_path, size_bytes: info.size };
  }

  const data = await res.json();
  if (data?.b64_model || data?.b64_glb) {
    const buf = Buffer.from(data.b64_model || data.b64_glb, 'base64');
    await mkdir(path.dirname(output_path), { recursive: true });
    await writeFile(output_path, buf);
    const info = await stat(output_path);
    return { ok: true, backend: 'local', mode: 'http-worker', output_path, size_bytes: info.size };
  }
  if (data?.output_path && existsSync(data.output_path)) {
    const info = await stat(data.output_path);
    return { ok: true, backend: 'local', mode: 'http-worker', output_path: data.output_path, size_bytes: info.size };
  }
  if (data?.download_url) {
    const dlUrl = validateEndpointUrl(data.download_url, 'Local worker download_url');
    const dlRes = await fetch(dlUrl, { signal });
    if (!dlRes.ok) throw Error(`Failed to download asset from local worker (HTTP ${dlRes.status}).`);
    const buf = Buffer.from(await dlRes.arrayBuffer());
    await mkdir(path.dirname(output_path), { recursive: true });
    await writeFile(output_path, buf);
    const info = await stat(output_path);
    return { ok: true, backend: 'local', mode: 'http-worker', output_path, size_bytes: info.size };
  }
  if (data?.status_url) {
    const statusUrl = validateEndpointUrl(data.status_url, 'Local worker status_url');
    const deadline = Date.now() + Math.max(30, timeout_sec ?? 600) * 1000;
    while (Date.now() < deadline) {
      await sleep(2000, signal);
      const stRes = await fetch(statusUrl, { signal });
      if (!stRes.ok) throw Error(`Local worker status poll failed (HTTP ${stRes.status}).`);
      const st = await stRes.json();
      if (typeof st?.progress === 'number') onProgress?.(st.progress, st.message || st.status || 'Running');
      if (st?.status === 'succeeded' || st?.status === 'completed') {
        const finalPath = st.output_path;
        if (finalPath && existsSync(finalPath)) {
          const info = await stat(finalPath);
          return { ok: true, backend: 'local', mode: 'http-worker', output_path: finalPath, size_bytes: info.size };
        }
        if (st.download_url) {
          const dlUrl = validateEndpointUrl(st.download_url, 'Local worker download_url');
          const dlRes = await fetch(dlUrl, { signal });
          if (!dlRes.ok) throw Error(`Failed to download asset from local worker (HTTP ${dlRes.status}).`);
          const buf = Buffer.from(await dlRes.arrayBuffer());
          await mkdir(path.dirname(output_path), { recursive: true });
          await writeFile(output_path, buf);
          const info = await stat(output_path);
          return { ok: true, backend: 'local', mode: 'http-worker', output_path, size_bytes: info.size };
        }
        throw Error('Local worker completed without output_path or download_url.');
      }
      if (st?.status === 'failed' || st?.status === 'cancelled') {
        throw Error(`Local worker job ${st.status}: ${st.error || 'unknown error'}`);
      }
    }
    throw Error(`Local worker timed out after ${timeout_sec ?? 600}s.`);
  }
  throw Error('Local HTTP worker response did not contain output_path, b64_model, download_url, or status_url.');
}

async function runViaPythonWorker(opts) {
  const python = findPython(opts.model_backend);
  if (!python.available || !python.command) {
    throw Error(
      'No Python interpreter found for local 3D generation. Set GEN3D_LOCAL_PYTHON to a venv with PyTorch/CUDA and 3D dependencies, configure GEN3D_LOCAL_WORKER_URL, or switch GEN3D_BACKEND=byo.'
    );
  }
  if (!existsSync(LOCAL_WORKER_SCRIPT)) {
    throw Error(`Local worker script missing at ${LOCAL_WORKER_SCRIPT}.`);
  }
  const { task, model_id, model_backend, image_path, prompt, negative_prompt, output_path, format, seed, target_triangles, texture_size, onProgress, signal, timeout_sec } = opts;
  const modelDir = resolveModelDir(model_id) || '';

  const args = [
    LOCAL_WORKER_SCRIPT,
    '--model-id', model_id,
    '--backend', model_backend || 'auto',
    '--model-dir', modelDir,
    '--task', task,
    '--input', task === 'image-to-3d' ? image_path : prompt,
    '--output', output_path,
    '--format', format || 'glb',
  ];
  if (opts.concept_model_dir) args.push('--concept-model-dir', opts.concept_model_dir);
  if (Number.isInteger(seed)) args.push('--seed', String(seed));
  if (negative_prompt) args.push('--negative-prompt', negative_prompt);
  if (Number.isInteger(target_triangles)) args.push('--target-triangles', String(target_triangles));
  if (Number.isInteger(texture_size)) args.push('--texture-size', String(texture_size));

  await mkdir(path.dirname(output_path), { recursive: true });

  return new Promise((resolve, reject) => {
    let settled = false;
    let lastError = null;
    let lastResult = null;
    let stderr = '';
    let abortError = null;
    const finish = (err, val) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (signal) signal.removeEventListener('abort', onAbort);
      if (err) reject(err);
      else resolve(val);
    };

    const child = spawn(python.command, args, {
      shell: false,
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
      env: { ...process.env, PYTHONUNBUFFERED: '1' },
    });

    const killChild = () => {
      if (child.exitCode === null && child.signalCode === null) {
        try {
          child.kill('SIGTERM');
          const force = setTimeout(() => {
            try {
              child.kill('SIGKILL');
            } catch {}
          }, 3000);
          force.unref?.();
        } catch {}
      }
    };

    // Settle only once the process has exited, so the GPU is not handed back while it still runs.
    const onAbort = () => {
      abortError = Error('Job cancelled.');
      killChild();
    };
    if (signal) {
      if (signal.aborted) onAbort();
      else signal.addEventListener('abort', onAbort, { once: true });
    }

    const timer = setTimeout(() => {
      abortError = Error(`Local 3D generation timed out after ${timeout_sec ?? 600}s.`);
      killChild();
    }, Math.max(30, timeout_sec ?? 600) * 1000);

    const rl = createInterface({ input: child.stdout, crlfDelay: Infinity });
    rl.on('line', line => {
      const trimmed = line.trim();
      if (!trimmed) return;
      try {
        const msg = JSON.parse(trimmed);
        if (msg.type === 'progress') {
          onProgress?.(typeof msg.progress === 'number' ? msg.progress : 0.5, msg.message || 'Running local 3D model...');
        } else if (msg.type === 'result') {
          lastResult = msg;
        } else if (msg.type === 'error') {
          lastError = msg;
        }
      } catch {
        // Ignore non-JSON stdout noise from underlying ML libs.
      }
    });

    child.stderr.setEncoding('utf8').on('data', chunk => {
      stderr = (stderr + chunk).slice(-8192);
    });

    child.once('error', err => finish(Error(`Failed to spawn local Python worker: ${err.message}`)));

    child.once('exit', () => {
      if (abortError) finish(abortError);
    });

    child.once('close', async code => {
      if (settled) return;
      if (code === 0 && lastResult?.ok !== false) {
        const outFile = lastResult?.output_path || output_path;
        try {
          const info = await stat(outFile);
          if (!info.size) throw Error('Generated output file is empty.');
          return finish(null, {
            ok: true,
            backend: 'local',
            mode: 'python-worker',
            model_id,
            output_path: outFile,
            size_bytes: info.size,
            meta: lastResult?.meta || null,
          });
        } catch (err) {
          return finish(Error(`Local worker exited 0 but output file is invalid: ${err.message}`));
        }
      }
      if (lastError) {
        const parts = [lastError.error || 'Local worker failed.'];
        if (Array.isArray(lastError.missing_packages) && lastError.missing_packages.length) {
          parts.push(`Missing packages: ${lastError.missing_packages.join(', ')}.`);
        }
        if (lastError.install_hint) {
          parts.push(lastError.install_hint);
        }
        return finish(Error(parts.join(' ')));
      }
      await rm(output_path, { force: true }).catch(() => {});
      const detail = stderr.trim().slice(-600);
      finish(Error(`Local worker exited with code ${code}.${detail ? ` Stderr: ${detail}` : ''}`));
    });
  });
}

export async function runLocalGeneration(opts) {
  if (opts.task === 'text-to-3d') {
    const manifest = JSON.parse(await readFile(path.resolve(__dirname, '../../harness-plugin.json'), 'utf8'));
    const custom = JSON.parse(process.env.HARNESS_CUSTOM_MODELS || '[]');
    const selected = [...manifest.models, ...custom].find(model => model.id === opts.model_id);
    const imageOnly = (opts.model_task ?? selected?.task) === 'image-to-3d';
    if (opts.two_stage || imageOnly) {
      const reference = opts.concept_image_path || opts.image_path;
      if (reference) {
        opts = { ...opts, task: 'image-to-3d', image_path: reference };
      } else {
        if (process.env.HARNESS_STACK_MODELS && !process.env.HARNESS_STACK_MODELS.split(',').includes('sdxl-turbo')) {
          throw Error('Provide a reference image or add SDXL Turbo to the agent stack.');
        }
        const concept = await checkModelInstalled(manifest.models.find(model => model.id === 'sdxl-turbo'));
        if (concept.installed) {
          opts = { ...opts, concept_model_dir: concept.model_dir };
        } else if (imageOnly) {
          throw Error('Download sdxl-turbo from the 3D Generation model pool, provide image_path, or pick trellis-text-large for direct text-to-3D.');
        }
      }
    }
  }
  const workerUrl = (process.env.GEN3D_LOCAL_WORKER_URL || '').trim();
  if (workerUrl) {
    return runViaHttpWorker(workerUrl, opts);
  }
  return runViaPythonWorker(opts);
}
