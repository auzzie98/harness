/**
 * BYO cloud 3D generation adapters using Node 18+ built-in fetch.
 * Supports: tripo, meshy, fal, replicate, custom.
 * Never logs or returns API key values.
 */

import { lookup } from 'node:dns/promises';
import { mkdir, readFile, rm, stat, writeFile } from 'node:fs/promises';
import { BlockList, isIP } from 'node:net';
import path from 'node:path';

const LOOPBACK_HOSTS = new Set(['localhost', '127.0.0.1', '::1', '[::1]']);

export const BYO_PROVIDERS = {
  tripo: {
    id: 'tripo',
    label: 'Tripo3D',
    baseUrl: 'https://api.tripo3d.ai/v2/openapi',
    envKey: 'TRIPO_API_KEY',
    tasks: ['image-to-3d', 'text-to-3d'],
  },
  meshy: {
    id: 'meshy',
    label: 'Meshy',
    baseUrl: 'https://api.meshy.ai/openapi/v2',
    envKey: 'MESHY_API_KEY',
    tasks: ['image-to-3d', 'text-to-3d'],
  },
  fal: {
    id: 'fal',
    label: 'fal.ai',
    baseUrl: 'https://queue.fal.run',
    envKey: 'FAL_KEY',
    tasks: ['image-to-3d', 'text-to-3d'],
  },
  replicate: {
    id: 'replicate',
    label: 'Replicate',
    baseUrl: 'https://api.replicate.com/v1',
    envKey: 'REPLICATE_API_TOKEN',
    tasks: ['image-to-3d', 'text-to-3d'],
  },
  custom: {
    id: 'custom',
    label: 'Custom Endpoint',
    baseUrl: null,
    envKey: 'GEN3D_CUSTOM_API_KEY',
    tasks: ['image-to-3d', 'text-to-3d'],
  },
};

const MIME_BY_EXT = {
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
};

export function validateEndpointUrl(rawUrl, label = 'Endpoint URL') {
  if (!rawUrl || typeof rawUrl !== 'string') {
    throw Error(`${label} is required.`);
  }
  let parsed;
  try {
    parsed = new URL(rawUrl.trim());
  } catch {
    throw Error(`Invalid ${label}.`);
  }
  if (parsed.username || parsed.password) {
    throw Error(`${label} must not contain embedded credentials.`);
  }
  const host = parsed.hostname.toLowerCase();
  const isHttps = parsed.protocol === 'https:';
  const isLoopbackHttp = parsed.protocol === 'http:' && LOOPBACK_HOSTS.has(host);
  if (!isHttps && !isLoopbackHttp) {
    throw Error(`${label} must use HTTPS (plain HTTP is only allowed for loopback hosts).`);
  }
  return parsed.toString().replace(/\/+$/, '');
}

export function getByoAvailability() {
  const customBaseRaw = (process.env.GEN3D_BYO_BASE_URL || '').trim();
  let customUrlValid = false;
  let customUrlError = null;
  if (customBaseRaw) {
    try {
      validateEndpointUrl(customBaseRaw, 'GEN3D_BYO_BASE_URL');
      customUrlValid = true;
    } catch (err) {
      customUrlError = err.message;
    }
  }
  const providers = {};
  for (const [id, spec] of Object.entries(BYO_PROVIDERS)) {
    const hasKey = Boolean((process.env[spec.envKey] || '').trim());
    providers[id] = {
      id,
      label: spec.label,
      api_key_present: hasKey,
      available: id === 'custom' ? customUrlValid : hasKey,
      ...(id === 'custom' ? { base_url_present: Boolean(customBaseRaw), base_url_valid: customUrlValid, base_url_error: customUrlError } : {}),
    };
  }
  const defaultProvider = (process.env.GEN3D_BYO_PROVIDER || 'tripo').trim().toLowerCase();
  return {
    default_provider: BYO_PROVIDERS[defaultProvider] ? defaultProvider : 'tripo',
    any_available: Object.values(providers).some(p => p.available),
    providers,
  };
}

