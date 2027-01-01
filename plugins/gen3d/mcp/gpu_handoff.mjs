/**
 * GPU handoff client for Harness-managed local LLM VRAM coordination.
 * Uses HARNESS_GPU_CONTROL_URL + HARNESS_GPU_CONTROL_TOKEN when provided.
 * Never logs or returns the control token.
 */

const FALSE_VALUES = new Set(['0', 'false', 'no', 'off']);
const LOOPBACK_HOSTS = new Set(['localhost', '127.0.0.1', '::1', '[::1]']);

export const GPU_HANDOFF_DISABLED_WARNING =
  'WARNING: Disabling GPU handoff keeps llama-server resident in VRAM during local 3D generation. On GPUs with <=16 GiB VRAM this frequently causes CUDA OOM errors or severe slowdowns.';

export function isLocalRunMode() {
  return (process.env.HARNESS_RUN_MODE || '').trim().toLowerCase() === 'local';
}

export function isGpuHandoffEnabled() {
  const raw = (process.env.GEN3D_GPU_HANDOFF ?? 'true').trim().toLowerCase();
  if (raw === '') return true;
  return !FALSE_VALUES.has(raw);
}

function getControlConfig() {
  const rawUrl = (process.env.HARNESS_GPU_CONTROL_URL || '').trim();
  const token = (process.env.HARNESS_GPU_CONTROL_TOKEN || '').trim();
  if (!rawUrl) {
    return { configured: false, url: null, hasToken: Boolean(token), error: null };
  }
  let parsed;
  try {
    parsed = new URL(rawUrl);
  } catch {
    return { configured: false, url: null, hasToken: Boolean(token), error: 'Invalid HARNESS_GPU_CONTROL_URL.' };
  }
  if (parsed.username || parsed.password) {
    return { configured: false, url: null, hasToken: Boolean(token), error: 'HARNESS_GPU_CONTROL_URL must not contain embedded credentials.' };
  }
  const isHttps = parsed.protocol === 'https:';
  const isLoopbackHttp = parsed.protocol === 'http:' && LOOPBACK_HOSTS.has(parsed.hostname.toLowerCase());
  if (!isHttps && !isLoopbackHttp) {
    return {
      configured: false,
      url: null,
      hasToken: Boolean(token),
      error: 'HARNESS_GPU_CONTROL_URL must use HTTPS or loopback HTTP.',
    };
  }
  return {
    configured: true,
    url: parsed.toString().replace(/\/+$/, ''),
    hasToken: Boolean(token),
    token,
    error: null,
  };
}

export function getGpuHandoffWarnings() {
  const warnings = [];
  if (!isGpuHandoffEnabled() && isLocalRunMode()) {
    warnings.push(GPU_HANDOFF_DISABLED_WARNING);
  }
  const cfg = getControlConfig();
  if (cfg.error) warnings.push(`GPU control warning: ${cfg.error}`);
  return warnings;
}

