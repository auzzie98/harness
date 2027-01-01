import {spawn,spawnSync} from 'node:child_process';
import {existsSync} from 'node:fs';
import {stat,mkdir} from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {createInterface} from 'node:readline';
import {validateEndpointUrl,request,consumeAudioResponse} from './byo.mjs';
import {sanitizedChildEnv} from '../child_env.mjs';
const script=fileURLToPath(new URL('../local_worker.py',import.meta.url));
export function getModelsRoot(){return process.env.HARNESS_MODELS_DIR ? path.join(path.resolve(process.env.HARNESS_MODELS_DIR),'plugins','audio-gen') : null;}
export function resolveModelDir(id){if(!/^[a-z0-9][a-z0-9-]*(?:\.[a-z0-9][a-z0-9-]*)*$/.test(id || '')) throw Error('Invalid model ID.');return getModelsRoot() ? path.join(getModelsRoot(),id) : null;}
export async function checkModelInstalled(model){const dir=resolveModelDir(model.id),missing=[];for(const f of model.hf_files){try{const s=await stat(path.join(dir || '/nonexistent',f));if(!dir || !s.isFile() || !s.size)missing.push(f);}catch{missing.push(f);}}return {installed:!missing.length,model_dir:dir,missing_files:missing};}
function managedPython(venv='venv'){return process.env.GENAUDIO_RUNTIME_DIR ? path.join(process.env.GENAUDIO_RUNTIME_DIR,venv,process.platform==='win32'?'Scripts/python.exe':'bin/python') : null;}
// Stable Audio 3 only runs from its own venv; the configured and system Pythons cannot load it.
export function findPython(backend){
  if(backend==='stable-audio-3'){const command=managedPython('venv-sa3');return command&&existsSync(command)?{command,available:true,configured:false,managed:true}:{command:null,available:false};}const configured=process.env.GENAUDIO_LOCAL_PYTHON;const managed=managedPython();for(const command of [configured,managed,'python3','python'].filter(Boolean)){const p=spawnSync(command,['--version'],{shell:false,timeout:4000,stdio:'ignore',windowsHide:true,env:sanitizedChildEnv()});if(p.status===0)return {command,available:true,configured:command===configured,managed:command===managed};if(command===configured)return {command,available:false,configured:true,managed:false};}return {command:null,available:false};}
const torchProbes = new Map();
function pythonReady(py) {
 if (!py.available) return false;
 if (py.configured || py.managed) return true;
 const cached = torchProbes.get(py.command);
 if (cached && Date.now() - cached.at < 30000) return cached.ready;
 const probe = spawnSync(py.command, ['-c', "import importlib.util; raise SystemExit(0 if importlib.util.find_spec('torch') else 1)"], {shell:false,timeout:3000,stdio:'ignore',windowsHide:true,env:sanitizedChildEnv()});
 const ready = probe.status === 0;
 torchProbes.set(py.command, {ready,at:Date.now()});
 return ready;
}
export function getLocalAvailability(backend){let url=null,error=null;try{if(process.env.GENAUDIO_LOCAL_WORKER_URL)url=validateEndpointUrl(process.env.GENAUDIO_LOCAL_WORKER_URL,'GENAUDIO_LOCAL_WORKER_URL');}catch(e){error=e.message;}const py=findPython(backend),managed=managedPython(backend==='stable-audio-3'?'venv-sa3':'venv');return {worker_url:url,worker_url_error:error,python:py,python_available:py.available,managed_venv_path:managed,managed_venv_installed:Boolean(managed&&existsSync(managed)),setup_command:'harness plugins setup-runtime genaudio --profile '+(backend==='stable-audio-3'?backend:'core'),models_root:getModelsRoot(),ready_via_worker:Boolean(url),ready_via_python:pythonReady(py)&&existsSync(script)};}
async function localGeneration(opts){
  opts.signal?.throwIfAborted();
  if(process.env.GENAUDIO_LOCAL_WORKER_URL){const base=validateEndpointUrl(process.env.GENAUDIO_LOCAL_WORKER_URL);const {onProgress,signal,...payload}=opts;const r=await request(base+'/generate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...payload,backend:opts.model_backend,model_dir:resolveModelDir(opts.model_id)}),signal});return consumeAudioResponse(r,{...opts,allow_local_path:true},{},base);}
  const py=findPython(opts.model_backend);if(!py.available)throw Error('Install runtime: harness plugins setup-runtime genaudio --profile '+(opts.model_backend==='stable-audio-3'?opts.model_backend:'core'));
  await mkdir(path.dirname(opts.output_path),{recursive:true});
  return new Promise((resolve,reject)=>{
    let result,error,stderr='',timedOut=false,aborted=false,force;
    const child=spawn(py.command,[script],{shell:false,windowsHide:true,stdio:['pipe','pipe','pipe'],env:sanitizedChildEnv({PYTHONUNBUFFERED:'1'})});
    const stop=()=>{child.kill('SIGTERM');force=setTimeout(()=>child.kill('SIGKILL'),2500);force.unref();};
    const abort=()=>{aborted=true;stop();};
    const timer=setTimeout(()=>{timedOut=true;stop();},(opts.timeout_sec || 600)*1000);
    opts.signal?.addEventListener('abort',abort,{once:true});
    createInterface({input:child.stdout}).on('line',line=>{try{const m=JSON.parse(line);if(m.type==='result')result=m;if(m.type==='error')error=m;if(m.type==='progress')opts.onProgress?.(m.progress,m.message);}catch{}});
    child.stderr.on('data',b=>{stderr=(stderr+b).slice(-2000);});
    child.stdin.on('error',()=>{});
    child.stdin.end(JSON.stringify({...opts,onProgress:undefined,signal:undefined,backend:opts.model_backend,model_dir:resolveModelDir(opts.model_id)}));
    const cleanup=()=>{clearTimeout(timer);clearTimeout(force);opts.signal?.removeEventListener('abort',abort);};
    child.on('error',e=>{cleanup();reject(e);});
    child.on('close',async code=>{cleanup();if(aborted||timedOut)return reject(Error(aborted?'Job cancelled.':'Local generation timed out.'));if(code!==0||!result)return reject(Object.assign(Error(error?.error || 'Local worker failed. '+stderr),{missing_packages:error?.missing_packages,install_hint:error?.install_hint}));try{const s=await stat(result.output_path);if(!s.size)throw Error('Empty audio output.');resolve({...result,size_bytes:s.size});}catch(e){reject(e);}});
    if(opts.signal?.aborted)abort();
  });
}

export async function runLocalGeneration(opts) {
  const controller = new AbortController();
  let timedOut = false;
  const abort = () => controller.abort();
  opts.signal?.addEventListener('abort', abort, {once: true});
  if (opts.signal?.aborted) abort();
  const timer = setTimeout(() => { timedOut = true; controller.abort(); }, (opts.timeout_sec || 600) * 1000);
  try {
    return await localGeneration({...opts, signal: controller.signal});
  } catch (error) {
    if (timedOut) throw Error('Local generation timed out.');
    throw error;
  } finally {
    clearTimeout(timer);
    opts.signal?.removeEventListener('abort', abort);
  }
}