function getProviderConfig(providerId) {
  const id = (providerId || process.env.GEN3D_BYO_PROVIDER || 'tripo').trim().toLowerCase();
  const spec = BYO_PROVIDERS[id];
  if (!spec) {
    throw Error(`Unsupported BYO provider "${id}". Choose one of: ${Object.keys(BYO_PROVIDERS).join(', ')}.`);
  }
  const apiKey = (process.env[spec.envKey] || '').trim();
  let baseUrl = spec.baseUrl;
  if (id === 'custom') {
    baseUrl = validateEndpointUrl((process.env.GEN3D_BYO_BASE_URL || '').trim(), 'GEN3D_BYO_BASE_URL');
  } else if (!apiKey) {
    throw Error(`${spec.label} API key (${spec.envKey}) is not configured.`);
  }
  return { id, label: spec.label, baseUrl, apiKey, envKey: spec.envKey };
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

const PRIVATE_NETS = new BlockList();
for (const [net, bits] of [['0.0.0.0', 8], ['10.0.0.0', 8], ['100.64.0.0', 10], ['127.0.0.0', 8],
  ['169.254.0.0', 16], ['172.16.0.0', 12], ['192.168.0.0', 16], ['224.0.0.0', 3]]) PRIVATE_NETS.addSubnet(net, bits);
for (const [net, bits] of [['::', 127], ['fc00::', 7], ['fe80::', 10], ['ff00::', 8]]) PRIVATE_NETS.addSubnet(net, bits, 'ipv6');

/**
 * Fetch a provider URL. Credentials and non-public destinations are allowed only on the
 * configured origin; every redirect hop is re-checked. (DNS can still change after lookup.)
 */
async function providerFetch(rawUrl, options, trustedBase) {
  const trusted = new URL(trustedBase).origin;
  let url = new URL(rawUrl);
  let opts = { ...options, redirect: 'manual' };
  for (let hop = 0; hop <= 5; hop += 1) {
    if (url.origin !== trusted) {
      validateEndpointUrl(url.href, 'Provider URL');
      const host = url.hostname.replace(/^\[|\]$/g, '');
      const addresses = isIP(host) ? [{ address: host }] : await lookup(host, { all: true });
      if (url.protocol !== 'https:' || addresses.some(a => PRIVATE_NETS.check(a.address, isIP(a.address) === 6 ? 'ipv6' : 'ipv4'))) {
        throw Error('Provider returned a URL pointing at a private or non-HTTPS destination.');
      }
      const headers = new Headers(opts.headers);
      headers.delete('authorization');
      opts = { ...opts, headers };
    }
    const res = await fetch(url, opts);
    const location = res.status >= 300 && res.status < 400 ? res.headers.get('location') : null;
    if (!location) return res;
    // A redirected request never re-sends the body.
    url = new URL(location, url);
    opts = { ...opts, method: 'GET', body: undefined };
  }
  throw Error('Provider redirected too many times.');
}

// A provider decides how much it sends; stop before it can exhaust memory.
async function readCapped(res, limit) {
  const chunks = [];
  let size = 0;
  for await (const chunk of res.body ?? []) {
    size += chunk.length;
    if (size > limit) throw Error(`Provider response exceeds ${limit / 1024 ** 2} MiB.`);
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}

async function fetchJson(url, options = {}, signal = null, trustedBase = url) {
  const res = await providerFetch(url, { ...options, signal }, trustedBase);
  // Room for a base64 model returned inline.
  const text = (await readCapped(res, 512 * 1024 ** 2)).toString('utf8');
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { raw: text.slice(0, 500) };
    }
  }
  if (!res.ok) {
    const detail =
      data?.message || data?.error?.message || data?.error || data?.detail || `HTTP ${res.status}`;
    throw Error(`Provider request failed (${res.status}): ${String(detail).slice(0, 300)}`);
  }
  return data;
}