async function controlRequest(endpoint, method = 'GET', body = null, signal = null, timeoutMs = 15000) {
  const cfg = getControlConfig();
  if (!cfg.configured) {
    return { ok: false, skipped: true, reason: cfg.error || 'HARNESS_GPU_CONTROL_URL is not configured.' };
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const onAbort = () => controller.abort();
  if (signal) {
    if (signal.aborted) {
      clearTimeout(timer);
      throw Error('GPU handoff request aborted.');
    }
    signal.addEventListener('abort', onAbort, { once: true });
  }
  try {
    const headers = { Accept: 'application/json' };
    if (cfg.token) headers.Authorization = `Bearer ${cfg.token}`;
    if (body !== null) headers['Content-Type'] = 'application/json';
    const res = await fetch(`${cfg.url}${endpoint}`, {
      method,
      headers,
      body: body !== null ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    });
    const text = await res.text();
    let json = null;
    if (text) {
      try {
        json = JSON.parse(text);
      } catch {
        json = { raw: text.slice(0, 500) };
      }
    }
    if (!res.ok) {
      const msg = json?.error || json?.message || `HTTP ${res.status}`;
      return { ok: false, status: res.status, error: String(msg) };
    }
    return { ok: true, status: res.status, data: json };
  } catch (err) {
    return { ok: false, error: err?.name === 'AbortError' ? 'GPU control request timed out or was cancelled.' : err.message };
  } finally {
    clearTimeout(timer);
    if (signal) signal.removeEventListener('abort', onAbort);
  }
}

export async function getGpuStatus() {
  const enabled = isGpuHandoffEnabled();
  const cfg = getControlConfig();
  const warnings = getGpuHandoffWarnings();
  const base = {
    enabled,
    configured: cfg.configured,
    control_url_present: Boolean((process.env.HARNESS_GPU_CONTROL_URL || '').trim()),
    token_present: cfg.hasToken,
    run_mode: (process.env.HARNESS_RUN_MODE || 'unknown').trim() || 'unknown',
    warnings,
  };
  if (!cfg.configured) {
    return { ...base, remote_status: null };
  }
  const resp = await controlRequest('/gpu/status', 'GET', null, null, 5000);
  if (!resp.ok) {
    return { ...base, remote_status: { reachable: false, error: resp.error } };
  }
  // Strip any unexpected sensitive fields before returning.
  const data = resp.data && typeof resp.data === 'object' ? { ...resp.data } : resp.data;
  if (data && typeof data === 'object') {
    delete data.token;
    delete data.secret;
    delete data.authorization;
  }
  return { ...base, remote_status: { reachable: true, ...(typeof data === 'object' ? data : { value: data }) } };
}

export async function acquireGpu(owner, opts = {}) {
  const warnings = getGpuHandoffWarnings();
  if (!isGpuHandoffEnabled()) {
    return { ok: true, acquired: false, skipped: true, reason: 'GEN3D_GPU_HANDOFF is disabled.', warnings };
  }
  const cfg = getControlConfig();
  if (!cfg.configured) {
    return {
      ok: true,
      acquired: false,
      skipped: true,
      reason: cfg.error || 'HARNESS_GPU_CONTROL_URL is not set; proceeding without Harness GPU handoff.',
      warnings,
    };
  }
  const resp = await controlRequest(
    '/gpu/acquire',
    'POST',
    {
      owner,
      plugin: 'gen3d',
      model_id: opts.model_id || null,
      reason: opts.reason || 'local-3d-generation',
      timeout_sec: opts.lease_sec ?? opts.timeout_sec ?? 60,
    },
    opts.signal || null,
    Math.max(15000, (opts.timeout_sec ?? 60) * 1000)
  );
  if (!resp.ok) {
    throw Error(`GPU handoff acquire failed: ${resp.error}`);
  }
  return { ok: true, acquired: true, owner, data: resp.data ?? null, warnings };
}

export async function releaseGpu(owner) {
  if (!isGpuHandoffEnabled()) {
    return { ok: true, released: false, skipped: true };
  }
  const cfg = getControlConfig();
  if (!cfg.configured) {
    return { ok: true, released: false, skipped: true };
  }
  const resp = await controlRequest('/gpu/release', 'POST', { owner, plugin: 'gen3d' }, null, 15000);
  if (resp.status === 409) {
    return { ok: true, released: false, skipped: true }; // Another owner holds the lease, so we do not.
  }
  if (!resp.ok) {
    process.stderr.write(`[gen3d-mcp] GPU handoff release warning (${owner}): ${resp.error}\n`);
    return { ok: false, released: false, error: resp.error };
  }
  return { ok: true, released: true, owner, data: resp.data ?? null };
}

export async function withGpuHandoff(owner, fn, opts = {}) {
  const acquireResult = await acquireGpu(owner, opts);
  try {
    return await fn(acquireResult);
  } finally {
    if (acquireResult.acquired) {
      await releaseGpu(owner);
    }
  }
}
