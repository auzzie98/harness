#!/usr/bin/env python3
"""Stdlib-only, isolated audio runtime installer. No model weights are downloaded."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import venv

# AudioLDM2's pipeline calls a GPT2 helper that transformers 4.50 removed.
TRANSFORMERS = 'transformers>=4.44,<4.50'
CORE = ['diffusers>=0.30.0', TRANSFORMERS, 'accelerate', 'safetensors', 'soundfile', 'numpy', 'scipy', 'sentencepiece', 'protobuf']
STABLE = ['diffusers>=0.30.0', 'torchsde', 'torchaudio', TRANSFORMERS, 'accelerate', 'safetensors', 'soundfile', 'numpy', 'scipy', 'einops', 'sentencepiece']
# The English pronunciation model is otherwise fetched the first time speech is generated.
KOKORO = ['kokoro>=0.9.4', 'soundfile', 'numpy', 'scipy', 'huggingface-hub',
          'en_core_web_sm @ https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl']
PROFILES = {'core': CORE, 'stable-audio': STABLE, 'kokoro': KOKORO, 'all': list(dict.fromkeys(CORE + STABLE + KOKORO))}


# Stable Audio 3 pins torch 2.7.1 and transformers 5, which conflict with the profiles above,
# so it gets its own venv and never changes GENAUDIO_LOCAL_PYTHON.
SA3_PROFILE = 'stable-audio-3'
SA3_COMMIT = '4007b6f2987bcb760626c2b4ae3e3541753984e9'
SA3 = [f'stable-audio-3 @ https://github.com/Stability-AI/stable-audio-3/archive/{SA3_COMMIT}.tar.gz',
       'torch==2.7.1', 'torchaudio==2.7.1', 'sentencepiece', 'protobuf']


def has_pip(py):
    return py.exists() and subprocess.run([str(py), '-m', 'pip', '--version'], capture_output=True).returncode == 0


def ensure_venv(venv_dir, py):
    """Create the venv, or rebuild one left without pip by an earlier failed run."""
    if has_pip(py):
        return
    if importlib.util.find_spec('ensurepip'):
        venv.EnvBuilder(with_pip=True, clear=True).create(venv_dir)
        return
    # Debian/Ubuntu ship ensurepip separately (python3-venv); uv can seed pip without it.
    uv = shutil.which('uv')
    if not uv:
        raise OSError('Python cannot install pip into a venv. Install python3-venv (or uv), then retry.')
    base = getattr(sys, '_base_executable', None) or sys.executable
    subprocess.run([uv, 'venv', '--clear', '--seed', '--python', base, str(venv_dir)], check=True, stdin=subprocess.DEVNULL)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--runtime-dir', type=Path, required=True)
    ap.add_argument('--profile', choices=[*PROFILES, SA3_PROFILE], default='core')
    ap.add_argument('--device', choices=['auto', 'cuda', 'cpu'], default='auto')
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()
    runtime = args.runtime_dir.expanduser().resolve()
    sa3 = args.profile == SA3_PROFILE
    venv_dir = runtime / ('venv-sa3' if sa3 else 'venv')
    py = venv_dir / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    device = args.device
    if device == 'auto':
        smi = shutil.which('nvidia-smi')
        try:
            device = 'cuda' if smi and subprocess.run([smi, '-L'], capture_output=True, timeout=8).returncode == 0 else 'cpu'
        except (OSError, subprocess.TimeoutExpired):
            device = 'cpu'
    wheels = ('cu126' if sa3 else 'cu124') if device == 'cuda' else 'cpu'
    torch_packages = ['torch==2.7.1', 'torchaudio==2.7.1'] if sa3 else ['torch', 'torchaudio']
    commands = [[str(py), '-m', 'pip', 'install', '--upgrade', 'pip'], [str(py), '-m', 'pip', 'install', *torch_packages, '--index-url', 'https://download.pytorch.org/whl/' + wheels], [str(py), '-m', 'pip', 'install', *(SA3 if sa3 else PROFILES[args.profile])]]
    if not args.dry_run:
        runtime.mkdir(parents=True, exist_ok=True)
        ensure_venv(venv_dir, py)
    else:
        print(f'[dry-run] Create isolated venv: {venv_dir}', flush=True)
    for cmd in commands:
        print(('[dry-run] ' if args.dry_run else '$ ') + ' '.join(cmd), flush=True)
        if not args.dry_run:
            subprocess.run(cmd, check=True, stdin=subprocess.DEVNULL)
    info = dict(ok=True, plugin='genaudio', profile=args.profile, device=device, python_path=str(py), python=str(py), python_executable=str(py), runtime_dir=str(runtime), setting_key='GENAUDIO_LOCAL_PYTHON', settings={'GENAUDIO_LOCAL_PYTHON': str(py)}, dry_run=args.dry_run)
    if sa3:
        # The worker finds venv-sa3 itself; do not save it as the shared runtime.
        for key in ('python_path', 'python', 'python_executable', 'setting_key', 'settings'):
            info.pop(key)
    if not args.dry_run:
        (runtime / ('runtime-info-sa3.json' if sa3 else 'runtime-info.json')).write_text(json.dumps(info, indent=2) + '\n', encoding='utf-8')
    print('<<<HARNESS_RUNTIME_JSON>>>' + json.dumps(info) + '<<<END_HARNESS_RUNTIME_JSON>>>', flush=True)
    if args.profile in ('kokoro', 'all'):
        print('Kokoro language support may require system espeak-ng and a first-use language model download.', flush=True)


if __name__ == '__main__':
    try:
        main()
    except (OSError, subprocess.SubprocessError) as exc:
        print(f'Runtime setup failed: {exc}', file=sys.stderr)
        sys.exit(1)