async function downloadAsset(rawUrl, outputPath, signal, trustedBase, headers = {}) {
  const url = validateEndpointUrl(rawUrl, 'Download URL');
  const res = await providerFetch(url, { method: 'GET', headers, signal }, trustedBase);
  if (!res.ok) {
    throw Error(`Failed to download generated 3D asset (HTTP ${res.status}).`);
  }
  const buf = await readCapped(res, 512 * 1024 ** 2);
  if (!buf.length) {
    throw Error('Downloaded 3D asset is empty.');
  }
  await mkdir(path.dirname(outputPath), { recursive: true });
  try {
    await writeFile(outputPath, buf);
    const info = await stat(outputPath);
    if (!info.size) throw Error('Saved 3D asset is empty.');
    return { output_path: outputPath, size_bytes: info.size };
  } catch (err) {
    await rm(outputPath, { force: true }).catch(() => {});
    throw err;
  }
}

async function readImageInfo(imagePath) {
  const ext = path.extname(imagePath).toLowerCase();
  const mime = MIME_BY_EXT[ext] || 'image/png';
  const bytes = await readFile(imagePath);
  if (!bytes.length) throw Error(`Input image is empty: ${imagePath}`);
  return { bytes, mime, ext: ext.replace(/^\./, '') || 'png', name: path.basename(imagePath) };
}

function makeDeadline(timeoutSec) {
  return Date.now() + Math.max(30, timeoutSec ?? 300) * 1000;
}

async function runTripo(cfg, opts) {
  const { task, image_path, prompt, negative_prompt, output_path, seed, target_triangles, onProgress, signal, timeout_sec } = opts;
  const auth = { Authorization: `Bearer ${cfg.apiKey}` };
  const deadline = makeDeadline(timeout_sec);
  let body;

  if (task === 'image-to-3d') {
    onProgress?.(0.1, 'Uploading reference image to Tripo3D...');
    const img = await readImageInfo(image_path);
    const form = new FormData();
    form.append('file', new Blob([img.bytes], { type: img.mime }), img.name);
    const upload = await fetchJson(`${cfg.baseUrl}/upload`, { method: 'POST', headers: auth, body: form }, signal);
    const imageToken = upload?.data?.image_token;
    if (!imageToken) throw Error('Tripo3D upload did not return an image_token.');
    body = {
      type: 'image_to_model',
      file: { type: img.ext, file_token: imageToken },
    };
  } else {
    body = {
      type: 'text_to_model',
      prompt,
      ...(negative_prompt ? { negative_prompt } : {}),
    };
  }
  if (Number.isInteger(seed)) body.model_seed = seed;
  if (Number.isInteger(target_triangles)) body.face_limit = target_triangles;

  onProgress?.(0.2, 'Submitting task to Tripo3D...');
  const created = await fetchJson(
    `${cfg.baseUrl}/task`,
    { method: 'POST', headers: { ...auth, 'Content-Type': 'application/json' }, body: JSON.stringify(body) },
    signal
  );
  const taskId = created?.data?.task_id;
  if (!taskId) throw Error('Tripo3D task creation did not return task_id.');

  while (Date.now() < deadline) {
    await sleep(3000, signal);
    const statusRes = await fetchJson(`${cfg.baseUrl}/task/${encodeURIComponent(taskId)}`, { headers: auth }, signal);
    const data = statusRes?.data || {};
    const status = data.status;
    if (typeof data.progress === 'number') {
      onProgress?.(0.2 + 0.7 * Math.min(1, Math.max(0, data.progress / 100)), `Tripo3D: ${status}`);
    }
    if (status === 'success') {
      const modelUrl = data.output?.pbr_model || data.output?.model || data.output?.rendered_image;
      if (!modelUrl) throw Error('Tripo3D task succeeded without a model URL.');
      onProgress?.(0.92, 'Downloading generated mesh from Tripo3D...');
      return downloadAsset(modelUrl, output_path, signal, cfg.baseUrl);
    }
    if (status === 'failed' || status === 'cancelled' || status === 'banned' || status === 'expired') {
      throw Error(`Tripo3D task ${status}.`);
    }
  }
  throw Error(`Tripo3D generation timed out after ${timeout_sec ?? 300}s.`);
}

