#!/usr/bin/env python3
"""Cross-platform environment setup, model catalog, and Hugging Face downloader for Harness.

Uses Python 3 standard library only so it runs cleanly on fresh Linux and Windows machines.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, Optional

IS_WINDOWS = os.name == "nt"
IS_MACOS = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")

MIN_VALID_GGUF_BYTES = 10 * 1024 * 1024
MIN_DOWNLOAD_GGUF_BYTES = 50 * 1024 * 1024
DOWNLOAD_CHUNK_BYTES = 1024 * 1024
USER_AGENT = "harness-installer/1.0"

# Unified local model registry (order preserved from legacy bin/harness).
# The 3 lightest Qwen & Gemma models have starter=True and include verified
# Hugging Face GGUF sources for direct beta download.
LOCAL_MODELS: list[dict] = [
    {
        "id": "gemma-4-e4b",
        "label": "Gemma-4-E4B Q6",
        "kind": "gguf",
        "rel_path": "Gemma-4-E4B-UD-Q6_K_XL/gemma-4-E4B-it-UD-Q6_K_XL.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 131072,
        "parallel_ctx": 65536,
        "speed": "Very Fast",
        "reasoning": "Moderate",
        "orch": "Good",
        "review": "Moderate",
        "extra_flags": ["--top-p", "0.95", "--top-k", "64", "--min-p", "0.0", "--reasoning-budget", "2048"],
        "starter": True,
        "hf_repo": "unsloth/gemma-4-E4B-it-GGUF",
        "hf_file": "gemma-4-E4B-it-UD-Q6_K_XL.gguf",
        "size_gib": 6.95,
        "vram_hint": "~6.2 GiB VRAM",
        "starter_blurb": "Lightest Gemma · 128K ctx · fastest on laptops / 8 GB GPUs",
    },
    {
        "id": "qwen3.5-9b",
        "label": "Qwen3.5-9B Q4",
        "kind": "gguf",
        "rel_path": "Qwen3.5-9B-UD-Q4_K_XL/Qwen3.5-9B-UD-Q4_K_XL.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 131072,
        "parallel_ctx": 65536,
        "speed": "Very Fast",
        "reasoning": "Very Good",
        "orch": "Good",
        "review": "Very Good",
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0", "--repeat-penalty", "1.0"],
        "starter": True,
        "hf_repo": "unsloth/Qwen3.5-9B-GGUF",
        "hf_file": "Qwen3.5-9B-UD-Q4_K_XL.gguf",
        "size_gib": 5.56,
        "vram_hint": "~8.2 GiB VRAM",
        "starter_blurb": "Lightest Qwen · smallest download · strong code & reasoning",
    },
    {
        "id": "gemma-4-12b",
        "label": "Gemma-4-12B QAT Q4",
        "kind": "gguf",
        "rel_path": "Gemma-4-12B-QAT-UD-Q4_K_XL/gemma-4-12B-it-qat-UD-Q4_K_XL.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 131072,
        "parallel_ctx": 65536,
        "speed": "Fast",
        "reasoning": "Excellent",
        "orch": "Excellent",
        "review": "Very Good",
        "extra_flags": ["--top-p", "0.95", "--top-k", "64", "--min-p", "0.0", "--reasoning-budget", "2048"],
        "starter": True,
        "hf_repo": "unsloth/gemma-4-12B-it-qat-GGUF",
        "hf_file": "gemma-4-12B-it-qat-UD-Q4_K_XL.gguf",
        "size_gib": 6.26,
        "vram_hint": "~8.4 GiB VRAM",
        "starter_blurb": "Recommended starter · 128K ctx · best all-around quality",
    },
    {
        "id": "ministral-3-14b",
        "label": "Ministral-3-14B Q4",
        "kind": "gguf",
        "rel_path": "Ministral-3-14B-UD-Q4_K_XL/Ministral-3-14B-Instruct-2512-UD-Q4_K_XL.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "speed": "Fast",
        "reasoning": "Good",
        "orch": "Excellent",
        "review": "Good",
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01", "--repeat-penalty", "1.0"],
        "starter": False,
        "hf_repo": None,
        "hf_file": None,
        "size_gib": 7.79,
        "vram_hint": "~10.4 GiB VRAM",
        "starter_blurb": "",
    },
    {
        "id": "qwen4-35b",
        "label": "Qwen4-35B-A3B Q4_K_M",
        "kind": "launcher",
        "rel_path": None,
        "single_launcher": "~/.local/bin/qwen-server",
        "parallel_launcher": "~/.local/bin/qwen-parallel",
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "speed": "Medium",
        "reasoning": "Excellent",
        "orch": "Excellent",
        "review": "Very Good",
        "extra_flags": [],
        "starter": False,
        "hf_repo": None,
        "hf_file": None,
        "size_gib": None,
        "vram_hint": "~10.3 GiB VRAM",
        "starter_blurb": "",
    },
    {
        "id": "devstral-small-2-24b",
        "label": "Devstral-Small-2-24B IQ3",
        "kind": "gguf",
        "rel_path": "Devstral-Small-2-24B-UD-IQ3_XXS/Devstral-Small-2-24B-Instruct-2512-UD-IQ3_XXS.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "speed": "Medium",
        "reasoning": "Very Good",
        "orch": "Good",
        "review": "Excellent",
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01", "--repeat-penalty", "1.0"],
        "starter": False,
        "hf_repo": None,
        "hf_file": None,
        "size_gib": 8.76,
        "vram_hint": "~10.6 GiB VRAM",
        "starter_blurb": "",
    },
    {
        "id": "qwen3.8-27b-iq3",
        "label": "Qwen3.8-27B IQ3_XXS",
        "kind": "gguf",
        "rel_path": "Qwen3.8-27B-UD-IQ3_XXS/Qwen3.8-27B-UD-IQ3_XXS.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "speed": "Medium",
        "reasoning": "Very Good",
        "orch": "Good",
        "review": "Very Good",
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0", "--repeat-penalty", "1.0"],
        "starter": False,
        "hf_repo": None,
        "hf_file": None,
        "size_gib": 10.18,
        "vram_hint": "~10.6 GiB VRAM",
        "starter_blurb": "",
    },
    {
        "id": "muse-glimmer-1.5-30b",
        "label": "Muse-Glimmer-1.5-30B Q4",
        "kind": "gguf",
        "rel_path": "Muse-Glimmer-1.5-30B-INT4-Q4_K/Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "speed": "Slow",
        "reasoning": "Excellent",
        "orch": "Very Good",
        "review": "Excellent",
        "extra_flags": ["--reasoning-effort", "high"],
        "starter": False,
        "hf_repo": None,
        "hf_file": None,
        "size_gib": 14.61,
        "vram_hint": "~10.5 GiB VRAM + RAM",
        "starter_blurb": "",
    },
    {
        "id": "qwen3.8-27b-q4",
        "label": "Qwen3.8-27B Q4_K_M",
        "kind": "gguf",
        "rel_path": "Qwen3.8-27B-UD-Q4_K_M/Qwen3.8-27B-UD-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "speed": "Slow",
        "reasoning": "Excellent",
        "orch": "Very Good",
        "review": "Excellent",
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0", "--repeat-penalty", "1.0"],
        "starter": False,
        "hf_repo": None,
        "hf_file": None,
        "size_gib": 15.43,
        "vram_hint": "~10.6 GiB VRAM + RAM",
        "starter_blurb": "",
    },
]


def get_workspace(script_file: str) -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(script_file).resolve().parent.parent


def default_models_dir() -> Path:
    return Path.home() / "AI" / "models"


def extra_bin_dirs() -> list[Path]:
    home = Path.home()
    if IS_WINDOWS:
        dirs = [
            home / ".local" / "bin",
            home / ".opencode" / "bin",
            home / ".llama-app",
            home / ".cargo" / "bin",
        ]
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            dirs.append(Path(local_app_data) / "llama.app")
        app_data = os.environ.get("APPDATA")
        if app_data:
            dirs.append(Path(app_data) / "npm")
        return dirs
    return [
        home / ".local" / "bin",
        home / ".opencode" / "bin",
        home / ".llama-app",
        home / ".cargo" / "bin",
    ]


def augmented_env(
    base_env: Optional[dict[str, str]] = None,
    extra_paths: Optional[list[Path | str]] = None,
) -> dict[str, str]:
    env = dict(os.environ if base_env is None else base_env)
    prepend: list[str] = []
    if extra_paths:
        for p in extra_paths:
            ps = str(p)
            if ps and ps not in prepend:
                prepend.append(ps)
    for d in extra_bin_dirs():
        ds = str(d)
        if ds not in prepend:
            prepend.append(ds)
    existing = env.get("PATH", "")
    parts = prepend + ([existing] if existing else [])
    env["PATH"] = os.pathsep.join(parts)
    return env


def get_model_by_id(model_id: str) -> Optional[dict]:
    for m in LOCAL_MODELS:
        if m["id"] == model_id:
            return m
    return None


def get_starter_models() -> list[dict]:
    return [m for m in LOCAL_MODELS if m.get("starter")]


def model_file_path(model: dict, models_dir: Path) -> Optional[Path]:
    if model["kind"] != "gguf" or not model.get("rel_path"):
        return None
    return Path(models_dir) / Path(model["rel_path"])


def launcher_path(raw: Optional[str]) -> Optional[Path]:
    if not raw:
        return None
    return Path(os.path.expanduser(raw))


def is_model_installed(model: dict, models_dir: Path) -> bool:
    if model["kind"] == "gguf":
        p = model_file_path(model, models_dir)
        try:
            return p is not None and p.is_file() and p.stat().st_size > MIN_VALID_GGUF_BYTES
        except OSError:
            return False
    if model["kind"] == "launcher":
        if IS_WINDOWS:
            return False
        s_path = launcher_path(model.get("single_launcher"))
        p_path = launcher_path(model.get("parallel_launcher"))
        return (
            s_path is not None
            and p_path is not None
            and s_path.is_file()
            and p_path.is_file()
            and os.access(s_path, os.X_OK)
            and os.access(p_path, os.X_OK)
        )
    return False


def get_installed_models(models_dir: Path) -> list[dict]:
    return [m for m in LOCAL_MODELS if is_model_installed(m, models_dir)]


def get_hf_url(model: dict) -> Optional[str]:
    repo = model.get("hf_repo")
    filename = model.get("hf_file")
    if not repo or not filename:
        return None
    return f"https://huggingface.co/{repo}/resolve/main/{filename}"


def _is_executable_file(path: Path) -> bool:
    try:
        if not path.is_file():
            return False
        return True if IS_WINDOWS else os.access(path, os.X_OK)
    except OSError:
        return False


def find_opencode() -> Optional[Path]:
    env_override = os.environ.get("OPENCODE_BIN", "").strip()
    if env_override:
        p = Path(os.path.expanduser(env_override))
        if _is_executable_file(p):
            return p

    home = Path.home()
    candidates = [
        home / ".opencode" / "bin" / ("opencode.exe" if IS_WINDOWS else "opencode"),
    ]
    if IS_WINDOWS:
        app_data = os.environ.get("APPDATA")
        if app_data:
            candidates.append(Path(app_data) / "npm" / "opencode.cmd")
            candidates.append(Path(app_data) / "npm" / "opencode.exe")

    for c in candidates:
        if _is_executable_file(c):
            return c

    path_str = augmented_env().get("PATH", "")
    found = shutil.which("opencode", path=path_str)
    if found:
        return Path(found)
    return None


def find_llama_runtime() -> Optional[tuple[list[str], dict[str, str], str]]:
    """Return (cmd_prefix, extra_env, label) for llama.cpp server, or None."""
    env_override = os.environ.get("LLAMA_SERVER_BIN", "").strip()
    if env_override:
        p = Path(os.path.expanduser(env_override))
        if _is_executable_file(p):
            return ([str(p)], {}, f"LLAMA_SERVER_BIN ({p})")

    home = Path.home()

    # Preserve workstation legacy CUDA llama.cpp build path on Linux if present.
    if IS_LINUX:
        legacy_dir = home / "AI" / "llama.cpp" / "llama-b13605"
        legacy_bin = legacy_dir / "llama-server"
        legacy_cuda = home / "AI" / "llama.cpp" / "cudart-llama-b13605-bin-ubuntu-cuda-13.5-x64"
        if _is_executable_file(legacy_bin):
            ld_parts = [str(legacy_dir)]
            if legacy_cuda.is_dir():
                ld_parts.append(str(legacy_cuda))
            existing_ld = os.environ.get("LD_LIBRARY_PATH", "")
            if existing_ld:
                ld_parts.append(existing_ld)
            return ([str(legacy_bin)], {"LD_LIBRARY_PATH": ":".join(ld_parts)}, str(legacy_bin))

    path_str = augmented_env().get("PATH", "")
    server_exe = "llama-server.exe" if IS_WINDOWS else "llama-server"
    found_server = shutil.which("llama-server", path=path_str)
    if found_server:
        return ([found_server], {}, found_server)

    server_candidates = [
        home / ".llama-app" / server_exe,
        home / ".local" / "bin" / server_exe,
    ]
    if IS_WINDOWS:
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            server_candidates.append(Path(local_app_data) / "llama.app" / server_exe)
    for c in server_candidates:
        if _is_executable_file(c):
            return ([str(c)], {}, str(c))

    llama_exe = "llama.exe" if IS_WINDOWS else "llama"
    found_llama = shutil.which("llama", path=path_str)
    if found_llama:
        return ([found_llama, "serve"], {}, f"{found_llama} serve")

    llama_candidates = [
        home / ".llama-app" / llama_exe,
        home / ".local" / "bin" / llama_exe,
    ]
    if IS_WINDOWS:
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            llama_candidates.append(Path(local_app_data) / "llama.app" / llama_exe)
    for c in llama_candidates:
        if _is_executable_file(c):
            return ([str(c), "serve"], {}, f"{c} serve")

    return None


def find_uvx() -> Optional[Path]:
    path_str = augmented_env().get("PATH", "")
    found = shutil.which("uvx", path=path_str)
    if found:
        return Path(found)
    home = Path.home()
    candidate = home / ".local" / "bin" / ("uvx.exe" if IS_WINDOWS else "uvx")
    if _is_executable_file(candidate):
        return candidate
    return None


def detect_threads() -> int:
    env_threads = os.environ.get("LLAMA_THREADS", "").strip()
    if env_threads.isdigit() and int(env_threads) > 0:
        return int(env_threads)
    cpus = os.cpu_count() or 4
    return min(max(cpus // 2, 4), 12)


def env_is_ready() -> bool:
    return find_opencode() is not None and find_llama_runtime() is not None


def _run_install_cmd(cmd: list[str], label: str) -> bool:
    print(f"\n--> Installing {label}...")
    try:
        rc = subprocess.call(cmd, env=augmented_env())
    except FileNotFoundError as exc:
        print(f"ERROR: Could not run installer for {label}: {exc}", file=sys.stderr)
        return False
    except KeyboardInterrupt:
        print(f"\nCancelled {label} installation.")
        return False
    if rc != 0:
        print(f"ERROR: {label} installer exited with code {rc}.", file=sys.stderr)
        return False
    return True


def _install_opencode_windows() -> bool:
    machine = platform.machine().lower()
    arch_tokens = ("arm64", "aarch64") if "arm" in machine or "aarch64" in machine else ("x64", "amd64", "x86_64")
    api_url = "https://api.github.com/repos/anomalyco/opencode/releases/latest"
    print("\n--> Installing OpenCode v2 (Windows standalone CLI)...")
    try:
        req = urllib.request.Request(api_url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            release = json.loads(resp.read().decode("utf-8"))
        assets = release.get("assets", []) if isinstance(release, dict) else []
        chosen = None
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name", "")).lower()
            if "windows" not in name or not name.endswith(".zip") or "desktop" in name:
                continue
            if any(tok in name for tok in arch_tokens):
                chosen = asset
                break
        if chosen and chosen.get("browser_download_url"):
            dl_url = str(chosen["browser_download_url"])
            print(f"Downloading {chosen.get('name')}...")
            dest_dir = Path.home() / ".opencode" / "bin"
            dest_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="harness-opencode-") as tmpdir:
                zip_path = Path(tmpdir) / "opencode.zip"
                dl_req = urllib.request.Request(dl_url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(dl_req, timeout=120) as dl_resp, open(zip_path, "wb") as out:
                    shutil.copyfileobj(dl_resp, out)
                with zipfile.ZipFile(zip_path, "r") as zf:
                    exe_member = None
                    for member in zf.namelist():
                        if Path(member).name.lower() == "opencode.exe":
                            exe_member = member
                            break
                    if not exe_member:
                        raise RuntimeError("opencode.exe not found inside downloaded archive")
                    out_exe = dest_dir / "opencode.exe"
                    with zf.open(exe_member) as src, open(out_exe, "wb") as dst:
                        shutil.copyfileobj(src, dst)
            print(f"Installed OpenCode to {dest_dir / 'opencode.exe'}")
            return True
    except Exception as exc:
        print(f"NOTE: Direct GitHub release download failed ({exc}). Trying npm fallback...", file=sys.stderr)

    npm_bin = shutil.which("npm", path=augmented_env().get("PATH", ""))
    if npm_bin:
        return _run_install_cmd([npm_bin, "install", "-g", "@opencode/cli"], "OpenCode v2 (via npm)")

    print(
        "ERROR: Could not automatically install OpenCode on Windows.\n"
        "Please install it manually from https://github.com/anomalyco/opencode/releases\n"
        "or install Node.js and run: npm install -g @opencode/cli",
        file=sys.stderr,
    )
    return False


def install_opencode() -> bool:
    if IS_WINDOWS:
        return _install_opencode_windows()
    if not shutil.which("curl"):
        print("ERROR: 'curl' is required to install OpenCode. Install curl and retry.", file=sys.stderr)
        return False
    ok = _run_install_cmd(["bash", "-c", "curl -fsSL https://opencode.ai/v2/install | bash"], "OpenCode v2")
    return ok and find_opencode() is not None


def install_llama_cpp() -> bool:
    if IS_WINDOWS:
        ok = _run_install_cmd(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", "irm https://llama.app/install.ps1 | iex"],
            "llama.cpp",
        )
        return ok and find_llama_runtime() is not None
    if not shutil.which("curl"):
        print("ERROR: 'curl' is required to install llama.cpp. Install curl and retry.", file=sys.stderr)
        return False
    ok = _run_install_cmd(["sh", "-c", "curl -LsSf https://llama.app/install.sh | sh"], "llama.cpp")
    return ok and find_llama_runtime() is not None


def install_uv() -> bool:
    if IS_WINDOWS:
        ok = _run_install_cmd(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", "irm https://astral.sh/uv/install.ps1 | iex"],
            "uv / uvx (optional MCP web tools)",
        )
        return ok and find_uvx() is not None
    if not shutil.which("curl"):
        print("ERROR: 'curl' is required to install uv. Install curl and retry.", file=sys.stderr)
        return False
    ok = _run_install_cmd(["sh", "-c", "curl -LsSf https://astral.sh/uv/install.sh | sh"], "uv / uvx (optional MCP web tools)")
    return ok and find_uvx() is not None


def shortcut_exists(workspace: Path) -> bool:
    if IS_WINDOWS:
        desktop_ok = (Path.home() / "Desktop" / "Harness.lnk").exists()
        app_data = os.environ.get("APPDATA")
        if app_data:
            start_menu_ok = (
                Path(app_data) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Harness.lnk"
            ).exists()
            return desktop_ok and start_menu_ok
        return desktop_ok
    if IS_LINUX:
        return (Path.home() / ".local" / "bin" / "harness").exists() and (
            Path.home() / ".local" / "share" / "applications" / "harness.desktop"
        ).exists()
    return True


def install_os_shortcuts(workspace: Path) -> bool:
    if IS_LINUX:
        try:
            bin_dir = Path.home() / ".local" / "bin"
            bin_dir.mkdir(parents=True, exist_ok=True)
            link_path = bin_dir / "harness"
            target = workspace / "bin" / "harness"
            if link_path.is_symlink() or link_path.exists():
                if link_path.is_symlink() and link_path.resolve() == target.resolve():
                    pass
                else:
                    link_path.unlink()
                    link_path.symlink_to(target)
            else:
                link_path.symlink_to(target)

            apps_dir = Path.home() / ".local" / "share" / "applications"
            apps_dir.mkdir(parents=True, exist_ok=True)
            desktop_file = apps_dir / "harness.desktop"
            icon_path = workspace / "assets" / "harness.png"
            # Avoid escaped quotes inside Exec= (GLib.KeyFile rejects them).
            lines = [
                "[Desktop Entry]",
                "Type=Application",
                "Name=Harness",
                "Comment=Local multi-agent terminal platform",
                f"Exec={target} --pause-on-error",
                "Terminal=true",
                "Categories=Development;",
            ]
            if icon_path.is_file():
                lines.append(f"Icon={icon_path}")
            desktop_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
            print(f"Installed CLI symlink: {link_path}")
            print(f"Installed desktop entry: {desktop_file}")
            return True
        except OSError as exc:
            print(f"ERROR: Could not create Linux shortcuts: {exc}", file=sys.stderr)
            return False

    if IS_WINDOWS:
        exe_path = workspace / "Harness.exe"
        bat_path = workspace / "Harness.bat"
        target_path = exe_path if exe_path.is_file() else bat_path
        if not target_path.is_file():
            print(f"ERROR: Missing launcher file: {bat_path}", file=sys.stderr)
            return False

        ico_path = workspace / "assets" / "harness.ico"
        icon_line = ""
        if ico_path.is_file():
            ps_ico = str(ico_path).replace("'", "''")
            icon_line = f"$s.IconLocation = '{ps_ico},0'; "

        shortcut_targets = [Path.home() / "Desktop" / "Harness.lnk"]
        app_data = os.environ.get("APPDATA")
        if app_data:
            shortcut_targets.append(
                Path(app_data) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Harness.lnk"
            )

        ps_target = str(target_path).replace("'", "''")
        ps_workdir = str(workspace).replace("'", "''")
        all_ok = True
        for lnk_path in shortcut_targets:
            try:
                lnk_path.parent.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                print(f"ERROR: Could not create directory for shortcut {lnk_path}: {exc}", file=sys.stderr)
                all_ok = False
                continue
            ps_lnk = str(lnk_path).replace("'", "''")
            ps_script = (
                "$ws = New-Object -ComObject WScript.Shell; "
                f"$s = $ws.CreateShortcut('{ps_lnk}'); "
                f"$s.TargetPath = '{ps_target}'; "
                f"$s.WorkingDirectory = '{ps_workdir}'; "
                f"{icon_line}"
                "$s.Description = 'Harness local multi-agent platform'; "
                "$s.Save()"
            )
            rc = subprocess.call(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script])
            if rc == 0:
                print(f"Created Windows shortcut: {lnk_path}")
            else:
                print(f"ERROR: Could not create Windows shortcut: {lnk_path}", file=sys.stderr)
                all_ok = False
        return all_ok

    return True


def _format_bytes(num_bytes: float) -> str:
    return f"{num_bytes / (1024 ** 3):.2f} GiB"


def _format_eta(seconds: float) -> str:
    if seconds < 0 or seconds > 99 * 3600:
        return "--:--"
    secs = int(seconds)
    mins, s = divmod(secs, 60)
    hrs, m = divmod(mins, 60)
    if hrs > 0:
        return f"{hrs}h{m:02d}m"
    return f"{m:02d}:{s:02d}"


def _ask_yes_no(prompt: str, default_yes: bool = True) -> bool:
    suffix = " [Y/n]: " if default_yes else " [y/N]: "
    try:
        ans = input(prompt + suffix).strip().lower()
    except EOFError:
        return default_yes
    if not ans:
        return default_yes
    return ans in ("y", "yes")


def download_model(model: dict, models_dir: Path) -> bool:
    """Download a starter GGUF model from Hugging Face with resume support."""
    url = get_hf_url(model)
    dest = model_file_path(model, models_dir)
    if not url or dest is None:
        print(f"ERROR: Model '{model['id']}' does not have a configured Hugging Face download URL.", file=sys.stderr)
        return False

    if is_model_installed(model, models_dir):
        print(f"Already installed: {model['label']} ({dest})")
        return True

    dest.parent.mkdir(parents=True, exist_ok=True)
    size_gib = float(model.get("size_gib") or 0.0)
    if size_gib > 0:
        try:
            usage = shutil.disk_usage(dest.parent)
            needed_bytes = int((size_gib + 1.0) * (1024 ** 3))
            if usage.free < needed_bytes:
                print(
                    f"WARNING: Low disk space at {dest.parent} "
                    f"(free: {_format_bytes(usage.free)}, recommended: {_format_bytes(needed_bytes)})."
                )
                if not _ask_yes_no("Continue downloading anyway?", default_yes=False):
                    return False
        except OSError:
            pass

    part = dest.with_suffix(dest.suffix + ".part")
    hf_token = (os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN") or "").strip()

    print("")
    print(f"Downloading {model['label']} from Hugging Face")
    print(f"  Source: {model['hf_repo']} / {model['hf_file']}")
    print(f"  Target: {dest}")
    if size_gib > 0:
        print(f"  Size:   ~{size_gib:.2f} GiB")

    def _open_stream(offset: int):
        headers = {"User-Agent": USER_AGENT}
        if hf_token:
            headers["Authorization"] = f"Bearer {hf_token}"
        if offset > 0:
            headers["Range"] = f"bytes={offset}-"
        req = urllib.request.Request(url, headers=headers)
        return urllib.request.urlopen(req, timeout=60)

    try:
        offset = part.stat().st_size if part.exists() else 0
        try:
            resp = _open_stream(offset)
        except urllib.error.HTTPError as exc:
            if exc.code == 416 and offset > 0:
                print("Partial file offset invalid (HTTP 416); restarting download cleanly...")
                offset = 0
                if part.exists():
                    part.unlink()
                resp = _open_stream(0)
            else:
                raise

        with resp:
            status = getattr(resp, "status", resp.getcode())
            content_length_raw = resp.headers.get("Content-Length")
            content_length = int(content_length_raw) if content_length_raw and content_length_raw.isdigit() else 0

            if status == 206 and offset > 0:
                mode = "ab"
                downloaded = offset
                total_bytes = offset + content_length if content_length > 0 else 0
                print(f"Resuming from {_format_bytes(offset)}...")
            else:
                mode = "wb"
                offset = 0
                downloaded = 0
                total_bytes = content_length

            start_time = time.monotonic()
            session_bytes = 0
            last_print = 0.0

            with open(part, mode) as out:
                while True:
                    chunk = resp.read(DOWNLOAD_CHUNK_BYTES)
                    if not chunk:
                        break
                    out.write(chunk)
                    n = len(chunk)
                    downloaded += n
                    session_bytes += n
                    now = time.monotonic()
                    if now - last_print >= 0.2:
                        elapsed = max(now - start_time, 0.001)
                        speed_bps = session_bytes / elapsed
                        speed_mbps = speed_bps / (1024 * 1024)
                        if total_bytes > 0:
                            pct = min(downloaded * 100.0 / total_bytes, 100.0)
                            bar_w = 24
                            filled = int(bar_w * pct / 100.0)
                            bar = "#" * filled + "-" * (bar_w - filled)
                            eta = _format_eta((total_bytes - downloaded) / speed_bps) if speed_bps > 0 else "--:--"
                            line = (
                                f"\r  [{bar}] {pct:5.1f}%  "
                                f"{_format_bytes(downloaded)} / {_format_bytes(total_bytes)}  "
                                f"{speed_mbps:5.1f} MB/s  ETA {eta}   "
                            )
                        else:
                            line = f"\r  {_format_bytes(downloaded)}  {speed_mbps:5.1f} MB/s   "
                        sys.stdout.write(line)
                        sys.stdout.flush()
                        last_print = now

        print("")
        final_size = part.stat().st_size
        if final_size < MIN_DOWNLOAD_GGUF_BYTES:
            print(
                f"ERROR: Downloaded file is unexpectedly small ({final_size} bytes). "
                "Check the Hugging Face URL or network connection.",
                file=sys.stderr,
            )
            return False
        if total_bytes > 0 and final_size != total_bytes:
            print(
                f"ERROR: Incomplete download ({final_size} of {total_bytes} bytes). "
                f"Partial file kept at {part} — re-run to resume.",
                file=sys.stderr,
            )
            return False

        os.replace(part, dest)
        print(f"Ready: {model['label']} ({_format_bytes(final_size)}) -> {dest}")
        return True

    except KeyboardInterrupt:
        print(f"\nDownload paused. Partial file kept at:\n  {part}\nRe-run to resume.")
        return False
    except urllib.error.HTTPError as exc:
        print(
            f"\nERROR: Hugging Face download failed (HTTP {exc.code}: {exc.reason}).\n"
            f"URL: {url}\nPartial file (if any) kept at {part} for resume.",
            file=sys.stderr,
        )
        return False
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        print(
            f"\nERROR: Network or disk error during download: {exc}\n"
            f"Partial file (if any) kept at {part} — re-run to resume.",
            file=sys.stderr,
        )
        return False


def print_doctor(workspace: Path, models_dir: Path) -> None:
    os_name = f"{platform.system()} {platform.release()} ({platform.machine()})"
    opencode = find_opencode()
    llama_rt = find_llama_runtime()
    uvx = find_uvx()
    installed = get_installed_models(models_dir)
    starters = get_starter_models()

    print("\n=== Harness Environment Doctor ===")
    print(f"Workspace:     {workspace}")
    print(f"OS:            {os_name}")
    print(f"Python:        {platform.python_version()} ({sys.executable})")
    print(f"CPU Threads:   {detect_threads()} (default for llama.cpp)")
    print(f"OpenCode:      {'OK — ' + str(opencode) if opencode else 'MISSING'}")
    print(f"llama.cpp:     {'OK — ' + llama_rt[2] if llama_rt else 'MISSING'}")
    print(f"uv / uvx:      {'OK — ' + str(uvx) if uvx else 'MISSING (optional: web research MCP)'}")

    free_str = "unknown"
    probe_dir = models_dir if models_dir.exists() else Path.home()
    try:
        usage = shutil.disk_usage(probe_dir)
        free_str = f"{_format_bytes(usage.free)} free"
    except OSError:
        pass
    print(f"Models Dir:    {models_dir} ({free_str})")

    print(f"\nInstalled Local Models ({len(installed)}):")
    if installed:
        for m in installed:
            if m["kind"] == "gguf":
                p = model_file_path(m, models_dir)
                size_str = _format_bytes(p.stat().st_size) if p and p.exists() else "?"
                print(f"  [OK] {m['id']:22s} {m['label']:24s} ({size_str})")
            else:
                print(f"  [OK] {m['id']:22s} {m['label']:24s} (local launcher)")
    else:
        print("  (none installed yet — run 'harness models' or 'harness setup')")

    print("\nBeta Starter Models (direct Hugging Face download):")
    for m in starters:
        status = "INSTALLED" if is_model_installed(m, models_dir) else f"~{m['size_gib']:.2f} GiB"
        print(f"  - {m['id']:16s} {m['label']:20s} [{status}]  {m['hf_repo']}/{m['hf_file']}")
    print("")


def run_model_installer_menu(
    models_dir: Path,
    on_model_installed: Optional[Callable[[str], None]] = None,
) -> Optional[str]:
    """Interactive starter model selector/downloader. Returns last downloaded model id."""
    starters = get_starter_models()
    last_installed: Optional[str] = None

    while True:
        print("\n=== Beta Starter Models (Hugging Face Download) ===")
        print(f"Models directory: {models_dir}")
        print("")
        for idx, m in enumerate(starters, start=1):
            installed = is_model_installed(m, models_dir)
            tag = "[INSTALLED]" if installed else f"[{m['size_gib']:.2f} GiB · {m['vram_hint']}]"
            print(f"  {idx}) {m['label']}  {tag}")
            print(f"     {m['starter_blurb']}")
        print("")
        print("Enter number(s) to download (e.g. 3 or 1,3), 'all', or 's' to skip/back:")
        try:
            raw = input("Choice: ").strip().lower()
        except EOFError:
            break

        if not raw or raw in ("s", "skip", "b", "back", "q", "quit"):
            break

        selected: list[dict] = []
        if raw == "all":
            selected = list(starters)
        else:
            parts = [p.strip() for p in raw.split(",") if p.strip()]
            valid = True
            for part in parts:
                if not part.isdigit():
                    valid = False
                    break
                n = int(part)
                if n < 1 or n > len(starters):
                    valid = False
                    break
                m = starters[n - 1]
                if m not in selected:
                    selected.append(m)
            if not valid or not selected:
                print("Invalid selection. Enter 1, 2, 3, comma-separated numbers, 'all', or 's'.")
                continue

        for m in selected:
            ok = download_model(m, models_dir)
            if ok:
                last_installed = m["id"]
                if on_model_installed is not None:
                    on_model_installed(m["id"])

        if last_installed:
            if not _ask_yes_no("\nDownload another starter model?", default_yes=False):
                break

    return last_installed


def run_setup_wizard(
    workspace: Path,
    models_dir: Path,
    on_model_installed: Optional[Callable[[str], None]] = None,
    force: bool = False,
) -> Optional[str]:
    """First-run installer wizard: runtime tools outside agents + starter model picker."""
    print("\n============================================")
    print("         HARNESS FIRST-RUN SETUP")
    print("============================================")
    print("Gets your local environment ready (no agents needed):")
    print("  • OpenCode v2 (agent runtime)")
    print("  • llama.cpp (local model server)")
    print("  • uv / uvx (optional MCP web research tools)")
    print("  • A starter Qwen or Gemma model from Hugging Face")
    print("")

    # Step 1: Environment prerequisites
    has_opencode = find_opencode() is not None
    has_llama = find_llama_runtime() is not None
    has_uvx = find_uvx() is not None

    print("Step 1/3 — Environment Check:")
    print(f"  OpenCode v2:  {'OK' if has_opencode else 'MISSING'}")
    print(f"  llama.cpp:    {'OK' if has_llama else 'MISSING'}")
    print(f"  uv / uvx:     {'OK' if has_uvx else 'MISSING (optional)'}")

    missing_core = (not has_opencode) or (not has_llama)
    if missing_core or (not has_uvx) or force:
        if missing_core:
            if _ask_yes_no("\nInstall missing required tools now?", default_yes=True):
                if not has_opencode:
                    install_opencode()
                if not has_llama:
                    install_llama_cpp()
                if not has_uvx and _ask_yes_no("Also install optional uv/uvx for web research MCP tools?", default_yes=True):
                    install_uv()
        elif not has_uvx:
            if _ask_yes_no("\nInstall optional uv/uvx for web research MCP tools?", default_yes=False):
                install_uv()
        elif force:
            print("\nCore tools are already installed.")
            if _ask_yes_no("Re-run tool installers anyway?", default_yes=False):
                install_opencode()
                install_llama_cpp()
                if not has_uvx:
                    install_uv()

    # Step 2: OS shortcut / PATH integration
    if not shortcut_exists(workspace) or force:
        print("\nStep 2/3 — OS Shortcut:")
        label = (
            "Create 'harness' CLI symlink and desktop menu entry?"
            if IS_LINUX
            else "Create Desktop & Start Menu app shortcuts (with Harness icon)?"
            if IS_WINDOWS
            else "Skip OS shortcut on this platform?"
        )
        if IS_LINUX or IS_WINDOWS:
            if _ask_yes_no(label, default_yes=True):
                install_os_shortcuts(workspace)
    else:
        print("\nStep 2/3 — OS Shortcut: already set up.")

    # Step 3: Starter model download
    installed = get_installed_models(models_dir)
    selected_model: Optional[str] = None
    if len(installed) == 0 or force:
        print(f"\nStep 3/3 — Starter Local Models ({len(installed)} installed):")
        selected_model = run_model_installer_menu(models_dir, on_model_installed=on_model_installed)
    else:
        print(f"\nStep 3/3 — Local Models: {len(installed)} already installed.")

    print("\nSetup complete.")
    print("Note: Harness runs 100% locally by default. To optionally use your own")
    print("OpenAI-compatible cloud API for Developer, run 'harness settings'.")
    return selected_model
