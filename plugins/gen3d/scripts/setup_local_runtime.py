#!/usr/bin/env python3
"""
Isolated local 3D runtime installer for the Harness gen3d plugin (stdlib only).

Creates/repairs an isolated virtual environment at <runtime_dir>/venv and clones
optional model repositories under <runtime_dir>/repos without touching Harness core.

Supported profiles:
  - hunyuan3d : PyTorch + core 3D deps + Tencent Hunyuan3D-2 (`hy3dgen`) [no nvcc needed]
  - triposr   : PyTorch + core 3D deps + TripoSR (`tsr`) [no nvcc needed]
  - trellis   : PyTorch + core 3D deps + Microsoft TRELLIS (`trellis`) [CUDA toolkit recommended]

Final structured result line:
  <<<HARNESS_RUNTIME_JSON>>>{...}<<<END_HARNESS_RUNTIME_JSON>>>
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

BEGIN_MARK = "<<<HARNESS_RUNTIME_JSON>>>"
END_MARK = "<<<END_HARNESS_RUNTIME_JSON>>>"

CORE_PACKAGES = [
    "pillow",
    "trimesh",
    "numpy",
    "scipy",
    "einops",
    "omegaconf",
    "huggingface-hub",
    "safetensors",
    "transformers",
    "diffusers",
    "accelerate",
    "pyyaml",
    "opencv-python-headless",
    "scikit-image",
    "timm",
    "rembg",
    "onnxruntime",
]

PROFILES = {
    "hunyuan3d": {
        "repo_url": "https://github.com/Tencent/Hunyuan3D-2.git",
        "repo_dir": "Hunyuan3D-2",
        "extra_packages": ["pygltflib", "pymeshlab", "xatlas", "tqdm"],
        "pth_name": "harness_gen3d_hunyuan3d.pth",
        "check_module": "hy3dgen",
        "probe_import": "hy3dgen.shapegen",
        "needs_nvcc": False,
    },
    "triposr": {
        "repo_url": "https://github.com/VAST-AI-Research/TripoSR.git",
        "repo_dir": "TripoSR",
        "extra_packages": ["imageio", "tqdm"],
        "pth_name": "harness_gen3d_triposr.pth",
        "check_module": "tsr",
        "probe_import": "tsr.system",
        "needs_nvcc": False,
    },
    "trellis": {
        "repo_url": "https://github.com/microsoft/TRELLIS.git",
        "repo_dir": "TRELLIS",
        "extra_packages": [
            "easydict",
            "plyfile",
            "imageio",
            "imageio-ffmpeg",
            "tqdm",
            "open3d",
            "xatlas",
            "pyvista",
            "pymeshfix",
            "igraph",
            "git+https://github.com/EasternJournalist/utils3d.git@9a4eb15e4021b67b12c460c7057d642626897ec8",
        ],
        "cuda_index_packages": ["xformers"],
        "find_links_packages": [("kaolin", "https://nvidia-kaolin.s3.us-east-2.amazonaws.com/torch-2.6.0_cu124.html")],
        "optional_packages": ["spconv-cu124"],
        "pth_name": "harness_gen3d_trellis.pth",
        "check_module": "trellis",
        "probe_import": "trellis.pipelines",
        "needs_nvcc": True,
    },
}


def say(msg: str) -> None:
    print(msg, flush=True)


def emit_result(payload: dict) -> None:
    print(f"{BEGIN_MARK}{json.dumps(payload, allow_nan=False)}{END_MARK}", flush=True)


def is_windows() -> bool:
    return os.name == "nt" or platform.system().lower().startswith("win")


def venv_python_path(venv_dir: Path) -> Path:
    return venv_dir / ("Scripts/python.exe" if is_windows() else "bin/python")


def detect_nvidia_gpu() -> tuple[bool, str]:
    smi = shutil.which("nvidia-smi")
    if not smi:
        return False, ""
    try:
        proc = subprocess.run(
            [smi, "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=8,
            stdin=subprocess.DEVNULL,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return True, proc.stdout.strip().splitlines()[0].strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return False, ""


def detect_uv() -> str:
    found = shutil.which("uv")
    if found:
        return found
    for candidate in (Path.home() / ".local/bin/uv", Path.home() / ".cargo/bin/uv"):
        if candidate.is_file():
            return str(candidate)
    return ""


def run_cmd(cmd: list[str], *, dry_run: bool = False, cwd: Path | None = None, allow_fail: bool = False) -> int:
    printable = " ".join(cmd)
    if dry_run:
        say(f"[dry-run] {printable}")
        return 0
    say(f"$ {printable}")
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd) if cwd else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
    )
    assert proc.stdout is not None
    for line in proc.stdout:
        say(line.rstrip("\r\n"))
    code = proc.wait()
    if code != 0 and not allow_fail:
        raise RuntimeError(f"Command failed (exit {code}): {printable}")
    return code


def find_site_packages(py_exe: Path) -> Path:
    proc = subprocess.run(
        [str(py_exe), "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])"],
        capture_output=True,
        text=True,
        timeout=15,
        stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        raise RuntimeError(f"Could not determine site-packages for {py_exe}")
    return Path(proc.stdout.strip())


def clone_or_update_repo(url: str, dest: Path, *, dry_run: bool = False) -> None:
    git = shutil.which("git")
    if not git:
        raise RuntimeError("git is required to clone model inference repositories.")
    if (dest / ".git").is_dir():
        say(f"Repository already present: {dest} (ensuring submodules)")
        run_cmd([git, "-C", str(dest), "submodule", "update", "--init", "--recursive", "--depth", "1"],
                dry_run=dry_run, allow_fail=True)
        return
    if not dry_run:
        dest.parent.mkdir(parents=True, exist_ok=True)
    run_cmd([git, "clone", "--depth", "1", "--recurse-submodules", url, str(dest)], dry_run=dry_run)


def probe_runtime(py_exe: Path, check_module: str, probe_import: str = "") -> dict:
    probe_code = (
        "import importlib, importlib.util, json, os; "
        "out = {}; "
        "out['torch'] = importlib.util.find_spec('torch') is not None; "
        "out['PIL'] = importlib.util.find_spec('PIL') is not None; "
        "out['trimesh'] = importlib.util.find_spec('trimesh') is not None; "
        f"out[{check_module!r}] = importlib.util.find_spec({check_module!r}) is not None; "
        "cuda = False; torch_ver = ''; "
        "\ntry:\n"
        " import torch\n"
        " torch_ver = getattr(torch, '__version__', '')\n"
        " cuda = bool(torch.cuda.is_available())\n"
        "except Exception:\n"
        " pass\n"
        "out['torch_version'] = torch_ver; "
        "out['cuda_available'] = cuda; "
        "imp_ok = False; imp_err = ''; "
        f"target = {probe_import!r}\n"
        "if target:\n"
        " if not os.environ.get('ATTN_BACKEND') and importlib.util.find_spec('xformers') is not None:\n"
        "  os.environ['ATTN_BACKEND'] = 'xformers'\n"
        "  os.environ.setdefault('SPARSE_ATTN_BACKEND', 'xformers')\n"
        " try:\n"
        "  importlib.import_module(target)\n"
        "  imp_ok = True\n"
        " except Exception as exc:\n"
        "  imp_err = f'{type(exc).__name__}: {exc}'\n"
        "out['import_ok'] = imp_ok; out['import_error'] = imp_err; "
        "print(json.dumps(out))"
    )
    proc = subprocess.run(
        [str(py_exe), "-c", probe_code],
        capture_output=True,
        text=True,
        timeout=60,
        stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Runtime probe failed: {proc.stderr.strip() or proc.stdout.strip()}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


def install_runtime(runtime_dir: Path, profile_id: str, device: str, dry_run: bool) -> dict:
    spec = PROFILES[profile_id]
    venv_dir = runtime_dir / "venv"
    repos_dir = runtime_dir / "repos"
    py_exe = venv_python_path(venv_dir)
    uv = detect_uv()
    has_gpu, gpu_name = detect_nvidia_gpu()
    has_nvcc = bool(shutil.which("nvcc"))

    use_cuda = (device == "cuda") or (device == "auto" and has_gpu)
    torch_index = (
        "https://download.pytorch.org/whl/cu124"
        if use_cuda
        else "https://download.pytorch.org/whl/cpu"
    )
    warnings: list[str] = []
    if spec["needs_nvcc"] and use_cuda and not has_nvcc:
        warnings.append(
            "nvcc (CUDA Toolkit) was not detected. Microsoft TRELLIS depends on compiled CUDA "
            "extensions (nvdiffrast, diffoctreerast, mip-gaussian); pure-Python setup will install "
            "the repo and base packages, but full TRELLIS rendering requires a CUDA toolkit or "
            "matching prebuilt wheels. For immediate local generation without nvcc, try profile 'hunyuan3d'."
        )

    say(f"Harness gen3d Local Runtime Setup")
    say(f"  Profile:     {profile_id}")
    say(f"  Runtime dir: {runtime_dir}")
    say(f"  Installer:   {uv or sys.executable + ' -m pip'}")
    say(f"  Device mode: {'cuda (' + gpu_name + ')' if use_cuda and gpu_name else ('cuda' if use_cuda else 'cpu')}")
    say(f"  nvcc found:  {'yes' if has_nvcc else 'no'}")
    for w in warnings:
        say(f"  WARNING:     {w}")

    if not dry_run:
        runtime_dir.mkdir(parents=True, exist_ok=True)
        repos_dir.mkdir(parents=True, exist_ok=True)

    # 1. Create isolated venv
    if not py_exe.is_file():
        if uv:
            run_cmd([uv, "venv", "--python", "3.12", str(venv_dir)], dry_run=dry_run)
        else:
            run_cmd([sys.executable, "-m", "venv", str(venv_dir)], dry_run=dry_run)
    else:
        say(f"Reusing existing venv: {venv_dir}")

    # 2. Install PyTorch (CUDA cu124 wheels are forward-compatible with CUDA 12.x/13.x drivers)
    def pip_install(packages: list[str], extra_args: list[str] | None = None, *, allow_fail: bool = False) -> int:
        args = extra_args or []
        if uv:
            return run_cmd(
                [uv, "pip", "install", "--python", str(py_exe), *args, *packages],
                dry_run=dry_run,
                allow_fail=allow_fail,
            )
        return run_cmd(
            [str(py_exe), "-m", "pip", "install", "--upgrade", *args, *packages],
            dry_run=dry_run,
            allow_fail=allow_fail,
        )

    pip_install(["torch", "torchvision"], ["--index-url", torch_index])
    pip_install(CORE_PACKAGES + list(spec.get("extra_packages") or []))
    if use_cuda:
        for cuda_pkg in spec.get("cuda_index_packages") or []:
            rc = pip_install([cuda_pkg], ["--index-url", torch_index], allow_fail=True)
            if rc != 0:
                warnings.append(f"Optional CUDA package '{cuda_pkg}' failed to install from {torch_index}; falling back.")
        for fl_pkg, fl_url in spec.get("find_links_packages") or []:
            rc = pip_install([fl_pkg], ["-f", fl_url], allow_fail=True)
            if rc != 0:
                warnings.append(f"Optional package '{fl_pkg}' failed to install from {fl_url}; skipping.")
    for opt_pkg in spec.get("optional_packages") or []:
        rc = pip_install([opt_pkg], allow_fail=True)
        if rc != 0:
            warnings.append(f"Optional package '{opt_pkg}' failed to install and was skipped.")

    # 3. Clone model repo and register via .pth file inside isolated venv
    repo_dest = repos_dir / spec["repo_dir"]
    clone_or_update_repo(spec["repo_url"], repo_dest, dry_run=dry_run)
    if dry_run:
        say(f"[dry-run] write {spec['pth_name']} -> {repo_dest}")
        return {
            "ok": True,
            "dry_run": True,
            "profile": profile_id,
            "runtime_dir": str(runtime_dir),
            "python_path": str(py_exe),
            "installer": "uv" if uv else "pip",
            "device": "cuda" if use_cuda else "cpu",
            "gpu_name": gpu_name,
            "nvcc_found": has_nvcc,
            "torch_index": torch_index,
            "repo_dir": str(repo_dest),
            "warnings": warnings,
        }

    site_pkg = find_site_packages(py_exe)
    pth_file = site_pkg / spec["pth_name"]
    pth_file.write_text(str(repo_dest.resolve()) + "\n", encoding="utf-8")
    say(f"Registered {repo_dest} in {pth_file}")

    # 4. Probe venv and persist metadata
    probe = probe_runtime(py_exe, spec["check_module"], spec.get("probe_import", ""))
    say(f"Probe: {json.dumps(probe)}")
    info = {
        "ok": True,
        "dry_run": False,
        "profile": profile_id,
        "runtime_dir": str(runtime_dir),
        "python_path": str(py_exe),
        "installer": "uv" if uv else "pip",
        "device": "cuda" if use_cuda else "cpu",
        "gpu_name": gpu_name,
        "nvcc_found": has_nvcc,
        "repo_dir": str(repo_dest),
        "torch_version": probe.get("torch_version", ""),
        "cuda_available": bool(probe.get("cuda_available")),
        "packages": {k: bool(probe.get(k)) for k in ("torch", "PIL", "trimesh", spec["check_module"])},
        "import_ok": bool(probe.get("import_ok")),
        "import_error": str(probe.get("import_error") or ""),
        "warnings": warnings,
    }
    if not probe.get(spec["check_module"]):
        warnings.append(f"Module '{spec['check_module']}' did not resolve in probe; check repository layout.")
    elif spec.get("probe_import") and not probe.get("import_ok"):
        warnings.append(f"Import check failed for '{spec['probe_import']}': {probe.get('import_error')}")
    if use_cuda and not probe.get("cuda_available"):
        warnings.append("PyTorch installed, but torch.cuda.is_available() returned False.")

    info_path = runtime_dir / "runtime-info.json"
    info_path.write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    say(f"Saved runtime info to {info_path}")
    return info


def main() -> int:
    parser = argparse.ArgumentParser(description="Install isolated local 3D runtime for Harness gen3d plugin")
    parser.add_argument("--runtime-dir", required=True, help="Plugin .runtime directory")
    parser.add_argument("--profile", choices=sorted(PROFILES), default="hunyuan3d")
    parser.add_argument("--device", choices=["auto", "cuda", "cpu"], default="auto")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    try:
        result = install_runtime(Path(args.runtime_dir).expanduser().resolve(), args.profile, args.device, args.dry_run)
        emit_result(result)
        return 0
    except Exception as exc:
        say(f"ERROR: {exc}")
        emit_result({"ok": False, "profile": args.profile, "error": str(exc)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