async function runMeshy(cfg, opts) {
  const { task, image_path, prompt, negative_prompt, output_path, format, seed, target_triangles, onProgress, signal, timeout_sec } = opts;
  const auth = { Authorization: `Bearer ${cfg.apiKey}`, 'Content-Type': 'application/json' };
  const deadline = makeDeadline(timeout_sec);
  let endpoint;
  let body;

  if (task === 'image-to-3d') {
    const img = await readImageInfo(image_path);
    const dataUri = `data:${img.mime};base64,${img.bytes.toString('base64')}`;
    endpoint = `${cfg.baseUrl}/image-to-3d`;
    body = {
      image_url: dataUri,
      enable_pbr: true,
      ...(Number.isInteger(target_triangles) ? { target_polycount: target_triangles } : {}),
      ...(Number.isInteger(seed) ? { seed } : {}),
    };
  } else {
    endpoint = `${cfg.baseUrl}/text-to-3d`;
    body = {
      mode: 'preview',
      prompt,
      ...(negative_prompt ? { negative_prompt } : {}),
      ...(Number.isInteger(target_triangles) ? { target_polycount: target_triangles } : {}),
      ...(Number.isInteger(seed) ? { seed } : {}),
    };
  }

  onProgress?.(0.15, 'Submitting task to Meshy...');
  const created = await fetchJson(endpoint, { method: 'POST', headers: auth, body: JSON.stringify(body) }, signal);
  const taskId = created?.result;
  if (!taskId) throw Error('Meshy did not return a task ID.');

  const pollUrl = `${endpoint}/${encodeURIComponent(taskId)}`;
  while (Date.now() < deadline) {
    await sleep(3000, signal);
    const data = await fetchJson(pollUrl, { headers: { Authorization: `Bearer ${cfg.apiKey}` } }, signal);
    if (typeof data?.progress === 'number') {
      onProgress?.(0.15 + 0.75 * Math.min(1, Math.max(0, data.progress / 100)), `Meshy: ${data.status}`);
    }
    if (data?.status === 'SUCCEEDED') {
      const urls = data.model_urls || {};
      const modelUrl = urls[format] || urls.glb || urls.fbx || urls.obj;
      if (!modelUrl) throw Error('Meshy task succeeded without a downloadable model URL.');
      onProgress?.(0.92, 'Downloading generated mesh from Meshy...');
      return downloadAsset(modelUrl, output_path, signal, cfg.baseUrl);
    }
    if (data?.status === 'FAILED' || data?.status === 'EXPIRED' || data?.status === 'CANCELED') {
      throw Error(`Meshy task ${data.status}: ${data.task_error?.message || 'unknown error'}`);
    }
  }
  throw Error(`Meshy generation timed out after ${timeout_sec ?? 300}s.`);
}

function selectFalRoute(task, modelId) {
  const m = (modelId || '').toLowerCase();
  if (m.includes('trellis')) return 'fal-ai/trellis';
  if (m.includes('hunyuan')) return 'fal-ai/hunyuan3d/v2';
  if (task === 'text-to-3d') return 'fal-ai/meshy/text-to-3d/preview';
  return 'fal-ai/triposr';
}

