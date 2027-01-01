#!/usr/bin/env python3
"""One request on stdin, NDJSON progress/result/error on stdout. ML imports are lazy."""
import array
import importlib.util
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid
import wave


def emit(kind, **fields):
    print(json.dumps(dict(type=kind, **fields), allow_nan=False), flush=True)


def load_stable_audio_3(model_dir, device):
    """Load Stable Audio 3 from the downloaded folder; the library's from_pretrained only reads the Hub."""
    from stable_audio_3.loading_utils import load_diffusion_cond
    from stable_audio_3.model import StableAudioModel

    config = json.loads((model_dir / 'model_config.json').read_text(encoding='utf-8'))
    for conditioner in config['model']['conditioning']['configs']:
        if conditioner['type'] == 't5gemma':
            conditioner['config']['repo_id'] = str(model_dir)
    half = device == 'cuda'
    model = load_diffusion_cond(config, str(model_dir / 'model.safetensors'), device=device, model_half=half)
    model.use_lora, model.lora_names = False, []
    return StableAudioModel(model, config, device, half)


def generate(o):
    backend = o['backend']
    if backend == 'stable-audio-3':
        required = ['stable_audio_3', 'torch', 'numpy', 'transformers', 'sentencepiece']
    else:
        required = (['torchsde'] if backend == 'stable-audio' else []) + ['torch', 'numpy'] + (['diffusers', 'transformers', 'accelerate', 'sentencepiece'] if backend in ('stable-audio', 'audioldm2') else ['kokoro'] if backend == 'kokoro' else ['transformers', 'sentencepiece'])
    missing = [name for name in required if importlib.util.find_spec(name) is None]
    if missing:
        profile = backend if backend == 'stable-audio-3' else 'stable-audio' if backend == 'stable-audio' else 'kokoro' if backend == 'kokoro' else 'core'
        emit('error', error='Required audio runtime packages are missing.', missing_packages=missing, install_hint=f'harness plugins setup-runtime genaudio --profile {profile}')
        return 1
    if backend == 'stable-audio-3':
        os.environ['HF_HUB_OFFLINE'] = '1'
    import numpy as np
    import torch
    model_dir = Path(o.get('model_dir') or '')
    if not o.get('model_dir') or not model_dir.is_dir():
        raise ValueError('Download the selected model from the Audio Generation pool first.')
    device = o.get('device', 'auto')
    if device == 'auto':
        device = 'cuda' if torch.cuda.is_available() else 'cpu'
    dtype = torch.float16 if device == 'cuda' else torch.float32
    seed = o.get('seed', 0)
    torch.manual_seed(seed)
    prompt = o['prompt']
    seconds = o.get('duration_sec', 10)
    emit('progress', progress=0.1, message=f'Loading {backend} on {device}')
    if backend == 'stable-audio-3':
        model = load_stable_audio_3(model_dir, device)
        emit('progress', progress=0.3, message='Generating audio')
        audio = model.generate(prompt=prompt, negative_prompt=o.get('negative_prompt') or None,
                               duration=min(seconds, 120), steps=o.get('steps', 8), seed=seed % 99999)
        audio = audio[0].float().cpu().numpy().T
        rate = model.model.sample_rate
    elif backend in ('stable-audio', 'audioldm2'):
        if backend == 'stable-audio':
            from diffusers import StableAudioPipeline as cls
        else:
            from diffusers import AudioLDM2Pipeline as cls
        pipe = cls.from_pretrained(str(model_dir), torch_dtype=dtype, local_files_only=True).to(device)
        kwargs = dict(prompt=prompt, negative_prompt=o.get('negative_prompt', ''), num_inference_steps=o.get('steps', 50), generator=torch.Generator(device=device).manual_seed(seed))
        if backend == 'stable-audio':
            kwargs.update(audio_end_in_s=min(seconds, 47), num_waveforms_per_prompt=1)
        else:
            kwargs['audio_length_in_s'] = seconds
        emit('progress', progress=0.3, message='Generating audio')
        with torch.inference_mode():
            audio = pipe(**kwargs).audios[0]
        if torch.is_tensor(audio):
            audio = audio.detach().float().cpu().numpy()
        rate = 44100 if backend == 'stable-audio' else 16000
        if backend == 'stable-audio':
            audio = np.asarray(audio).T
    elif backend == 'musicgen':
        from transformers import AutoProcessor, MusicgenForConditionalGeneration
        processor = AutoProcessor.from_pretrained(str(model_dir), local_files_only=True)
        model = MusicgenForConditionalGeneration.from_pretrained(str(model_dir), torch_dtype=dtype, local_files_only=True).to(device)
        inputs = processor(text=[prompt], padding=True, return_tensors='pt').to(device)
        emit('progress', progress=0.3, message='Generating music')
        with torch.inference_mode():
            audio = model.generate(**inputs, do_sample=True, max_new_tokens=min(1503, max(1, int(seconds * 50))))[0].detach().float().cpu().numpy().T
        rate = model.config.audio_encoder.sampling_rate
    elif backend == 'bark':
        from transformers import AutoProcessor, BarkModel
        processor = AutoProcessor.from_pretrained(str(model_dir), local_files_only=True)
        # Bark downloads voice presets separately; only use an explicitly supplied preset.
        kwargs = {'voice_preset': o['voice']} if o.get('voice') else {}
        inputs = processor(prompt, return_tensors='pt', **kwargs).to(device)
        model = BarkModel.from_pretrained(str(model_dir), torch_dtype=dtype, local_files_only=True).to(device)
        emit('progress', progress=0.3, message='Generating expressive speech')
        with torch.inference_mode():
            audio = model.generate(**inputs)[0].detach().float().cpu().numpy()
        rate = model.generation_config.sample_rate
    elif backend == 'kokoro':
        from kokoro import KPipeline, KModel
        voice = o.get('voice') or 'af_heart'
        if not voice.replace('_', '').isalnum():
            raise ValueError('Kokoro voice must be a voice ID, not a path.')
        voice_path = model_dir / 'voices' / (voice + '.pt')
        if not voice_path.is_file():
            raise ValueError(f'Voice not installed: {voice}. Download its .pt file into the model voices folder.')
        model = KModel(config=str(model_dir / 'config.json'), model=str(model_dir / 'kokoro-v1_0.pth')).to(device).eval()
        pipe = KPipeline(lang_code=voice[0], model=model, device=device)
        emit('progress', progress=0.3, message='Generating speech')
        chunks = [a.detach().float().cpu().numpy() if torch.is_tensor(a) else np.asarray(a) for _, _, a in pipe(prompt, voice=str(voice_path), speed=o.get('speed', 1)) if a is not None]
        if not chunks:
            raise ValueError('Kokoro returned no audio.')
        audio, rate = np.concatenate(chunks), 24000
    else:
        raise ValueError(f'Unsupported backend: {backend}')
    audio = np.asarray(audio, dtype=np.float32)
    if audio.ndim == 1:
        audio = audio[:, None]
    if audio.ndim != 2 or not audio.size or not np.isfinite(audio).all():
        raise ValueError('Model returned invalid audio samples.')
    output = Path(o['output_path']).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    fmt = o.get('format', 'wav')
    if fmt not in ('wav', 'ogg', 'mp3', 'flac'):
        raise ValueError('Unsupported output format.')
    ffmpeg = shutil.which('ffmpeg')
    if fmt != 'wav' and not ffmpeg:
        raise ValueError('Install ffmpeg to export OGG/MP3/FLAC, or request WAV.')
    wav_path = output if fmt == 'wav' else output.with_name(output.name + '.source-' + uuid.uuid4().hex + '.wav')
    pcm = array.array('h', (round(max(-1.0, min(1.0, float(x))) * 32767) for x in audio.flat))
    if sys.byteorder != 'little':
        pcm.byteswap()
    try:
        with wave.open(str(wav_path), 'wb') as wav:
            wav.setnchannels(audio.shape[1])
            wav.setsampwidth(2)
            wav.setframerate(rate)
            wav.writeframes(pcm.tobytes())
        if fmt != 'wav':
            subprocess.run([ffmpeg, '-y', '-v', 'error', '-i', str(wav_path), str(output)], check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    finally:
        if fmt != 'wav':
            wav_path.unlink(missing_ok=True)
    emit('result', ok=True, output_path=str(output), sample_rate=rate, channels=audio.shape[1], duration_sec=audio.shape[0] / rate)
    return 0


def main():
    try:
        return generate(json.load(sys.stdin))
    except ModuleNotFoundError as exc:
        emit('error', error='Audio dependency missing.', missing_packages=[exc.name], install_hint='Install / repair the selected genaudio runtime profile.')
    except Exception as exc:
        emit('error', error=str(exc))
    return 1


if __name__ == '__main__':
    sys.exit(main())
