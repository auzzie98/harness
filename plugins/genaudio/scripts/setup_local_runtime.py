#!/usr/bin/env python3
"""Stdlib-only, isolated audio runtime installer. No model weights are downloaded."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import venv

CORE = ['diffusers>=0.30.0', 'transformers>=4.44,<5', 'accelerate', 'safetensors', 'soundfile', 'numpy', 'scipy', 'sentencepiece', 'protobuf']
STABLE = ['diffusers>=0.30.0', 'torchsde', 'torchaudio', 'transformers>=4.44,<5', 'accelerate', 'safetensors', 'soundfile', 'numpy', 'scipy', 'einops', 'sentencepiece']
KOKORO = ['kokoro>=0.9.4', 'soundfile', 'numpy', 'scipy', 'huggingface-hub']
PROFILES = {'core': CORE, 'stable-audio': STABLE, 'kokoro': KOKORO, 'all': list(dict.fromkeys(CORE + STABLE + KOKORO))}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--runtime-dir', type=Path, required=True)
    ap.add_argument('--profile', choices=PROFILES, default='core')
    ap.add_argument('--device', choices=['auto', 'cuda', 'cpu'], default='auto')
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()
    runtime = args.runtime_dir.expanduser().resolve()
    py = runtime / 'venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    device = args.device
    if device == 'auto':
        smi = shutil.which('nvidia-smi')
        try:
            device = 'cuda' if smi and subprocess.run([smi, '-L'], capture_output=True, timeout=8).returncode == 0 else 'cpu'
        except (OSError, subprocess.TimeoutExpired):
            device = 'cpu'
    commands = [[str(py), '-m', 'pip', 'install', '--upgrade', 'pip'], [str(py), '-m', 'pip', 'install', 'torch', 'torchaudio', '--index-url', 'https://download.pytorch.org/whl/' + ('cu124' if device == 'cuda' else 'cpu')], [str(py), '-m', 'pip', 'install', *PROFILES[args.profile]]]
    if not args.dry_run:
        runtime.mkdir(parents=True, exist_ok=True)
        if not py.exists():
            venv.EnvBuilder(with_pip=True).create(runtime / 'venv')
    else:
        print(f'[dry-run] Create isolated venv: {runtime / "venv"}', flush=True)
    for cmd in commands:
        print(('[dry-run] ' if args.dry_run else '$ ') + ' '.join(cmd), flush=True)
        if not args.dry_run:
            subprocess.run(cmd, check=True, stdin=subprocess.DEVNULL)
    info = dict(ok=True, plugin='genaudio', profile=args.profile, device=device, python_path=str(py), python=str(py), python_executable=str(py), runtime_dir=str(runtime), setting_key='GENAUDIO_LOCAL_PYTHON', settings={'GENAUDIO_LOCAL_PYTHON': str(py)}, dry_run=args.dry_run)
    if not args.dry_run:
        (runtime / 'runtime-info.json').write_text(json.dumps(info, indent=2) + '\n', encoding='utf-8')
    print('<<<HARNESS_RUNTIME_JSON>>>' + json.dumps(info) + '<<<END_HARNESS_RUNTIME_JSON>>>', flush=True)
    if args.profile in ('kokoro', 'all'):
        print('Kokoro language support may require system espeak-ng and a first-use language model download.', flush=True)


if __name__ == '__main__':
    try:
        main()
    except (OSError, subprocess.SubprocessError) as exc:
        print(f'Runtime setup failed: {exc}', file=sys.stderr)
        sys.exit(1)