async function runFal(cfg, opts) {
  const { task, image_path, prompt, negative_prompt, output_path, model_id, seed, onProgress, signal, timeout_sec } = opts;
  const auth = { Authorization: `Key ${cfg.apiKey}`, 'Content-Type': 'application/json' };
  const route = selectFalRoute(task, model_id);
  const deadline = makeDeadline(timeout_sec);
  let input;

  if (task === 'image-to-3d') {
    const img = await readImageInfo(image_path);
    const dataUri = `data:${img.mime};base64,${img.bytes.toString('base64')}`;
    input = { image_url: dataUri, ...(Number.isInteger(seed) ? { seed } : {}) };
  } else {
    input = {
      prompt,
      ...(negative_prompt ? { negative_prompt } : {}),
      ...(Number.isInteger(seed) ? { seed } : {}),
    };
  }

  onProgress?.(0.15, `Submitting job to fal.ai (${route})...`);
  const queued = await fetchJson(`${cfg.baseUrl}/${route}`, { method: 'POST', headers: auth, body: JSON.stringify(input) }, signal);
  const statusUrl = queued?.status_url ? validateEndpointUrl(queued.status_url, 'fal status_url') : null;
  const responseUrl = queued?.response_url ? validateEndpointUrl(queued.response_url, 'fal response_url') : null;
  if (!statusUrl || !responseUrl) {
    throw Error('fal.ai did not return queue status/response URLs.');
  }

  while (Date.now() < deadline) {
    await sleep(3000, signal);
    const status = await fetchJson(statusUrl, { headers: { Authorization: `Key ${cfg.apiKey}` } }, signal, cfg.baseUrl);
    if (status?.status === 'COMPLETED') {
      const result = await fetchJson(responseUrl, { headers: { Authorization: `Key ${cfg.apiKey}` } }, signal, cfg.baseUrl);
      const modelUrl =
        result?.model_mesh?.url ||
        result?.mesh?.url ||
        result?.glb?.url ||
        result?.model_urls?.glb ||
        result?.output?.url;
      if (!modelUrl) throw Error('fal.ai completed without a mesh download URL.');
      onProgress?.(0.92, 'Downloading generated mesh from fal.ai...');
      return downloadAsset(modelUrl, output_path, signal, cfg.baseUrl);
    }
    if (status?.status === 'FAILED' || status?.status === 'CANCELLED') {
      throw Error(`fal.ai job ${status.status}.`);
    }
    onProgress?.(0.45, `fal.ai: ${status?.status || 'IN_PROGRESS'}`);
  }
  throw Error(`fal.ai generation timed out after ${timeout_sec ?? 300}s.`);
}

async function runReplicate(cfg, opts) {
  const { task, image_path, prompt, negative_prompt, output_path, model_id, seed, onProgress, signal, timeout_sec } = opts;
  const auth = { Authorization: `Bearer ${cfg.apiKey}`, 'Content-Type': 'application/json' };
  const deadline = makeDeadline(timeout_sec);

  // Use model endpoint when specified as owner/model, else sensible public default.
  const ownerModel = model_id && model_id.includes('/') ? model_id : 'firtoz/trellis';
  const input = {};
  if (task === 'image-to-3d') {
    const img = await readImageInfo(image_path);
    input.images = [`data:${img.mime};base64,${img.bytes.toString('base64')}`];
  } else {
    input.prompt = prompt;
    if (negative_prompt) input.negative_prompt = negative_prompt;
  }
  if (Number.isInteger(seed)) input.seed = seed;

  onProgress?.(0.15, `Submitting prediction to Replicate (${ownerModel})...`);
  const created = await fetchJson(
    `${cfg.baseUrl}/models/${ownerModel}/predictions`,
    { method: 'POST', headers: auth, body: JSON.stringify({ input }) },
    signal
  );
  const pollUrl = created?.urls?.get ? validateEndpointUrl(created.urls.get, 'Replicate poll URL') : null;
  if (!pollUrl) throw Error('Replicate did not return a prediction polling URL.');

  while (Date.now() < deadline) {
    await sleep(3000, signal);
    const pred = await fetchJson(pollUrl, { headers: { Authorization: `Bearer ${cfg.apiKey}` } }, signal, cfg.baseUrl);
    if (pred?.status === 'succeeded') {
      const out = pred.output;
      const modelUrl =
        typeof out === 'string'
          ? out
          : out?.model_file || out?.glb || out?.mesh || (Array.isArray(out) ? out.find(v => typeof v === 'string') : null);
      if (!modelUrl) throw Error('Replicate succeeded without an output model URL.');
      onProgress?.(0.92, 'Downloading generated mesh from Replicate...');
      return downloadAsset(modelUrl, output_path, signal, cfg.baseUrl);
    }
    if (pred?.status === 'failed' || pred?.status === 'canceled') {
      throw Error(`Replicate prediction ${pred.status}: ${pred.error || 'unknown error'}`);
    }
    onProgress?.(0.5, `Replicate: ${pred?.status || 'processing'}`);
  }
  throw Error(`Replicate generation timed out after ${timeout_sec ?? 300}s.`);
}

