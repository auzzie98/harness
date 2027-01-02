#!/usr/bin/env python3
"""
Isolated local 3D runtime installer for the Harness gen3d plugin (stdlib only).

Creates/repairs an isolated virtual environment at <runtime_dir>/venv and clones
optional model repositories under <runtime_dir>/repos without touching Harness core.

Supported profiles:
  - hunyuan3d   : PyTorch + core 3D deps + Tencent Hunyuan3D-2 (`hy3dgen`) [no nvcc needed]
  - triposr     : PyTorch + core 3D deps + TripoSR (`tsr`) [no nvcc needed]
  - trellis     : PyTorch + core 3D deps + Microsoft TRELLIS (`trellis`) [CUDA toolkit recommended]
  - stable-fast : PyTorch + core 3D deps + Stability AI SF3D (`sf3d`) & SPAR3D (`spar3d`) [CUDA toolkit / nvcc needed]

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
import sysconfig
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
    "transformers>=4.42,<5",
    "diffusers",
    "accelerate",
    "pyyaml",
    "opencv-python-headless",
    "scikit-image",
    "timm",
    "rembg",
    "onnxruntime",
]

TORCH_26 = ["torch==2.6.0", "torchvision==0.21.0"]

PROFILES = {
    "triposg": {
        "repo_url": "https://github.com/VAST-AI-Research/TripoSG.git",
        "commit": "a2fce33522cebc080247ad35ab811aeeedc19581",
        "repo_dir": "TripoSG",
        "torch_packages": TORCH_26,
        "extra_packages": ["peft", "jaxtyping", "typeguard", "pymeshlab", "tqdm"],
        "pth_name": "harness_gen3d_triposg.pth",
        "check_module": "triposg",
        "probe_import": "triposg.pipelines.pipeline_triposg",
        "needs_nvcc": False,
    },
    "hunyuan3d": {
        "repo_url": "https://github.com/Tencent/Hunyuan3D-2.git",
        "commit": "f8db63096c8282cb27354314d896feba5ba6ff8a",
        "repo_dir": "Hunyuan3D-2",
        "torch_packages": TORCH_26,
        "extra_packages": ["pygltflib", "pymeshlab", "xatlas", "tqdm"],
        "pth_name": "harness_gen3d_hunyuan3d.pth",
        "check_module": "hy3dgen",
        "probe_import": "hy3dgen.shapegen",
        "needs_nvcc": False,
    },
    "triposr": {
        "repo_url": "https://github.com/VAST-AI-Research/TripoSR.git",
        "commit": "107cefdc244c39106fa830359024f6a2f1c78871",
        "repo_dir": "TripoSR",
        "torch_packages": TORCH_26,
        "extra_packages": ["imageio", "tqdm", "setuptools<81", "wheel", "pybind11", "scikit-build-core"],
        "no_build_isolation_packages": [
            "git+https://github.com/tatsy/torchmcubes.git@a9ac95aa329957ba646e7bb057f825f5dfa77f38",
        ],
        "pth_name": "harness_gen3d_triposr.pth",
        "check_module": "tsr",
        "probe_import": "tsr.system",
        "needs_nvcc": False,
    },
    "trellis": {
        "repo_url": "https://github.com/microsoft/TRELLIS.git",
        "commit": "193e0502b5cb3eb5997ec457d5340e95d09b158e",
        "repo_dir": "TRELLIS",
        "torch_packages": ["torch==2.4.0", "torchvision==0.19.0"],
        "python": "3.11",  # spconv has no wheels for newer Pythons
        "cuda_wheel": "cu121",
        "constraints": "constraints-trellis.txt",
        "extra_packages": [
            "setuptools<81",
            "wheel",
            "ninja",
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
        "cuda_index_packages": ["xformers==0.0.27.post2"],
        "find_links_packages": [("kaolin==0.17.0", "https://nvidia-kaolin.s3.us-east-2.amazonaws.com/torch-2.4.0_cu121.html")],
        "cuda_packages": ["spconv-cu120"],
        # Compiled CUDA rasterizers used for texture baking.
        "cuda_build_packages": [
            "git+https://github.com/NVlabs/nvdiffrast.git@253ac4fcea7de5f396371124af597e6cc957bfae",
            "git+https://github.com/JeffreyXiang/diffoctreerast.git@b09c20b84ec3aace4729e6e18a613112320eca3a",
            "git+https://github.com/autonomousvision/mip-splatting.git@dda02ab5ecf45d6edb8c540d9bb65c7e451345a9#subdirectory=submodules/diff-gaussian-rasterization",
        ],
        "pth_name": "harness_gen3d_trellis.pth",
        "check_module": "trellis",
        "probe_import": "trellis.pipelines",
        "needs_nvcc": True,
    },
    "stable-fast": {
        "repo_url": "https://github.com/Stability-AI/stable-fast-3d.git",
        "commit": "ff21fc491b4dc5314bf6734c7c0dabd86b5f5bb2",
        "repo_dir": "stable-fast-3d",
        "extra_repos": [
            {
                "repo_url": "https://github.com/Stability-AI/stable-point-aware-3d.git",
                "commit": "fdc311b16809e6a8adc2f5a3407ebb3db1a95bd1",
                "repo_dir": "stable-point-aware-3d",
                "pth_name": "harness_gen3d_spar3d.pth",
            }
        ],
        "extra_packages": [
            "setuptools>=69.5.1,<81",
            "wheel",
            "ninja",
            "cmake",
            "jaxtyping",
            "typeguard",
            "open-clip-torch",
            "gpytoolbox>=0.3.3",
            "loralib",
            "transparent-background",
            "imageio",
            "tqdm",
        ],
        # CLIP's legacy setup.py imports pkg_resources, unavailable in current
        # isolated build environments. Use the setuptools installed above.
        "no_build_isolation_packages": [
            "git+https://github.com/openai/CLIP.git@dcba3cb2e2827b402d2701e7e1c7d9fed8a20ef1",
            "git+https://github.com/SunzeY/AlphaCLIP.git@ef9262bc539728bf8ef2dfe9c402ae12bbfcd9ff",
        ],
        "optional_packages": ["pynanoinstantmeshes>=0.0.3"],
        "no_build_isolation_subdirs": [
            ("stable-point-aware-3d", "uv_unwrapper"),
            ("stable-point-aware-3d", "texture_baker"),
        ],
        "pth_name": "harness_gen3d_sf3d.pth",
        # Applied to CUDA installs only; see the header of the constraints file.
        "torch_packages": ["torch==2.6.0", "torchvision==0.21.0"],
        "constraints": "constraints-stable-fast.txt",
        "check_module": "sf3d",
        "extra_check_modules": ["spar3d", "uv_unwrapper._C", "texture_baker._C"],
        "probe_import": "spar3d.system",
        "probe_imports": ["sf3d.system", "spar3d.system", "uv_unwrapper._C", "texture_baker._C"],
        "needs_nvcc": True,
        "needs_python_headers": True,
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
    name = "uv.exe" if is_windows() else "uv"
    for candidate in (Path.home() / ".local" / "bin" / name, Path.home() / ".cargo" / "bin" / name):
        if candidate.is_file():
            return str(candidate)
    return ""


def configure_cuda_toolchain() -> tuple[bool, str]:
    """Auto-discover nvcc / CUDA_HOME (e.g. /usr/local/cuda-12.4) and export into os.environ."""
    nvcc_name = "nvcc.exe" if is_windows() else "nvcc"
    found_nvcc = shutil.which("nvcc")
    if found_nvcc:
        cuda_home = str(Path(found_nvcc).resolve().parent.parent)
        os.environ.setdefault("CUDA_HOME", cuda_home)
        return True, cuda_home

    candidates: list[Path] = []
    for env_key in ("CUDA_HOME", "CUDA_PATH"):
        val = (os.environ.get(env_key) or "").strip()
        if val:
            candidates.append(Path(val))
    if is_windows():
        win_root = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "NVIDIA GPU Computing Toolkit" / "CUDA"
        if win_root.is_dir():
            candidates.extend(sorted(win_root.glob("v12*"), reverse=True))
            candidates.extend(sorted(win_root.glob("v*"), reverse=True))
    else:
        candidates.append(Path("/usr/local/cuda-12.4"))
        candidates.append(Path("/usr/local/cuda"))
        usr_local = Path("/usr/local")
        if usr_local.is_dir():
            candidates.extend(sorted(usr_local.glob("cuda-12*"), reverse=True))
            candidates.extend(sorted(usr_local.glob("cuda-*"), reverse=True))

    for cand in candidates:
        nvcc_bin = cand / "bin" / nvcc_name
        if nvcc_bin.is_file():
            cuda_home = str(cand.resolve())
            os.environ["CUDA_HOME"] = cuda_home
            os.environ["PATH"] = str(nvcc_bin.parent) + os.pathsep + os.environ.get("PATH", "")
            return True, cuda_home
    return False, ""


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


def clone_or_update_repo(url: str, commit: str, dest: Path, *, dry_run: bool = False) -> None:
    git = shutil.which("git")
    if not git:
        raise RuntimeError("git is required to clone model inference repositories.")
    # A .git without a commit is an interrupted fetch; fetch it again.
    if (dest / ".git").is_dir() and (dry_run or subprocess.run(
            [git, "-C", str(dest), "rev-parse", "--verify", "--quiet", "HEAD"],
            capture_output=True, stdin=subprocess.DEVNULL).returncode == 0):
        say(f"Repository already present: {dest} (ensuring submodules)")
        if not dry_run and len(commit) == 40:
            head = subprocess.run([git, "-C", str(dest), "rev-parse", "HEAD"], capture_output=True,
                                  text=True, stdin=subprocess.DEVNULL).stdout.strip()
            if head != commit:
                # Left as is: it may be a working install or hold the owner's changes.
                say(f"WARNING: {dest} is at {head[:12]}, not the pinned {commit[:12]}. Delete it to refetch.")
        run_cmd([git, "-C", str(dest), "submodule", "update", "--init", "--recursive", "--depth", "1"],
                dry_run=dry_run, allow_fail=True)
        return
    if not dry_run:
        dest.parent.mkdir(parents=True, exist_ok=True)
    # Fetch the pinned commit, not whatever the default branch points at today.
    run_cmd([git, "init", "--quiet", str(dest)], dry_run=dry_run)
    run_cmd([git, "-C", str(dest), "fetch", "--depth", "1", url, commit], dry_run=dry_run)
    run_cmd([git, "-C", str(dest), "checkout", "--quiet", "--detach", "FETCH_HEAD"], dry_run=dry_run)
    run_cmd([git, "-C", str(dest), "remote", "add", "origin", url], dry_run=dry_run)
    run_cmd([git, "-C", str(dest), "submodule", "update", "--init", "--recursive", "--depth", "1"], dry_run=dry_run)


def has_python_dev_headers() -> tuple[bool, str]:
    inc = sysconfig.get_paths().get("include") or ""
    header = Path(inc) / "Python.h" if inc else Path("/nonexistent/Python.h")
    return header.is_file(), str(header)


def probe_runtime(
    py_exe: Path,
    check_module: str,
    probe_import: str = "",
    extra_modules: list[str] | None = None,
    probe_imports: list[str] | None = None,
) -> dict:
    modules_to_check = [check_module, *(extra_modules or [])]
    targets = list(probe_imports) if probe_imports else ([probe_import] if probe_import else [])
    checks_src = "".join(
        f"\ntry:\n out[{m!r}] = importlib.util.find_spec({m!r}) is not None\nexcept Exception:\n out[{m!r}] = False\n"
        for m in modules_to_check
    )
    probe_code = (
        "import importlib, importlib.util, json, os, sys, types; "
        "out = {}; "
        "out['torch'] = importlib.util.find_spec('torch') is not None; "
        "out['PIL'] = importlib.util.find_spec('PIL') is not None; "
        "out['trimesh'] = importlib.util.find_spec('trimesh') is not None; "
        + checks_src +
        "cuda = False; torch_ver = ''; "
        "\ntry:\n"
        " import torch\n"
        " torch_ver = getattr(torch, '__version__', '')\n"
        " cuda = bool(torch.cuda.is_available())\n"
        "except Exception:\n"
        " pass\n"
        "out['torch_version'] = torch_ver; "
        "out['cuda_available'] = cuda; "
        "imp_ok = True; imp_errs = []; "
        f"targets = {targets!r}\n"
        "if 'sf3d.system' in targets and importlib.util.find_spec('pynanoinstantmeshes') is None:\n"
        " sys.modules['pynanoinstantmeshes'] = types.ModuleType('pynanoinstantmeshes')\n"
        "if targets:\n"
        " if not os.environ.get('ATTN_BACKEND') and importlib.util.find_spec('xformers') is not None:\n"
        "  os.environ['ATTN_BACKEND'] = 'xformers'\n"
        "  os.environ.setdefault('SPARSE_ATTN_BACKEND', 'xformers')\n"
        " for t in targets:\n"
        "  try:\n"
        "   importlib.import_module(t)\n"
        "  except Exception as exc:\n"
        "   imp_ok = False\n"
        "   imp_errs.append(f'{t}: {type(exc).__name__}: {exc}')\n"
        "out['import_ok'] = imp_ok; out['import_error'] = '; '.join(imp_errs); "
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


def profile_venv(runtime_dir: Path, profile_id: str, dry_run: bool) -> Path:
    """Each profile gets its own venv; their torch and library pins conflict.

    Installs made before this kept one shared `venv`, which stays with the profile
    it was last built for so it is not downloaded again.
    """
    shared = runtime_dir / "venv"
    owner_file = runtime_dir / "legacy-venv-profile"
    owner = ""
    try:
        owner = owner_file.read_text(encoding="utf-8").strip()
    except OSError:
        try:
            info = json.loads((runtime_dir / "runtime-info.json").read_text(encoding="utf-8"))
            if info.get("ok") and venv_python_path(shared).is_file():
                owner = str(info.get("profile") or "")
                if owner and not dry_run:
                    owner_file.write_text(owner + "\n", encoding="utf-8")
        except (OSError, ValueError, AttributeError):
            pass
    return shared if owner == profile_id else runtime_dir / f"venv-{profile_id}"


def install_runtime(runtime_dir: Path, profile_id: str, device: str, dry_run: bool) -> dict:
    spec = PROFILES[profile_id]
    venv_dir = profile_venv(runtime_dir, profile_id, dry_run)
    repos_dir = runtime_dir / "repos"
    py_exe = venv_python_path(venv_dir)
    uv = detect_uv()
    has_gpu, gpu_name = detect_nvidia_gpu()
    has_nvcc, cuda_home = configure_cuda_toolchain()
    has_py_h, py_h_path = has_python_dev_headers()

    use_cuda = (device == "cuda") or (device == "auto" and has_gpu)
    torch_index = (
        f"https://download.pytorch.org/whl/{spec.get('cuda_wheel', 'cu124')}"
        if use_cuda
        else "https://download.pytorch.org/whl/cpu"
    )
    warnings: list[str] = []
    if spec.get("needs_python_headers") and not has_py_h and not dry_run:
        raise RuntimeError(
            f"Missing Python C development headers ({py_h_path}). "
            "Install Python development headers and build tools (Ubuntu/Debian: sudo apt install "
            "python3-dev build-essential cmake ninja-build clang libomp-dev). "
            "For CUDA builds install a CUDA 12.x toolkit available for your OS "
            "(Ubuntu 24.04 NVIDIA repository: cuda-toolkit-12-6)."
        )
    if spec["needs_nvcc"] and use_cuda and not has_nvcc:
        if profile_id == "stable-fast":
            warnings.append(
                "nvcc (CUDA Toolkit) was not detected. texture_baker will compile its CPU/OpenMP C++ backend; "
                "for full CUDA rasterization speed install CUDA Toolkit 12.x "
                "(Ubuntu 24.04 NVIDIA repository: cuda-toolkit-12-6) and re-run "
                "'harness plugins setup-runtime gen3d --profile stable-fast'."
            )
        else:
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
    say(f"  nvcc found:  {'yes (' + cuda_home + ')' if has_nvcc and cuda_home else ('yes' if has_nvcc else 'no')}")
    for w in warnings:
        say(f"  WARNING:     {w}")

    if not dry_run:
        runtime_dir.mkdir(parents=True, exist_ok=True)
        repos_dir.mkdir(parents=True, exist_ok=True)

    # 1. Create isolated venv
    if spec.get("python") and not uv and not py_exe.is_file():
        raise RuntimeError(f"Profile {profile_id} needs Python {spec['python']}; install uv so it can be provided.")
    if not py_exe.is_file():
        if uv:
            run_cmd([uv, "venv", "--python", spec.get("python", "3.12"), str(venv_dir)], dry_run=dry_run)
        else:
            run_cmd([sys.executable, "-m", "venv", str(venv_dir)], dry_run=dry_run)
    else:
        say(f"Reusing existing venv: {venv_dir}")

    # 2. Install PyTorch (CUDA cu124 wheels are forward-compatible with CUDA 12.x/13.x drivers)
    constraint_args: list[str] = []
    def pip_install(packages: list[str], extra_args: list[str] | None = None, *, allow_fail: bool = False) -> int:
        args = [*(extra_args or []), *constraint_args]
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

    pip_install(spec.get("torch_packages") or ["torch", "torchvision"], ["--index-url", torch_index])
    # After the PyTorch index step: that index does not carry every pinned version.
    if use_cuda and spec.get("constraints"):
        constraint_args += ["-c", str(Path(__file__).resolve().with_name(spec["constraints"]))]
    pip_install(CORE_PACKAGES + list(spec.get("extra_packages") or []))
    for package in spec.get("no_build_isolation_packages") or []:
        pip_install([package], ["--no-build-isolation"])
    if use_cuda:
        for cuda_pkg in spec.get("cuda_index_packages") or []:
            rc = pip_install([cuda_pkg], ["--index-url", torch_index], allow_fail=True)
            if rc != 0:
                warnings.append(f"Optional CUDA package '{cuda_pkg}' failed to install from {torch_index}; falling back.")
        for fl_pkg, fl_url in spec.get("find_links_packages") or []:
            rc = pip_install([fl_pkg], ["-f", fl_url], allow_fail=True)
            if rc != 0:
                warnings.append(f"Optional package '{fl_pkg}' failed to install from {fl_url}; skipping.")
    if use_cuda:
        for package in spec.get("cuda_packages") or []:
            pip_install([package])
        if has_nvcc:
            for package in spec.get("cuda_build_packages") or []:
                pip_install([package], ["--no-build-isolation"])
    for opt_pkg in spec.get("optional_packages") or []:
        rc = pip_install([opt_pkg], allow_fail=True)
        if rc != 0:
            warnings.append(f"Optional package '{opt_pkg}' failed to install and was skipped.")

    # 3. Clone model repo(s), compile local extensions if any, and register via .pth file(s)
    repo_dest = repos_dir / spec["repo_dir"]
    clone_or_update_repo(spec["repo_url"], spec["commit"], repo_dest, dry_run=dry_run)
    extra_repo_entries: list[tuple[Path, str]] = []
    for extra_repo in spec.get("extra_repos") or []:
        extra_dest = repos_dir / extra_repo["repo_dir"]
        clone_or_update_repo(extra_repo["repo_url"], extra_repo["commit"], extra_dest, dry_run=dry_run)
        extra_repo_entries.append((extra_dest, extra_repo["pth_name"]))

    for sub_repo, sub_dir in spec.get("no_build_isolation_subdirs") or []:
        ext_path = repos_dir / sub_repo / sub_dir
        if dry_run or ext_path.is_dir():
            pip_install([str(ext_path)], ["--no-build-isolation"], allow_fail=False)

    if dry_run:
        say(f"[dry-run] write {spec['pth_name']} -> {repo_dest}")
        for extra_dest, extra_pth in extra_repo_entries:
            say(f"[dry-run] write {extra_pth} -> {extra_dest}")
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
            "cuda_home": cuda_home,
            "torch_index": torch_index,
            "repo_dir": str(repo_dest),
            "warnings": warnings,
        }

    site_pkg = find_site_packages(py_exe)
    pth_file = site_pkg / spec["pth_name"]
    pth_file.write_text(str(repo_dest.resolve()) + "\n", encoding="utf-8")
    say(f"Registered {repo_dest} in {pth_file}")
    for extra_dest, extra_pth in extra_repo_entries:
        epth = site_pkg / extra_pth
        epth.write_text(str(extra_dest.resolve()) + "\n", encoding="utf-8")
        say(f"Registered {extra_dest} in {epth}")

    # 4. Probe venv and persist metadata
    extra_mods = list(spec.get("extra_check_modules") or [])
    probe = probe_runtime(
        py_exe,
        spec["check_module"],
        spec.get("probe_import", ""),
        extra_mods,
        list(spec.get("probe_imports") or []),
    )
    say(f"Probe: {json.dumps(probe)}")
    pkg_keys = ("torch", "PIL", "trimesh", spec["check_module"], *extra_mods)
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
        "cuda_home": cuda_home,
        "repo_dir": str(repo_dest),
        "torch_version": probe.get("torch_version", ""),
        "cuda_available": bool(probe.get("cuda_available")),
        "packages": {k: bool(probe.get(k)) for k in pkg_keys},
        "import_ok": bool(probe.get("import_ok")),
        "import_error": str(probe.get("import_error") or ""),
        "warnings": warnings,
    }
    for mod_name in (spec["check_module"], *extra_mods):
        if not probe.get(mod_name):
            warnings.append(f"Module '{mod_name}' did not resolve in probe; check repository layout or CUDA build logs.")
    if probe.get(spec["check_module"]) and spec.get("probe_import") and not probe.get("import_ok"):
        warnings.append(f"Import check failed for '{spec['probe_import']}': {probe.get('import_error')}")
    if use_cuda and not probe.get("cuda_available"):
        warnings.append("PyTorch installed, but torch.cuda.is_available() returned False.")

    required = ["torch", "PIL", "trimesh", spec["check_module"], *extra_mods]
    failed = [name for name in required if not probe.get(name)]
    if spec.get("probe_import") and not probe.get("import_ok"):
        failed.append(f"import {spec['probe_import']}")
    if use_cuda and not probe.get("cuda_available"):
        failed.append("CUDA availability")
    if failed:
        info["ok"] = False
        info["error"] = f"Runtime probe failed: {', '.join(failed)}. {probe.get('import_error') or ''}".strip()

    info_path = runtime_dir / "runtime-info.json"
    temp = info_path.with_name(info_path.name + ".tmp")
    temp.write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, info_path)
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
        return 0 if result.get("ok") else 1
    except Exception as exc:
        say(f"ERROR: {exc}")
        emit_result({"ok": False, "profile": args.profile, "error": str(exc)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
