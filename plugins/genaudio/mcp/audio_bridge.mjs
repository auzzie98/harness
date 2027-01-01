import {spawn,spawnSync} from 'node:child_process';
import {readFile,writeFile,mkdir,stat,realpath} from 'node:fs/promises';
import path from 'node:path';
import {randomUUID} from 'node:crypto';
import {sanitizedChildEnv} from './child_env.mjs';
export function discoverFfmpeg(){const probe=n=>spawnSync(n,['-version'],{shell:false,stdio:'ignore',timeout:3000,windowsHide:true,env:sanitizedChildEnv()}).status===0;return {ffmpeg:probe('ffmpeg')?'ffmpeg':null,ffprobe:probe('ffprobe')?'ffprobe':null};}
function run(cmd,args,signal){
 signal?.throwIfAborted();
 return new Promise((resolve,reject)=>{
  const c=spawn(cmd,args,{shell:false,windowsHide:true,stdio:['ignore','pipe','pipe'],env:sanitizedChildEnv()});
  let out='',err='',timedOut=false;
  const abort=()=>c.kill('SIGKILL');
  const timer=setTimeout(()=>{timedOut=true;abort();},120000);
  signal?.addEventListener('abort',abort,{once:true});
  if(signal?.aborted)abort();
  const cleanup=()=>{clearTimeout(timer);signal?.removeEventListener('abort',abort);};
  c.stdout.on('data',b=>out+=b);c.stderr.on('data',b=>err=(err+b).slice(-16000));
  c.on('error',e=>{cleanup();reject(e);});
  c.on('close',code=>{cleanup();signal?.aborted?reject(Error('Audio processing cancelled.')):timedOut?reject(Error('Audio processing timed out.')):code===0?resolve({out,err}):reject(Error(`Audio processing failed: ${err.slice(-1000)}`));});
 });
}
function parseWav(b){
 if(b.toString('ascii',0,4)!=='RIFF'||b.toString('ascii',8,12)!=='WAVE')throw Error('Input is not a RIFF/WAV file. Install ffmpeg for other formats.');
 let fmt,data;
 for(let o=12;o+8<=b.length;){const n=b.readUInt32LE(o+4),start=o+8;if(start+n>b.length)throw Error('Truncated WAV chunk.');const id=b.toString('ascii',o,o+4);if(id==='fmt ')fmt=b.subarray(start,start+n);if(id==='data')data=b.subarray(start,start+n);o=start+n+(n%2);}
 if(!fmt||fmt.length<16||!data)throw Error('Missing WAV format/data chunk.');
 let code=fmt.readUInt16LE(0);const channels=fmt.readUInt16LE(2),rate=fmt.readUInt32LE(4),align=fmt.readUInt16LE(12),bits=fmt.readUInt16LE(14);
 if(code===65534&&fmt.length>=40)code=fmt.readUInt16LE(24);
 if(!channels||!rate||![16,24,32].includes(bits)||!([1,3].includes(code))||(code===3&&bits!==32)||align!==channels*bits/8||data.length%align)throw Error('Unsupported WAV encoding; use PCM16/24/32 or float32.');
 const samples=new Float64Array(data.length/(bits/8));let peak=0,sum=0;
 for(let i=0,o=0;i<samples.length;i++,o+=bits/8){const x=code===3?data.readFloatLE(o):bits===16?data.readInt16LE(o)/32768:bits===24?data.readIntLE(o,3)/8388608:data.readInt32LE(o)/2147483648;if(!Number.isFinite(x))throw Error('Non-finite WAV sample.');samples[i]=x;peak=Math.max(peak,Math.abs(x));sum+=x*x;}
 const db=x=>x>0?20*Math.log10(x):null;
 return {samples,sample_rate:rate,channels,bits_per_sample:bits,duration_sec:data.length/align/rate,peak_dbfs:db(peak),rms_dbfs:db(Math.sqrt(sum/(samples.length||1))),size_bytes:b.length};
}
function metrics(w){const {samples,...rest}=w;return rest;}
export async function inspectAudioAsset({input_path,signal}){
 const file=path.resolve(input_path);const s=await stat(file);if(!s.isFile())throw Error('input_path must be a file.');
 const bytes=await readFile(file);let wav,wavError;try{wav=parseWav(bytes);}catch(e){wavError=e;}
 const tools=discoverFfmpeg();
 if(!tools.ffprobe||!tools.ffmpeg){if(wav)return {...metrics(wav),input_path:file};throw wavError || Error('Install ffmpeg and ffprobe to inspect audio.');}
 const {out}=await run(tools.ffprobe,['-v','error','-select_streams','a:0','-show_streams','-show_format','-of','json',file],signal);const d=JSON.parse(out),a=d.streams?.[0];if(!a)throw Error('No audio stream.');
 const {err}=await run(tools.ffmpeg,['-hide_banner','-i',file,'-af','volumedetect','-f','null','-'],signal);const value=n=>{const m=err.match(new RegExp(n+':\\s*([-\\w.]+) dB'));const v=Number(m?.[1]);return Number.isFinite(v)?v:null;};
 return {input_path:file,duration_sec:Number(a.duration || d.format.duration),sample_rate:Number(a.sample_rate),channels:a.channels,bits_per_sample:Number(a.bits_per_raw_sample||a.bits_per_sample)||null,peak_dbfs:value('max_volume'),rms_dbfs:value('mean_volume'),size_bytes:s.size,...(wav?metrics(wav):{})};
}
async function writeWav(file,samples,rate,channels){const b=Buffer.alloc(44+samples.length*2);b.write('RIFF');b.writeUInt32LE(b.length-8,4);b.write('WAVEfmt ',8);b.writeUInt32LE(16,16);b.writeUInt16LE(1,20);b.writeUInt16LE(channels,22);b.writeUInt32LE(rate,24);b.writeUInt32LE(rate*channels*2,28);b.writeUInt16LE(channels*2,32);b.writeUInt16LE(16,34);b.write('data',36);b.writeUInt32LE(samples.length*2,40);samples.forEach((x,i)=>b.writeInt16LE(Math.round(Math.max(-1,Math.min(1,x))*32767),44+i*2));await mkdir(path.dirname(file),{recursive:true});await writeFile(file,b);}
export async function postprocessGameAudio(args){
 const input=await realpath(path.resolve(args.input_path)),before=await inspectAudioAsset({input_path:input,signal:args.signal});
 const engine=args.target_engine||'generic',format=args.format||(engine==='godot4'&&(args.loop||args.audio_type==='music')?'ogg':'wav');
 if(!['wav','ogg','mp3','flac'].includes(format))throw Error('Unsupported output format.');
 const output=path.resolve(args.output_path||path.join(path.dirname(input),path.parse(input).name+'.processed.'+format));
 const outputReal=await realpath(output).catch(e=>{if(e.code==='ENOENT')return output;throw e;});
 if(input===outputReal)throw Error('Choose an output_path different from input_path.');
 if(path.extname(output).toLowerCase()!=='.'+format)throw Error('output_path extension must match format.');
 const rate=args.sample_rate||(engine==='unreal'?48000:['godot4','unity'].includes(engine)?44100:before.sample_rate),channels=args.channels||before.channels;
 await mkdir(path.dirname(output),{recursive:true});const warnings=[],tools=discoverFfmpeg();
 if(tools.ffmpeg){
  let source=input,sourceDuration=before.duration_sec,trimmed=null;
  try {
  // Measure after trimming so loop boundaries and fades use the actual duration.
  if(args.trim_silence){
    trimmed=output+'.trim-'+randomUUID()+'.wav';
    await run(tools.ffmpeg,['-y','-hide_banner','-i',input,'-af','silenceremove=start_periods=1:start_threshold=-50dB,areverse,silenceremove=start_periods=1:start_threshold=-50dB,areverse','-c:a','pcm_s16le',trimmed],args.signal);
    source=trimmed;sourceDuration=(await inspectAudioAsset({input_path:trimmed,signal:args.signal})).duration_sec;
    if(!sourceDuration)throw Error('Silence trimming would produce empty audio.');
  }
  const f=[`aresample=${before.sample_rate}`];let duration=Math.min(sourceDuration,args.max_duration_sec||Infinity);
  if(args.max_duration_sec)f.push(`atrim=duration=${args.max_duration_sec}`);
  if(args.loop&&args.loop_crossfade_sec){const x=Math.min(args.loop_crossfade_sec,duration/3);f.push(`asplit=3[body][tail][head];[body]atrim=start=${x}:end=${duration-x},asetpts=PTS-STARTPTS[b];[tail]atrim=start=${duration-x}:end=${duration},asetpts=PTS-STARTPTS,afade=t=out:d=${x}[t];[head]atrim=end=${x},asetpts=PTS-STARTPTS,afade=t=in:d=${x}[h];[t][h]amix=inputs=2:duration=shortest:normalize=0[m];[b][m]concat=n=2:v=0:a=1`);duration-=x;}
  if(args.fade_in_sec)f.push(`afade=t=in:d=${args.fade_in_sec}`);
  if(args.fade_out_sec)f.push(`afade=t=out:st=${Math.max(0,duration-args.fade_out_sec)}:d=${args.fade_out_sec}`);
  if(args.loudness_lufs!==undefined)f.push(`loudnorm=I=${args.loudness_lufs}:TP=-1:LRA=11`);
  const codec={wav:'pcm_s16le',ogg:'libvorbis',mp3:'libmp3lame',flac:'flac'}[format];
  await run(tools.ffmpeg,['-y','-hide_banner','-i',source,...(f.length?['-af',f.join(',')]:[]),'-ar',String(rate),'-ac',String(channels),'-c:a',codec,output],args.signal);
  } finally { if(trimmed){const {rm}=await import('node:fs/promises');await rm(trimmed,{force:true});} }
 }else{
  if(format!=='wav')throw Error('Install ffmpeg to export OGG, MP3 or FLAC; WAV is available without it.');
  let w=parseWav(await readFile(input)),s=w.samples;let start=0,end=s.length/w.channels;
  if(args.trim_silence){const active=i=>{for(let c=0;c<w.channels;c++)if(Math.abs(s[i*w.channels+c])>.003162)return true;return false;};while(start<end&&!active(start))start++;while(end>start&&!active(end-1))end--;}
  end=Math.min(end,start+Math.floor((args.max_duration_sec||Infinity)*w.sample_rate));
  const frames=Math.floor((end-start)*rate/w.sample_rate);if(!frames)throw Error('Processing would produce empty audio.');let out=new Float64Array(frames*channels);
  for(let i=0;i<frames;i++){const pos=start+i*w.sample_rate/rate,j=Math.floor(pos),t=pos-j;for(let c=0;c<channels;c++){const sample=k=>{k=Math.min(end-1,k);if(channels===1){let n=0;for(let z=0;z<w.channels;z++)n+=s[k*w.channels+z];return n/w.channels;}return s[k*w.channels+Math.min(c,w.channels-1)];};out[i*channels+c]=sample(j)*(1-t)+sample(j+1)*t;}}
  if(args.loop&&args.loop_crossfade_sec){const n=Math.min(Math.floor(args.loop_crossfade_sec*rate),Math.floor(frames/3));if(n){const body=out.slice(n*channels);for(let i=0;i<n;i++)for(let c=0;c<channels;c++){const j=(frames-2*n+i)*channels+c;body[j]=body[j]*(1-i/n)+out[i*channels+c]*(i/n);}out=body;}}
  let sum=0;for(const x of out)sum+=x*x;
  let gain=1;if(args.loudness_lufs!==undefined){const rms=Math.sqrt(sum/out.length);gain=rms?10**(args.loudness_lufs/20)/rms:1;warnings.push('Node WAV fallback approximates loudness using RMS; install ffmpeg for integrated LUFS loudnorm.');}
  for(let i=0;i<out.length/channels;i++){let env=1;if(args.fade_in_sec)env=Math.min(env,i/(args.fade_in_sec*rate));if(args.fade_out_sec)env=Math.min(env,(out.length/channels-1-i)/(args.fade_out_sec*rate));for(let c=0;c<channels;c++)out[i*channels+c]*=gain*Math.max(0,env);}
  let peak=0;for(const x of out)peak=Math.max(peak,Math.abs(x));if(peak>1){for(let i=0;i<out.length;i++)out[i]/=peak;warnings.push('Gain limited to prevent clipping.');}
  await writeWav(output,out,rate,channels);
 }
 return {ok:true,output_path:output,before,after:await inspectAudioAsset({input_path:output,signal:args.signal}),processor:tools.ffmpeg?'ffmpeg':'node-wav',warnings};
}
export async function synthesizeUiSfx(args){
 const presets={click:[.06,1000,450,'noise'],hover:[.09,650,850,'sine'],confirm:[.24,660,1100,'sine'],cancel:[.18,500,180,'triangle'],error:[.3,180,100,'square'],chime:[.7,880,1320,'sine'],powerup:[.6,220,1760,'triangle'],laser:[.3,1800,80,'square'],hit:[.14,160,40,'noise'],coin:[.3,990,1980,'square']};
 const preset=presets[args.preset||'click'];if(!preset)throw Error('Unknown UI SFX preset.');
 const [seconds,from,to,shape]=preset,rate=args.sample_rate||44100,duration=args.duration_sec||seconds,n=Math.floor(rate*duration),s=new Float64Array(n);let state=(args.seed??1)>>>0,phase=0;
 const random=()=>{state=(Math.imul(state,1664525)+1013904223)>>>0;return state/4294967296*2-1;};
 for(let i=0;i<n;i++){const t=i/rate,u=i/n;phase+=2*Math.PI*(from+(to-from)*u)/rate;const sine=Math.sin(phase);let x=shape==='square'?(sine>=0?1:-1):shape==='triangle'?2/Math.PI*Math.asin(sine):shape==='noise'?random()*.7+sine*.3:sine; x+=.15*Math.sin(phase*2)+.05*Math.sin(phase*3);const a=.005,d=.04,r=Math.min(.12,duration/2),env=t<a?t/a:t<a+d?1-.4*(t-a)/d:t>duration-r?.6*(duration-t)/r:.6;s[i]=Math.tanh(x*env*10**((args.gain_db??-6)/20));}
 const format=args.format||'wav',output=path.resolve(args.output_path||`audio/${args.preset||'click'}.${format}`);if(path.extname(output)!=='.'+format)throw Error('output_path extension must match format.');const temp=format==='wav'?output:output+'.source-'+randomUUID()+'.wav';try{await writeWav(temp,s,rate,1);
 if(format!=='wav')await postprocessGameAudio({input_path:temp,output_path:output,format,signal:args.signal});
 }finally{if(format!=='wav'){const {rm}=await import('node:fs/promises');await rm(temp,{force:true});}}
 return {ok:true,output_path:output,preset:args.preset||'click',seed:args.seed??1,metrics:await inspectAudioAsset({input_path:output,signal:args.signal})};
}
export function playAudioFile(filePath) {
  try {
    const file = path.resolve(filePath);
    // Encode the complete PowerShell program, escaping the path as a literal.
    const script = "$w = New-Object System.Media.SoundPlayer; $w.SoundLocation = '" + file.replaceAll("'", "''") + "'; $w.PlaySync()";
    const choices = process.platform === 'darwin' ? [['afplay', [file]]]
      : process.platform === 'win32' ? [['powershell', ['-NoProfile', '-NonInteractive', '-EncodedCommand', Buffer.from(script, 'utf16le').toString('base64')]]]
      : [['ffplay', ['-nodisp', '-autoexit', '-loglevel', 'quiet', file]], ['paplay', [file]], ...(path.extname(file).toLowerCase()==='.wav' ? [['aplay', [file]]] : [])];
    for (const [cmd, args] of choices) {
      const probe = spawnSync(process.platform === 'win32' ? 'where' : 'which', [cmd], {shell: false, stdio: 'ignore', timeout: 1500, env: sanitizedChildEnv()});
      if (probe.status !== 0) continue;
      const child = spawn(cmd, args, {shell: false, detached: true, stdio: 'ignore', windowsHide: true, env: sanitizedChildEnv()});
      child.on('error', () => {});
      child.unref();
      return {started: true};
    }
  } catch {}
  return {started: false};
}