async function runCustom(cfg, opts) {
  const { task, image_path, prompt, negative_prompt, output_path, format, model_id, seed, target_triangles, texture_size, onProgress, signal, timeout_sec } = opts;
  const headers = { 'Content-Type': 'application/json', Accept: 'application/json' };
  if (cfg.apiKey) headers.Authorization = `Bearer ${cfg.apiKey}`;
  const deadline = makeDeadline(timeout_sec);
  const endpoint = cfg.baseUrl.endsWith('/generate') ? cfg.baseUrl : `${cfg.baseUrl}/generate`;

  const payload = {
    task,
    model_id: model_id || null,
    format,
    ...(Number.isInteger(seed) ? { seed } : {}),
    ...(Number.isInteger(target_triangles) ? { target_triangles } : {}),
    ...(Number.isInteger(texture_size) ? { texture_size } : {}),
  };
  if (task === 'image-to-3d') {
    const img = await readImageInfo(image_path);
    payload.image_base64 = img.bytes.toString('base64');
    payload.image_mime = img.mime;
  } else {
    payload.prompt = prompt;
    if (negative_prompt) payload.negative_prompt = negative_prompt;
  }

  onProgress?.(0.2, 'Submitting request to custom 3D endpoint...');
  const data = await fetchJson(endpoint, { method: 'POST', headers, body: JSON.stringify(payload) }, signal);

  if (data?.b64_model || data?.b64_glb) {
    const buf = Buffer.from(data.b64_model || data.b64_glb, 'base64');
    await mkdir(path.dirname(output_path), { recursive: true });
    await writeFile(output_path, buf);
    const info = await stat(output_path);
    return { output_path, size_bytes: info.size };
  }
  const directUrl = data?.model_url || data?.output_url || data?.download_url;
  if (directUrl) {
    return downloadAsset(directUrl, output_path, signal, cfg.baseUrl, cfg.apiKey ? { Authorization: `Bearer ${cfg.apiKey}` } : {});
  }
  const statusUrlRaw = data?.status_url || (data?.job_id ? `${cfg.baseUrl}/jobs/${encodeURIComponent(data.job_id)}` : null);
  if (!statusUrlRaw) {
    throw Error('Custom endpoint returned neither a model URL, base64 model, nor polling status_url/job_id.');
  }
  const statusUrl = validateEndpointUrl(statusUrlRaw, 'Custom status_url');
  while (Date.now() < deadline) {
    await sleep(2000, signal);
    const st = await fetchJson(statusUrl, { headers: cfg.apiKey ? { Authorization: `Bearer ${cfg.apiKey}` } : {} }, signal, cfg.baseUrl);
    if (typeof st?.progress === 'number') onProgress?.(Math.min(0.95, Math.max(0.2, st.progress)), st.message || st.status || 'Running');
    if (st?.status === 'succeeded' || st?.status === 'completed') {
      const url = st.model_url || st.output_url || st.download_url;
      if (!url) throw Error('Custom endpoint completed without a model URL.');
      return downloadAsset(url, output_path, signal, cfg.baseUrl, cfg.apiKey ? { Authorization: `Bearer ${cfg.apiKey}` } : {});
    }
    if (st?.status === 'failed' || st?.status === 'cancelled') {
      throw Error(`Custom endpoint job ${st.status}: ${st.error || 'unknown error'}`);
    }
  }
  throw Error(`Custom endpoint timed out after ${timeout_sec ?? 300}s.`);
}

export async function runByoGeneration(opts) {
  const cfg = getProviderConfig(opts.provider);
  const runners = {
    tripo: runTripo,
    meshy: runMeshy,
    fal: runFal,
    replicate: runReplicate,
    custom: runCustom,
  };
  const runner = runners[cfg.id];
  const result = await runner(cfg, opts);
  return {
    ok: true,
    backend: 'byo',
    provider: cfg.id,
    ...result,
  };
}
