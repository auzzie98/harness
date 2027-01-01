import { mkdir, writeFile, stat } from 'node:fs/promises';
import path from 'node:path';
import {randomUUID} from 'node:crypto';
import { setTimeout as delay } from 'node:timers/promises';
import { postprocessGameAudio, inspectAudioAsset } from '../audio_bridge.mjs';

export function validateEndpointUrl(rawUrl, label = 'Endpoint') {
  let u; try { u = new URL(rawUrl); } catch { throw Error(`${label}: invalid URL.`); }
  if (u.username || u.password || !(u.protocol === 'https:' || (u.protocol === 'http:' && ['localhost','127.0.0.1','[::1]'].includes(u.hostname.toLowerCase())))) throw Error(`${label}: HTTPS or loopback HTTP required; embedded credentials forbidden.`);
  return u.toString().replace(/\/+$/, '');
}
const loopback = host => host === 'localhost' || host.endsWith('.localhost') || ['::1','[::1]'].includes(host) || /^127\./.test(host);
function returnedUrl(raw, base, label) {
 const safe = validateEndpointUrl(raw, label), host = new URL(safe).hostname.toLowerCase();
 if (base && new URL(safe).origin === new URL(base).origin) return safe;
 const octets = host.split('.').map(Number);
 const privateV4 = octets.length === 4 && (octets[0] === 0 || octets[0] === 10 || octets[0] === 127 || (octets[0] === 169 && octets[1] === 254) || (octets[0] === 172 && octets[1] >= 16 && octets[1] <= 31) || (octets[0] === 192 && octets[1] === 168));
 // Also cover IPv4-mapped IPv6 literals normalized by URL.
 const mapped = host.match(/^\[::ffff:([\da-f]+):([\da-f]+)\]$/i);
 const mappedHost = mapped ? [parseInt(mapped[1],16) >> 8,parseInt(mapped[1],16) & 255,parseInt(mapped[2],16) >> 8,parseInt(mapped[2],16) & 255].join('.') : null;
 if (mappedHost) returnedUrl('https://' + mappedHost, base, label);
 const privateV6 = host === '[::]' || /^\[(?:f[cd][\da-f]{2}:|fe80:)/i.test(host);
 if (loopback(host) || host === 'localhost.' || privateV4 || privateV6) {
  throw Error(`${label}: private or loopback provider URLs are forbidden.`);
 }
 return safe;
}
function pcm16Wav(bytes, rate) {
 const header = Buffer.alloc(44);
 header.write('RIFF');header.writeUInt32LE(bytes.length+36,4);header.write('WAVEfmt ',8);header.writeUInt32LE(16,16);header.writeUInt16LE(1,20);header.writeUInt16LE(1,22);header.writeUInt32LE(rate,24);header.writeUInt32LE(rate*2,28);header.writeUInt16LE(2,32);header.writeUInt16LE(16,34);header.write('data',36);header.writeUInt32LE(bytes.length,40);
 return Buffer.concat([header,bytes]);
}
const keys = {elevenlabs:'ELEVENLABS_API_KEY',fal:'FAL_KEY',replicate:'REPLICATE_API_TOKEN',openai:'OPENAI_API_KEY',custom:'GENAUDIO_CUSTOM_API_KEY'};
export function getByoAvailability() { return Object.fromEntries(Object.entries(keys).map(([p,k]) => [p,p === 'custom' ? Boolean(process.env.GENAUDIO_BYO_BASE_URL?.trim()) : Boolean(process.env[k]?.trim())])); }
// Redirects are deliberately rejected so credentials cannot cross origins.
export async function request(url, options = {}) {
  const r = await fetch(validateEndpointUrl(url), {...options, redirect:'error'});
  if (!r.ok) throw Error(`Audio endpoint returned HTTP ${r.status}.`);
  return r;
}
export async function consumeAudioResponse(response, opts, pollHeaders = {}, baseUrl = '') {
  let r = response, responseUrl = null, statusPoll = null;
  for (;;) {
    opts.signal?.throwIfAborted();
    if (!(r.headers.get('content-type') || '').includes('json')) {
      let bytes = Buffer.from(await r.arrayBuffer());
      if (!bytes.length) throw Error('Endpoint returned empty audio.');
      if (opts.raw_pcm_rate && bytes.toString('ascii',0,4) !== 'RIFF' && !/audio\/(?:mpeg|wav)/i.test(r.headers.get('content-type') || '')) bytes = pcm16Wav(bytes, opts.raw_pcm_rate);
      if (!bytes.length) throw Error('Endpoint returned empty audio.');
      await mkdir(path.dirname(opts.output_path), {recursive:true});
      // Store the original container separately; ffmpeg detects the actual format.
      const source = `${opts.output_path}.provider-${randomUUID()}.audio`;
      try { await writeFile(source, bytes); await postprocessGameAudio({input_path:source,output_path:opts.output_path,format:opts.format || 'wav',signal:opts.signal}); }
      finally { const {rm} = await import('node:fs/promises'); await rm(source,{force:true}); }
      return {ok:true,output_path:opts.output_path,size_bytes:(await stat(opts.output_path)).size};
    }
    const d = await r.json();
    if (d.response_url) responseUrl = returnedUrl(d.response_url, baseUrl, 'Result URL');
    if (opts.allow_local_path && d.output_path) {
      if (path.resolve(d.output_path) === path.resolve(opts.output_path)) { const info = await inspectAudioAsset({input_path:opts.output_path,signal:opts.signal}); return {ok:true,output_path:opts.output_path,size_bytes:info.size_bytes}; }
      const result = await postprocessGameAudio({input_path:d.output_path,output_path:opts.output_path,format:opts.format || 'wav',signal:opts.signal});
      return {ok:true,output_path:result.output_path,size_bytes:result.after.size_bytes};
    }
    if (['failed','error','canceled','cancelled'].includes(String(d.status).toLowerCase()) || d.error) throw Error('Audio provider job failed or was cancelled.');
    if (d.b64_audio || d.b64_wav) {
      r = new Response(Buffer.from(d.b64_audio || d.b64_wav,'base64'),{headers:{'content-type':'audio/wav'}}); continue;
    }
    const output = d.audio_url || d.output_url || d.download_url || d.audio?.url || d.audio_file?.url || (typeof d.output === 'string' ? d.output : Array.isArray(d.output) ? d.output[0] : d.output?.audio || d.output?.audio_out);
    if (output) { r = await request(returnedUrl(output,baseUrl,'Download URL'),{signal:opts.signal}); continue; }
    if (d.status === 'COMPLETED' && responseUrl) { r = await request(responseUrl,{headers:new URL(responseUrl).origin === new URL(baseUrl).origin ? pollHeaders : {},signal:opts.signal}); continue; }
    const statusUrl = d.status_url || d.urls?.get || statusPoll || (d.job_id && baseUrl ? `${baseUrl}/jobs/${encodeURIComponent(d.job_id)}` : null);
    if (!statusUrl) throw Error('Audio response has no audio or polling URL.');
    const safe = returnedUrl(statusUrl,baseUrl,'Polling URL'); statusPoll = safe;
    const sameOrigin = baseUrl && new URL(safe).origin === new URL(baseUrl).origin;
    await delay(1500,undefined,{signal:opts.signal});
    r = await request(safe,{headers:sameOrigin ? pollHeaders : {},signal:opts.signal});

  }
}
export async function runByoGeneration(opts) {
  const p = opts.provider; const key = process.env[keys[p]] || '';
  if (!keys[p] || !getByoAvailability()[p]) throw Error(`Configure ${keys[p] || 'a supported BYO provider'} in plugin settings.`);
  const speech = opts.task === 'text-to-speech';
  let base, endpoint, headers = {}, body;
  if (p === 'elevenlabs') {
    base='https://api.elevenlabs.io/v1'; headers={'xi-api-key':key};
    if (opts.task === 'text-to-music') throw Error('ElevenLabs adapter supports SFX and speech; select fal or Replicate for music.');
    endpoint=speech ? `/text-to-speech/${encodeURIComponent(opts.voice || 'JBFqnCBsd6RMkjVDRZzb')}` : '/sound-generation';
    body=speech ? {text:opts.prompt,model_id:'eleven_multilingual_v2'} : {text:opts.prompt,duration_seconds:Math.min(22,Math.max(.5,opts.duration_sec ?? 5))};
    if ((opts.format || 'wav') === 'wav') { endpoint += '?output_format=pcm_44100'; opts = {...opts,raw_pcm_rate:44100}; }
  } else if (p === 'openai') {
    if (!speech) throw Error('OpenAI audio adapter supports text-to-speech only.');
    base='https://api.openai.com/v1';endpoint='/audio/speech';headers={Authorization:`Bearer ${key}`};body={model:opts.provider_model || 'gpt-4o-mini-tts',input:opts.prompt,voice:opts.voice || 'alloy',response_format:'wav'};
  } else if (p === 'fal') {
    base='https://queue.fal.run';endpoint=speech ? '/fal-ai/kokoro/american-english' : '/fal-ai/stable-audio';headers={Authorization:`Key ${key}`};body=speech ? {prompt:opts.prompt,voice:opts.voice || 'af_heart'} : {prompt:opts.prompt,seconds_total:Math.min(47,Math.max(1,Math.round(opts.duration_sec || 10)))};
  } else if (p === 'replicate') {
    base='https://api.replicate.com/v1'; const model=opts.provider_model || (opts.model_id?.includes('/') ? opts.model_id : speech ? 'suno-ai/bark' : 'meta/musicgen');
    if (!/^[\w.-]+\/[\w.-]+$/.test(model)) throw Error('Replicate model must be owner/model.');
    endpoint=`/models/${model}/predictions`;headers={Authorization:`Bearer ${key}`};body={input:speech ? {prompt:opts.prompt} : {prompt:opts.prompt,duration:opts.duration_sec || 10}};
  } else {
    base=validateEndpointUrl(process.env.GENAUDIO_BYO_BASE_URL,'GENAUDIO_BYO_BASE_URL');endpoint='/generate';if(key) headers.Authorization=`Bearer ${key}`;
    body={task:opts.task,prompt:opts.prompt,negative_prompt:opts.negative_prompt,model_id:opts.provider_model || opts.model_id,format:opts.format,duration_sec:opts.duration_sec,seed:opts.seed,voice:opts.voice};
  }
  headers['Content-Type']='application/json';
  try {
    const r=await request(base+endpoint,{method:'POST',headers,body:JSON.stringify(body),signal:opts.signal});
    return await consumeAudioResponse(r,opts,headers,base);
  } catch (error) {
    if (p === 'replicate' && /HTTP (400|404|422)/.test(error.message)) throw Error(`${error.message} Check Replicate model ${endpoint.split('/').slice(2,4).join('/')}: use an accessible owner/model with a published version supporting the predictions endpoint.`);
    throw error;
  }
}
