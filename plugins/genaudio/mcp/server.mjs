#!/usr/bin/env node
import {readFile,realpath,lstat} from 'node:fs/promises';
import os from 'node:os';
import {createInterface} from 'node:readline';
import {randomUUID} from 'node:crypto';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {getLocalAvailability,checkModelInstalled,runLocalGeneration} from './backends/local.mjs';
import {getByoAvailability,runByoGeneration} from './backends/byo.mjs';
import {getGpuStatus,acquireGpu,releaseGpu,getGpuHandoffWarnings} from './gpu_handoff.mjs';
import {discoverFfmpeg,inspectAudioAsset,postprocessGameAudio,synthesizeUiSfx,playAudioFile} from './audio_bridge.mjs';
const manifest=JSON.parse(await readFile(new URL('../harness-plugin.json',import.meta.url),'utf8'));
manifest.models.push(...JSON.parse(process.env.HARNESS_CUSTOM_MODELS || '[]'));
if (process.env.HARNESS_STACK_MODELS) {
 const allowed = process.env.HARNESS_STACK_MODELS.split(',');
 manifest.models = manifest.models.filter(model => allowed.includes(model.id));
}
const providers=['elevenlabs','fal','replicate','openai','custom'],formats=['wav','ogg','mp3','flac'],tasks=['text-to-sfx','text-to-music','text-to-speech'];
const string=(description,maxLength=8192)=>({type:'string',description,minLength:1,maxLength});
const number=(minimum,maximum)=>({type:'number',minimum,maximum});
const integer=(minimum,maximum)=>({type:'integer',minimum,maximum});
const select=values=>({type:'string',enum:values});
const boolean={type:'boolean'};
const generation={prompt:string('Sound description or spoken text'),output_path:string('Output audio file path'),backend:select(['auto','local','byo']),provider:select(providers),model_id:string('Local model ID or provider owner/model'),provider_model:string('BYO model override'),format:select(formats),duration_sec:number(.05,300),negative_prompt:string('Unwanted sounds'),seed:integer(0,4294967295),voice:string('Speech voice'),speed:number(.25,4),steps:integer(1,250),timeout_sec:integer(10,7200),device:select(['auto','cpu','cuda'])};
const audioOptions={format:select(formats),sample_rate:integer(8000,192000),channels:integer(1,2)};
const definitions=[
 ['get_audio_capabilities','Inspect local, BYO, GPU handoff and audio processing availability.',{},[]],
 ['list_audio_models','List bundled local models and installation status.',{task:select([...tasks,'text-to-audio']),installed_only:boolean},[]],
 ...[['sfx','Generate organic SFX, foley, impacts or ambience.'],['music','Generate original music, BGM, stingers or loop material.'],['speech','Generate dialogue, NPC barks or narration.']].map(([t,d])=>['start_text_to_'+t,d,generation,['prompt']]),
 ['get_job_status','Long-poll a job; use wait_sec: 15.',{job_id:string('Job ID'),wait_sec:number(0,30)},['job_id']],
 ['cancel_job','Cancel an active job and release GPU after worker cleanup.',{job_id:string('Job ID')},['job_id']],
 ['inspect_audio_asset','Inspect duration, format, peak and RMS levels.',{input_path:string('Existing audio file')},['input_path']],
 ['postprocess_game_audio','Finish audio: trim, loop crossfade, fades, loudness and engine formats.',{input_path:string('Existing audio file'),output_path:string('Destination file'),...audioOptions,target_engine:select(['generic','godot4','unity','unreal']),audio_type:select(['sfx','music','speech','ambience']),trim_silence:boolean,max_duration_sec:number(.01,3600),loop:boolean,loop_crossfade_sec:number(0,30),fade_in_sec:number(0,30),fade_out_sec:number(0,30),loudness_lufs:number(-70,-5)},['input_path']],
 ['synthesize_ui_sfx','Deterministic procedural UI sounds; no AI runtime needed.',{preset:select(['click','hover','confirm','cancel','error','chime','powerup','laser','hit','coin']),output_path:string('Destination file'),format:select(formats),sample_rate:integer(8000,192000),duration_sec:number(.01,10),seed:integer(0,4294967295),gain_db:number(-60,6)},['preset']]
];
export const toolDefinitions=definitions.map(([name,description,properties,required])=>({name,description,inputSchema:{type:'object',properties,required,additionalProperties:false}}));
export function validateArgs(name,args){const def=toolDefinitions.find(t=>t.name===name);if(!def)throw Error('Unknown tool: '+name);if(!args||typeof args!=='object'||Array.isArray(args))throw Error('Arguments must be an object.');const s=def.inputSchema;for(const k of s.required)if(args[k]===undefined)throw Error(`Missing required argument: ${k}`);for(const [k,v]of Object.entries(args)){const spec=s.properties[k];if(!spec)throw Error(`Unknown argument: ${k}`);if(spec.type==='string'){if(typeof v!=='string'||!v.trim()||v.length>(spec.maxLength||8192)||/[\x00-\x1f\x7f]/.test(v.replace(/[\r\n\t]/g,'')))throw Error(`Invalid string: ${k}`);if(k.endsWith('_path')&&/[\r\n\t]/.test(v))throw Error('Invalid path.');}else if(spec.type==='boolean'){if(typeof v!=='boolean')throw Error(`Invalid boolean: ${k}`);}else if(typeof v!=='number'||!Number.isFinite(v)||(spec.type==='integer'&&!Number.isInteger(v))||v<spec.minimum||v>spec.maximum)throw Error(`Out of range: ${k}`);if(spec.enum&&!spec.enum.includes(v))throw Error(`Invalid choice: ${k}`);}return args;}
const matches=(m,task)=>m.task===task||(m.task==='text-to-audio'&&['text-to-sfx','text-to-music'].includes(task));
export async function resolveExecutionTarget(requestedBackend,requestedProvider,task,modelId){
 if(process.env.HARNESS_STACK_MODELS){
  const provider=process.env.HARNESS_STACK_PROVIDER;
  if(requestedBackend==='byo'||(!modelId&&!manifest.models.length&&provider)){
   if(!provider||modelId||(requestedProvider&&requestedProvider!==provider))throw Error('Select the configured cloud provider assigned to this stack.');
   requestedProvider=provider;
   requestedBackend='byo';
  }else{
   if(!manifest.models.length||(modelId&&!manifest.models.some(m=>m.id===modelId)))throw Error('Add a matching audio model to this stack.');
   requestedBackend='local';
  }
 }
 const backend=requestedBackend||process.env.GENAUDIO_BACKEND||'auto',provider=requestedProvider||process.env.GENAUDIO_BYO_PROVIDER||'elevenlabs';
 if(!['auto','local','byo'].includes(backend)||!providers.includes(provider))throw Error('Invalid configured backend/provider.');
 const models=await Promise.all(manifest.models.map(async m=>({...m,...await checkModelInstalled(m)})));
 let model=modelId?models.find(m=>m.id===modelId):null;
 if(model&&!matches(model,task))throw Error(`Model ${model.id} does not support ${task}.`);
  // Local Only: no cloud upload unless the owner set GENAUDIO_BACKEND=byo. A tool call cannot opt in.
 const byoBlocked=(process.env.HARNESS_RUN_MODE||'').trim().toLowerCase()==='local'&&process.env.GENAUDIO_BACKEND!=='byo';
 if(byoBlocked&&backend==='byo')throw Error('BYO providers are disabled in Local Only mode. The owner can opt in by setting GENAUDIO_BACKEND=byo.');
 const shared=getLocalAvailability(),byo=byoBlocked?{}:getByoAvailability();
 const runtimeFor=m=>m?.backend==='stable-audio-3'?getLocalAvailability(m.backend):shared;
 const autoByo=backend==='auto'&&byo[provider]&&!shared.ready_via_worker&&!models.some(m=>m.installed&&matches(m,task)&&runtimeFor(m).ready_via_python);
 if(!modelId){const preferred=models.find(m=>m.id===(process.env.GENAUDIO_DEFAULT_MODEL||'audioldm2'));model=(preferred&&matches(preferred,task)&&(preferred.installed||shared.ready_via_worker||backend==='byo'||autoByo)?preferred:null)||models.find(m=>m.installed&&matches(m,task))||models.find(m=>m.starter&&matches(m,task)&&!m.gated)||models.find(m=>m.starter&&matches(m,task));}
 const local=runtimeFor(model);
 const ready=Boolean(model&&(local.ready_via_worker||(local.ready_via_python&&model.installed)));
 const resolved=backend==='auto'?(ready?'local':byo[provider]?'byo':'local'):backend;
 if(resolved==='byo'){if(!byo[provider])throw Error(`Configure the ${provider} provider in Harness plugin settings.`);return {backend:'byo',provider,model_id:modelId||model?.id,model_backend:model?.backend};}
 if(!model)throw Error('Unknown local model. Select a model from list_audio_models.');
 if(!local.ready_via_worker&&!model.installed)throw Error(`Download ${model.id} from the Audio Generation model pool first.`);
 if(!local.ready_via_worker&&!local.ready_via_python)throw Error(local.setup_command);
 return {backend:'local',provider:null,model_id:model.id,model_backend:model.backend};
}
const jobs=new Map(),terminal=new Set(['succeeded','failed','cancelled']);let shuttingDown=false,localTail=Promise.resolve();
function publicJob(j){const {controller,done,listeners,...rest}=j;return rest;}
function update(j,fields){Object.assign(j,fields,{updated_at:new Date().toISOString()});for(const notify of j.listeners)notify();}
async function execute(j,opts){let gpuAttempt=false,result,error;
 try{
  j.controller.signal.throwIfAborted();
  if(j.backend==='local'){gpuAttempt=true;update(j,{status:'acquiring_gpu'});await acquireGpu(j.job_id,{model_id:j.model_id,signal:j.controller.signal,timeout_sec:opts.timeout_sec});}
  j.controller.signal.throwIfAborted();update(j,{status:'running'});
  const run=j.backend==='local'?runLocalGeneration:runByoGeneration;
  result=await run({...opts,...{backend:j.backend,provider:j.provider,model_id:j.model_id,model_backend:j.model_backend},signal:j.controller.signal,onProgress:(progress,message)=>update(j,{progress,message})});
 }catch(e){error={message:j.timed_out?'Generation timed out.':redact(e.message),...(e.missing_packages?{missing_packages:e.missing_packages}:{}),...(e.install_hint?{install_hint:e.install_hint}:{})};}
 finally{
  if(gpuAttempt){update(j,{status:'releasing_gpu'});const release=await releaseGpu(j.job_id);if(!release.ok)j.warnings.push('GPU release failed; inspect Harness GPU control status.');}
  const cancelled=j.controller.signal.aborted&&!j.timed_out;
  update(j,{status:cancelled?'cancelled':error||j.timed_out?'failed':'succeeded',...(result?{result}:{}),...(error?{error}:{}),finished_at:new Date().toISOString()});
  if(j.status==='succeeded'&&process.env.GENAUDIO_AUTO_PLAY==='true')j.playback=playAudioFile(result.output_path);
 }
}
async function start(task,args){if(shuttingDown)throw Error('Server is shutting down.');if(process.env.HARNESS_STACK_MODELS&&args.provider_model)throw Error('Provider model overrides are disabled for this stack.');const target=await resolveExecutionTarget(args.backend,args.provider,task,args.model_id);if(shuttingDown)throw Error('Server is shutting down.');const format=args.format||process.env.GENAUDIO_DEFAULT_FORMAT||'wav';if(!formats.includes(format))throw Error('Invalid default format.');const id=randomUUID(),output=await safeOutputPath(args.output_path||`audio/${id}.${format}`);if(path.extname(output).toLowerCase()!=='.'+format)throw Error('output_path extension must match format.');const j={job_id:id,...target,status:'queued',progress:0,output_path:output,warnings:getGpuHandoffWarnings(),created_at:new Date().toISOString(),controller:new AbortController(),listeners:new Set()};jobs.set(id,j);
 const opts={...args,task,format,output_path:output,timeout_sec:Math.min(args.timeout_sec||600,target.backend==='local'?1740:7200)};const run=async()=>{if(j.status==='cancelled')return;const timer=setTimeout(()=>{j.timed_out=true;j.controller.abort();},opts.timeout_sec*1000);try{await execute(j,opts);}finally{clearTimeout(timer);}};
 if(j.backend==='local'){j.done=localTail.then(run);localTail=j.done.catch(()=>{});}else j.done=Promise.resolve().then(run);
 return publicJob(j);
}
function getJob(id){const j=jobs.get(id);if(!j)throw Error('Unknown job_id.');return j;}
async function poll(j,sec){if(!terminal.has(j.status)&&sec>0)await new Promise(resolve=>{const finish=()=>{if(terminal.has(j.status)){cleanup();resolve();}};const cleanup=()=>{clearTimeout(timer);j.listeners.delete(finish);};const timer=setTimeout(()=>{cleanup();resolve();},sec*1000);j.listeners.add(finish);finish();});return publicJob(j);}
async function canonicalPath(file) {
 try { return await realpath(file); }
 catch (error) {
  if (error.code !== 'ENOENT') throw error;
  const entry=await lstat(file).catch(e=>{if(e.code!=='ENOENT')throw e;return null;});
  if(entry?.isSymbolicLink())throw Error('output_path contains a dangling symbolic link.');
  const parent = path.dirname(file);
  if (parent === file) throw error;
  return path.join(await canonicalPath(parent),path.basename(file));
 }
}
async function safeOutputPath(file) {
 const output=await canonicalPath(path.resolve(file));
 const roots=[process.cwd(),os.tmpdir(),...(process.env.GENAUDIO_ALLOWED_OUTPUT_DIRS||'').split(path.delimiter).filter(Boolean)];
 for(const root of roots){const relative=path.relative(await canonicalPath(path.resolve(root)),output);if(relative===''||(!relative.startsWith('..'+path.sep)&&relative!=='..'&&!path.isAbsolute(relative)))return output;}
 throw Error('output_path must be inside the working directory, temporary directory, or GENAUDIO_ALLOWED_OUTPUT_DIRS.');
}
export async function callTool(name,args={}){validateArgs(name,args);
 if(name==='postprocess_game_audio'||name==='synthesize_ui_sfx'){
  const format=args.format||(name==='synthesize_ui_sfx'?'wav':args.target_engine==='godot4'&&(args.loop||args.audio_type==='music')?'ogg':'wav');
  const output=args.output_path||(name==='synthesize_ui_sfx'?`audio/${args.preset||'click'}.${format}`:path.join(path.dirname(args.input_path),path.parse(args.input_path).name+'.processed.'+format));
  args={...args,output_path:await safeOutputPath(output)};
 }
 if(name.startsWith('start_text_to_'))return start(name.slice(6).replaceAll('_','-'),args);
 if(name==='get_job_status')return poll(getJob(args.job_id),args.wait_sec??0);
 if(name==='cancel_job'){const j=getJob(args.job_id);if(!terminal.has(j.status)){j.controller.abort();if(j.status==='queued')update(j,{status:'cancelled',finished_at:new Date().toISOString()});}return publicJob(j);}
 if(name==='get_audio_capabilities')return {configured_backend:process.env.GENAUDIO_BACKEND||'auto',byo:{providers:getByoAvailability()},local:getLocalAvailability(),gpu_handoff:await getGpuStatus(),audio_processing:discoverFfmpeg(),models:manifest.models.map(({id,task,backend})=>({id,task,backend})),warnings:getGpuHandoffWarnings()};
 if(name==='list_audio_models'){const models=await Promise.all(manifest.models.filter(m=>!args.task||matches(m,args.task)).map(async m=>({...m,...await checkModelInstalled(m)})));return {models:models.filter(m=>!args.installed_only||m.installed)};}
 if(name==='inspect_audio_asset')return inspectAudioAsset(args);
 if(name==='postprocess_game_audio')return postprocessGameAudio(args);
 if(name==='synthesize_ui_sfx'){const r=await synthesizeUiSfx(args);if(process.env.GENAUDIO_AUTO_PLAY==='true')r.playback=playAudioFile(r.output_path);return r;}
 throw Error('Unknown tool.');
}
function redact(value){let s=String(value||'');for(const key of ['HARNESS_GPU_CONTROL_TOKEN',...manifest.secrets.map(s=>s.key)]){const secret=process.env[key];if(secret)s=s.split(secret).join('[redacted]');}return s;}
function send(message){process.stdout.write(redact(JSON.stringify(message))+'\n');}
async function handle(m){if(!m||m.jsonrpc!=='2.0'||typeof m.method!=='string')return send({jsonrpc:'2.0',id:m?.id??null,error:{code:-32600,message:'Invalid Request'}});const reply=result=>{if(m.id!==undefined)send({jsonrpc:'2.0',id:m.id,result});};try{
 if(m.method==='initialize')reply({protocolVersion:'2024-11-05',capabilities:{tools:{}},serverInfo:{name:'genaudio',version:'1.0.0'}});
 else if(m.method==='ping')reply({});
 else if(m.method==='tools/list')reply({tools:toolDefinitions});
 else if(m.method==='tools/call'){try{const r=await callTool(m.params?.name,m.params?.arguments??{});reply({content:[{type:'text',text:JSON.stringify(r)}],isError:false});}catch(e){reply({content:[{type:'text',text:redact(e.message)}],isError:true});}}
 else if(!m.method.startsWith('notifications/')){if(m.id!==undefined)send({jsonrpc:'2.0',id:m.id,error:{code:-32601,message:'Method not found'}});}
 }catch(e){if(m.id!==undefined)send({jsonrpc:'2.0',id:m.id,error:{code:-32603,message:redact(e.message)}});}}
async function shutdown(){if(shuttingDown)return;shuttingDown=true;for(const j of jobs.values())if(!terminal.has(j.status))j.controller.abort();await Promise.allSettled([...jobs.values()].map(j=>j.done));process.exit(0);}
if(process.argv[1]&&path.resolve(process.argv[1])===fileURLToPath(import.meta.url)){
 const lines=createInterface({input:process.stdin,crlfDelay:Infinity});
 lines.on('line',line=>{let m;try{m=JSON.parse(line);}catch{send({jsonrpc:'2.0',id:null,error:{code:-32700,message:'Parse error'}});return;}void handle(m);});
 lines.on('close',()=>{void shutdown();});process.on('SIGINT',shutdown);process.on('SIGTERM',shutdown);
}
