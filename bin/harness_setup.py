#!/usr/bin/env python3
"""Cross-platform environment setup, model catalog, and Hugging Face downloader for Harness.

Uses Python 3 standard library only so it runs cleanly on fresh Linux and Windows machines.
"""

from __future__ import annotations

import bz2
import contextlib
import gzip
import hashlib
import http.client
import json
import lzma
import os
import platform
import re
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import textwrap
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PureWindowsPath
from typing import Callable, Optional

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import harness_hw as hhw  # noqa: E402

IS_WINDOWS = os.name == "nt"
IS_MACOS = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")

HARNESS_VERSION = "0.1.0-beta.1"
MIN_SHARD_GGUF_BYTES = 1024**2
MIN_VALID_GGUF_BYTES = 10 * 1024 * 1024
DOWNLOAD_CHUNK_BYTES = 1024 * 1024
USER_AGENT = f"harness-installer/{HARNESS_VERSION}"
HARNESS_ENV_FILE = Path.home() / ".config" / "opencode" / "cloud-coder.env"


def _unquote_env_value(raw: str) -> str:
    val = raw.strip()
    if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
        return val[1:-1].replace("'\\''", "'")
    if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
        inner = val[1:-1]
        return inner.replace('\\"', '"').replace("\\\\", "\\")
    return val


def _shell_quote(val: str) -> str:
    return "'" + val.replace("'", "'\\''") + "'"


def _load_harness_env() -> dict[str, str]:
    """Read key/value pairs from Harness's shared cloud-coder.env config file."""
    cfg: dict[str, str] = {}
    if not HARNESS_ENV_FILE.is_file():
        return cfg
    try:
        for line in HARNESS_ENV_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if stripped.startswith("export "):
                stripped = stripped[len("export "):].strip()
            if "=" not in stripped:
                continue
            key, raw_val = stripped.split("=", 1)
            key = key.strip()
            if key:
                cfg[key] = _unquote_env_value(raw_val)
    except OSError as exc:
        print(f"WARNING: Could not read {HARNESS_ENV_FILE}: {exc.strerror}", file=sys.stderr)
    return cfg


def _save_harness_env_key(key: str, value: str) -> None:
    """Update or append a single key in Harness's shared cloud-coder.env config file.

    Holds the same cross-process lock as harness_cli.update_env_vars() so a concurrent
    Settings save cannot be overwritten by this read-modify-write (issue #30).
    """
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
        raise ValueError(f"Invalid environment variable name: {key!r}")
    if any(not isinstance(item, str) or re.search(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]", item)
           for item in (key, value)):
        raise ValueError("Environment keys and values must be single-line text without control characters")
    HARNESS_ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
    lock = HARNESS_ENV_FILE.with_suffix(HARNESS_ENV_FILE.suffix + ".lock")
    if lock.is_symlink():
        raise OSError(f"Refusing to use symlinked lock file: {lock}")
    fd = os.open(lock, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        if IS_WINDOWS:
            import msvcrt
            while True:
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.05)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            _save_harness_env_key_locked(key, value)
        finally:
            if IS_WINDOWS:
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(fd)


def _save_harness_env_key_locked(key: str, value: str) -> None:
    lines: list[str] = []
    if HARNESS_ENV_FILE.is_file():
        # An unreadable file raises: treating it as empty would discard every other setting.
        lines = HARNESS_ENV_FILE.read_text(encoding="utf-8", errors="surrogateescape").splitlines()
    new_line = f"export {key}={_shell_quote(value)}"
    replaced = False
    out_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        candidate = stripped[len("export "):].strip() if stripped.startswith("export ") else stripped
        if "=" in candidate and candidate.split("=", 1)[0].strip() == key:
            if not replaced:
                out_lines.append(new_line)
                replaced = True
            continue
        out_lines.append(line)
    if not replaced:
        out_lines.append(new_line)
    content = "\n".join(out_lines) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".cloud-coder.env.", dir=str(HARNESS_ENV_FILE.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as fh:
            fh.write(content)
        if not IS_WINDOWS:
            os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, HARNESS_ENV_FILE)
        if not IS_WINDOWS:
            os.chmod(HARNESS_ENV_FILE, 0o600)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _warm_windows_root_ca(url: str) -> None:
    """Trigger Windows Schannel/WinHTTP on-demand Root CA fetch for a host."""
    if not IS_WINDOWS:
        return
    try:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "https" or not parsed.netloc:
            return
        origin = f"https://{parsed.netloc}/"
        curl_exe = shutil.which("curl.exe") or shutil.which("curl")
        if curl_exe:
            subprocess.run(
                [curl_exe, "-q", "-fsSI", "--max-time", "10", origin],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=12, env=_setup_env(),
                check=False,
            )
    except Exception:
        pass


def _setup_env() -> dict[str, str]:
    allowed = {
        "PATH", "HOME", "USER", "LOGNAME", "SHELL", "TERM", "LANG", "LC_ALL", "LC_CTYPE",
        "TMP", "TEMP", "TMPDIR", "USERPROFILE", "USERNAME", "SYSTEMROOT", "WINDIR",
        "COMSPEC", "PATHEXT", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES",
        "PROGRAMFILES(X86)", "PROCESSOR_ARCHITECTURE", "XDG_DATA_HOME", "XDG_CONFIG_HOME",
        "XDG_CACHE_HOME", "SSL_CERT_FILE", "SSL_CERT_DIR", "PYTHONUTF8",
    }
    return {k: v for k, v in augmented_env().items() if k.upper() in allowed}


def _origin(url: str):
    parsed = urllib.parse.urlsplit(url)
    host = parsed.hostname
    if not host or parsed.username is not None or not (
        parsed.scheme == "https" or
        (parsed.scheme == "http" and host in {"localhost", "127.0.0.1", "::1"})
    ):
        raise ValueError("Downloads require HTTPS except on loopback")
    return parsed.scheme, host, parsed.port or (443 if parsed.scheme == "https" else 80)


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        cross_origin = _origin(newurl) != _origin(req.full_url)
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if cross_origin and redirected is not None:
            for name, _ in redirected.header_items():
                if name.lower() not in {"user-agent", "accept", "range", "if-range"}:
                    redirected.remove_header(name)
        return redirected


def _urlopen(req, timeout: int = 20):
    url = req.full_url if isinstance(req, urllib.request.Request) else str(req)
    _origin(url)
    opener = urllib.request.build_opener(_SafeRedirect())
    try:
        return opener.open(req, timeout=timeout)
    except urllib.error.URLError as exc:
        if not IS_WINDOWS or "CERTIFICATE_VERIFY_FAILED" not in str(exc):
            raise
        _warm_windows_root_ca(url)
        return urllib.request.build_opener(_SafeRedirect()).open(req, timeout=timeout)


TIER_LABELS = {
    "1-Tiny": "Tiny (1B–2.3B)",
    "2-Small": "Small (3B–4.5B)",
    "3-Medium": "Medium (7B–8.2B)",
    "4-Mid": "Mid (9B–16B)",
    "5-Large": "Large (20B–35B)",
    "6-XL": "XL (36B–119B)",
    "7-Frontier": "Frontier (120B+)",
}

CUSTOM_MODELS_FILE = Path.home() / ".config" / "opencode" / "custom-models.json"

# Sizes are HF file bytes / 2**30. Tool flags reflect chat templates, not runtime tests.
# Omit the flag when template support is unknown.
BUILTIN_LOCAL_MODELS: list[dict] = [
    # --- Tier 1: Tiny (1B–2.3B) ---
    {
        "id": "llama-3.2-1b",
        "label": "Llama-3.2-1B Instruct",
        "kind": "gguf",
        "rel_path": "Llama-3.2-1B-Instruct-Q4_K_M/Llama-3.2-1B-Instruct-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 1.2,
        "active_b": 1.2,
        "tier": "1-Tiny",
        "role": "Quick rewrites, extraction, routing",
        "speed": "Fastest",
        "reasoning": "Basic",
        "orch": "Basic",
        "review": "Basic",
        "tools": True,
        "extra_flags": ["--top-p", "0.9", "--repeat-penalty", "1.05"],
        "starter": False,
        "hf_repo": "unsloth/Llama-3.2-1B-Instruct-GGUF",
        "hf_revision": "b69aef112e9f895e6f98d7ae0949f72ff09aa401",
        "hf_fallback_repos": ["bartowski/Llama-3.2-1B-Instruct-GGUF"],
        "hf_file": "Llama-3.2-1B-Instruct-Q4_K_M.gguf",
        "size_gib": 0.75,
        "vram_hint": "~1.3 GiB",
        "starter_blurb": "Tiny 1B · ultra-fast on CPU laptops · extraction & routing",
    },
    {
        "id": "lfm2-1.2b",
        "label": "LFM2-1.2B Q4",
        "kind": "gguf",
        "rel_path": "LFM2-1.2B-Q4_K_M/LFM2-1.2B-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 32768,
        "parallel_ctx": 16384,
        "params_b": 1.2,
        "active_b": 1.2,
        "tier": "1-Tiny",
        "role": "Ultra-fast local edge & routing",
        "speed": "Fastest",
        "reasoning": "Basic",
        "orch": "Basic",
        "review": "Basic",
        "tools": False,
        "extra_flags": ["--top-p", "0.9", "--repeat-penalty", "1.05"],
        "starter": False,
        "hf_repo": "unsloth/LFM2-1.2B-GGUF",
        "hf_revision": "154016c6696a2d84ea8c5c2a9e6b2c97f2547f59",
        "hf_fallback_repos": [],
        "hf_file": "LFM2-1.2B-Q4_K_M.gguf",
        "size_gib": 0.68,
        "vram_hint": "~1.2 GiB",
        "starter_blurb": "Compact Liquid AI hybrid · smallest footprint in catalog",
    },
    {
        "id": "qwen3-1.7b",
        "label": "Qwen3-1.7B Q4",
        "kind": "gguf",
        "rel_path": "Qwen3-1.7B-UD-Q4_K_XL/Qwen3-1.7B-UD-Q4_K_XL.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 1.7,
        "active_b": 1.7,
        "tier": "1-Tiny",
        "role": "Fast drafts, rewrites, simple code",
        "speed": "Fastest",
        "reasoning": "Moderate",
        "orch": "Basic",
        "review": "Basic",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "unsloth/Qwen3-1.7B-GGUF",
        "hf_revision": "d7f544eead698dbd1f15126ef60b45a1e1933222",
        "hf_fallback_repos": ["bartowski/Qwen_Qwen3-1.7B-GGUF"],
        "hf_file": "Qwen3-1.7B-UD-Q4_K_XL.gguf",
        "size_gib": 1.06,
        "vram_hint": "~1.8 GiB",
        "starter_blurb": "Snappy tiny Qwen3 · strong for its size on CPU laptops",
    },
    {
        "id": "aion-1.0-instruct",
        "label": "Aion-1.0-Instruct (2.3B)",
        "kind": "gguf",
        "rel_path": "Aion-1.0-Instruct-2.3B-Q4_K_M/Aion-1.0-Instruct-2.3B-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 32768,
        "parallel_ctx": 16384,
        "params_b": 2.3,
        "active_b": 2.3,
        "tier": "1-Tiny",
        "role": "Fast edge assistant (note: 2.3B)",
        "speed": "Fastest",
        "reasoning": "Basic",
        "orch": "Basic",
        "review": "Basic",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "AtomicChat/Aion-1.0-Instruct-2.3B-GGUF",
        "hf_revision": "bf9c0991646f170bbeb8bba991b1bf2b18986224",
        "hf_fallback_repos": ["mradermacher/Aion-1.0-Instruct-2.3B-GGUF"],
        "hf_file": "Aion-1.0-Instruct-2.3B-AD-Q4_K_M.gguf",
        "size_gib": 1.47,
        "vram_hint": "~2.2 GiB",
        "starter_blurb": "Microsoft Aion-1.0-Instruct (2.3B release) · compact edge model",
    },
    # --- Tier 2: Small (3B–4.5B) ---
    {
        "id": "qwen2.5-coder-3b",
        "label": "Qwen2.5-Coder-3B Q4",
        "kind": "gguf",
        "rel_path": "Qwen2.5-Coder-3B-Instruct-Q4_K_M/Qwen2.5-Coder-3B-Instruct-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 32768,
        "parallel_ctx": 16384,
        "params_b": 3.1,
        "active_b": 3.1,
        "tier": "2-Small",
        "role": "Small scripts, autocomplete, edits",
        "speed": "Fast",
        "reasoning": "Moderate",
        "orch": "Moderate",
        "review": "Moderate",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "bartowski/Qwen2.5-Coder-3B-Instruct-GGUF",
        "hf_revision": "7c137640ef0332dfedb229f2504c58d83ed4307a",
        "hf_fallback_repos": ["Qwen/Qwen2.5-Coder-3B-Instruct-GGUF"],
        "hf_file": "Qwen2.5-Coder-3B-Instruct-Q4_K_M.gguf",
        "size_gib": 1.80,
        "vram_hint": "~2.9 GiB",
        "starter_blurb": "Compact coder · great balance for CPU-only / 4 GB GPU laptops",
    },
    {
        "id": "gemma-4-e2b",
        "label": "Gemma-4-E2B Q4",
        "kind": "gguf",
        "rel_path": "Gemma-4-E2B-UD-Q4_K_XL/gemma-4-E2B-it-UD-Q4_K_XL.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 2.3,
        "active_b": 2.3,
        "tier": "1-Tiny",
        "role": "Daily chat, lightweight tasks",
        "speed": "Fast",
        "reasoning": "Moderate",
        "orch": "Moderate",
        "review": "Moderate",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--top-k", "64", "--min-p", "0.0", "--reasoning-budget", "1024"],
        "starter": False,
        "hf_repo": "unsloth/gemma-4-E2B-it-GGUF",
        "hf_revision": "0314792d7f1f7e229411f620751375812bb9faf2",
        "hf_fallback_repos": ["bartowski/google_gemma-4-E2B-it-GGUF"],
        "hf_file": "gemma-4-E2B-it-UD-Q4_K_XL.gguf",
        "size_gib": 2.97,
        "vram_hint": "~4.0 GiB",
        "starter_blurb": "Compact Gemma 4 · fast daily driver on small GPUs / CPU",
    },
    {
        "id": "phi-4-mini",
        "label": "Phi-4-Mini (3.8B) Q4",
        "kind": "gguf",
        "rel_path": "Phi-4-mini-instruct-Q4_K_M/Phi-4-mini-instruct-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 3.8,
        "active_b": 3.8,
        "tier": "2-Small",
        "role": "Compact reasoning & code helper",
        "speed": "Fast",
        "reasoning": "Good",
        "orch": "Moderate",
        "review": "Moderate",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "unsloth/Phi-4-mini-instruct-GGUF",
        "hf_revision": "78eb92a46fc37e6b524df991ed9aca9bc6aa7b80",
        "hf_fallback_repos": ["bartowski/microsoft_Phi-4-mini-instruct-GGUF"],
        "hf_file": "Phi-4-mini-instruct-Q4_K_M.gguf",
        "size_gib": 2.32,
        "vram_hint": "~3.5 GiB",
        "starter_blurb": "Microsoft 3.8B · sharp logic in a tiny 2.5 GiB download",
    },
    {
        "id": "qwen3-4b",
        "label": "Qwen3-4B Q4",
        "kind": "gguf",
        "rel_path": "Qwen3-4B-UD-Q4_K_XL/Qwen3-4B-UD-Q4_K_XL.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 4.0,
        "active_b": 4.0,
        "tier": "2-Small",
        "role": "Daily chat, small scripts, balanced",
        "speed": "Fast",
        "reasoning": "Good",
        "orch": "Good",
        "review": "Moderate",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0"],
        "starter": True,
        "hf_repo": "unsloth/Qwen3-4B-GGUF",
        "hf_revision": "22c9fc8a8c7700b76a1789366280a6a5a1ad1120",
        "hf_fallback_repos": ["bartowski/Qwen_Qwen3-4B-GGUF"],
        "hf_file": "Qwen3-4B-UD-Q4_K_XL.gguf",
        "size_gib": 2.37,
        "vram_hint": "~3.6 GiB",
        "starter_blurb": "Top laptop starter · 2.5 GiB · best speed/quality on CPU & 4 GB GPUs",
    },
    {
        "id": "gemma-4-e4b",
        "label": "Gemma-4-E4B Q6",
        "kind": "gguf",
        "rel_path": "Gemma-4-E4B-UD-Q6_K_XL/gemma-4-E4B-it-UD-Q6_K_XL.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 131072,
        "parallel_ctx": 65536,
        "params_b": 4.5,
        "active_b": 4.5,
        "tier": "2-Small",
        "role": "Fast daily chat & 128K context",
        "speed": "Very Fast",
        "reasoning": "Moderate",
        "orch": "Good",
        "review": "Moderate",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--top-k", "64", "--min-p", "0.0", "--reasoning-budget", "2048"],
        "starter": False,
        "hf_repo": "unsloth/gemma-4-E4B-it-GGUF",
        "hf_revision": "bfc15c382204943c3a8fff0c750b94ae2364d7a3",
        "hf_fallback_repos": ["bartowski/google_gemma-4-E4B-it-GGUF"],
        "hf_file": "gemma-4-E4B-it-UD-Q6_K_XL.gguf",
        "size_gib": 6.95,
        "vram_hint": "~6.2 GiB VRAM",
        "starter_blurb": "Lightest Gemma · 128K ctx · fastest on laptops / 8 GB GPUs",
    },
    # --- Tier 3: Medium (7B–8.2B) ---
    {
        "id": "qwen2.5-coder-7b",
        "label": "Qwen2.5-Coder-7B Q4",
        "kind": "gguf",
        "rel_path": "Qwen2.5-Coder-7B-Instruct-Q4_K_M/Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 7.6,
        "active_b": 7.6,
        "tier": "3-Medium",
        "role": "Refactoring, coding, debugging",
        "speed": "Fast",
        "reasoning": "Good",
        "orch": "Good",
        "review": "Good",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "bartowski/Qwen2.5-Coder-7B-Instruct-GGUF",
        "hf_revision": "1f629da0c8bed16b9e50cee91c70693650e66c35",
        "hf_fallback_repos": [],
        "hf_file": "Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf",
        "size_gib": 4.36,
        "vram_hint": "~6.0 GiB",
        "starter_blurb": "Strong 7B coder · sweet spot for 6–8 GB GPUs",
    },
    {
        "id": "deepseek-r1-qwen-7b",
        "label": "DeepSeek-R1-Qwen-7B Q4",
        "kind": "gguf",
        "rel_path": "DeepSeek-R1-Distill-Qwen-7B-Q4_K_M/DeepSeek-R1-Distill-Qwen-7B-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 7.6,
        "active_b": 7.6,
        "tier": "3-Medium",
        "role": "Step-by-step reasoning & math",
        "speed": "Fast",
        "reasoning": "Very Good",
        "orch": "No Tools",
        "review": "Good",
        "tools": False,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "unsloth/DeepSeek-R1-Distill-Qwen-7B-GGUF",
        "hf_revision": "097680e4eed7a83b3df6b0bb5e5134099cadf1b0",
        "hf_fallback_repos": ["bartowski/DeepSeek-R1-Distill-Qwen-7B-GGUF"],
        "hf_file": "DeepSeek-R1-Distill-Qwen-7B-Q4_K_M.gguf",
        "size_gib": 4.36,
        "vram_hint": "~6.0 GiB",
        "starter_blurb": "Compact R1 reasoning distill · strong chain-of-thought",
    },
    {
        "id": "deepseek-r1-0528-qwen3-8b",
        "label": "DeepSeek-R1-0528-Qwen3-8B",
        "kind": "gguf",
        "rel_path": "DeepSeek-R1-0528-Qwen3-8B-UD-Q4_K_XL/DeepSeek-R1-0528-Qwen3-8B-UD-Q4_K_XL.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 131072,
        "parallel_ctx": 65536,
        "params_b": 8.2,
        "active_b": 8.2,
        "tier": "3-Medium",
        "role": "Fast updated R1 reasoning & long ctx",
        "speed": "Very Fast",
        "reasoning": "Excellent",
        "orch": "Good",
        "review": "Very Good",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "unsloth/DeepSeek-R1-0528-Qwen3-8B-GGUF",
        "hf_revision": "eb48357c179d34dbf515983f798dfb8752a0f261",
        "hf_fallback_repos": ["bartowski/deepseek-ai_DeepSeek-R1-0528-Qwen3-8B-GGUF"],
        "hf_file": "DeepSeek-R1-0528-Qwen3-8B-UD-Q4_K_XL.gguf",
        "size_gib": 4.77,
        "vram_hint": "~6.5 GiB",
        "starter_blurb": "Updated R1-0528 Qwen3 8B · very fast with huge context headroom",
    },
    {
        "id": "deepseek-r1-llama-8b",
        "label": "DeepSeek-R1-Llama-8B Q4",
        "kind": "gguf",
        "rel_path": "DeepSeek-R1-Distill-Llama-8B-Q4_K_M/DeepSeek-R1-Distill-Llama-8B-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 131072,
        "parallel_ctx": 65536,
        "params_b": 8.0,
        "active_b": 8.0,
        "tier": "3-Medium",
        "role": "Fast R1 reasoning & big context",
        "speed": "Very Fast",
        "reasoning": "Very Good",
        "orch": "No Tools",
        "review": "Good",
        "tools": False,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "unsloth/DeepSeek-R1-Distill-Llama-8B-GGUF",
        "hf_revision": "615f8936e16dfde29dcc00be71145d4d5ce8ed53",
        "hf_fallback_repos": ["bartowski/DeepSeek-R1-Distill-Llama-8B-GGUF"],
        "hf_file": "DeepSeek-R1-Distill-Llama-8B-Q4_K_M.gguf",
        "size_gib": 4.58,
        "vram_hint": "~6.4 GiB",
        "starter_blurb": "Llama-3.1 8B R1 distill · fast & roomy for long context",
    },
    {
        "id": "llama-3.1-8b",
        "label": "Llama-3.1-8B Instruct",
        "kind": "gguf",
        "rel_path": "Meta-Llama-3.1-8B-Instruct-Q4_K_M/Meta-Llama-3.1-8B-Instruct-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 8.0,
        "active_b": 8.0,
        "tier": "3-Medium",
        "role": "General instruct, local RAG, chat",
        "speed": "Fast",
        "reasoning": "Good",
        "orch": "Good",
        "review": "Good",
        "tools": True,
        "extra_flags": ["--top-p", "0.9", "--repeat-penalty", "1.05"],
        "starter": False,
        "hf_repo": "bartowski/Meta-Llama-3.1-8B-Instruct-GGUF",
        "hf_revision": "bf5b95e96dac0462e2a09145ec66cae9a3f12067",
        "hf_fallback_repos": [],
        "hf_file": "Meta-Llama-3.1-8B-Instruct-Q4_K_M.gguf",
        "size_gib": 4.58,
        "vram_hint": "~6.4 GiB",
        "starter_blurb": "Reliable 8B workhorse · solid general assistant",
    },
    {
        "id": "qwen3-8b",
        "label": "Qwen3-8B Q4",
        "kind": "gguf",
        "rel_path": "Qwen3-8B-UD-Q4_K_XL/Qwen3-8B-UD-Q4_K_XL.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 8.2,
        "active_b": 8.2,
        "tier": "3-Medium",
        "role": "Refactoring, reasoning, general",
        "speed": "Fast",
        "reasoning": "Very Good",
        "orch": "Good",
        "review": "Good",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "unsloth/Qwen3-8B-GGUF",
        "hf_revision": "a6adef130ffb23ddaf1a62fec9dced968c9bc482",
        "hf_fallback_repos": ["bartowski/Qwen_Qwen3-8B-GGUF"],
        "hf_file": "Qwen3-8B-UD-Q4_K_XL.gguf",
        "size_gib": 4.78,
        "vram_hint": "~6.5 GiB",
        "starter_blurb": "Strong modern 8B · balanced coding & reasoning",
    },
    # --- Tier 4: Mid (9B–16B) ---
    {
        "id": "qwen3.5-9b",
        "label": "Qwen3.5-9B Q4",
        "kind": "gguf",
        "rel_path": "Qwen3.5-9B-UD-Q4_K_XL/Qwen3.5-9B-UD-Q4_K_XL.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 131072,
        "parallel_ctx": 65536,
        "params_b": 9.0,
        "active_b": 9.0,
        "tier": "4-Mid",
        "role": "Strong coding, review, 128K ctx",
        "speed": "Very Fast",
        "reasoning": "Very Good",
        "orch": "Good",
        "review": "Very Good",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0", "--repeat-penalty", "1.0"],
        "starter": False,
        "hf_repo": "unsloth/Qwen3.5-9B-GGUF",
        "hf_revision": "3885219b6810b007914f3a7950a8d1b469d598a5",
        "hf_fallback_repos": [],
        "hf_file": "Qwen3.5-9B-UD-Q4_K_XL.gguf",
        "size_gib": 5.56,
        "vram_hint": "~8.2 GiB VRAM",
        "starter_blurb": "Lightest Qwen3.5 · small download · strong code & reasoning",
    },
    {
        "id": "ornith-1.5-9b",
        "label": "Ornith-1.5-9B Q4",
        "kind": "gguf",
        "rel_path": "Ornith-1.5-9B-Q4_K_M/Ornith-1.5-9B-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 9.0,
        "active_b": 9.0,
        "tier": "4-Mid",
        "role": "General instruct & coding drafts",
        "speed": "Fast",
        "reasoning": "Very Good",
        "orch": "Good",
        "review": "Good",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "ornith-ai/Ornith-1.5-9B-GGUF",
        "hf_revision": "abdd624b12ebf020b767fff532ff44fe552b28c3",
        "hf_fallback_repos": ["ornith-ai/Ornith-1.0-9B-GGUF", "AtomicChat/Ornith-9B-GGUF"],
        "hf_file": "Ornith-1.5-9B-Q4_K_M.gguf",
        "size_gib": 5.38,
        "vram_hint": "~7.2 GiB",
        "starter_blurb": "Ornith 1.5 9B · strong mid-size reasoning & chat",
    },
    {
        "id": "mimo-v2.6-9b",
        "label": "MiMo-V2.6-9B Q4",
        "kind": "gguf",
        "rel_path": "MiMo-V2.6-Distill-Qwen-9B-Q4_K_M/MiMo-V2.6-Distill-Qwen-9B-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 9.0,
        "active_b": 9.0,
        "tier": "4-Mid",
        "role": "Distilled reasoning & coding",
        "speed": "Fast",
        "reasoning": "Very Good",
        "orch": "Good",
        "review": "Good",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "bartowski/MiMo-V2.6-Distill-Qwen-9B-GGUF",
        "hf_revision": "4371da10c84fb26da3592d4cf312d24aa82b7b65",
        "hf_fallback_repos": [],
        "hf_file": "MiMo-V2.6-Distill-Qwen-9B-Q4_K_M.gguf",
        "size_gib": 5.44,
        "vram_hint": "~7.2 GiB",
        "starter_blurb": "MiMo-V2.6 9B Qwen distill · compact reasoning model",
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
        "params_b": 12.0,
        "active_b": 12.0,
        "tier": "4-Mid",
        "role": "Best all-around 12B coordinator",
        "speed": "Fast",
        "reasoning": "Excellent",
        "orch": "Excellent",
        "review": "Very Good",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--top-k", "64", "--min-p", "0.0", "--reasoning-budget", "2048"],
        "starter": True,
        "hf_repo": "unsloth/gemma-4-12B-it-qat-GGUF",
        "hf_revision": "980b060c40a8539ac159e0501a3e0f66a6365af3",
        "hf_fallback_repos": [],
        "hf_file": "gemma-4-12B-it-qat-UD-Q4_K_XL.gguf",
        "size_gib": 6.26,
        "vram_hint": "~8.4 GiB VRAM",
        "starter_blurb": "Recommended starter · 128K ctx · best all-around quality",
    },
    {
        "id": "gemma-3-12b",
        "label": "Gemma-3-12B Q4",
        "kind": "gguf",
        "rel_path": "Gemma-3-12B-UD-Q4_K_XL/gemma-3-12b-it-UD-Q4_K_XL.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 12.2,
        "active_b": 12.2,
        "tier": "4-Mid",
        "role": "Strong general drafting & review",
        "speed": "Fast",
        "reasoning": "Very Good",
        "orch": "No Tools",
        "review": "Very Good",
        "tools": False,
        "extra_flags": ["--top-p", "0.95", "--top-k", "64", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "unsloth/gemma-3-12b-it-GGUF",
        "hf_revision": "d15e4c7dc21dc55d56bf8549db57a71ad8a2a35d",
        "hf_fallback_repos": ["bartowski/google_gemma-3-12b-it-GGUF"],
        "hf_file": "gemma-3-12b-it-UD-Q4_K_XL.gguf",
        "size_gib": 6.92,
        "vram_hint": "~9.2 GiB",
        "starter_blurb": "Gemma 3 12B instruct · proven solid mid-size model",
    },
    {
        "id": "mistral-nemo-12b",
        "label": "Mistral-Nemo-12B Q4",
        "kind": "gguf",
        "rel_path": "Mistral-Nemo-Instruct-2407-Q4_K_M/Mistral-Nemo-Instruct-2407-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 12.2,
        "active_b": 12.2,
        "tier": "4-Mid",
        "role": "Reliable instruction following",
        "speed": "Fast",
        "reasoning": "Good",
        "orch": "Good",
        "review": "Good",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "bartowski/Mistral-Nemo-Instruct-2407-GGUF",
        "hf_revision": "a2dd64a0a76ea1bdb2bb6ab6fa5496b003c7c908",
        "hf_fallback_repos": [],
        "hf_file": "Mistral-Nemo-Instruct-2407-Q4_K_M.gguf",
        "size_gib": 6.96,
        "vram_hint": "~9.3 GiB",
        "starter_blurb": "Mistral Nemo 12B · clean tool-use & long context",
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
        "params_b": 13.9,
        "active_b": 13.9,
        "tier": "4-Mid",
        "role": "Fast orchestration & tool calls",
        "speed": "Fast",
        "reasoning": "Good",
        "orch": "Excellent",
        "review": "Good",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01", "--repeat-penalty", "1.0"],
        "starter": False,
        "hf_repo": "unsloth/Ministral-3-14B-Instruct-2512-GGUF",
        "hf_revision": "9b948841b705cc11285ff274b84ba6c885908b19",
        "hf_fallback_repos": [],
        "hf_file": "Ministral-3-14B-Instruct-2512-UD-Q4_K_XL.gguf",
        "size_gib": 7.79,
        "vram_hint": "~10.4 GiB VRAM",
        "starter_blurb": "Mistral 14B edge model · strong tool-calling",
    },
    {
        "id": "qwen2.5-coder-14b",
        "label": "Qwen2.5-Coder-14B Q4",
        "kind": "gguf",
        "rel_path": "Qwen2.5-Coder-14B-Instruct-Q4_K_M/Qwen2.5-Coder-14B-Instruct-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 14.8,
        "active_b": 14.8,
        "tier": "4-Mid",
        "role": "Dedicated coding & refactoring",
        "speed": "Fast",
        "reasoning": "Very Good",
        "orch": "Good",
        "review": "Very Good",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "bartowski/Qwen2.5-Coder-14B-Instruct-GGUF",
        "hf_revision": "5b379ec4bf71bafecb5f9081ad28b19939128988",
        "hf_fallback_repos": [],
        "hf_file": "Qwen2.5-Coder-14B-Instruct-Q4_K_M.gguf",
        "size_gib": 8.37,
        "vram_hint": "~10.9 GiB",
        "starter_blurb": "Classic 14B coding specialist · great on 12 GB GPUs",
    },
    {
        "id": "qwen3-14b",
        "label": "Qwen3-14B Q4",
        "kind": "gguf",
        "rel_path": "Qwen3-14B-UD-Q4_K_XL/Qwen3-14B-UD-Q4_K_XL.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 14.8,
        "active_b": 14.8,
        "tier": "4-Mid",
        "role": "All-around coding, planning, review",
        "speed": "Fast",
        "reasoning": "Excellent",
        "orch": "Very Good",
        "review": "Very Good",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "unsloth/Qwen3-14B-GGUF",
        "hf_revision": "a04a82c4739b3ef5fa6da7d10261db2c67dd1985",
        "hf_fallback_repos": ["bartowski/Qwen_Qwen3-14B-GGUF"],
        "hf_file": "Qwen3-14B-UD-Q4_K_XL.gguf",
        "size_gib": 8.53,
        "vram_hint": "~10.9 GiB",
        "starter_blurb": "Strong dense 14B · top fit on 12 GB VRAM GPUs",
    },
    {
        "id": "phi-4-14b",
        "label": "Phi-4 (14B) Q4",
        "kind": "gguf",
        "rel_path": "phi-4-Q4_K_M/phi-4-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 32768,
        "parallel_ctx": 16384,
        "params_b": 14.7,
        "active_b": 14.7,
        "tier": "4-Mid",
        "role": "STEM reasoning & concise answers",
        "speed": "Fast",
        "reasoning": "Excellent",
        "orch": "No Tools",
        "review": "Very Good",
        "tools": False,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "unsloth/phi-4-GGUF",
        "hf_revision": "5110b7771e8166d5530e73346a15aea096a8cb99",
        "hf_fallback_repos": ["bartowski/phi-4-GGUF"],
        "hf_file": "phi-4-Q4_K_M.gguf",
        "size_gib": 8.28,
        "vram_hint": "~11.0 GiB",
        "starter_blurb": "Microsoft Phi-4 14B · strong math & reasoning quality",
    },
    {
        "id": "deepseek-r1-qwen-14b",
        "label": "DeepSeek-R1-Qwen-14B Q4",
        "kind": "gguf",
        "rel_path": "DeepSeek-R1-Distill-Qwen-14B-Q4_K_M/DeepSeek-R1-Distill-Qwen-14B-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 14.8,
        "active_b": 14.8,
        "tier": "4-Mid",
        "role": "Deep reasoning & complex debugging",
        "speed": "Fast",
        "reasoning": "Excellent",
        "orch": "No Tools",
        "review": "Very Good",
        "tools": False,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "unsloth/DeepSeek-R1-Distill-Qwen-14B-GGUF",
        "hf_revision": "7b05b58b41f623e66fc74cd27b35475267b2f3e3",
        "hf_fallback_repos": ["bartowski/DeepSeek-R1-Distill-Qwen-14B-GGUF"],
        "hf_file": "DeepSeek-R1-Distill-Qwen-14B-Q4_K_M.gguf",
        "size_gib": 8.37,
        "vram_hint": "~10.9 GiB",
        "starter_blurb": "R1 14B reasoning distill · sharp debugging & logic",
    },
    {
        "id": "deepseek-coder-v2-lite",
        "label": "DeepSeek-Coder-V2-Lite",
        "kind": "gguf",
        "rel_path": "DeepSeek-Coder-V2-Lite-Instruct-Q4_K_M/DeepSeek-Coder-V2-Lite-Instruct-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 15.7,
        "active_b": 2.4,
        "tier": "4-Mid",
        "role": "Fast MoE coder (2.4B active)",
        "speed": "Very Fast",
        "reasoning": "Good",
        "orch": "No Tools",
        "review": "Good",
        "tools": False,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "bartowski/DeepSeek-Coder-V2-Lite-Instruct-GGUF",
        "hf_revision": "8f248fa2072348f77a8bc37754e470de1f61866e",
        "hf_fallback_repos": [],
        "hf_file": "DeepSeek-Coder-V2-Lite-Instruct-Q4_K_M.gguf",
        "size_gib": 9.65,
        "vram_hint": "~12.0 GiB",
        "starter_blurb": "MoE 16B (2.4B active) · very fast decode when loaded",
    },
    # --- Tier 5: Large (20B–35B) ---
    {
        "id": "gpt-oss-20b",
        "label": "gpt-oss-20b (MXFP4)",
        "kind": "gguf",
        "rel_path": "gpt-oss-20b-MXFP4/gpt-oss-20b-MXFP4.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 21.0,
        "active_b": 3.6,
        "tier": "5-Large",
        "role": "Fast MoE reasoning & coding",
        "speed": "Fast",
        "reasoning": "Excellent",
        "orch": "Very Good",
        "review": "Very Good",
        "tools": True,
        "extra_flags": ["--top-p", "1.0", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "ggml-org/gpt-oss-20b-GGUF",
        "hf_revision": "41e8a94d15d62070b36cf4553a0250717ecf46b8",
        "hf_fallback_repos": ["bartowski/openai_gpt-oss-20b-GGUF"],
        "hf_file": "gpt-oss-20b-MXFP4.gguf",
        "quant_prefs": ["MXFP4", "Q4_K_M", "UD-Q4_K_XL"],
        "size_gib": 11.28,
        "vram_hint": "~13.5 GiB",
        "starter_blurb": "OpenAI open-weight 21B MoE (3.6B active) · native MXFP4",
    },
    {
        "id": "codestral-22b",
        "label": "Codestral-22B Q4",
        "kind": "gguf",
        "rel_path": "Codestral-22B-v0.1-Q4_K_M/Codestral-22B-v0.1-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 32768,
        "parallel_ctx": 16384,
        "params_b": 22.2,
        "active_b": 22.2,
        "tier": "5-Large",
        "role": "Dedicated code generation & edits",
        "speed": "Medium",
        "reasoning": "Very Good",
        "orch": "Good",
        "review": "Very Good",
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "bartowski/Codestral-22B-v0.1-GGUF",
        "hf_revision": "0e6abe14d6aeaf2c99d5dc9973205e8e38692d90",
        "hf_fallback_repos": [],
        "hf_file": "Codestral-22B-v0.1-Q4_K_M.gguf",
        "size_gib": 12.42,
        "vram_hint": "~15.5 GiB",
        "starter_blurb": "Mistral Codestral 22B · strong multi-language coding",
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
        "params_b": 24.0,
        "active_b": 24.0,
        "tier": "5-Large",
        "role": "Code review & agentic engineering",
        "speed": "Medium",
        "reasoning": "Very Good",
        "orch": "Good",
        "review": "Excellent",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01", "--repeat-penalty", "1.0"],
        "starter": False,
        "hf_repo": "unsloth/Devstral-Small-2-24B-Instruct-2512-GGUF",
        "hf_revision": "6e458b8add42681bfd023de5eab93637694aaf82",
        "hf_fallback_repos": ["bartowski/mistralai_Devstral-Small-2-24B-Instruct-2512-GGUF"],
        "hf_file": "Devstral-Small-2-24B-Instruct-2512-UD-IQ3_XXS.gguf",
        "quant_prefs": ["UD-IQ3_XXS", "IQ3_XXS", "Q4_K_M"],
        "size_gib": 8.76,
        "vram_hint": "~10.6 GiB VRAM",
        "starter_blurb": "Agentic coding specialist · compressed IQ3 fits 12 GB GPUs",
    },
    {
        "id": "mistral-small-3.1-24b",
        "label": "Mistral-Small-3.1-24B Q4",
        "kind": "gguf",
        "rel_path": "Mistral-Small-3.1-24B-Instruct-2503-Q4_K_M/mistralai_Mistral-Small-3.1-24B-Instruct-2503-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 24.0,
        "active_b": 24.0,
        "tier": "5-Large",
        "role": "General instruct, synthesis, review",
        "speed": "Slow",
        "reasoning": "Very Good",
        "orch": "Very Good",
        "review": "Very Good",
        "tools": False,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "bartowski/mistralai_Mistral-Small-3.1-24B-Instruct-2503-GGUF",
        "hf_revision": "f73dfd9e812922fb503a993e3fa5671424f486d3",
        "hf_fallback_repos": [],
        "hf_file": "mistralai_Mistral-Small-3.1-24B-Instruct-2503-Q4_K_M.gguf",
        "size_gib": 13.35,
        "vram_hint": "~16.5 GiB",
        "starter_blurb": "Dense 24B workhorse · best on 16–24 GB GPUs",
    },
    {
        "id": "gemma-4-26b-a4b",
        "label": "Gemma-4-26B-A4B QAT Q4",
        "kind": "gguf",
        "rel_path": "Gemma-4-26B-A4B-QAT-UD-Q4_K_XL/gemma-4-26B-A4B-it-qat-UD-Q4_K_XL.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 26.0,
        "active_b": 4.0,
        "tier": "5-Large",
        "role": "Fast MoE powerhouse (4B active)",
        "speed": "Fast",
        "reasoning": "Excellent",
        "orch": "Excellent",
        "review": "Very Good",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--top-k", "64", "--min-p", "0.0", "--reasoning-budget", "2048"],
        "starter": True,
        "hf_repo": "unsloth/gemma-4-26B-A4B-it-qat-GGUF",
        "hf_revision": "7b92b5b28818151e8669af2e45e88d6086f490dd",
        "hf_fallback_repos": ["unsloth/gemma-4-26B-A4B-it-GGUF"],
        "hf_file": "gemma-4-26B-A4B-it-qat-UD-Q4_K_XL.gguf",
        "size_gib": 13.27,
        "vram_hint": "~18 GiB (or GPU+RAM)",
        "starter_blurb": "Gemma 4 MoE (4B active) · very fast per-token decode",
    },
    {
        "id": "inkling-2-mini",
        "label": "Inkling-2-Mini (26B-A5B)",
        "kind": "gguf",
        "rel_path": "Inkling-2-Mini-UD-Q4_K_XL/Inkling-2-Mini-UD-Q4_K_XL.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 26.0,
        "active_b": 5.0,
        "tier": "5-Large",
        "role": "Reasoning & coding MoE (5B active)",
        "speed": "Fast",
        "reasoning": "Excellent",
        "orch": "Very Good",
        "review": "Very Good",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "unsloth/Inkling-2-Mini-GGUF",
        "hf_revision": "8078d149286eec7193795413b9e0643da6d11fa1",
        "hf_fallback_repos": ["ggml-org/Inkling-2-Mini-GGUF"],
        "hf_file": "Inkling-2-Mini-UD-Q4_K_XL.gguf",
        "size_gib": 16.42,
        "vram_hint": "~18 GiB (or GPU+RAM)",
        "starter_blurb": "26B MoE (5B active) · strong reasoning & fast generation",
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
        "params_b": 27.0,
        "active_b": 27.0,
        "tier": "5-Large",
        "role": "Heavy coding & review (compact IQ3)",
        "speed": "Medium",
        "reasoning": "Very Good",
        "orch": "Good",
        "review": "Very Good",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0", "--repeat-penalty", "1.0"],
        "starter": False,
        "hf_repo": "unsloth/Qwen3.8-27B-GGUF",
        "hf_revision": "4af51b3542f775b0a8e4b310bfb3f17e01c306c9",
        "hf_fallback_repos": ["bartowski/Qwen3.8-27B-GGUF", "ggml-org/Qwen3.8-27B-GGUF"],
        "hf_file": "Qwen3.8-27B-UD-IQ3_XXS.gguf",
        "quant_prefs": ["UD-IQ3_XXS", "IQ3_XXS", "Q3_K_S"],
        "size_gib": 10.18,
        "vram_hint": "~10.6 GiB VRAM",
        "starter_blurb": "27B squeezed into 12 GB VRAM via dynamic IQ3_XXS",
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
        "params_b": 27.0,
        "active_b": 27.0,
        "tier": "5-Large",
        "role": "Flagship dense quality & review",
        "speed": "Slow",
        "reasoning": "Excellent",
        "orch": "Very Good",
        "review": "Excellent",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0", "--repeat-penalty", "1.0"],
        "starter": False,
        "hf_repo": "unsloth/Qwen3.8-27B-GGUF",
        "hf_revision": "4af51b3542f775b0a8e4b310bfb3f17e01c306c9",
        "hf_fallback_repos": ["bartowski/Qwen3.8-27B-GGUF", "ggml-org/Qwen3.8-27B-GGUF"],
        "hf_file": "Qwen3.8-27B-UD-Q4_K_M.gguf",
        "quant_prefs": ["UD-Q4_K_M", "Q4_K_M", "UD-Q4_K_XL"],
        "size_gib": 15.43,
        "vram_hint": "~10.6 GiB VRAM + RAM",
        "starter_blurb": "High-quality 27B Q4 · best on 20–24 GB VRAM or combined",
    },
    {
        "id": "qwen3-coder-30b-a3b",
        "label": "Qwen3-Coder-30B-A3B Q4",
        "kind": "gguf",
        "rel_path": "Qwen3-Coder-30B-A3B-Instruct-UD-Q4_K_XL/Qwen3-Coder-30B-A3B-Instruct-UD-Q4_K_XL.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 30.5,
        "active_b": 3.3,
        "tier": "5-Large",
        "role": "Fast MoE coder (3.3B active)",
        "speed": "Fast",
        "reasoning": "Excellent",
        "orch": "Very Good",
        "review": "Excellent",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF",
        "hf_revision": "b17cb02dd882d5b6ab62fc777ad2995f19668350",
        "hf_fallback_repos": [],
        "hf_file": "Qwen3-Coder-30B-A3B-Instruct-UD-Q4_K_XL.gguf",
        "size_gib": 16.45,
        "vram_hint": "~20 GiB (or GPU+RAM)",
        "starter_blurb": "30B coding MoE (3.3B active) · flagship local coder",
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
        "params_b": 30.0,
        "active_b": 30.0,
        "tier": "5-Large",
        "role": "Deep reasoning, planning, review",
        "speed": "Slow",
        "reasoning": "Excellent",
        "orch": "Very Good",
        "review": "Excellent",
        "tools": True,
        "extra_flags": ["--reasoning-effort", "high"],
        "starter": False,
        "hf_repo": "meta-models/Muse-Glimmer-1.5-30B-GGUF",
        "hf_revision": "916bf4e6737f6e99751310a7d4c569f21da516aa",
        "hf_fallback_repos": ["unsloth/Muse-Glimmer-30B-GGUF"],
        "hf_file": "Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf",
        "size_gib": 14.61,
        "vram_hint": "~10.5 GiB VRAM + RAM",
        "starter_blurb": "Muse Glimmer 30B · strong coordinator & reviewer",
    },
    {
        "id": "gemma-4-31b",
        "label": "Gemma-4-31B Q4",
        "kind": "gguf",
        "rel_path": "Gemma-4-31B-UD-Q4_K_XL/gemma-4-31B-it-UD-Q4_K_XL.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 31.0,
        "active_b": 31.0,
        "tier": "5-Large",
        "role": "Heavyweight general & review",
        "speed": "Slow",
        "reasoning": "Excellent",
        "orch": "Excellent",
        "review": "Excellent",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--top-k", "64", "--min-p", "0.0", "--reasoning-budget", "2048"],
        "starter": False,
        "hf_repo": "unsloth/gemma-4-31B-it-GGUF",
        "hf_revision": "c1ac76e99d5513b141e8adde7288b85c3f9c32ec",
        "hf_fallback_repos": ["bartowski/google_gemma-4-31B-it-GGUF"],
        "hf_file": "gemma-4-31B-it-UD-Q4_K_XL.gguf",
        "size_gib": 17.53,
        "vram_hint": "~21 GiB (or GPU+RAM)",
        "starter_blurb": "Gemma 4 31B dense · max quality for 24 GB+ GPUs",
    },
    {
        "id": "deepseek-r1-qwen-32b",
        "label": "DeepSeek-R1-Qwen-32B Q4",
        "kind": "gguf",
        "rel_path": "DeepSeek-R1-Distill-Qwen-32B-Q4_K_M/DeepSeek-R1-Distill-Qwen-32B-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 32.8,
        "active_b": 32.8,
        "tier": "5-Large",
        "role": "Heavy one-off deep reasoning (hybrid)",
        "speed": "Slow",
        "reasoning": "Excellent",
        "orch": "No Tools",
        "review": "Excellent",
        "tools": False,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "unsloth/DeepSeek-R1-Distill-Qwen-32B-GGUF",
        "hf_revision": "1938d05cc893a60f37be1dc16e7465038f4fca63",
        "hf_fallback_repos": ["bartowski/DeepSeek-R1-Distill-Qwen-32B-GGUF"],
        "hf_file": "DeepSeek-R1-Distill-Qwen-32B-Q4_K_M.gguf",
        "size_gib": 18.49,
        "vram_hint": "~22 GiB (or GPU+RAM)",
        "starter_blurb": "Heavyweight 32B R1 distill · hybrid GPU+RAM for tough reasoning",
    },
    {
        "id": "qwen4-35b",
        "label": "Qwen4-35B-A3B Q4_K_M",
        "kind": "launcher",
        "rel_path": "Qwen4-35B-A3B-Q4_K_M/Qwen4-35B-A3B-Q4_K_M.gguf",
        "single_launcher": "~/.local/bin/qwen-server",
        "parallel_launcher": "~/.local/bin/qwen-parallel",
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 35.0,
        "active_b": 3.0,
        "tier": "5-Large",
        "role": "Flagship MoE team lead (3B active)",
        "speed": "Medium",
        "reasoning": "Excellent",
        "orch": "Excellent",
        "review": "Very Good",
        "tools": True,
        "extra_flags": [],
        "starter": False,
        "hf_repo": "bartowski/Qwen4-35B-A3B-GGUF",
        "hf_revision": "beca70cfdea28322e3ed11e224848936fb0ccfc6",
        "hf_fallback_repos": [],
        "hf_file": "Qwen4-35B-A3B-Q4_K_M.gguf",
        "size_gib": 34.75,
        "vram_hint": "~37 GiB (or GPU+RAM)",
        "starter_blurb": "Qwen4 35B MoE (3B active) · Harness default workstation model",
    },
    {
        "id": "qwen3.5-35b-a3b",
        "label": "Qwen3.5-35B-A3B Q4",
        "kind": "gguf",
        "rel_path": "Qwen3.5-35B-A3B-UD-Q4_K_XL/Qwen3.5-35B-A3B-UD-Q4_K_XL.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 131072,
        "parallel_ctx": 65536,
        "params_b": 34.7,
        "active_b": 3.0,
        "tier": "5-Large",
        "role": "Fast MoE general & coding (3B active)",
        "speed": "Fast",
        "reasoning": "Excellent",
        "orch": "Excellent",
        "review": "Very Good",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0", "--repeat-penalty", "1.0"],
        "starter": False,
        "hf_repo": "unsloth/Qwen3.5-35B-A3B-GGUF",
        "hf_revision": "bc014a17be43adabd7066b7a86075ff935c6a4e2",
        "hf_fallback_repos": [],
        "hf_file": "Qwen3.5-35B-A3B-UD-Q4_K_XL.gguf",
        "size_gib": 20.71,
        "vram_hint": "~24 GiB (or GPU+RAM)",
        "starter_blurb": "Qwen3.5 35B MoE (3B active) · 128K ctx · fast workstation decode",
    },
    # --- Tier 6: XL (36B+) ---
    {
        "id": "nemotron-super-49b",
        "label": "Nemotron-Super-49B Q4",
        "kind": "gguf",
        "rel_path": "Llama-3_3-Nemotron-Super-49B-v1-Q4_K_M/Llama-3_3-Nemotron-Super-49B-v1-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 49.9,
        "active_b": 49.9,
        "tier": "6-XL",
        "role": "NVIDIA 49B reasoning & analysis",
        "speed": "Slow",
        "reasoning": "Excellent",
        "orch": "No Tools",
        "review": "Excellent",
        "tools": False,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "unsloth/Llama-3_3-Nemotron-Super-49B-v1-GGUF",
        "hf_revision": "6c679d12e88815cf6c66cf627b46ea66acfdeb4d",
        "hf_fallback_repos": [],
        "hf_file": "Llama-3_3-Nemotron-Super-49B-v1-Q4_K_M.gguf",
        "size_gib": 28.14,
        "vram_hint": "~32 GiB (or GPU+RAM)",
        "starter_blurb": "NVIDIA Nemotron Super 49B · strong reasoning on 32–48 GB systems",
    },
    {
        "id": "llama-3.3-70b",
        "label": "Llama-3.3-70B Instruct Q4",
        "kind": "gguf",
        "rel_path": "Llama-3.3-70B-Instruct-Q4_K_M/Llama-3.3-70B-Instruct-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 70.6,
        "active_b": 70.6,
        "tier": "6-XL",
        "role": "Flagship dense 70B general & tools",
        "speed": "Slow",
        "reasoning": "Excellent",
        "orch": "Excellent",
        "review": "Excellent",
        "tools": True,
        "extra_flags": ["--top-p", "0.9", "--repeat-penalty", "1.05"],
        "starter": False,
        "hf_repo": "unsloth/Llama-3.3-70B-Instruct-GGUF",
        "hf_revision": "8f14c5c5d06fca109ff16f94496147a8479711de",
        "hf_fallback_repos": ["bartowski/Llama-3.3-70B-Instruct-GGUF"],
        "hf_file": "Llama-3.3-70B-Instruct-Q4_K_M.gguf",
        "size_gib": 39.60,
        "vram_hint": "~44 GiB (or GPU+RAM)",
        "starter_blurb": "Meta Llama 3.3 70B Instruct · mainstream dense flagship",
    },
    {
        "id": "deepseek-r1-llama-70b",
        "label": "DeepSeek-R1-Llama-70B Q4",
        "kind": "gguf",
        "rel_path": "DeepSeek-R1-Distill-Llama-70B-Q4_K_M/DeepSeek-R1-Distill-Llama-70B-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 70.6,
        "active_b": 70.6,
        "tier": "6-XL",
        "role": "Heavyweight 70B deep reasoning",
        "speed": "Slow",
        "reasoning": "Excellent",
        "orch": "No Tools",
        "review": "Excellent",
        "tools": False,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "unsloth/DeepSeek-R1-Distill-Llama-70B-GGUF",
        "hf_revision": "732dd974083ea5877d7b6d788b36fe7c2e5eab36",
        "hf_fallback_repos": ["bartowski/DeepSeek-R1-Distill-Llama-70B-GGUF"],
        "hf_file": "DeepSeek-R1-Distill-Llama-70B-Q4_K_M.gguf",
        "size_gib": 39.60,
        "vram_hint": "~44 GiB (or GPU+RAM)",
        "starter_blurb": "DeepSeek-R1 70B distill · top-tier offline reasoning & debugging",
    },
    {
        "id": "qwen2.5-72b",
        "label": "Qwen2.5-72B Instruct Q4",
        "kind": "gguf",
        "rel_path": "Qwen2.5-72B-Instruct-Q4_K_M/Qwen2.5-72B-Instruct-Q4_K_M.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 32768,
        "parallel_ctx": 16384,
        "params_b": 72.7,
        "active_b": 72.7,
        "tier": "6-XL",
        "role": "Dense 72B coding, review & synthesis",
        "speed": "Slow",
        "reasoning": "Excellent",
        "orch": "Excellent",
        "review": "Excellent",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "bartowski/Qwen2.5-72B-Instruct-GGUF",
        "hf_revision": "d43fd973131bce821f41e2df3c78c6fe15c5627a",
        "hf_fallback_repos": [],
        "hf_file": "Qwen2.5-72B-Instruct-Q4_K_M.gguf",
        "size_gib": 44.16,
        "vram_hint": "~48 GiB (or GPU+RAM)",
        "starter_blurb": "Alibaba Qwen2.5 72B Instruct · proven dense all-rounder",
    },
    {
        "id": "qwen3-coder-next-80b",
        "label": "Qwen3-Coder-Next (80B-A3B) Q4",
        "kind": "gguf",
        "rel_path": "Qwen3-Coder-Next-UD-Q4_K_XL/Qwen3-Coder-Next-UD-Q4_K_XL.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 131072,
        "parallel_ctx": 65536,
        "params_b": 79.7,
        "active_b": 3.0,
        "tier": "6-XL",
        "role": "Flagship 80B MoE coder (3B active)",
        "speed": "Fast",
        "reasoning": "Excellent",
        "orch": "Excellent",
        "review": "Excellent",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0", "--repeat-penalty", "1.0"],
        "starter": False,
        "hf_repo": "unsloth/Qwen3-Coder-Next-GGUF",
        "hf_revision": "ce09c67b53bc8739eef83fe67b2f5d293c270632",
        "hf_fallback_repos": [],
        "hf_file": "Qwen3-Coder-Next-UD-Q4_K_XL.gguf",
        "size_gib": 46.20,
        "vram_hint": "~50 GiB (or GPU+RAM)",
        "starter_blurb": "Qwen3-Coder-Next 80B MoE (3B active) · fast flagship local coder",
    },
    # --- Tier 7: Frontier (120B+) ---
    {
        "id": "gpt-oss-120b",
        "label": "gpt-oss-120b Q4",
        "kind": "gguf",
        "rel_path": "gpt-oss-120b-UD-Q4_K_XL/gpt-oss-120b-UD-Q4_K_XL-00001-of-00002.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 131072,
        "parallel_ctx": 65536,
        "params_b": 116.8,
        "active_b": 5.1,
        "tier": "7-Frontier",
        "role": "Fast 120B MoE reasoning & coding (5.1B active)",
        "speed": "Fast",
        "reasoning": "Excellent",
        "orch": "Excellent",
        "review": "Excellent",
        "tools": True,
        "extra_flags": ["--top-p", "1.0", "--top-k", "0"],
        "starter": False,
        "hf_repo": "unsloth/gpt-oss-120b-GGUF",
        "hf_revision": "ff1a82da6ad466e32284fa3d2b86694db3204789",
        "hf_fallback_repos": [],
        "hf_file": "UD-Q4_K_XL/gpt-oss-120b-UD-Q4_K_XL-00001-of-00002.gguf",
        "hf_files": [
            "UD-Q4_K_XL/gpt-oss-120b-UD-Q4_K_XL-00001-of-00002.gguf",
            "UD-Q4_K_XL/gpt-oss-120b-UD-Q4_K_XL-00002-of-00002.gguf",
        ],
        "size_gib": 58.69,
        "vram_hint": "~64 GiB (or GPU+RAM)",
        "starter_blurb": "OpenAI gpt-oss-120b MoE (5.1B active) · fast workstation frontier model",
    },
    {
        "id": "qwen3.5-122b-a10b",
        "label": "Qwen3.5-122B-A10B Q4",
        "kind": "gguf",
        "rel_path": "Qwen3.5-122B-A10B-UD-Q4_K_XL/Qwen3.5-122B-A10B-UD-Q4_K_XL-00001-of-00003.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 131072,
        "parallel_ctx": 65536,
        "params_b": 122.0,
        "active_b": 10.0,
        "tier": "7-Frontier",
        "role": "122B MoE coding, reasoning & planning (10B active)",
        "speed": "Fast",
        "reasoning": "Excellent",
        "orch": "Excellent",
        "review": "Excellent",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0", "--repeat-penalty", "1.0"],
        "starter": False,
        "hf_repo": "unsloth/Qwen3.5-122B-A10B-GGUF",
        "hf_revision": "51eab4d59d53f573fb9206cb3ce613f1d0aa392b",
        "hf_fallback_repos": [],
        "hf_file": "UD-Q4_K_XL/Qwen3.5-122B-A10B-UD-Q4_K_XL-00001-of-00003.gguf",
        "hf_files": [
            "UD-Q4_K_XL/Qwen3.5-122B-A10B-UD-Q4_K_XL-00001-of-00003.gguf",
            "UD-Q4_K_XL/Qwen3.5-122B-A10B-UD-Q4_K_XL-00002-of-00003.gguf",
            "UD-Q4_K_XL/Qwen3.5-122B-A10B-UD-Q4_K_XL-00003-of-00003.gguf",
        ],
        "size_gib": 71.74,
        "vram_hint": "~80 GiB (or GPU+RAM)",
        "starter_blurb": "Qwen3.5 122B MoE (10B active) · 128K ctx · strong all-round workstation lead",
    },
    {
        "id": "mistral-large-123b",
        "label": "Mistral-Large-2411 (123B) Q4",
        "kind": "gguf",
        "rel_path": "Mistral-Large-Instruct-2411-Q4_K_M/Mistral-Large-Instruct-2411-Q4_K_M-00001-of-00002.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 122.6,
        "active_b": 122.6,
        "tier": "7-Frontier",
        "role": "Dense 123B instruction following & synthesis",
        "speed": "Slow",
        "reasoning": "Excellent",
        "orch": "Excellent",
        "review": "Excellent",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "bartowski/Mistral-Large-Instruct-2411-GGUF",
        "hf_revision": "cc2729f0da879f162f8d2a7e74c7324bab6e51b7",
        "hf_fallback_repos": [],
        "hf_file": "Mistral-Large-Instruct-2411-Q4_K_M/Mistral-Large-Instruct-2411-Q4_K_M-00001-of-00002.gguf",
        "hf_files": [
            "Mistral-Large-Instruct-2411-Q4_K_M/Mistral-Large-Instruct-2411-Q4_K_M-00001-of-00002.gguf",
            "Mistral-Large-Instruct-2411-Q4_K_M/Mistral-Large-Instruct-2411-Q4_K_M-00002-of-00002.gguf",
        ],
        "size_gib": 68.19,
        "vram_hint": "~76 GiB (or GPU+RAM)",
        "starter_blurb": "Mistral Large 2411 (123B dense) · thorough code review & long-form writing",
    },
    {
        "id": "minimax-m2.5",
        "label": "MiniMax-M2.5 (230B) Q4",
        "kind": "gguf",
        "rel_path": "MiniMax-M2.5-UD-Q4_K_XL/MiniMax-M2.5-UD-Q4_K_XL-00001-of-00004.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 131072,
        "parallel_ctx": 65536,
        "params_b": 229.0,
        "active_b": 10.0,
        "tier": "7-Frontier",
        "role": "230B MoE agentic coding & tool use (10B active)",
        "speed": "Fast",
        "reasoning": "Excellent",
        "orch": "Excellent",
        "review": "Excellent",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "unsloth/MiniMax-M2.5-GGUF",
        "hf_revision": "7c50dca0e5592483ad308ecffc876aecac725660",
        "hf_fallback_repos": [],
        "hf_file": "UD-Q4_K_XL/MiniMax-M2.5-UD-Q4_K_XL-00001-of-00004.gguf",
        "hf_files": [
            "UD-Q4_K_XL/MiniMax-M2.5-UD-Q4_K_XL-00001-of-00004.gguf",
            "UD-Q4_K_XL/MiniMax-M2.5-UD-Q4_K_XL-00002-of-00004.gguf",
            "UD-Q4_K_XL/MiniMax-M2.5-UD-Q4_K_XL-00003-of-00004.gguf",
            "UD-Q4_K_XL/MiniMax-M2.5-UD-Q4_K_XL-00004-of-00004.gguf",
        ],
        "size_gib": 122.30,
        "vram_hint": "~136 GiB (or GPU+RAM)",
        "starter_blurb": "MiniMax M2.5 (230B MoE, 10B active) · fast frontier coding & orchestration",
    },
    {
        "id": "qwen3-235b-a22b",
        "label": "Qwen3-235B-A22B Q4",
        "kind": "gguf",
        "rel_path": "Qwen3-235B-A22B-Instruct-2507-UD-Q4_K_XL/Qwen3-235B-A22B-Instruct-2507-UD-Q4_K_XL-00001-of-00003.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 131072,
        "parallel_ctx": 65536,
        "params_b": 235.1,
        "active_b": 22.0,
        "tier": "7-Frontier",
        "role": "Flagship 235B MoE general & reasoning (22B active)",
        "speed": "Medium",
        "reasoning": "Excellent",
        "orch": "Excellent",
        "review": "Excellent",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0", "--repeat-penalty", "1.0"],
        "starter": False,
        "hf_repo": "unsloth/Qwen3-235B-A22B-Instruct-2507-GGUF",
        "hf_revision": "437d6915c5c512869e4cf8b16b840bbe3fb172bc",
        "hf_fallback_repos": [],
        "hf_file": "UD-Q4_K_XL/Qwen3-235B-A22B-Instruct-2507-UD-Q4_K_XL-00001-of-00003.gguf",
        "hf_files": [
            "UD-Q4_K_XL/Qwen3-235B-A22B-Instruct-2507-UD-Q4_K_XL-00001-of-00003.gguf",
            "UD-Q4_K_XL/Qwen3-235B-A22B-Instruct-2507-UD-Q4_K_XL-00002-of-00003.gguf",
            "UD-Q4_K_XL/Qwen3-235B-A22B-Instruct-2507-UD-Q4_K_XL-00003-of-00003.gguf",
        ],
        "size_gib": 125.11,
        "vram_hint": "~140 GiB (or GPU+RAM)",
        "starter_blurb": "Qwen3 235B MoE (22B active) · flagship local reasoning, planning & coding",
    },
    {
        "id": "qwen3-coder-480b",
        "label": "Qwen3-Coder-480B-A35B Q4",
        "kind": "gguf",
        "rel_path": "Qwen3-Coder-480B-A35B-Instruct-UD-Q4_K_XL/Qwen3-Coder-480B-A35B-Instruct-UD-Q4_K_XL-00001-of-00006.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 131072,
        "parallel_ctx": 65536,
        "params_b": 480.0,
        "active_b": 35.0,
        "tier": "7-Frontier",
        "role": "Frontier 480B MoE software engineering (35B active)",
        "speed": "Slow",
        "reasoning": "Excellent",
        "orch": "Excellent",
        "review": "Excellent",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0", "--repeat-penalty", "1.0"],
        "starter": False,
        "hf_repo": "unsloth/Qwen3-Coder-480B-A35B-Instruct-GGUF",
        "hf_revision": "b86deeefd82f1a3374c5536dfc1dd0ce27ac092d",
        "hf_fallback_repos": [],
        "hf_file": "UD-Q4_K_XL/Qwen3-Coder-480B-A35B-Instruct-UD-Q4_K_XL-00001-of-00006.gguf",
        "hf_files": [
            "UD-Q4_K_XL/Qwen3-Coder-480B-A35B-Instruct-UD-Q4_K_XL-00001-of-00006.gguf",
            "UD-Q4_K_XL/Qwen3-Coder-480B-A35B-Instruct-UD-Q4_K_XL-00002-of-00006.gguf",
            "UD-Q4_K_XL/Qwen3-Coder-480B-A35B-Instruct-UD-Q4_K_XL-00003-of-00006.gguf",
            "UD-Q4_K_XL/Qwen3-Coder-480B-A35B-Instruct-UD-Q4_K_XL-00004-of-00006.gguf",
            "UD-Q4_K_XL/Qwen3-Coder-480B-A35B-Instruct-UD-Q4_K_XL-00005-of-00006.gguf",
            "UD-Q4_K_XL/Qwen3-Coder-480B-A35B-Instruct-UD-Q4_K_XL-00006-of-00006.gguf",
        ],
        "size_gib": 256.63,
        "vram_hint": "~280 GiB (server / Mac Studio Ultra)",
        "starter_blurb": "Qwen3-Coder 480B MoE (35B active) · frontier agentic coding powerhouse",
    },
    {
        "id": "deepseek-r1-0528-671b",
        "label": "DeepSeek-R1-0528 (671B) Q4",
        "kind": "gguf",
        "rel_path": "DeepSeek-R1-0528-UD-Q4_K_XL/DeepSeek-R1-0528-UD-Q4_K_XL-00001-of-00008.gguf",
        "single_launcher": None,
        "parallel_launcher": None,
        "single_ctx": 65536,
        "parallel_ctx": 32768,
        "params_b": 671.0,
        "active_b": 37.0,
        "tier": "7-Frontier",
        "role": "Full 671B MoE deep reasoning flagship (37B active)",
        "speed": "Slow",
        "reasoning": "Excellent",
        "orch": "Excellent",
        "review": "Excellent",
        "tools": True,
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "unsloth/DeepSeek-R1-0528-GGUF",
        "hf_revision": "72f5d5bd7f0821bc0be039b094cc1501bdbf232a",
        "hf_fallback_repos": [],
        "hf_file": "UD-Q4_K_XL/DeepSeek-R1-0528-UD-Q4_K_XL-00001-of-00008.gguf",
        "hf_files": [
            "UD-Q4_K_XL/DeepSeek-R1-0528-UD-Q4_K_XL-00001-of-00008.gguf",
            "UD-Q4_K_XL/DeepSeek-R1-0528-UD-Q4_K_XL-00002-of-00008.gguf",
            "UD-Q4_K_XL/DeepSeek-R1-0528-UD-Q4_K_XL-00003-of-00008.gguf",
            "UD-Q4_K_XL/DeepSeek-R1-0528-UD-Q4_K_XL-00004-of-00008.gguf",
            "UD-Q4_K_XL/DeepSeek-R1-0528-UD-Q4_K_XL-00005-of-00008.gguf",
            "UD-Q4_K_XL/DeepSeek-R1-0528-UD-Q4_K_XL-00006-of-00008.gguf",
            "UD-Q4_K_XL/DeepSeek-R1-0528-UD-Q4_K_XL-00007-of-00008.gguf",
            "UD-Q4_K_XL/DeepSeek-R1-0528-UD-Q4_K_XL-00008-of-00008.gguf",
        ],
        "size_gib": 357.62,
        "vram_hint": "~384 GiB (server / multi-GPU)",
        "starter_blurb": "Full DeepSeek-R1-0528 (671B MoE, 37B active) · maximum offline reasoning",
    },
]

LOCAL_MODELS: list[dict] = []


def _relative_gguf(value: object) -> bool:
    if not isinstance(value, str) or not value.lower().endswith(".gguf"):
        return False
    return _safe_path_parts(value)


def _relative_safe_path(value: object) -> bool:
    return isinstance(value, str) and "\\" not in value and _safe_path_parts(value)


def _safe_path_parts(value: str) -> bool:
    return not PureWindowsPath(value).anchor and all(
        part and not part.endswith((" ", ".")) and ":" not in part
        and not re.fullmatch(r"(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³]|conin\$|conout\$) *(?:\..*)?", part, re.I)
        and part.isprintable()
        for part in re.split(r"[\\/]", value)
    )


def _valid_repo(repo: str) -> bool:
    return isinstance(repo, str) and bool(re.fullmatch(r"[\w-][\w.-]*/[\w-][\w.-]*", repo))


def _valid_revision(value: str) -> bool:
    return (isinstance(value, str) and value not in (".", "..")
            and bool(re.fullmatch(r"[A-Za-z0-9._-]+", value)))


def _normalize_custom_model(entry: object) -> Optional[dict]:
    """Validate JSON types before using custom data in prompts, paths or commands."""
    if not isinstance(entry, dict):
        return None
    strings = ("id", "label", "name", "kind", "rel_path", "tier", "role", "speed",
               "reasoning", "orch", "review", "hf_repo", "repo", "hf_file", "filename",
               "vram_hint", "starter_blurb", "hf_revision", "sha256")
    for key in strings:
        if key in entry and (not isinstance(entry[key], str) or not entry[key].isprintable()):
            return None
    for key in ("single_launcher", "parallel_launcher"):
        value = entry.get(key)
        if value is not None and (not isinstance(value, str) or not value.isprintable()):
            return None
    for key in ("extra_flags", "hf_fallback_repos", "quant_prefs"):
        values = entry.get(key, [])
        if not isinstance(values, list) or not all(isinstance(v, str) and v.isprintable() for v in values):
            return None
    for key in ("tools", "starter"):
        if key in entry and type(entry[key]) is not bool:
            return None
    for key in ("single_ctx", "parallel_ctx"):
        if key in entry and (type(entry[key]) is not int or not 0 < entry[key] <= 2**31 - 1):
            return None
    for key in ("params_b", "active_b", "size_gib"):
        value = entry.get(key, 1)
        if type(value) not in (int, float) or not 0 <= value <= 1_000_000 or (not value and key != "size_gib"):
            return None

    mid = entry.get("id", "").strip()
    label = entry.get("label", entry.get("name", "")).strip()
    rel = entry.get("rel_path", "").replace("\\", "/")
    repo = entry.get("hf_repo", entry.get("repo", "")).strip()
    filename = entry.get("hf_file", entry.get("filename", "")).strip()
    revision = entry.get("hf_revision") or "main"
    digest = entry.get("sha256", "").lower()
    if not _valid_revision(revision) or (digest and not re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", digest)):
        return None
    if not mid or not label or not _relative_gguf(rel):
        return None
    if entry.get("tier", "5-Large") not in TIER_LABELS or entry.get("kind", "gguf") not in ("launcher", "gguf"):
        return None
    if bool(repo) != bool(filename) or (repo and (not _valid_repo(repo) or not _relative_gguf(filename))):
        return None
    if not all(_valid_repo(r) for r in entry.get("hf_fallback_repos", [])):
        return None
    params = entry.get("params_b", 8.0)
    return {
        "id": mid, "label": label, "kind": entry.get("kind", "gguf"), "rel_path": rel,
        "single_launcher": entry.get("single_launcher"), "parallel_launcher": entry.get("parallel_launcher"),
        "single_ctx": entry.get("single_ctx", 65536), "parallel_ctx": entry.get("parallel_ctx", 32768),
        "params_b": params, "active_b": entry.get("active_b", params),
        "tier": entry.get("tier", "5-Large"), "role": entry.get("role", "Custom user model"),
        "speed": entry.get("speed", "Fast"), "reasoning": entry.get("reasoning", "Very Good"),
        "orch": entry.get("orch", "Very Good"), "review": entry.get("review", "Very Good"),
        "tools": entry.get("tools"), "extra_flags": entry.get("extra_flags", []),
        "starter": entry.get("starter", False), "hf_repo": repo, "hf_file": filename,
        "hf_revision": revision, "sha256": digest.removeprefix("sha256:"),
        "hf_fallback_repos": entry.get("hf_fallback_repos", []), "quant_prefs": entry.get("quant_prefs", []),
        "size_gib": entry.get("size_gib", 0.0), "vram_hint": entry.get("vram_hint", ""),
        "starter_blurb": entry.get("starter_blurb", "Custom user model"), "custom": True,
    }


def load_custom_models(path: Optional[Path] = None) -> list[dict]:
    """Load private user-defined local models from ~/.config/opencode/custom-models.json."""
    target = path or CUSTOM_MODELS_FILE
    if not target.is_file():
        return []
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        print(f"WARNING: Ignoring {target} (left unchanged): {exc}", file=sys.stderr)
        return []
    items = raw.get("models") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        print(f"WARNING: Expected a model list in {target} (left unchanged)", file=sys.stderr)
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for index, item in enumerate(items, 1):
        norm = _normalize_custom_model(item)
        if norm is not None and norm["id"] not in seen:
            seen.add(norm["id"])
            out.append(norm)
        else:
            print(f"WARNING: Skipping invalid or duplicate model #{index} in {target}", file=sys.stderr)
    return out


def reload_local_models(custom_path: Optional[Path] = None) -> list[dict]:
    """Rebuild LOCAL_MODELS in-place from BUILTIN_LOCAL_MODELS + private custom-models.json."""
    merged = [dict(m) for m in BUILTIN_LOCAL_MODELS]
    seen_ids = {m["id"] for m in merged}
    for cm in load_custom_models(custom_path):
        if cm["id"] not in seen_ids:
            seen_ids.add(cm["id"])
            merged.append(cm)
    tier_rank = {tier: idx for idx, tier in enumerate(TIER_LABELS)}
    merged.sort(key=lambda m: tier_rank.get(str(m.get("tier") or ""), len(tier_rank)))
    LOCAL_MODELS[:] = merged
    return LOCAL_MODELS


reload_local_models()


def _edit_custom_models(target: Path, model_id: str, model: Optional[dict], replace: bool) -> bool:
    target.parent.mkdir(parents=True, exist_ok=True)
    lock = target.with_suffix(target.suffix + ".lock")
    _check_file(lock)
    with open(lock, "a+b", opener=_nofollow) as handle:
        if IS_WINDOWS:
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            os.fchmod(handle.fileno(), 0o600)
            fcntl.flock(handle, fcntl.LOCK_EX)

        _check_file(target)
        try:
            with open(target, encoding="utf-8", opener=_nofollow) as src:
                raw = json.load(src)
        except FileNotFoundError:
            raw = []
        except (ValueError, RecursionError) as exc:
            raise ValueError(f"Refusing to overwrite invalid JSON in {target}: {exc}") from exc
        items = raw.get("models") if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            raise ValueError(f"Expected a model list in {target}")

        # Preserve unrelated entries and any extra fields in the enclosing object.
        matches = [i for i, item in enumerate(items) if isinstance(item, dict)
                   and isinstance(item.get("id"), str) and item["id"].strip() == model_id]
        if model is None and not matches:
            reload_local_models(target)
            return False
        if matches and not replace:
            raise ValueError(f"Custom model ID already exists: {model_id}")
        for i in reversed(matches):
            del items[i]
        if model is not None:
            items.insert(matches[0] if matches else len(items), model)

        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                json.dump(raw, out, indent=2, allow_nan=False)
                out.write("\n")
            os.replace(tmp, target)
        finally:
            Path(tmp).unlink(missing_ok=True)
        reload_local_models(target)
        return True


def save_custom_model(entry: dict, path: Optional[Path] = None, *, replace: bool = False) -> dict:
    model = _normalize_custom_model(entry)
    if model is None:
        raise ValueError("Invalid custom model entry")
    if any(m["id"] == model["id"] for m in BUILTIN_LOCAL_MODELS):
        raise ValueError(f"Built-in model ID already exists: {model['id']}")
    # An omitted tools flag means auto-detect. Explicit JSON flags must be booleans.
    saved = {k: v for k, v in model.items() if v is not None}
    _edit_custom_models(path or CUSTOM_MODELS_FILE, model["id"], saved, replace)
    return model


def delete_custom_model(model_id: str, path: Optional[Path] = None) -> bool:
    return _edit_custom_models(path or CUSTOM_MODELS_FILE, model_id, None, True)


def _enable_windows_ansi(stream) -> bool:
    if not IS_WINDOWS:
        return True
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-12 if stream is sys.stderr else -11)
        if handle in (0, -1):
            return False
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        if mode.value & 0x0004:  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
            return True
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:
        return False


def _supports_color(stream=None) -> bool:
    stream = stream or sys.stdout
    force = os.environ.get("FORCE_COLOR", "").strip()
    if "NO_COLOR" in os.environ or force == "0" or not stream.isatty():
        return False
    if force == "1":
        return True
    if os.environ.get("TERM", "").lower() == "dumb":
        return False
    return _enable_windows_ansi(stream)


def _unicode(stream=None) -> bool:
    encoding = (getattr(stream or sys.stdout, "encoding", None) or "").lower().replace("-", "")
    return not IS_WINDOWS and encoding in ("utf8", "utf_8")


def display(value, stream=None) -> str:
    text = str(value)
    if not _unicode(stream):
        text = text.translate(str.maketrans("—–·→", "--|>"))
        encoding = getattr(stream or sys.stdout, "encoding", None) or "ascii"
        text = text.encode(encoding, "replace").decode(encoding)
    return text


def paint(text: str, code: str, stream=None) -> str:
    return f"\033[{code}m{text}\033[0m" if _supports_color(stream) else text


MINT = (111, 247, 199)
GLACIER = (76, 227, 178)
ALPINE = (139, 107, 255)
VIOLET = (109, 74, 255)
ROYAL = (124, 92, 255)
INDIGO = (61, 40, 140)
SNOW = (245, 247, 255)
LAVENDER = (166, 158, 201)
MIDNIGHT = (13, 11, 26)


def rgb(text, r, g, b, bold=False, bg=None) -> str:
    code = f"38;2;{r};{g};{b}"
    if bg is not None:
        code += f";48;2;{bg[0]};{bg[1]};{bg[2]}"
    return paint(text, ("1;" if bold else "") + code)


def _width() -> int:
    return max(24, shutil.get_terminal_size().columns - 1)


def divider(width: int) -> None:
    rule = "─" if _unicode() else "-"
    print(rgb("  " + rule * min(width, _width() - 2), *VIOLET))


_TERM_THEME_APPLIED = False


def _interactive_stdin() -> bool:
    return bool(sys.stdin and not sys.stdin.closed and sys.stdin.isatty())


def apply_terminal_theme() -> None:
    """Set Harness midnight-alpine terminal colors (OSC 10/11/12) on interactive TTYs."""
    global _TERM_THEME_APPLIED
    if _TERM_THEME_APPLIED:
        return
    if os.environ.get("HARNESS_NO_TERM_THEME", "").strip().lower() in ("1", "true", "yes"):
        return
    if not (_interactive_stdin() and sys.stdout.isatty() and _supports_color()):
        return
    try:
        sys.stdout.write("\033]11;#0A091A\007\033]10;#F2F5FF\007\033]12;#5CECC0\007")
        sys.stdout.flush()
        _TERM_THEME_APPLIED = True
    except OSError:
        pass


def restore_terminal_theme() -> None:
    """Restore the user's original terminal colors if Harness changed them."""
    global _TERM_THEME_APPLIED
    if not _TERM_THEME_APPLIED:
        return
    _TERM_THEME_APPLIED = False
    try:
        sys.stdout.write("\033]111\007\033]110\007\033]112\007")
        sys.stdout.flush()
    except OSError:
        pass


def clear_screen() -> None:
    if not sys.stdout.isatty():
        return
    if IS_WINDOWS:
        subprocess.call(["cmd", "/d", "/c", "cls"], env=_setup_env())
    else:
        sys.stdout.write("\033[2J\033[3J\033[H")
        sys.stdout.flush()


def show_launch_splash(require_tty: bool = True):
    if require_tty and not (_interactive_stdin() and sys.stdout.isatty()):
        return None
    try:
        import harness_splash
        return harness_splash.show_splash(
            color=_supports_color(),
            clear_fn=clear_screen if require_tty else None,
            require_tty=require_tty,
        )
    except Exception:
        if require_tty:
            clear_screen()
        return None

def print_banner(clear: bool = True) -> None:
    if clear:
        clear_screen()
    name = rgb(">_", *MINT, bold=True) + rgb("  HARNESS", *SNOW, bold=True)
    subtitle = "Agentic terminal platform (beta)"
    width = len(">_  HARNESS") + len(subtitle) + 5
    if _width() < width + 4:
        print("\n  " + name)
        print("  " + rgb(clipped(subtitle, _width() - 2), *LAVENDER))
        return
    tl, tr, bl, br, bar, side = "╭╮╰╯─│" if _unicode() else "++++-|"
    edge = rgb(side, *VIOLET)
    print("\n  " + rgb(tl + bar * width + tr, *VIOLET))
    print(f"  {edge} {name}   {rgb(subtitle, *LAVENDER)} {edge}")
    print("  " + rgb(bl + bar * width + br, *VIOLET))


def section(title: str) -> None:
    title = display(title)
    print("\n  " + rgb(title, *SNOW, bold=True))
    divider(max(40, len(title)))


def field(label: str, value) -> None:
    print("  " + rgb(f"{label:<16}", *LAVENDER) + "  " + rgb(display(value), *SNOW))


def read_prompt(label: str) -> str:
    if not sys.stdin or sys.stdin.closed:
        raise EOFError
    marker = "›" if _unicode() else ">"
    spacing = "\n  " if label.startswith("\n") else "  "
    return input(spacing + rgb(marker, *MINT, bold=True) + " " + rgb(display(label).strip(), *SNOW) + " ")


def pause_enter() -> None:
    if sys.stdout.isatty() and _interactive_stdin():
        try:
            read_prompt("Press Enter to continue...")
        except (EOFError, OSError, ValueError):
            pass


def option(number: int, label: str) -> None:
    prefix = rgb(f"{number:>3})", *MINT, bold=True)
    lines = textwrap.wrap(display(label), max(16, _width() - 6), break_on_hyphens=False, break_long_words=False)
    print(" " + prefix + " " + rgb("\n      ".join(lines), *SNOW))


def notice(message: str, *, file=None) -> None:
    stream = file or sys.stdout
    label, _, detail = message.strip().partition(":")
    color = "1;31" if label == "ERROR" else "1;33"
    print("  " + paint(f"[{label}]", color, stream), display(detail.strip(), stream), file=stream)


def short_path(value) -> str:
    """Display a path with '~' in place of the user's home directory."""
    text = str(value)
    if not text:
        return text
    home = str(Path.home())
    if text == home:
        return "~"
    for sep in ("/", "\\"):
        if text.startswith(home + sep):
            return "~" + text[len(home):]
    return text


def status_badge(ready: bool, detail="", optional="", fix="") -> str:
    if ready:
        return rgb("[OK]", *GLACIER, bold=True) + (f"  {detail}" if detail else "")
    notes = []
    if optional:
        notes.append(f"optional: {optional}")
    if fix:
        notes.append(fix)
    suffix = f"  ({' — '.join(notes)})" if notes else ""
    return rgb("[MISSING]", *ALPINE, bold=True) + suffix


def clipped(value: str, width: int) -> str:
    if len(value) <= width:
        return value
    suffix = "…" if _unicode() else "..."
    return value[:width - len(suffix)] + suffix


def hardware_summary(profile: dict) -> str:
    return hhw.format_hardware_summary(profile).removeprefix("Hardware: ")


class MenuTable:
    """Choose one layout per table and clip or wrap long cells before applying color."""

    def __init__(
        self,
        *columns,
        expand=None,
        gap: int = 1,
        wrap_last: bool = False,
        sub_last: bool = False,
    ):
        self.labels, widths = zip(*columns)
        self.widths = list(widths)
        self.gap = max(1, int(gap))
        self.wrap_last = wrap_last
        self.sub_last = sub_last and len(columns) >= 2
        self.available = _width()

        header_labels = self.labels[:-1] if self.sub_last else self.labels
        header_widths = self.widths[:-1] if self.sub_last else self.widths
        sep_total = self.gap * max(0, len(header_widths) - 1)
        width = 6 + sum(header_widths) + sep_total
        self.compact = width > self.available
        if not self.compact:
            if expand and expand in header_labels:
                idx = header_labels.index(expand)
                self.widths[idx] += self.available - width
                width = self.available
            print(rgb("   #  " + self._cells(header_labels, self.widths[:len(header_labels)]), *SNOW, bold=True))
            divider(width - 2)

    @staticmethod
    def _badge_color(value: str) -> Optional[tuple[int, int, int]]:
        if value.startswith(("[Ready]", "[INSTALLED]", "[API Ready]", "[Tuned]")):
            return GLACIER
        if value.startswith(("[Install", "[+", "[Outdated", "[NO TOOLS]", "NO TOOLS")):
            return ALPINE
        return None

    @classmethod
    def _badge(cls, value: str) -> str:
        color = cls._badge_color(value)
        return rgb(value, *color, bold=True) if color else value

    def _cells(self, values, widths=None, strip_trailing: bool = True) -> str:
        cols = self.widths if widths is None else widths
        sep = " " * self.gap
        joined = sep.join(self._badge(clipped(v, w).ljust(w)) for v, w in zip(values, cols))
        return joined.rstrip() if strip_trailing else joined

    def row(self, number: int, *values) -> None:
        values = tuple(display(v) for v in values)
        if self.compact:
            option(number, values[0])
            line = []
            used = 6
            for label, value in zip(self.labels[1:], values[1:]):
                if not value:
                    continue
                item = value if label == "Status" else f"{label}: {value}"
                if line and used + len(item) > self.available:
                    print("      " + "   ".join(line))
                    line, used = [], 6
                line.append(self._badge(item) if label == "Status" else f"{label}: {self._badge(value)}")
                used += len(item) + 3
            if line:
                print("      " + "   ".join(line))
        elif self.sub_last:
            head_vals = values[:-1]
            head_widths = self.widths[:-1]
            print(" " + rgb(f"{number:>3})", *MINT, bold=True) + " " + self._cells(head_vals, head_widths))
            tail = values[-1].strip()
            if tail:
                color = self._badge_color(tail)
                wrapped = textwrap.wrap(
                    tail,
                    max(20, self.available - 6),
                    break_on_hyphens=False,
                    break_long_words=False,
                )
                for chunk in wrapped:
                    rendered = rgb(chunk, *color, bold=True) if color else chunk
                    print("      " + rendered)
        elif self.wrap_last and len(values) >= 2 and len(values[-1]) > self.widths[-1]:
            tail = values[-1]
            color = self._badge_color(tail)
            wrapped = textwrap.wrap(
                tail,
                max(12, self.widths[-1]),
                break_on_hyphens=False,
                break_long_words=False,
            ) or [tail]
            head_vals = values[:-1]
            head_widths = self.widths[:-1]
            first_tail = rgb(wrapped[0], *color, bold=True) if color else wrapped[0]
            sep = " " * self.gap
            head_str = self._cells(head_vals, head_widths, strip_trailing=False)
            print(" " + rgb(f"{number:>3})", *MINT, bold=True) + " " + head_str + sep + first_tail)
            indent = " " * (6 + sum(head_widths) + self.gap * len(head_widths))
            for chunk in wrapped[1:]:
                rendered = rgb(chunk, *color, bold=True) if color else chunk
                print(indent + rendered)
        else:
            print(" " + rgb(f"{number:>3})", *MINT, bold=True) + " " + self._cells(values))


def get_workspace(script_file: str) -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(script_file).resolve().parent.parent


def default_models_dir() -> Path:
    return Path.home() / "AI" / "models"


def default_projects_dir() -> Path:
    return Path.home() / "Harness" / "Projects"


def _discover_extension_and_node_bin_dirs(home: Path) -> list[Path]:
    """Auto-discover CLI bin dirs for VS Code extensions (claude/codex) and Node managers."""
    found: list[Path] = []
    seen: set[str] = set()

    def _add_if_dir(p: Path) -> None:
        if p.is_dir():
            key = str(p)
            if key not in seen:
                seen.add(key)
                found.append(p)

    # Common user CLI bin dirs not loaded by desktop launchers
    for rel in (
        Path(".npm-global") / "bin",
        Path(".bun") / "bin",
        Path(".volta") / "bin",
        Path(".local") / "share" / "pnpm",
    ):
        _add_if_dir(home / rel)

    # Newest nvm Node bin directory (if nvm is installed)
    nvm_versions = home / ".nvm" / "versions" / "node"
    if nvm_versions.is_dir():
        try:
            node_dirs = sorted(
                (p / "bin" for p in nvm_versions.iterdir() if (p / "bin").is_dir()),
                key=lambda p: p.parent.name,
                reverse=True,
            )
            if node_dirs:
                _add_if_dir(node_dirs[0])
        except OSError:
            pass

    # VS Code / Insiders / Cursor extension native binaries (Claude Code & Codex), newest first
    for ext_root in (
        home / ".vscode" / "extensions",
        home / ".vscode-insiders" / "extensions",
        home / ".cursor" / "extensions",
    ):
        if not ext_root.is_dir():
            continue
        try:
            claude_dirs = sorted(
                (p / "resources" / "native-binary" for p in ext_root.glob("anthropic.claude-code-*")),
                key=lambda p: p.parents[1].name,
                reverse=True,
            )
            for d in claude_dirs:
                if d.is_dir():
                    _add_if_dir(d)
                    break

            codex_ext_dirs = sorted(
                ext_root.glob("openai.chatgpt-*"),
                key=lambda p: p.name,
                reverse=True,
            )
            for ext_dir in codex_ext_dirs:
                bin_root = ext_dir / "bin"
                if bin_root.is_dir():
                    sub_bins = sorted(
                        (p for p in bin_root.iterdir() if p.is_dir()),
                        key=lambda p: p.name,
                    )
                    if sub_bins:
                        for sb in sub_bins:
                            _add_if_dir(sb)
                        break
        except OSError:
            pass

    return found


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
        dirs.extend(_discover_extension_and_node_bin_dirs(home))
        return dirs
    dirs = [
        home / ".local" / "bin",
        home / ".opencode" / "bin",
        home / ".llama-app",
        home / ".cargo" / "bin",
    ]
    dirs.extend(_discover_extension_and_node_bin_dirs(home))
    return dirs


def augmented_env(
    base_env: Optional[dict[str, str]] = None,
    extra_paths: Optional[list[Path | str]] = None,
) -> dict[str, str]:
    env = hhw.child_env() if base_env is None else dict(base_env)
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


def is_model_downloadable(model: dict) -> bool:
    return bool(model.get("hf_repo"))


def model_file_path(model: dict, models_dir: Path) -> Optional[Path]:
    rel = model.get("rel_path")
    if not _relative_gguf(rel):
        return None
    try:
        root = Path(models_dir).resolve()
        dest = root / rel.replace("\\", "/")
        resolved = dest.resolve()
        if dest.is_symlink() or resolved == root or not resolved.is_relative_to(root):
            return None
        return resolved
    except (OSError, RuntimeError, ValueError):
        return None


def launcher_path(raw: Optional[str]) -> Optional[Path]:
    if not raw:
        return None
    return Path(os.path.expanduser(raw))


def has_launcher_installed(model: dict) -> bool:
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


def _valid_local_gguf(path: Optional[Path], min_bytes: int = MIN_VALID_GGUF_BYTES) -> bool:
    try:
        if not path or path.is_symlink() or not path.is_file() or path.stat().st_size < min_bytes:
            return False
        with open(path, "rb", opener=_nofollow) as src:
            return src.read(4) == b"GGUF"
    except OSError:
        return False


def model_shard_paths(model: dict, models_dir: Path) -> list[Path]:
    """Return local GGUF path(s) for single-file or multi-shard models."""
    primary = model_file_path(model, models_dir)
    if primary is None:
        return []
    hf_files = model.get("hf_files")
    if not isinstance(hf_files, list) or len(hf_files) <= 1:
        return [primary]
    root = Path(models_dir).resolve()
    paths: list[Path] = []
    for hf_file in hf_files:
        name = Path(str(hf_file).replace("\\", "/")).name
        if not name or not _shard_gguf(name):
            return []
        cand = primary.parent / name
        try:
            resolved = cand.resolve()
            if cand.is_symlink() or not resolved.is_relative_to(root):
                return []
            paths.append(resolved)
        except (OSError, RuntimeError, ValueError):
            return []
    return paths


def _shard_manifest_path(model: dict, models_dir: Path) -> Path:
    primary = model_file_path(model, models_dir)
    if primary is None:
        raise ValueError("Unsafe model path")
    path = primary.with_name(f".{primary.name}.verified.json")
    _check_file(path)
    return path


def _write_shard_manifest(model: dict, models_dir: Path, shards: list[dict]) -> None:
    path = _shard_manifest_path(model, models_dir)
    records = [{k: shard[k] for k in ("filename", "size_bytes", "sha256")} for shard in shards]
    out = tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False)
    try:
        with out:
            json.dump({"shards": records}, out)
        os.replace(out.name, path)
    finally:
        Path(out.name).unlink(missing_ok=True)


def _file_identity(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


# SHA-256 of a large model takes seconds, so digests are kept and reused while the
# file is unchanged. What is stored is the digest itself, never "this file is fine",
# so a changed pin or manifest is still compared on every check.
DIGEST_CACHE_FILE = HARNESS_ENV_FILE.with_name("verified-files.json")
DIGEST_CACHE_MIN_BYTES = 64 * 1024**2  # Smaller files are quick to hash again.
_DIGESTS: dict[str, tuple[tuple, str]] = {}
_DIGEST_LOCK = threading.Lock()


class _DigestState(threading.local):
    mode = "normal"  # "normal", "cached" (never hash large files) or "fresh" (always hash)
    pending: Optional[dict] = None
    hashed: Optional[list] = None
    cancel_event = None


_DIGEST_STATE = _DigestState()


@contextlib.contextmanager
def _digest_mode(mode: str, *, pending: Optional[dict] = None, hashed: Optional[list] = None, cancel_event=None):
    state = _DIGEST_STATE
    saved = state.mode, state.pending, state.hashed, state.cancel_event
    state.mode, state.pending, state.hashed, state.cancel_event = mode, pending, hashed, cancel_event
    try:
        yield
    finally:
        state.mode, state.pending, state.hashed, state.cancel_event = saved


def cached_digests_only(pending: dict):
    """Within this block (this thread only), never hash a large file.

    A large file whose digest is not known yet counts as matching and is added to
    ``pending`` as {path: expected sha256}. Only for display: anything that runs a
    model must check it in the normal mode.
    """
    return _digest_mode("cached", pending=pending)


def _stored_identity(st) -> tuple:
    # Device numbers can change between boots, so they are not written to disk.
    return st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _read_digest_cache() -> dict:
    try:
        _check_file(DIGEST_CACHE_FILE)
        with open(DIGEST_CACHE_FILE, "rb", opener=_nofollow) as src:
            files = json.load(src)["files"]
        return files if isinstance(files, dict) else {}
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return {}


def _known_digest(path: Path, st) -> str:
    """Digest already computed for this exact file, or ''."""
    with _DIGEST_LOCK:
        known = _DIGESTS.get(str(path))
    if known and known[0] == _file_identity(st):
        return known[1]
    # Windows ctime is creation time, so it cannot prove that a file is unchanged.
    if IS_WINDOWS or st.st_size < DIGEST_CACHE_MIN_BYTES:
        return ""
    record = _read_digest_cache().get(str(path))
    if not isinstance(record, dict) or record.get("identity") != list(_stored_identity(st)):
        return ""
    sha = record.get("sha256")
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
        return ""
    with _DIGEST_LOCK:
        _DIGESTS[str(path)] = (_file_identity(st), sha)
    return sha


def _remember_digest(path: Path, st, sha: str) -> None:
    with _DIGEST_LOCK:
        _DIGESTS[str(path)] = (_file_identity(st), sha)
        if IS_WINDOWS or st.st_size < DIGEST_CACHE_MIN_BYTES:
            return
        files = {name: rec for name, rec in _read_digest_cache().items() if os.path.exists(name)}
        files[str(path)] = {"identity": list(_stored_identity(st)), "sha256": sha}
        tmp = None
        try:
            _check_file(DIGEST_CACHE_FILE)
            DIGEST_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile("w", dir=DIGEST_CACHE_FILE.parent, delete=False) as out:
                tmp = Path(out.name)
                json.dump({"version": 1, "files": files}, out)
            os.replace(tmp, DIGEST_CACHE_FILE)
        except OSError:
            # Losing the cache only costs another hash later.
            if tmp is not None:
                tmp.unlink(missing_ok=True)


def _hash_file(path: Path, cancel_event=None) -> str:
    """Hash a file now and remember the result; '' if it changed while being read."""
    with open(path, "rb", opener=_nofollow) as src:
        st = os.fstat(src.fileno())
        sha = hashlib.sha256()
        for chunk in iter(lambda: src.read(DOWNLOAD_CHUNK_BYTES), b""):
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("Verification cancelled")
            sha.update(chunk)
        if _file_identity(os.fstat(src.fileno())) != _file_identity(st):
            return ""
    _remember_digest(path, st, sha.hexdigest())
    return sha.hexdigest()


def _digest_matches(path: Path, expected: str, *, fresh: bool = False, cancel_event=None) -> bool:
    state = _DIGEST_STATE
    st = path.stat()
    small = st.st_size < DIGEST_CACHE_MIN_BYTES
    if state.mode == "cached" and not fresh:
        known = _known_digest(path, st)
        if known:
            return known == expected
        if not small:
            if state.pending is not None:
                state.pending[str(path)] = expected
            return True
    if not (fresh or small or IS_WINDOWS or state.mode == "fresh"):
        known = _known_digest(path, st)
        if known:
            return known == expected
    if state.hashed is not None:
        state.hashed.append(str(path))
    return _hash_file(path, cancel_event or state.cancel_event) == expected


def check_pending_file(path: str, expected: str, cancel_event=None) -> bool:
    """Hash one file reported by cached_digests_only(); later checks reuse the result."""
    return _digest_matches(Path(path), expected, cancel_event=cancel_event)


def verify_model_files(models: list[dict], models_dir: Path, *, progress_cb=None, cancel_event=None) -> dict:
    """Read every byte of the given models again and compare checksums.

    Returns {"checked": [...], "failed": [...]} with model labels. Models that are not
    downloaded, or that have no published checksum, appear in neither list.
    """
    checked, failed = [], []
    for i, model in enumerate(models):
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("Verification cancelled")
        label = str(model.get("label") or model.get("id"))
        if progress_cb is not None:
            progress_cb(i, len(models), label)
        hashed: list[str] = []
        with _digest_mode("fresh", hashed=hashed, cancel_event=cancel_event):
            ok = (is_plugin_model_installed if model.get("pool") else is_model_installed)(model, models_dir)
        # The checks above report a cancelled read as "not installed".
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("Verification cancelled")
        if hashed:
            (checked if ok else failed).append(label)
    return {"checked": checked, "failed": failed}


def _verify_file_sha256(path: Path, expected_bytes: int, expected_sha256: str,
                        min_bytes: int = MIN_VALID_GGUF_BYTES, *, fresh: bool = False) -> bool:
    try:
        if type(expected_bytes) is not int or expected_bytes < min_bytes or not _valid_local_gguf(path, min_bytes):
            return False
        st = path.stat()
        if st.st_size != expected_bytes:
            return False
        if not expected_sha256:
            return True
        return _digest_matches(path, expected_sha256, fresh=fresh)
    except OSError:
        return False


def _catalog_pin(model: dict, filename: str, index: int) -> tuple[Optional[int], str]:
    meta = model.get("shard_meta", {})
    if len(model.get("hf_files") or []) <= 1:
        entry = model
    elif isinstance(meta, list):
        if len(meta) != len(model["hf_files"]):
            raise ValueError("Incomplete shard metadata")
        entry = meta[index]
    elif isinstance(meta, dict):
        entry = meta.get(filename, {})
    else:
        raise ValueError("Invalid shard metadata")
    if not isinstance(entry, dict) or entry.get("filename", filename) != filename:
        raise ValueError("Invalid shard metadata")
    digest = str(entry.get("sha256") or "").strip().lower()
    if digest and not re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", digest):
        raise ValueError("Invalid pinned sha256 in model catalog entry")
    return entry.get("size_bytes"), digest.removeprefix("sha256:")


def is_model_installed(model: dict, models_dir: Path) -> bool:
    multi = len(model.get("hf_files") or []) > 1
    if (not multi and not model.get("sha256") and model.get("single_launcher")
            and model.get("parallel_launcher") and has_launcher_installed(model)):
        primary = model_file_path(model, models_dir)
        if primary is None or not primary.exists():
            return True
    # Most catalog models are not downloaded; skip the path checks for those.
    if not os.path.exists(Path(models_dir) / str(model.get("rel_path") or "").replace("\\", "/")):
        return False
    paths = model_shard_paths(model, models_dir)
    if not paths or not all(p.is_file() for p in paths):
        return False
    if multi and (paths[0] != model_file_path(model, models_dir) or len(set(paths)) != len(paths)):
        return False
    try:
        manifest = _shard_manifest_path(model, models_dir)
        records = None
        if manifest.exists():
            with open(manifest, "rb", opener=_nofollow) as src:
                records = json.loads(src.read(65536))["shards"]
            if not isinstance(records, list) or len(records) != len(paths):
                return False
        elif not multi and not model.get("sha256"):
            return _valid_local_gguf(paths[0])
        names = model["hf_files"] if multi else [model.get("hf_file", paths[0].name)]
        floor = MIN_SHARD_GGUF_BYTES if multi else MIN_VALID_GGUF_BYTES
        for i, (name, path) in enumerate(zip(names, paths)):
            size, digest = _catalog_pin(model, name, i)
            if records is not None:
                record = records[i]
                if (record["filename"] != name or (size is not None and size != record["size_bytes"])
                        or (digest and digest != record["sha256"])):
                    return False
                size, digest = record["size_bytes"], record["sha256"]
            elif not multi and size is None:
                size = path.stat().st_size  # A standalone digest also binds the file length.
            if not digest or not _verify_file_sha256(path, size, digest, floor):
                return False
        return True
    except (OSError, ValueError, TypeError, KeyError, IndexError, RecursionError):
        return False


def get_installed_models(models_dir: Path) -> list[dict]:
    return [m for m in LOCAL_MODELS if is_model_installed(m, models_dir)]


def resolve_model_gguf_for_bench(model: dict, models_dir: Path) -> Optional[Path]:
    """Return a valid GGUF path for benchmarking, including from local launcher scripts."""
    direct = model_file_path(model, models_dir)
    if model.get("hf_files"):
        return direct if is_model_installed(model, models_dir) else None
    if _valid_local_gguf(direct):
        return direct

    for key in ("single_launcher", "parallel_launcher"):
        lpath = launcher_path(model.get(key))
        if lpath is None or not lpath.is_file():
            continue
        try:
            text = lpath.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for match in re.finditer(r'([~/$][^\s"\']+\.gguf)', text):
            raw_path = match.group(1).replace("$HOME", str(Path.home())).replace("${HOME}", str(Path.home()))
            cand = Path(os.path.expanduser(os.path.expandvars(raw_path)))
            try:
                if cand.is_file() and cand.stat().st_size > MIN_VALID_GGUF_BYTES:
                    return cand
            except OSError:
                continue
    return None


_GGUF_TOOLS_CACHE: dict[tuple[str, int, int], Optional[bool]] = {}
_GGUF_TEMPLATE_KEY = b"tokenizer.chat_template"
_GGUF_TEMPLATE_SCAN_BYTES = 24 * 1024 * 1024


def gguf_chat_template_supports_tools(gguf_path: Path) -> Optional[bool]:
    """Return True/False if the GGUF's embedded chat_template references `tools`, or None if unreadable."""
    try:
        st = gguf_path.stat()
    except OSError:
        return None
    cache_key = (str(gguf_path), int(st.st_mtime_ns), int(st.st_size))
    if cache_key in _GGUF_TOOLS_CACHE:
        return _GGUF_TOOLS_CACHE[cache_key]

    result: Optional[bool] = None
    try:
        with open(gguf_path, "rb") as f:
            head = f.read(_GGUF_TEMPLATE_SCAN_BYTES)
        idx = head.find(_GGUF_TEMPLATE_KEY)
        if idx != -1:
            pos = idx + len(_GGUF_TEMPLATE_KEY)
            if pos + 12 <= len(head):
                vtype, vlen = struct.unpack("<IQ", head[pos : pos + 12])
                if vtype == 8 and vlen <= 512 * 1024 and pos + 12 + vlen <= len(head):
                    tmpl = head[pos + 12 : pos + 12 + vlen].decode("utf-8", errors="replace")
                    result = "tools" in tmpl
    except OSError:
        result = None

    _GGUF_TOOLS_CACHE[cache_key] = result
    return result


def model_supports_tools(model: dict, models_dir: Optional[Path] = None) -> bool:
    """Return False when catalog metadata or an installed GGUF's chat_template lacks OpenAI tool support."""
    if model.get("tools") is False:
        return False
    if models_dir is not None:
        gguf = resolve_model_gguf_for_bench(model, models_dir)
        if gguf is not None:
            detected = gguf_chat_template_supports_tools(gguf)
            if detected is not None:
                return detected
    return model.get("tools") is True


def get_hf_url(
    model: dict,
    repo: Optional[str] = None,
    filename: Optional[str] = None,
    revision: Optional[str] = None,
    allow_shard: bool = False,
) -> Optional[str]:
    use_repo = repo or model.get("hf_repo")
    use_file = filename or model.get("hf_file")
    use_rev = str(revision or model.get("hf_revision") or "main").strip()
    valid_file = _shard_gguf(use_file) if allow_shard else _main_gguf(use_file)
    if not use_repo or not _valid_repo(use_repo) or not valid_file:
        return None
    if not _valid_revision(use_rev):
        return None
    encoded_file = urllib.parse.quote(str(use_file), safe="/")
    return f"https://huggingface.co/{use_repo}/resolve/{use_rev}/{encoded_file}"


def _shard_gguf(filename: str) -> bool:
    return (_relative_gguf(filename) and "\\" not in filename and not re.search(
        r"draft|mmproj|imatrix|projector|(?:^|[-_./])(?:mtp|aux|auxiliary|vocab|tokenizer)(?:[-_./]|$)",
        filename, re.I,
    ))


def _main_gguf(filename: str) -> bool:
    return _shard_gguf(filename) and not re.search(r"-\d+-of-\d+\.gguf$", filename, re.I)


def _hf_open(url: str, token: str, headers: dict, timeout: int):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **headers})
    try:
        return _urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        if (exc.code not in (401, 403) or not token or exc.geturl() != url
                or _origin(url) != ("https", "huggingface.co", 443)):
            raise
        exc.close()
    req.add_unredirected_header("Authorization", f"Bearer {token}")
    return _urlopen(req, timeout=timeout)


def parse_hf_source_input(text: str) -> dict:
    text = text.strip()
    revision, filename = "main", ""
    repo = text
    if not _valid_repo(text):
        parsed = urllib.parse.urlsplit(text)
        if parsed.scheme != "https" or parsed.netloc.lower() != "huggingface.co" or not text.isprintable():
            raise ValueError("Expected owner/repo or an HTTPS huggingface.co URL")
        parts = parsed.path[1:].split("/", 4)
        repo = "/".join(parts[:2])
        if len(parts) == 4 and parts[2] == "tree":
            revision = parts[3]
        elif len(parts) == 5 and parts[2] in ("blob", "resolve"):
            revision = parts[3]
            filename = urllib.parse.unquote(parts[4], errors="strict")
            if not _main_gguf(filename):
                raise ValueError("Expected a safe single main GGUF filename")
        elif len(parts) != 2 and parts[2:] != [""]:
            raise ValueError("Invalid Hugging Face repository or file URL")
    if not _valid_repo(repo) or not _valid_revision(revision):
        raise ValueError("Invalid Hugging Face repository or revision")
    return {"repo": repo, "filename": filename, "revision": revision}


def _hf_token() -> str:
    tok = (os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN") or "").strip()
    if tok:
        return tok
    tok_file = _hf_token_file()
    try:
        if tok_file.is_file() and not tok_file.is_symlink():
            return tok_file.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return ""


def _hf_token_file() -> Path:
    hf_home = Path(os.environ.get("HF_HOME") or (Path.home() / ".cache" / "huggingface"))
    return Path(os.environ.get("HF_TOKEN_PATH") or (hf_home / "token"))


def save_hf_token(token: str) -> None:
    """Store the token where Hugging Face tools look for it, readable only by the owner."""
    token = token.strip()
    if not re.fullmatch(r"hf_[A-Za-z0-9]{10,200}", token):
        raise ValueError("That is not a Hugging Face token. It starts with 'hf_'.")
    target = _hf_token_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".token.")  # mkstemp creates 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(token)
        os.replace(tmp, target)
    finally:
        Path(tmp).unlink(missing_ok=True)


def check_hf_access(model: dict) -> str:
    """Return "" when the model's files can be downloaded, else what is wrong in plain words."""
    repo, rev = model.get("hf_repo"), model.get("hf_revision", "main")
    names = model.get("hf_files") or []
    if not _valid_repo(repo) or not _valid_revision(rev) or not names or not _relative_safe_path(names[0]):
        return "This model has no valid Hugging Face source."
    url = f"https://huggingface.co/{repo}/resolve/{rev}/{urllib.parse.quote(names[0])}"
    token = _hf_token()
    try:
        with _hf_open(url, token, {"Range": "bytes=0-0"}, 30):
            return ""
    except urllib.error.HTTPError as exc:
        if not token:
            return "No access token saved yet. Follow the three steps below."
        if exc.code == 401:
            return "Hugging Face rejected your token. Create a new one (step 2) and save it."
        if exc.code == 403:
            return ("Your token works, but this model has not been unlocked for your account. Do step 1. "
                    "If you already did, make sure the token type is 'Read'.")
        return f"Hugging Face returned HTTP {exc.code}. Try again shortly."
    except (OSError, http.client.HTTPException) as exc:
        return f"Could not reach Hugging Face: {exc}"


def _hf_tree(repo: str, revision: str, folder: str, token: str) -> list:
    if not _valid_repo(repo) or not _valid_revision(revision):
        raise ValueError("Invalid Hugging Face repository or revision")
    url = f"https://huggingface.co/api/models/{repo}/tree/{revision}"
    if folder:
        url += "/" + urllib.parse.quote(folder)
    with _hf_open(url, token, {"Accept": "application/json"}, 15) as resp:
        entries = json.loads(resp.read(8 * 1024**2))
    if not isinstance(entries, list):
        raise ValueError("Invalid Hugging Face directory listing")
    return entries


def _hf_file_info(entry: dict, *, listing: bool = False, allow_shard: bool = False) -> tuple[int, str]:
    lfs = entry.get("lfs") or {}
    if not isinstance(lfs, dict):
        raise ValueError("Invalid LFS metadata")
    minimum = MIN_SHARD_GGUF_BYTES if allow_shard else 256 * 1024**2
    size = lfs.get("size", entry.get("size"))
    if (type(size) is not int or size != entry.get("size", size)
            or not minimum <= size <= 128 * 1024**3):
        if allow_shard:
            raise ValueError("Missing or unsafe shard size (allowed 1 MiB to 128 GiB)")
        raise ValueError("Missing or unsafe main model size (allowed 256 MiB to 128 GiB)")
    digest = lfs.get("sha256") or lfs.get("oid") or ""
    if not isinstance(digest, str) or (digest and not re.fullmatch(r"(?:sha256:)?[0-9a-fA-F]{64}", digest)):
        if listing:
            return size, ""
        raise ValueError("Invalid LFS SHA256")
    return size, digest.removeprefix("sha256:").lower()


def _hf_metadata(repo: str, filename: str, token: str, revision: str = "main", *,
                 allow_shard: bool = False, tree_cache: Optional[dict] = None) -> tuple[int, str]:
    if not (_shard_gguf(filename) if allow_shard else _main_gguf(filename)):
        raise ValueError("Invalid GGUF shard" if allow_shard else "Expected a single main GGUF filename")
    folder = filename.rpartition("/")[0]
    cache = tree_cache if tree_cache is not None else {}
    key = (repo, revision, folder)
    if key not in cache:
        cache[key] = _hf_tree(repo, revision, folder, token)
    for entry in cache[key]:
        if isinstance(entry, dict) and entry.get("type") == "file" and entry.get("path") == filename:
            return _hf_file_info(entry, allow_shard=allow_shard)
    raise ValueError(f"Exact file missing from {repo}: {filename}")


def list_hf_gguf_files(repo: str, revision: str = "main", token: str = "") -> list[dict]:
    token = token or _hf_token()
    files = []
    folders = [""]
    remaining = 200
    while folders and remaining:
        folder = folders.pop(0)
        entries = _hf_tree(repo, revision, folder, token)[:remaining]
        remaining -= len(entries)
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            path = entry.get("path")
            if not isinstance(path, str) or path.rpartition("/")[0] != folder or path.startswith("/"):
                continue
            if entry.get("type") == "directory":
                if path.count("/") < 2 and "\\" not in path and _relative_gguf(path + "/file.gguf"):
                    folders.append(path)
            elif entry.get("type") == "file" and _main_gguf(path):
                try:
                    size, digest = _hf_file_info(entry, listing=True)
                except ValueError:
                    continue
                files.append({"filename": path, "size_bytes": size,
                              "size_gib": round(size / 1024**3, 2), "sha256": digest})
    return sorted(files, key=lambda item: item["size_bytes"])


def inspect_hf_model_file(repo: str, filename: str, revision: str = "main", token: str = "") -> dict:
    url = get_hf_url({}, repo, filename, revision=revision)
    if not url:
        raise ValueError("Invalid Hugging Face model source")
    size, digest = _hf_metadata(repo, filename, token or _hf_token(), revision=revision)
    return {"repo": repo, "filename": filename, "revision": revision, "url": url,
            "size_bytes": size, "size_gib": round(size / 1024**3, 2), "sha256": digest}


def inspect_hf_model(model: dict, token: str = "") -> dict:
    repo = model.get("hf_repo")
    revision = str(model.get("hf_revision") or "main").strip()
    names = model.get("hf_files") or [model.get("hf_file")]
    if (not isinstance(names, list) or names[0] != model.get("hf_file")
            or not all(isinstance(n, str) for n in names)
            or len({Path(n).name for n in names}) != len(names)):
        raise ValueError("Invalid GGUF file list")
    multi = len(names) > 1
    token = token or _hf_token()
    cache = {}
    shards = []
    for i, name in enumerate(names):
        url = get_hf_url(model, repo, name, revision=revision, allow_shard=multi)
        if not url:
            raise ValueError("Invalid Hugging Face model source")
        pinned_size, pin = _catalog_pin(model, name, i)
        size, digest = _hf_metadata(repo, name, token, revision=revision, allow_shard=multi, tree_cache=cache)
        if pinned_size is not None and size != pinned_size:
            raise ValueError(f"Size mismatch against pinned catalog size for {name}")
        if pin and digest and digest != pin:
            raise ValueError(f"SHA256 mismatch against pinned catalog hash for {name}")
        shards.append({"filename": name, "url": url, "size_bytes": size, "sha256": pin or digest})
    total = sum(s["size_bytes"] for s in shards)
    if not 256 * 1024**2 <= total <= 1024 * 1024**3:
        raise ValueError("Unsafe total model size")
    return {"repo": repo, "filename": names[0], "revision": revision, "url": shards[0]["url"],
            "size_bytes": total, "size_gib": round(total / 1024**3, 2),
            "sha256": "" if multi else shards[0]["sha256"], "shard_count": len(shards),
            "shards": shards, "all_verified": all(s["sha256"] for s in shards)}


def _pick_hf_gguf_from_repo(
    repo: str,
    preferred_file: Optional[str],
    quant_prefs: list[str],
    hf_token: str = "",
) -> Optional[tuple[str, str, str]]:
    """Only accept the explicitly named complete model."""
    url = get_hf_url({}, repo, preferred_file)
    if not url:
        return None
    try:
        _hf_metadata(repo, preferred_file, hf_token)
    except (OSError, ValueError, http.client.HTTPException):
        return None
    return repo, preferred_file, url


def resolve_hf_source(
    model: dict,
    hf_token: str = "",
    skip_direct: bool = False,
) -> Optional[tuple[str, str, str]]:
    repo, filename = model.get("hf_repo"), model.get("hf_file")
    allow_shard = isinstance(model.get("hf_files"), list) and len(model["hf_files"]) > 1
    url = get_hf_url(model, allow_shard=allow_shard)
    if not url:
        return None
    if skip_direct:
        return _pick_hf_gguf_from_repo(repo, filename, [], hf_token)
    return repo, filename, url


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
    server_exe = "llama-server.exe" if IS_WINDOWS else "llama-server"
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

    managed_llama = _managed_llama_dir()
    managed_server = managed_llama / server_exe
    if _is_executable_file(managed_server):
        return ([str(managed_server)], _llama_lib_env(managed_llama), str(managed_server))

    path_str = augmented_env().get("PATH", "")
    found_server = shutil.which("llama-server", path=path_str)
    if found_server:
        return ([found_server], {}, found_server)

    server_candidates = [
        home / ".llama-app" / server_exe,
        home / ".llama-app" / "bin" / server_exe,
        home / ".local" / "bin" / server_exe,
    ]
    llama_app_dir = home / ".llama-app"
    if llama_app_dir.is_dir():
        try:
            server_candidates.extend(sorted(llama_app_dir.glob(f"*/{server_exe}")))
        except OSError:
            pass
    if IS_WINDOWS:
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            win_llama_app = Path(local_app_data) / "llama.app"
            server_candidates.append(win_llama_app / server_exe)
            server_candidates.append(win_llama_app / "bin" / server_exe)
            if win_llama_app.is_dir():
                try:
                    server_candidates.extend(sorted(win_llama_app.glob(f"*/{server_exe}")))
                except OSError:
                    pass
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


def find_llama_bench() -> Optional[tuple[list[str], dict[str, str], str]]:
    """Return (cmd_prefix, extra_env, label) for llama-bench, or None."""
    env_override = os.environ.get("LLAMA_BENCH_BIN", "").strip()
    if env_override:
        p = Path(os.path.expanduser(env_override))
        if _is_executable_file(p):
            return ([str(p)], {}, f"LLAMA_BENCH_BIN ({p})")

    home = Path.home()
    bench_exe = "llama-bench.exe" if IS_WINDOWS else "llama-bench"
    if IS_LINUX:
        legacy_dir = home / "AI" / "llama.cpp" / "llama-b13605"
        legacy_bin = legacy_dir / "llama-bench"
        legacy_cuda = home / "AI" / "llama.cpp" / "cudart-llama-b13605-bin-ubuntu-cuda-13.5-x64"
        if _is_executable_file(legacy_bin):
            ld_parts = [str(legacy_dir)]
            if legacy_cuda.is_dir():
                ld_parts.append(str(legacy_cuda))
            existing_ld = os.environ.get("LD_LIBRARY_PATH", "")
            if existing_ld:
                ld_parts.append(existing_ld)
            return ([str(legacy_bin)], {"LD_LIBRARY_PATH": ":".join(ld_parts)}, str(legacy_bin))

    managed_llama = _managed_llama_dir()
    managed_bench = managed_llama / bench_exe
    if _is_executable_file(managed_bench):
        return ([str(managed_bench)], _llama_lib_env(managed_llama), str(managed_bench))

    path_str = augmented_env().get("PATH", "")
    found = shutil.which("llama-bench", path=path_str)
    if found:
        return ([found], {}, found)

    candidates = [
        home / ".llama-app" / bench_exe,
        home / ".local" / "bin" / bench_exe,
    ]
    if IS_WINDOWS:
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            candidates.append(Path(local_app_data) / "llama.app" / bench_exe)
    for c in candidates:
        if _is_executable_file(c):
            return ([str(c)], {}, str(c))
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


def _managed_bin_dir() -> Path:
    if IS_WINDOWS:
        local_app = os.environ.get("LOCALAPPDATA")
        base = Path(local_app) if local_app else (Path.home() / "AppData" / "Local")
        return base / "Harness" / "bin"
    return Path.home() / ".local" / "bin"


def _managed_llama_dir() -> Path:
    if IS_WINDOWS:
        local_app = os.environ.get("LOCALAPPDATA")
        base = Path(local_app) if local_app else (Path.home() / "AppData" / "Local")
        return base / "Harness" / "llama.cpp"
    return Path.home() / ".local" / "share" / "harness" / "llama.cpp"


def _llama_lib_env(llama_dir: Path) -> dict[str, str]:
    if IS_WINDOWS:
        return {}
    key = "DYLD_LIBRARY_PATH" if IS_MACOS else "LD_LIBRARY_PATH"
    existing = os.environ.get(key, "")
    return {key: f"{llama_dir}:{existing}" if existing else str(llama_dir)}


def _find_doc_tool(name: str) -> Optional[Path]:
    exe = f"{name}.exe" if IS_WINDOWS else name
    path_str = augmented_env().get("PATH", "")
    found = shutil.which(name, path=path_str)
    if found:
        return Path(found)
    for directory in (_managed_bin_dir(), Path.home() / ".local" / "bin"):
        candidate = directory / exe
        if _is_executable_file(candidate):
            return candidate
    return None


def find_pandoc() -> Optional[Path]:
    return _find_doc_tool("pandoc")


def find_typst() -> Optional[Path]:
    return _find_doc_tool("typst")


def detect_threads() -> int:
    env_threads = os.environ.get("LLAMA_THREADS", "").strip()
    if env_threads.isdigit() and int(env_threads) > 0:
        return int(env_threads)
    cpus = os.cpu_count() or 4
    return min(max(cpus // 2, 4), 12)


def env_is_ready() -> bool:
    return find_opencode() is not None and find_llama_runtime() is not None


def _windows_known_folder(csidl: int, fallback: Path) -> Path:
    if not IS_WINDOWS:
        return fallback
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(260)
        rc = ctypes.windll.shell32.SHGetFolderPathW(0, csidl, 0, 0, buf)
        if rc == 0 and buf.value:
            return Path(buf.value)
    except Exception:
        pass
    return fallback


def _windows_desktop_dir() -> Path:
    return _windows_known_folder(0x0010, Path.home() / "Desktop")


def _windows_start_menu_programs_dir() -> Optional[Path]:
    app_data = os.environ.get("APPDATA")
    fallback = (
        Path(app_data) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        if app_data
        else None
    )
    resolved = _windows_known_folder(0x0002, fallback) if fallback is not None else _windows_known_folder(0x0002, Path())
    return resolved if str(resolved) not in ("", ".") else fallback


def _notify_windows_shell_icon_change() -> None:
    if not IS_WINDOWS:
        return
    try:
        import ctypes

        # SHCNE_ASSOCCHANGED = 0x08000000, SHCNF_IDLIST = 0x0000
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x0000, None, None)
    except Exception:
        pass


def configure_windows_console(workspace: Path) -> None:
    """Enable UTF-8 output and set Windows console title + Harness icon."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    if not IS_WINDOWS:
        return

    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        kernel32.SetConsoleTitleW("Harness")
        ico_path = (workspace / "assets" / "harness.ico").resolve()
        hwnd = kernel32.GetConsoleWindow()
        if hwnd and ico_path.is_file():
            # IMAGE_ICON = 1, LR_LOADFROMFILE = 0x10, LR_DEFAULTSIZE = 0x40
            hicon_big = user32.LoadImageW(None, str(ico_path), 1, 0, 0, 0x10 | 0x40)
            hicon_small = user32.LoadImageW(None, str(ico_path), 1, 16, 16, 0x10)
            if hicon_big:
                user32.SendMessageW(hwnd, 0x0080, 1, hicon_big)  # WM_SETICON, ICON_BIG
            if hicon_small:
                user32.SendMessageW(hwnd, 0x0080, 0, hicon_small)  # WM_SETICON, ICON_SMALL
            elif hicon_big:
                user32.SendMessageW(hwnd, 0x0080, 0, hicon_big)
    except Exception:
        pass


def install_opencode() -> bool:
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    if IS_WINDOWS:
        asset = f"opencode-windows-{arch}.zip"
    elif IS_MACOS:
        asset = f"opencode-darwin-{arch}.zip"
    else:
        musl = "-musl" if list(Path("/lib").glob("ld-musl-*.so.*")) else ""
        asset = f"opencode-linux-{arch}{musl}.tar.gz"
    return _install_github_release_binary(
        "anomalyco/opencode", "opencode", lambda n: n == asset, "OpenCode v2",
        tag="v2.7.0", directory=Path.home() / ".opencode" / "bin",
    ) and find_opencode() is not None


# Pinned GitHub release asset sizes and SHA-256 digests so first-run setup can download
# directly from github.com without hitting unauthenticated api.github.com rate limits.
_PINNED_RELEASE_ASSETS: dict[tuple[str, str], tuple[dict[str, object], ...]] = {
    ("anomalyco/opencode", "v2.7.0"): (
        {"name": "opencode-linux-x64.tar.gz", "size": 131118988, "digest": "sha256:da3079ad0a80fa2c4c751ac5a14e1d6f7877f2529cbc417a039fe563e7171c60"},
        {"name": "opencode-linux-x64-musl.tar.gz", "size": 130576171, "digest": "sha256:36e0e3b5ab6675c37cbbb5311b46c295526e64d3bff998725e2dffe44f352383"},
        {"name": "opencode-linux-arm64.tar.gz", "size": 128954484, "digest": "sha256:15ed34ebf68256a86b808ccbd99d32e9ab654186487c06d8199acb662edb498a"},
        {"name": "opencode-linux-arm64-musl.tar.gz", "size": 127854234, "digest": "sha256:f20b75477ccf5240b260adece64540e8b597f7999ee1ff7c0eee8fa029814202"},
        {"name": "opencode-windows-x64.zip", "size": 132624136, "digest": "sha256:f4c6984bf4c2a1992ddaba521ffb6d2010928257b625a73c503f7f793c0dd7fa"},
        {"name": "opencode-windows-arm64.zip", "size": 125300303, "digest": "sha256:72c504b5b96a5bb300c0603dd97d223ebd289a9f48e38c0cd08755eca74b1b71"},
        {"name": "opencode-darwin-arm64.zip", "size": 115164199, "digest": "sha256:241b846a3008c6b5ca091f50d9cedcfcebd21b298d51e9b83c451bb2821a055c"},
        {"name": "opencode-darwin-x64.zip", "size": 115427334, "digest": "sha256:d6de7ff9c2d230d1db7b0ef7be6b94c586c6bf88c719b9b2c35be849b8781061"},
    ),
    ("astral-sh/uv", "0.14.0"): (
        {"name": "uv-x86_64-unknown-linux-musl.tar.gz", "size": 19079478, "digest": "sha256:faea6f7a44be208b108a0356a889cad02491e558920276c8622cf8c9d2caca08"},
        {"name": "uv-aarch64-unknown-linux-musl.tar.gz", "size": 17557357, "digest": "sha256:b2e6fd5c9810c7a510850c23d53b673c46c38cbdf88c20c20a4e2f2fcc6c699c"},
        {"name": "uv-x86_64-pc-windows-msvc.zip", "size": 15809813, "digest": "sha256:4599e5fcab7f4eb1c1524c2ead0a95f825971b5d32015cdc22477193b4b7e27f"},
        {"name": "uv-aarch64-pc-windows-msvc.zip", "size": 16033577, "digest": "sha256:8499027486706f43a068b484e8ff22cc2eafe84d9207da46de848832544ff404"},
        {"name": "uv-aarch64-apple-darwin.tar.gz", "size": 14761448, "digest": "sha256:9f29a3f22aff771cb5695eb5e3f77e359177e6d09ea0278b0aa3928ec6b63fb1"},
        {"name": "uv-x86_64-apple-darwin.tar.gz", "size": 17705571, "digest": "sha256:07fdb9ee2c47f75a690aa112499a47795d16f4d4c6003e1fb039d129a7f75f45"},
    ),
    ("jgm/pandoc", "3.15"): (
        {"name": "pandoc-3.15-linux-amd64.tar.gz", "size": 38867415, "digest": "sha256:b1b952cf00581713d9141f571b1855bc40fc766061ea97e51bba6f48efa0ddac"},
        {"name": "pandoc-3.15-linux-arm64.tar.gz", "size": 41672664, "digest": "sha256:715e5137b7594c243c4f5462ebae6d62d9d3f5bfa826f4ae833ade5e40a07052"},
        {"name": "pandoc-3.15-windows-x86_64.zip", "size": 46261717, "digest": "sha256:e2a4ef90759932b574f4e4afcf624b7f8b9b14cbba8744e86266a9096d351247"},
        {"name": "pandoc-3.15-arm64-macOS.zip", "size": 46507246, "digest": "sha256:71b87dae3a842e217588afcc2a263562eed7e97c262b15793721d7a687f17903"},
        {"name": "pandoc-3.15-x86_64-macOS.zip", "size": 30539068, "digest": "sha256:90e0c66d00fb4dd2333c11d26498f57093548a68e58a1d0f5ffe874dd8624ca8"},
    ),
    ("typst/typst", "v0.15.1"): (
        {"name": "typst-x86_64-unknown-linux-musl.tar.xz", "size": 17462992, "digest": "sha256:a6d077d0a95eed5a2eba715b2dae06be954f624ccbf85758a03f389ded33118c"},
        {"name": "typst-aarch64-unknown-linux-musl.tar.xz", "size": 16216812, "digest": "sha256:5aa8d74a3d906e60ea12a66ac2f37f8eef1b14cbad7182a745e393a10c23dcee"},
        {"name": "typst-x86_64-pc-windows-msvc.zip", "size": 22463684, "digest": "sha256:19ce3551153c2fe7ee9fa2f95208310c8f4d3209fedb699e0333faf8913f6736"},
        {"name": "typst-aarch64-pc-windows-msvc.zip", "size": 21246627, "digest": "sha256:4ab28e1b71ec3184d38d580ab797f499b6770d952b6b19167be5cea5c2662e14"},
        {"name": "typst-aarch64-apple-darwin.tar.xz", "size": 14438168, "digest": "sha256:48f62ed034aa3a7978309579ac6ca00045e2ef0da73114e8af27cfd8e74dc05a"},
        {"name": "typst-x86_64-apple-darwin.tar.xz", "size": 15635600, "digest": "sha256:7f9fdd9584866245de9a79e0add8f9236fae6f40a8a45e2c4771ccc14db4e0fa"},
    ),
    ("ggml-org/llama.cpp", "b13833"): (
        {"name": "llama-b13833-bin-ubuntu-x64.tar.gz", "size": 24883523, "digest": "sha256:09b8a06413d95152a3b3bdc502b8ed68c91cbf9a54d98b652e225f7edeefa619"},
        {"name": "llama-b13833-bin-ubuntu-vulkan-x64.tar.gz", "size": 33089796, "digest": "sha256:b3d43f8e7dcee8d7731c7de9540c7a9ade73b1ebc26f75d0d0d0e1d17045b56e"},
        {"name": "llama-b13833-bin-ubuntu-arm64.tar.gz", "size": 20312613, "digest": "sha256:d6d98856d7c14b41d8952c8d5df5b871be1f03c7a23a442abb43254916284483"},
        {"name": "llama-b13833-bin-ubuntu-vulkan-arm64.tar.gz", "size": 28507695, "digest": "sha256:1768ecccfce3966d2dc2c0a18caa5ed61ebe6829f25e97e97a0510496e65e7ce"},
        {"name": "llama-b13833-bin-win-cpu-x64.zip", "size": 27825834, "digest": "sha256:b86e7b5691e792a8ea4686eb2039edab8cb44b50ae84700313e3fd9f7242becf"},
        {"name": "llama-b13833-bin-win-vulkan-x64.zip", "size": 31243939, "digest": "sha256:221487da2935036c39490834dce89d7c0382c9289fd61bfd08d33a2dc9a90b44"},
        {"name": "llama-b13833-bin-win-cpu-arm64.zip", "size": 15647390, "digest": "sha256:77bc6c944bc30d7f252ff68cc064e7db4710c80b653188bf498a3f7f7d9b98ec"},
        {"name": "llama-b13833-bin-win-vulkan-arm64.zip", "size": 20425222, "digest": "sha256:a80716f672a816659ae8c654de3784cb1b40c1b8e74a07869e4a011e79584420"},
        {"name": "llama-b13833-bin-macos-arm64.tar.gz", "size": 17971697, "digest": "sha256:2547c2bb493cb1bf3488412c5a8e8d0ed6acc32908040e8d41560f6e477ac08d"},
    ),
}

LLAMA_CPP_RELEASE_TAG = "b13833"
_LLAMA_SHARED_LIB_RE = re.compile(
    r"^(?:lib[A-Za-z0-9._-]+\.(?:so(?:\.[0-9]+)*|dylib)|[A-Za-z0-9._-]+\.dll)$"
)
_LLAMA_POSIX_LIB_LINK_RE = re.compile(r"^lib[A-Za-z0-9._-]+\.(?:so(?:\.[0-9]+)*|dylib)$")


def _has_vulkan_gpu_runtime() -> bool:
    """Return True when a compute-capable GPU and Vulkan loader appear available for llama.cpp."""
    if IS_WINDOWS:
        sysroot = Path(os.environ.get("SYSTEMROOT") or r"C:\Windows")
        if not (sysroot / "System32" / "vulkan-1.dll").is_file():
            return False
        profile = hhw.load_hardware_profile() or {}
        if "gpu_has_compute" in profile:
            return bool(profile["gpu_has_compute"])
        gpu_name = str(profile.get("gpu_name") or "").strip().lower()
        gpu_vendor = str(profile.get("gpu_vendor") or "").strip().lower()
        if gpu_name and gpu_name != "none detected" and gpu_vendor != "none":
            return True
        return bool(shutil.which("nvidia-smi") or list((sysroot / "System32").glob("amdvlk*.dll")))
    if IS_LINUX:
        import ctypes.util
        has_loader = bool(ctypes.util.find_library("vulkan")) or any(
            Path(p).exists() for p in (
                "/usr/lib/x86_64-linux-gnu/libvulkan.so.1",
                "/usr/lib/aarch64-linux-gnu/libvulkan.so.1",
                "/usr/lib64/libvulkan.so.1",
                "/usr/lib/libvulkan.so.1",
            )
        )
        if not has_loader:
            return False
        has_gpu = bool(shutil.which("nvidia-smi")) or bool(list(Path("/dev/dri").glob("renderD*")))
        return has_gpu
    return False


def _select_llama_cpp_asset(tag: str = LLAMA_CPP_RELEASE_TAG) -> str:
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    if IS_WINDOWS:
        backend = "vulkan" if _has_vulkan_gpu_runtime() else "cpu"
        return f"llama-{tag}-bin-win-{backend}-{arch}.zip"
    if IS_MACOS:
        return f"llama-{tag}-bin-macos-arm64.tar.gz"
    if _has_vulkan_gpu_runtime():
        return f"llama-{tag}-bin-ubuntu-vulkan-{arch}.tar.gz"
    return f"llama-{tag}-bin-ubuntu-{arch}.tar.gz"


def _resolve_release_asset(
    repo: str,
    tag: str,
    asset_matcher: Callable[[str], bool],
) -> tuple[str, int, str]:
    """Return (download_url, size, sha256_digest) from pinned manifest or GitHub Releases API."""
    for pinned in _PINNED_RELEASE_ASSETS.get((repo, tag), ()):
        name = str(pinned["name"])
        if asset_matcher(name):
            url = f"https://github.com/{repo}/releases/download/{tag}/{urllib.parse.quote(name)}"
            return url, int(pinned["size"]), str(pinned["digest"])

    url = f"https://api.github.com/repos/{repo}/releases/tags/{tag}"
    headers = {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}
    req = urllib.request.Request(url, headers=headers)
    try:
        with _urlopen(req) as resp:
            release = json.loads(resp.read(4 * 1024**2))
    except urllib.error.HTTPError as exc:
        token = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
        if exc.code != 403 or not token:
            raise
        auth_req = urllib.request.Request(url, headers=headers)
        auth_req.add_unredirected_header("Authorization", f"Bearer {token}")
        with _urlopen(auth_req) as resp:
            release = json.loads(resp.read(4 * 1024**2))
    asset = next((a for a in release["assets"] if asset_matcher(a["name"])), None)
    if not asset or release["tag_name"] != tag:
        raise ValueError("No matching release asset for this platform")
    return str(asset["browser_download_url"]), int(asset["size"]), str(asset.get("digest") or "")


def _download_verified_release_archive(
    download_url: str,
    size: int,
    digest: str,
    archive: Path,
) -> None:
    if not 0 < size <= 1024**3 or not re.fullmatch(r"sha256:[a-f0-9]{64}", digest or ""):
        raise ValueError("Missing or unsafe release size or SHA256")
    sha = hashlib.sha256()
    with _urlopen(download_url, timeout=180) as resp, archive.open("xb") as out:
        _check_binary(resp, size)
        for chunk in iter(lambda: resp.read(DOWNLOAD_CHUNK_BYTES), b""):
            if out.tell() + len(chunk) > size:
                raise ValueError("Oversized release download")
            out.write(chunk)
            sha.update(chunk)
    if archive.stat().st_size != size or "sha256:" + sha.hexdigest() != digest:
        raise ValueError("Release size or SHA256 mismatch")


def _extract_llama_bundle(archive: Path, directory: Path) -> set[str]:
    """Stream llama-server, llama-bench, and their shared libraries from a verified release archive.

    Only plain regular files matching the required executables or shared libraries are written,
    plus validated intra-directory POSIX library symlinks pointing strictly to extracted files.
    """
    server_exe = "llama-server.exe" if IS_WINDOWS else "llama-server"
    bench_exe = "llama-bench.exe" if IS_WINDOWS else "llama-bench"
    wanted_bins = {server_exe, bench_exe}
    extracted: set[str] = set()
    pending_links: list[tuple[str, str]] = []
    total = [0]

    def want_regular(base: str) -> bool:
        return base in wanted_bins or bool(_LLAMA_SHARED_LIB_RE.fullmatch(base))

    def validate_member(count: int, name: str, regular: bool, symlink: bool, ignorable: bool) -> str:
        if count > ARCHIVE_MEMBER_LIMIT:
            raise ValueError("Too many files in archive")
        _check_member_name(name)
        if not regular and not symlink and not ignorable:
            raise ValueError(f"Special file in archive: {name!r}")
        base = name.replace("\\", "/").rsplit("/", 1)[-1]
        if regular and want_regular(base):
            if base in extracted:
                raise ValueError(f"Duplicate archive entry: {base!r}")
            return base
        if not regular and want_regular(base):
            if symlink and not IS_WINDOWS and _LLAMA_POSIX_LIB_LINK_RE.fullmatch(base):
                return ""
            raise ValueError(f"Archive entry is not a regular file: {name!r}")
        return ""

    with archive.open("rb") as stream:
        magic = stream.read(6)
    try:
        if magic.startswith(b"PK"):
            with zipfile.ZipFile(archive) as zf:
                for count, info in enumerate(zf.infolist(), 1):
                    kind = stat.S_IFMT(info.external_attr >> 16)
                    regular = not info.is_dir() and kind in (0, stat.S_IFREG)
                    symlink = kind == stat.S_IFLNK
                    ignorable = info.is_dir() or symlink
                    if base := validate_member(count, info.filename, regular, symlink, ignorable):
                        with zf.open(info) as source:
                            _write_member(source, directory / base, total)
                        extracted.add(base)
        else:
            opener = gzip.open if magic.startswith(b"\x1f\x8b") else (
                lzma.open if magic.startswith(b"\xfd7zXZ\x00") else bz2.open if magic.startswith(b"BZh") else open
            )
            with opener(archive, "rb") as raw, tarfile.open(
                    fileobj=_CappedReader(raw, ARCHIVE_TOTAL_LIMIT), mode="r|") as tf:
                for count, member in enumerate(tf, 1):
                    symlink = member.issym()
                    ignorable = member.isdir() or member.islnk() or symlink
                    if base := validate_member(count, member.name, member.isreg(), symlink, ignorable):
                        with tf.extractfile(member) as source:
                            _write_member(source, directory / base, total)
                        extracted.add(base)
                    elif symlink and not IS_WINDOWS:
                        link_base = member.name.replace("\\", "/").rsplit("/", 1)[-1]
                        target = member.linkname
                        if _LLAMA_POSIX_LIB_LINK_RE.fullmatch(link_base):
                            if "/" in target or "\\" in target or ".." in target or not _LLAMA_POSIX_LIB_LINK_RE.fullmatch(target):
                                raise ValueError(f"Unsafe library symlink target in archive: {target!r}")
                            pending_links.append((link_base, target))
    except (zipfile.BadZipFile, tarfile.TarError, lzma.LZMAError, EOFError) as exc:
        raise ValueError(f"Corrupt or unsafe archive: {exc}") from exc

    if server_exe not in extracted:
        raise ValueError(f"Archive does not contain: {server_exe}")

    if pending_links:
        link_map: dict[str, str] = {}
        for link_base, target in pending_links:
            if link_base in link_map:
                raise ValueError(f"Duplicate library symlink in archive: {link_base!r}")
            link_map[link_base] = target
        for link_base, target in pending_links:
            if link_base in extracted:
                raise ValueError(f"Library symlink collides with regular file: {link_base!r}")
            cur, seen = target, {link_base}
            while cur in link_map:
                if cur in seen:
                    raise ValueError(f"Cyclic library symlink in archive: {link_base!r}")
                seen.add(cur)
                cur = link_map[cur]
            if cur not in extracted:
                raise ValueError(f"Dangling library symlink in archive: {link_base!r} -> {target!r}")
        for link_base, target in pending_links:
            os.symlink(target, directory / link_base)

    return extracted


def install_llama_cpp() -> bool:
    section("Installing llama.cpp (runs local AI models)")
    tag = LLAMA_CPP_RELEASE_TAG
    asset_name = _select_llama_cpp_asset(tag)
    print(f"\nInstalling llama.cpp {tag} ({asset_name})...")
    try:
        download_url, size, digest = _resolve_release_asset(
            "ggml-org/llama.cpp", tag, lambda n: n == asset_name,
        )
        install_dir = _managed_llama_dir()
        if install_dir.is_symlink() or install_dir.parent.is_symlink():
            raise OSError(f"Refusing symlinked llama.cpp install directory: {install_dir}")
        install_dir.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=install_dir.parent, prefix=".llama-install-") as tmp:
            archive = Path(tmp) / "archive"
            _download_verified_release_archive(download_url, size, digest, archive)
            staging = Path(tmp) / "staged"
            staging.mkdir()
            extracted = _extract_llama_bundle(archive, staging)
            if not IS_WINDOWS:
                for exe in ("llama-server", "llama-bench"):
                    p = staging / exe
                    if p.is_file():
                        p.chmod(0o755)
            install_dir.mkdir(exist_ok=True)
            if install_dir.is_symlink():
                raise OSError(f"Refusing symlinked llama.cpp install directory: {install_dir}")
            staged_items = sorted(staging.iterdir(), key=lambda p: p.name)
            staged_names = {p.name for p in staged_items}
            # Pre-validate every target before modifying install_dir so failures leave the prior install intact.
            for item in staged_items:
                dest = install_dir / item.name
                if dest.is_dir() and not dest.is_symlink():
                    raise OSError(f"Refusing to overwrite directory: {dest}")
                if not dest.is_symlink():
                    _check_file(dest)
            for item in staged_items:
                dest = install_dir / item.name
                os.replace(item, dest)
            # Prune stale files from older releases only after all staged entries are in place.
            for existing in list(install_dir.iterdir()):
                if existing.name not in staged_names:
                    if existing.is_symlink() or existing.is_file():
                        existing.unlink()
            print(f"  Installed llama.cpp {tag} ({len(extracted)} files) -> {install_dir}")
        return find_llama_runtime() is not None
    except Exception as exc:
        notice(
            f"ERROR: Could not install llama.cpp {tag}: {exc}\n"
            "You can install llama.cpp manually from https://github.com/ggml-org/llama.cpp/releases "
            "and place llama-server on PATH.",
            file=sys.stderr,
        )
        return False


ARCHIVE_MEMBER_LIMIT = 10_000
ARCHIVE_FILE_LIMIT = 512 * 1024**2
ARCHIVE_TOTAL_LIMIT = 1024**3


class _CappedReader:
    """Count the bytes a stream really yields, whatever the archive metadata claims."""

    def __init__(self, stream, limit: int) -> None:
        self.stream, self.left = stream, limit

    def read(self, size: int = -1) -> bytes:
        if size < 0 or size > self.left + 1:
            size = self.left + 1
        data = self.stream.read(size)
        self.left -= len(data)
        if self.left < 0:
            raise ValueError("Archive expands past the extraction size limit")
        return data


def _check_member_name(name: str) -> None:
    plain = name.replace("\\", "/")
    if plain.startswith("/") or PureWindowsPath(name).drive or ".." in plain.split("/"):
        raise ValueError(f"Unsafe path in archive: {name!r}")


def _write_member(source, target: Path, total: list) -> None:
    written = 0
    with target.open("xb") as out:
        while chunk := source.read(DOWNLOAD_CHUNK_BYTES):
            written += len(chunk)
            total[0] += len(chunk)
            if written > ARCHIVE_FILE_LIMIT or total[0] > ARCHIVE_TOTAL_LIMIT:
                raise ValueError("Archive expands past the extraction size limit")
            out.write(chunk)


def _extract_release_binaries(archive: Path, names: tuple, directory: Path) -> None:
    """Stream only the named regular files out of a zip or tar archive, within fixed limits.

    Links are never created. A link posing as a wanted binary, any device or FIFO,
    and any path leaving the archive root refuse the whole archive.
    """
    wanted, total = set(names), [0]

    def wanted_name(count: int, name: str, regular: bool, ignorable: bool) -> str:
        if count > ARCHIVE_MEMBER_LIMIT:
            raise ValueError("Too many files in archive")
        _check_member_name(name)
        if not regular and not ignorable:
            raise ValueError(f"Special file in archive: {name!r}")
        base = name.replace("\\", "/").rsplit("/", 1)[-1]
        if base not in wanted:
            return ""
        if not regular:
            raise ValueError(f"Archive entry is not a regular file: {name!r}")
        return base

    with archive.open("rb") as stream:
        magic = stream.read(6)
    try:
        if magic.startswith(b"PK"):
            with zipfile.ZipFile(archive) as zf:
                for count, info in enumerate(zf.infolist(), 1):
                    kind = stat.S_IFMT(info.external_attr >> 16)
                    regular = not info.is_dir() and kind in (0, stat.S_IFREG)
                    ignorable = info.is_dir() or kind in (stat.S_IFDIR, stat.S_IFLNK)
                    if name := wanted_name(count, info.filename, regular, ignorable):
                        with zf.open(info) as source:
                            _write_member(source, directory / name, total)
                        wanted.discard(name)
        else:
            opener = gzip.open if magic.startswith(b"\x1f\x8b") else (
                lzma.open if magic.startswith(b"\xfd7zXZ\x00") else bz2.open if magic.startswith(b"BZh") else open
            )
            # Streaming mode, so every decompressed byte passes the counter, skipped members included.
            with opener(archive, "rb") as raw, tarfile.open(
                    fileobj=_CappedReader(raw, ARCHIVE_TOTAL_LIMIT), mode="r|") as tf:
                for count, member in enumerate(tf, 1):
                    ignorable = member.isdir() or member.issym() or member.islnk()
                    if name := wanted_name(count, member.name, member.isreg(), ignorable):
                        with tf.extractfile(member) as source:
                            _write_member(source, directory / name, total)
                        wanted.discard(name)
    except (zipfile.BadZipFile, tarfile.TarError, lzma.LZMAError, EOFError) as exc:
        raise ValueError(f"Corrupt or unsafe archive: {exc}") from exc
    if wanted:
        raise ValueError(f"Archive does not contain: {', '.join(sorted(wanted))}")


def install_uv() -> bool:
    arch = "aarch64" if platform.machine().lower() in ("arm64", "aarch64") else "x86_64"
    target = "pc-windows-msvc.zip" if IS_WINDOWS else (
        "apple-darwin.tar.gz" if IS_MACOS else "unknown-linux-musl.tar.gz"
    )
    return _install_github_release_binary(
        "astral-sh/uv", "uv", lambda n: n == f"uv-{arch}-{target}", "uv / uvx",
        tag="0.14.0", directory=Path.home() / ".local" / "bin", extra=("uvx",),
    ) and find_uvx() is not None


def _install_github_release_binary(
    repo: str,
    binary_name: str,
    asset_matcher: Callable[[str], bool],
    label: str,
    *,
    tag: str,
    directory: Optional[Path] = None,
    extra: tuple[str, ...] = (),
) -> bool:
    """Verify the tagged release archive before extracting named binaries."""
    print(f"\nInstalling {label} {tag}...")
    try:
        download_url, size, digest = _resolve_release_asset(repo, tag, asset_matcher)
        bin_dir = directory or _managed_bin_dir()
        bin_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=bin_dir) as tmp:
            archive = Path(tmp) / "archive"
            _download_verified_release_archive(download_url, size, digest, archive)

            executables = tuple(n + ".exe" if IS_WINDOWS else n for n in (binary_name, *extra))
            staging = Path(tmp) / "staged"
            staging.mkdir()
            _extract_release_binaries(archive, executables, staging)
            for exe in executables:
                staged, dest = staging / exe, bin_dir / exe
                _check_file(dest)
                if not IS_WINDOWS:
                    staged.chmod(0o755)
                os.replace(staged, dest)
                print(f"  Installed {exe} -> {dest}")
        return True
    except Exception as exc:
        notice(f"ERROR: Could not install {label} {tag}: {exc}", file=sys.stderr)
        return False


def install_pandoc() -> bool:
    arch = platform.machine().lower()
    is_arm = arch in ("arm64", "aarch64")
    if IS_WINDOWS:
        matcher = lambda n: n.endswith("-windows-x86_64.zip")
    elif IS_MACOS:
        suffix = "-arm64-macOS.zip" if is_arm else "-x86_64-macOS.zip"
        matcher = lambda n: n.endswith(suffix)
    else:
        suffix = "-linux-arm64.tar.gz" if is_arm else "-linux-amd64.tar.gz"
        matcher = lambda n: n.endswith(suffix)
    return _install_github_release_binary("jgm/pandoc", "pandoc", matcher, "Pandoc (Word & PDF documents)", tag="3.15") and (
        find_pandoc() is not None
    )


def install_typst() -> bool:
    arch = platform.machine().lower()
    is_arm = arch in ("arm64", "aarch64")
    if IS_WINDOWS:
        matcher = lambda n: n == "typst-x86_64-pc-windows-msvc.zip"
    elif IS_MACOS:
        target = "typst-aarch64-apple-darwin.tar.xz" if is_arm else "typst-x86_64-apple-darwin.tar.xz"
        matcher = lambda n: n == target
    else:
        target = "typst-aarch64-unknown-linux-musl.tar.xz" if is_arm else "typst-x86_64-unknown-linux-musl.tar.xz"
        matcher = lambda n: n == target
    return _install_github_release_binary("typst/typst", "typst", matcher, "Typst (PDF documents)", tag="v0.15.1") and (
        find_typst() is not None
    )


def shortcut_exists(workspace: Path) -> bool:
    if IS_WINDOWS:
        desktop_ok = (_windows_desktop_dir() / "Harness.lnk").exists()
        programs_dir = _windows_start_menu_programs_dir()
        if programs_dir is not None:
            start_menu_ok = (programs_dir / "Harness.lnk").exists()
            return desktop_ok and start_menu_ok
        return desktop_ok
    if IS_LINUX:
        return (Path.home() / ".local" / "bin" / "harness").exists() and (
            Path.home() / ".local" / "share" / "applications" / "harness.desktop"
        ).exists()
    return True


def _publish_shortcut(staged: Path, dest: Path) -> None:
    _check_file(staged)
    _check_file(dest)
    if dest.exists():
        with open(dest, "rb", opener=_nofollow) as old:
            if dest.stat().st_size == staged.stat().st_size and old.read() == staged.read_bytes():
                return
            old.seek(0)
            with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=dest.name + ".", suffix=".bak",
                                             delete=False) as backup:
                shutil.copyfileobj(old, backup)
            print(f"Saved previous shortcut to {backup.name}")
    _check_file(dest)
    os.replace(staged, dest)


def install_os_shortcuts(workspace: Path) -> bool:
    if IS_LINUX:
        try:
            bin_dir = Path.home() / ".local" / "bin"
            bin_dir.mkdir(parents=True, exist_ok=True)
            link_path = bin_dir / "harness"
            target = workspace / "bin" / "harness"
            if link_path.is_symlink():
                if link_path.readlink() != target:
                    raise OSError(f"Refusing to replace symlink: {link_path}")
            else:
                _check_file(link_path)
                if link_path.exists():
                    raise OSError(f"Existing command preserved: {link_path}")

            apps_dir = Path.home() / ".local" / "share" / "applications"
            apps_dir.mkdir(parents=True, exist_ok=True)
            desktop_file = apps_dir / "harness.desktop"
            icon_path = workspace / "assets" / "harness.png"
            # Avoid escaped quotes inside Exec= (GLib.KeyFile rejects them).
            lines = [
                "[Desktop Entry]",
                "Type=Application",
                "Name=Harness",
                "Comment=Local multi-agent desktop & terminal platform",
                f'Exec="{target}"',
                "Terminal=false",
                "Categories=Development;",
            ]
            if icon_path.is_file():
                lines.append(f"Icon={icon_path}")
            _check_file(desktop_file)
            with tempfile.TemporaryDirectory(dir=apps_dir) as tmp:
                staged = Path(tmp) / desktop_file.name
                staged.write_text("\n".join(lines) + "\n", encoding="utf-8")
                _publish_shortcut(staged, desktop_file)
            if not link_path.is_symlink():
                link_path.symlink_to(target)
            print(f"Added 'harness' terminal command: {link_path}")
            print(f"Added Harness to Applications menu: {desktop_file}")
            return True
        except OSError as exc:
            notice(f"ERROR: Could not create Linux shortcuts: {exc}", file=sys.stderr)
            return False

    if IS_WINDOWS:
        exe_path = workspace / "Harness.exe"
        bat_path = workspace / "Harness.bat"
        target_path = exe_path if exe_path.is_file() else bat_path
        if not target_path.is_file():
            notice(f"ERROR: Missing launcher file: {bat_path}", file=sys.stderr)
            return False

        ico_path = (workspace / "assets" / "harness.ico").resolve()
        icon_line = ""
        if ico_path.is_file():
            ps_ico = str(ico_path).replace("'", "''")
            icon_line = f"$s.IconLocation = '{ps_ico},0'; "

        shortcut_targets = [_windows_desktop_dir() / "Harness.lnk"]
        programs_dir = _windows_start_menu_programs_dir()
        if programs_dir is not None:
            shortcut_targets.append(programs_dir / "Harness.lnk")

        ps_target = str(target_path.resolve()).replace("'", "''")
        ps_workdir = str(workspace.resolve()).replace("'", "''")
        all_ok = True
        for lnk_path in shortcut_targets:
            try:
                lnk_path.parent.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                notice(f"ERROR: Could not create directory for shortcut {lnk_path}: {exc}", file=sys.stderr)
                all_ok = False
                continue
            try:
                _check_file(lnk_path)
                with tempfile.TemporaryDirectory(dir=lnk_path.parent) as tmp:
                    staged = Path(tmp) / lnk_path.name
                    ps_lnk = str(staged).replace("'", "''")
                    ps_script = (
                        "$ErrorActionPreference = 'Stop'; "
                        "$ws = New-Object -ComObject WScript.Shell; "
                        f"$s = $ws.CreateShortcut('{ps_lnk}'); "
                        f"$s.TargetPath = '{ps_target}'; "
                        f"$s.WorkingDirectory = '{ps_workdir}'; "
                        f"{icon_line}"
                        "$s.Description = 'Harness local multi-agent platform'; "
                        "$s.Save()"
                    )
                    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script]
                    subprocess.run(cmd, env=_setup_env(), check=True)
                    _publish_shortcut(staged, lnk_path)
                print(f"Created Windows shortcut: {lnk_path}")
            except (OSError, subprocess.CalledProcessError) as exc:
                notice(f"ERROR: Could not create Windows shortcut {lnk_path}: {exc}", file=sys.stderr)
                all_ok = False
        _notify_windows_shell_icon_change()
        return all_ok

    return True


def ensure_windows_shortcuts_auto(workspace: Path) -> None:
    """Automatically create Desktop & Start Menu shortcuts (with icon) on Windows."""
    if not IS_WINDOWS:
        return
    if not shortcut_exists(workspace) and _ask_yes_no("Create Desktop and Start Menu shortcuts?"):
        print("Setting up Windows Desktop & Start Menu shortcuts with Harness icon...")
        install_os_shortcuts(workspace)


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
    if not _interactive_stdin():
        return False
    try:
        ans = read_prompt(prompt + suffix).strip().lower()
    except (EOFError, OSError, ValueError):
        return False
    if not ans:
        return default_yes
    return ans in ("y", "yes")


def _check_file(path: Path) -> None:
    if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
        raise OSError(f"Refusing linked or non-regular file: {path}")


def _nofollow(path, flags):
    return os.open(path, flags | getattr(os, "O_NOFOLLOW", 0), 0o600)


def _install_verified(part: Path, dest: Path, sha: str) -> None:
    """Move a just-verified download into place and keep its digest (renaming changes ctime)."""
    before = part.stat()
    os.replace(part, dest)
    after = dest.stat()
    if sha and (before.st_ino, before.st_size, before.st_mtime_ns) == (after.st_ino, after.st_size, after.st_mtime_ns):
        _remember_digest(dest, after, sha)


def _check_binary(resp, expected: int) -> None:
    mime = resp.headers.get("Content-Type", "").split(";")[0].strip().lower()
    if mime and mime not in {"application/octet-stream", "binary/octet-stream",
                             "application/gguf", "application/x-gguf", "application/zip",
                             "application/x-xz", "application/gzip", "application/x-gzip"}:
        raise ValueError(f"Unexpected download content type {mime}")
    length = resp.headers.get("Content-Length")
    if length is not None and int(length) != expected:
        raise ValueError(f"Response length differs from expected {expected} bytes")


def _resume_stream(url, token, identity, part, meta):
    size = identity["size"]
    headers = {}
    if identity["sha256"] and part.exists() and meta.exists():
        try:
            with open(meta, "rb", opener=_nofollow) as src:
                saved = json.loads(src.read(8192))
            etag = saved.get("etag") if isinstance(saved, dict) else None
            offset = part.stat().st_size
            if offset == size and saved == {**identity, "etag": etag}:
                # Cancelled while hashing. Reverify the complete file before publishing it.
                return None, offset
            if (isinstance(etag, str) and re.fullmatch(r'"[!#-~]+"', etag)
                    and saved == {**identity, "etag": etag} and 4 <= offset < size):
                headers = {"Range": f"bytes={offset}-", "If-Range": etag}
        except (ValueError, RecursionError):
            pass
    if headers:
        try:
            resp = _hf_open(url, token, headers, 60)
        except urllib.error.HTTPError as exc:
            if exc.code != 416:
                raise
            exc.close()
        else:
            if resp.status == 200:
                return resp, 0
            if (resp.status == 206 and resp.headers.get("ETag") == etag
                    and resp.headers.get("Content-Range") == f"bytes {offset}-{size - 1}/{size}"):
                return resp, offset
            resp.close()
    return _hf_open(url, token, {}, 60), 0


def _plugin_child(root: Path, relative: str) -> Optional[Path]:
    if not _relative_safe_path(relative):
        return None
    try:
        path = root
        for part in relative.split("/"):
            path /= part
            if path.is_symlink() or path.resolve() != path:
                return None
        return path if path != root and path.is_relative_to(root) else None
    except (OSError, RuntimeError):
        return None


def plugin_model_dir(model: dict, models_dir: Path) -> Optional[Path]:
    pool, mid = model.get("pool"), model.get("id")
    if not isinstance(pool, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", pool):
        return None
    if (not isinstance(mid, str) or len(mid) > 64
            or not re.fullmatch(r"[a-z0-9][a-z0-9-]*(?:\.[a-z0-9][a-z0-9-]*)*", mid)):
        return None
    root = Path(models_dir)
    try:
        if root.is_symlink():
            return None
        return _plugin_child(root.resolve(), f"plugins/{pool}/{mid}")
    except (OSError, RuntimeError):
        return None


def plugin_model_file_paths(model: dict, models_dir: Path) -> list[Path]:
    root = plugin_model_dir(model, models_dir)
    names = model.get("hf_files")
    if not root or not isinstance(names, list):
        return []
    paths = []
    reserved = {root / ".verified.json"}
    for name in names:
        path = _plugin_child(root, name)
        if path is None:
            return []
        # A download must never use another model file as scratch space.
        group = {path, path.with_name(path.name + ".part"), path.with_name(path.name + ".part.meta.json")}
        if group & reserved:
            return []
        reserved.update(group)
        paths.append(path)
    return paths


def _plugin_manifest_path(model: dict, models_dir: Path) -> Optional[Path]:
    root = plugin_model_dir(model, models_dir)
    return _plugin_child(root, ".verified.json") if root else None


def _plugin_file_matches(path: Path, record: dict, cancel_event=None, *, fresh: bool = False) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    st = path.stat()
    size, sha = record.get("size_bytes"), record.get("sha256", "")
    if type(size) is not int or size <= 0 or st.st_size != size or not isinstance(sha, str):
        return False
    if not sha:
        blob = record.get("git_sha1")
        if not blob:
            return True
        # Files stored directly in Git have no SHA-256, only a Git blob id.
        git = hashlib.sha1(b"blob %d\0" % size)
        with open(path, "rb", opener=_nofollow) as src:
            for chunk in iter(lambda: src.read(DOWNLOAD_CHUNK_BYTES), b""):
                git.update(chunk)
        return git.hexdigest() == blob
    return _digest_matches(path, sha.lower(), fresh=fresh, cancel_event=cancel_event)


def is_plugin_model_installed(model: dict, models_dir: Path) -> bool:
    try:
        # Most catalog models are not downloaded; skip the path checks for those.
        if not (Path(models_dir) / "plugins" / model["pool"] / model["id"]).is_dir():
            return False
        paths = plugin_model_file_paths(model, models_dir)
        manifest = _plugin_manifest_path(model, models_dir)
        if not paths or not manifest:
            return False
        if not manifest.exists():
            return all(p.is_file() and not p.is_symlink() and p.stat().st_size > 0 for p in paths)
        _check_file(manifest)
        with open(manifest, "rb", opener=_nofollow) as src:
            files = json.load(src)["files"]
        if not isinstance(files, list) or len(files) != len(paths) or not all(isinstance(f, dict) for f in files):
            return False
        records = {f["filename"]: f for f in files}
        return all(_plugin_file_matches(path, records[name]) for name, path in zip(model["hf_files"], paths))
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        return False


def _gated_hf_error(repo: str, code: int) -> str:
    return (
        f"Access denied (HTTP {code}) for {repo}. This is a gated Hugging Face model: "
        f"accept the license at https://huggingface.co/{repo} and launch Harness with "
        "HF_TOKEN set (https://huggingface.co/settings/tokens)."
    )


def inspect_hf_plugin_model(model: dict, token: str = "") -> dict:
    repo, rev = model.get("hf_repo"), model.get("hf_revision", "main")
    names = model.get("hf_files")
    if (not _valid_repo(repo) or not _valid_revision(rev) or not isinstance(names, list) or not names
            or not all(_relative_safe_path(n) for n in names) or len(set(names)) != len(names)):
        raise ValueError("Invalid plugin model source")
    source = urllib.parse.quote(repo)
    url = f"https://huggingface.co/api/models/{source}/revision/{rev}?blobs=true"
    try:
        with _hf_open(url, token or _hf_token(), {"Accept": "application/json"}, 30) as resp:
            data = json.loads(resp.read(32 * 1024**2))
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise ValueError(_gated_hf_error(repo, exc.code)) from None
        raise
    if not isinstance(data, dict) or not isinstance(data.get("siblings"), list):
        raise ValueError("Invalid Hugging Face model metadata")
    siblings = {f["rfilename"]: f for f in data["siblings"]
                if isinstance(f, dict) and isinstance(f.get("rfilename"), str)}
    files = []
    for name in names:
        entry = siblings.get(name)
        if not entry:
            raise ValueError(f"Missing Hugging Face file: {name}")
        is_lfs = entry.get("lfs") is not None
        lfs = entry.get("lfs") if is_lfs else {}
        if not isinstance(lfs, dict):
            raise ValueError(f"Invalid LFS metadata for {name}")
        size = lfs.get("size", entry.get("size"))
        if type(size) is not int or size <= 0 or size != entry.get("size", size):
            raise ValueError(f"Invalid file size for {name}")
        sha = ""
        for candidate in (lfs.get("oid"), lfs.get("sha256"), entry.get("sha256")):
            if isinstance(candidate, str) and re.fullmatch(r"(?:sha256:)?[a-fA-F0-9]{64}", candidate):
                sha = candidate.removeprefix("sha256:").lower()
                break
        small_text = (not is_lfs and size < 2 * 1024**2
                      and Path(name).suffix.lower() in (".json", ".yaml", ".yml", ".txt", ".md", ".cfg"))
        blob = entry.get("blobId")
        blob = blob if not is_lfs and isinstance(blob, str) and re.fullmatch(r"[a-f0-9]{40}", blob) else ""
        files.append({"filename": name, "size_bytes": size, "sha256": sha, "git_sha1": blob,
                      "url": f"https://huggingface.co/{source}/resolve/{rev}/{urllib.parse.quote(name)}",
                      "is_lfs": is_lfs, "verified": bool(sha or blob) or small_text})
    return {"repo": repo, "revision": rev, "gated": bool(data.get("gated") or model.get("gated")),
            "files": files, "size_bytes": sum(f["size_bytes"] for f in files),
            "all_verified": all(f["verified"] for f in files)}


def install_model_runtime(model: dict) -> None:
    """Install a downloaded 3D/audio model's dependencies."""
    import harness_plugins as hp
    try:
        if hp.model_runtime_profile(model)[0]:
            print("Checking what this model needs to run...")
            hp.ensure_model_runtime(model, log=print)
    except (OSError, ValueError) as exc:
        print(f"Dependencies failed to install: {exc}")


def download_plugin_model(model: dict, models_dir: Path, *, confirmed: bool = False,
                          progress_cb=None, cancel_event=None, status_cb=None) -> bool:
    report = status_cb or print
    total = completed = 0
    last_print = 0.0

    def progress(stage, current=0, speed=0.0):
        nonlocal last_print
        if progress_cb:
            progress_cb(completed + current, total, speed, stage)
        elif not confirmed and stage == "downloading" and time.monotonic() - last_print >= 0.2:
            last_print = time.monotonic()
            print(f"\r  {(completed + current) / total:6.1%}  {speed:6.1f} MB/s", end="", flush=True)
        elif not confirmed and stage == "verifying":
            print("\r  Verifying download...     ")

    def check_cancel():
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("Download cancelled (partial file kept for resume).")

    try:
        check_cancel()
        paths = plugin_model_file_paths(model, models_dir)
        manifest = _plugin_manifest_path(model, models_dir)
        if not paths or not manifest:
            raise ValueError("Unsafe plugin model paths")
        _check_file(manifest)
        if not confirmed and not _interactive_stdin():
            return False
        progress("metadata")
        token = _hf_token()
        info = inspect_hf_plugin_model(model, token)
        check_cancel()
        if not info["all_verified"]:
            raise ValueError("Hugging Face did not provide checksums to verify these files.")
        total = info["size_bytes"]
        if info["gated"] and not token:
            report("Gated model. Accept the repository terms and set HF_TOKEN if access is denied.")
        if not confirmed and not _ask_yes_no(f"Download {info['repo']} ({_format_bytes(total)})?", False):
            return False
        for dest, record in zip(paths, info["files"]):
            check_cancel()
            name, size = record["filename"], record["size_bytes"]
            part = dest.with_name(dest.name + ".part")
            meta = dest.with_name(dest.name + ".part.meta.json")

            def check_paths():
                if (_plugin_manifest_path(model, models_dir) != manifest
                        or _plugin_child(manifest.parent, name) != dest):
                    raise OSError("Plugin model path changed")
                for path in (dest, part, meta):
                    _check_file(path)

            check_paths()
            dest.parent.mkdir(parents=True, exist_ok=True)
            if (record["sha256"] or record.get("git_sha1")) and _plugin_file_matches(dest, record, cancel_event, fresh=True):
                completed += size
                continue
            report(f"Downloading {name} ({_format_bytes(size)})")
            check_cancel()
            check_paths()
            identity = {"url": record["url"], "size": size, "sha256": record["sha256"]}
            resp, offset = _resume_stream(record["url"], token, identity, part, meta)
            if resp is not None:
                with resp:
                    check_paths()
                    check_cancel()
                    if resp.status != (206 if offset else 200):
                        raise ValueError(f"Unexpected HTTP status {resp.status}")
                    if int(resp.headers.get("Content-Length", size - offset)) != size - offset:
                        raise ValueError(f"Unexpected response length for {name}")
                    reusable = part.stat().st_size if not offset and part.exists() else 0
                    if shutil.disk_usage(dest.parent).free + reusable < size - offset:
                        raise OSError("Insufficient disk space for plugin model")
                    if not offset:
                        part.unlink(missing_ok=True)
                        meta.unlink(missing_ok=True)
                        with open(meta, "x", encoding="utf-8", opener=_nofollow) as out:
                            json.dump({**identity, "etag": resp.headers.get("ETag")}, out)
                    downloaded = offset
                    start = time.monotonic()
                    with open(part, "ab" if offset else "xb", opener=_nofollow) as out:
                        st = os.fstat(out.fileno())
                        if st.st_nlink != 1 or st.st_size != offset:
                            raise OSError("Partial file changed")
                        for chunk in iter(lambda: resp.read(DOWNLOAD_CHUNK_BYTES), b""):
                            check_cancel()
                            downloaded += len(chunk)
                            if downloaded > size:
                                raise ValueError(f"Oversized response for {name}")
                            out.write(chunk)
                            speed = (downloaded - offset) / max(0.001, time.monotonic() - start) / 1024**2
                            progress("downloading", downloaded, speed)
            check_cancel()
            progress("verifying", size)
            check_paths()
            if not _plugin_file_matches(part, record, cancel_event, fresh=True):
                if part.stat().st_size >= size:
                    part.unlink()
                    meta.unlink(missing_ok=True)
                raise ValueError(f"Size or checksum mismatch for {name}")
            check_cancel()
            check_paths()
            _install_verified(part, dest, record["sha256"].lower())
            meta.unlink(missing_ok=True)
            completed += size
        check_cancel()
        if _plugin_manifest_path(model, models_dir) != manifest:
            raise OSError("Plugin model manifest path changed")
        records = [{"git_sha1": "", **{k: f[k] for k in ("filename", "size_bytes", "sha256", "git_sha1") if k in f}}
                   for f in info["files"]]
        tmp = tempfile.NamedTemporaryFile("w", dir=manifest.parent, delete=False)
        try:
            with tmp:
                json.dump({"files": records}, tmp)
            os.replace(tmp.name, manifest)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
        progress("done")
        report(f"Installed {model['id']} in {manifest.parent}")
        return True
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            report(f"ERROR: {_gated_hf_error(str(model.get('hf_repo') or ''), exc.code)}")
        else:
            report(f"ERROR: {exc}")
        return False
    except (ValueError, OSError, http.client.HTTPException) as exc:
        report(f"ERROR: {exc}")
        return False


def download_model(model: dict, models_dir: Path, *, confirmed: bool = False,
                   progress_cb=None, cancel_event=None, status_cb=None) -> bool:
    """Install an exact HF model, resuming only verifiable partial downloads."""
    def report(message, *, file=None):
        if status_cb is not None:
            status_cb(message)
        if not confirmed or status_cb is None:
            if message.lstrip().startswith(("ERROR:", "WARNING:")):
                notice(message, file=file)
            else:
                print(message, file=file)

    def progress(stage, downloaded=0, total=0, speed=0.0):
        if progress_cb is not None:
            progress_cb(downloaded, total, speed, stage)

    def cancelled():
        if cancel_event is not None and cancel_event.is_set():
            report("Download cancelled (partial file kept for resume).")
            return True
        return False

    dest = model_file_path(model, models_dir)
    source = resolve_hf_source(model)
    if dest is None or source is None:
        report(f"ERROR: Unsafe path or invalid source: {model.get('hf_repo')} / {model.get('hf_file')}", file=sys.stderr)
        return False
    repo, filename, url = source
    shard_dests = model_shard_paths(model, models_dir)
    if not shard_dests or shard_dests[0] != dest:
        report(f"ERROR: Unsafe shard paths for {repo}", file=sys.stderr)
        return False

    token = _hf_token()
    current_part = dest.with_suffix(dest.suffix + ".part")
    current_url = url
    current_file = filename

    def check_shard_paths(s_dest: Path, s_part: Path, s_meta: Path):
        root = Path(models_dir).resolve()
        if s_dest.is_symlink() or not s_dest.resolve().is_relative_to(root):
            raise OSError("Model path changed or escaped the models directory")
        for path in (s_dest, s_part, s_meta):
            _check_file(path)

    try:
        for s_dest in shard_dests:
            s_part = s_dest.with_suffix(s_dest.suffix + ".part")
            check_shard_paths(s_dest, s_part, s_part.with_suffix(".part.meta.json"))
        _shard_manifest_path(model, models_dir)
        if not confirmed and not _interactive_stdin():
            report("WARNING: Download requires interactive confirmation.")
            return False
        progress("metadata")
        if cancelled():
            return False
        info = inspect_hf_model(model, token)
        revision = info["revision"]
        total_all_bytes = info["size_bytes"]
        shard_meta_list = [(s["filename"], path, s["url"], s["size_bytes"], s["sha256"])
                           for s, path in zip(info["shards"], shard_dests)]
        min_b = MIN_SHARD_GGUF_BYTES if len(shard_dests) > 1 else MIN_VALID_GGUF_BYTES
        if not confirmed:
            section(f"Download {model['label']} from Hugging Face")
            src_label = f"{repo}@{revision} / {filename}"
            if len(shard_dests) > 1:
                src_label += f" (+{len(shard_dests) - 1} shards)"
            field("Source", src_label)
            field("Target", short_path(dest.parent if len(shard_dests) > 1 else dest))
            field("Size", _format_bytes(total_all_bytes))
        if not info["all_verified"]:
            if len(shard_dests) > 1:
                raise ValueError("Refusing unverified download: every shard needs a published or pinned SHA256.")
            if os.environ.get("HARNESS_ALLOW_UNVERIFIED_MODEL") != "1":
                raise ValueError(
                    "Refusing unverified download: no published SHA256 digest in Hugging Face metadata. "
                    "Set HARNESS_ALLOW_UNVERIFIED_MODEL=1 to allow unverified downloads."
                )
            report("WARNING: No published SHA256. Only file size and GGUF structure can be verified.")
            if not confirmed and not _ask_yes_no("Proceed with UNVERIFIED model download?", default_yes=False):
                return False
        if not confirmed:
            profile = hhw.load_hardware_profile()
            if profile and not hhw.evaluate_model({**model, "size_gib": total_all_bytes / 1024**3}, profile)["fits"]:
                _explain_memory(profile)
                report("WARNING: Too Big for available memory. This model may fail to load.")
            if not _ask_yes_no(f"Download {_format_bytes(total_all_bytes)} now?", default_yes=False):
                return False

        dest.parent.mkdir(parents=True, exist_ok=True)
        needed_bytes = 0
        for _, path, _, size, digest in shard_meta_list:
            if digest and _verify_file_sha256(path, size, digest, min_b, fresh=True):
                continue
            # A resumable partial already occupies part of the space this shard needs.
            part = path.with_suffix(path.suffix + ".part")
            needed_bytes += size - (min(part.stat().st_size, size) if part.is_file() else 0)
        free = shutil.disk_usage(dest.parent).free
        if needed_bytes and confirmed and free < needed_bytes + 512 * 1024**2:
            raise OSError(f"Insufficient disk space: need {_format_bytes(needed_bytes + 512 * 1024**2)}, "
                          f"available {_format_bytes(free)}")
        if needed_bytes and not confirmed and free < needed_bytes + 1024**3:
            if not _ask_yes_no("Low disk space. Continue anyway?", default_yes=False):
                return False
        if cancelled():
            return False

        completed_bytes = 0
        for idx_s, (s_file, s_dest, s_url, s_bytes, digest) in enumerate(shard_meta_list, start=1):
            part = s_dest.with_suffix(s_dest.suffix + ".part")
            meta = part.with_suffix(".part.meta.json")
            current_part, current_url, current_file = part, s_url, s_file
            check_shard_paths(s_dest, part, meta)
            if digest and _verify_file_sha256(s_dest, s_bytes, digest, min_b):
                completed_bytes += s_bytes
                continue
            if len(shard_meta_list) > 1:
                report(f"Downloading shard {idx_s}/{len(shard_meta_list)}: {s_dest.name} ({_format_bytes(s_bytes)})")
            identity = {"url": s_url, "size": s_bytes, "sha256": digest}
            resp, offset = _resume_stream(s_url, token, identity, part, meta)
            if resp is not None:
                with resp:
                    if resp.status != (206 if offset else 200):
                        raise ValueError(f"Unexpected HTTP status {resp.status}")
                    _check_binary(resp, s_bytes - offset)
                    check_shard_paths(s_dest, part, meta)
                    if cancelled():
                        return False
                    if offset:
                        report(f"Resuming from {_format_bytes(offset)}...")
                    else:
                        meta.unlink(missing_ok=True)
                        part.unlink(missing_ok=True)
                        with open(meta, "x", encoding="utf-8", opener=_nofollow) as out:
                            json.dump({**identity, "etag": resp.headers.get("ETag")}, out)
                    downloaded = offset
                    start_time = time.monotonic()
                    session_bytes = 0
                    last_print = 0.0

                    with open(part, "ab" if offset else "xb", opener=_nofollow) as out:
                        if os.fstat(out.fileno()).st_size != offset or os.fstat(out.fileno()).st_nlink != 1:
                            raise OSError("Partial file changed")
                        progress("downloading", completed_bytes + offset, total_all_bytes)
                        while True:
                            if cancelled():
                                return False
                            chunk = resp.read(DOWNLOAD_CHUNK_BYTES)
                            if not chunk:
                                break
                            if downloaded + len(chunk) > s_bytes or (not downloaded and chunk[:4] != b"GGUF"):
                                out.close()
                                part.unlink()
                                meta.unlink()
                                raise ValueError("Invalid GGUF header or oversized response")
                            out.write(chunk)
                            n = len(chunk)
                            downloaded += n
                            session_bytes += n
                            now = time.monotonic()
                            if now - last_print >= 0.2:
                                elapsed = max(now - start_time, 0.001)
                                speed_bps = session_bytes / elapsed
                                speed_mbps = speed_bps / (1024 * 1024)
                                overall_done = completed_bytes + downloaded
                                progress("downloading", overall_done, total_all_bytes, speed_mbps)
                                last_print = now
                                if confirmed:
                                    continue
                                if total_all_bytes > 0:
                                    pct = min(overall_done * 100.0 / total_all_bytes, 100.0)
                                    bar_w = max(6, min(24, _width() - 60))
                                    filled = int(bar_w * pct / 100.0)
                                    full, empty = ("━", "─") if _unicode() else ("#", "-")
                                    bar = rgb(full * filled, *GLACIER) + empty * (bar_w - filled)
                                    eta = _format_eta((total_all_bytes - overall_done) / speed_bps) if speed_bps > 0 else "--:--"
                                    line = (
                                        f"\r  [{bar}] {pct:5.1f}%  "
                                        f"{_format_bytes(overall_done)} / {_format_bytes(total_all_bytes)}  "
                                        f"{speed_mbps:5.1f} MB/s  ETA {eta}   "
                                    )
                                else:
                                    line = f"\r  {_format_bytes(overall_done)}  {speed_mbps:5.1f} MB/s   "
                                sys.stdout.write(line if sys.stdout.isatty() else line.strip() + "\n")
                                sys.stdout.flush()

            if cancelled():
                return False
            if not confirmed:
                print("")
            check_shard_paths(s_dest, part, meta)
            final_size = part.stat().st_size
            if final_size != s_bytes:
                raise OSError(f"Incomplete download ({final_size} of {s_bytes} bytes)")
            progress("verifying", completed_bytes + final_size, total_all_bytes)
            if cancelled():
                return False
            with open(part, "rb", opener=_nofollow) as src:
                valid = src.read(4) == b"GGUF"
                if valid and digest:
                    report(f"Verifying SHA256 ({s_dest.name})..." if len(shard_meta_list) > 1 else "Verifying SHA256...")
                    src.seek(0)
                    sha = hashlib.sha256()
                    for chunk in iter(lambda: src.read(DOWNLOAD_CHUNK_BYTES), b""):
                        if cancelled():
                            return False
                        sha.update(chunk)
                    valid = sha.hexdigest() == digest
            if valid and idx_s == 1 and hhw.read_gguf_metadata(part) is None:
                valid = False
            check_shard_paths(s_dest, part, meta)
            if cancelled():
                return False
            if not valid:
                part.unlink()
                meta.unlink()
                raise ValueError("GGUF metadata or SHA256 mismatch. Removed corrupt download.")
            meta.unlink()
            _install_verified(part, s_dest, digest)
            completed_bytes += final_size

        if info["all_verified"]:
            _write_shard_manifest(model, models_dir, info["shards"])
        progress("done", total_all_bytes, total_all_bytes)
        if status_cb is not None:
            status_cb(f"Installed {model['label']} at {dest}")
        if not confirmed:
            print(f"  {status_badge(True)} {model['label']} ({_format_bytes(total_all_bytes)}) -> {short_path(dest)}")
            print(
                f"Tip: Run 'harness bench --local-model {model['id']}' "
                "(or Tests & Benchmarks) to optimize speed for your computer."
            )
        return True

    except KeyboardInterrupt:
        report(f"\nDownload paused. Partial file kept at:\n  {current_part}\nRe-run to resume.")
        return False
    except urllib.error.HTTPError as exc:
        report(
            f"\nERROR: Hugging Face download failed (HTTP {exc.code}: {exc.reason}).\n"
            f"URL: {current_url}\nPartial file (if any) kept at {current_part} for resume.",
            file=sys.stderr,
        )
        return False
    except (OSError, ValueError, RecursionError, http.client.HTTPException) as exc:
        report(f"ERROR: Cannot install {repo} / {current_file}: {exc}", file=sys.stderr)
        return False


def print_doctor(workspace: Path, models_dir: Path) -> None:
    os_name = f"{platform.system()} {platform.release()} ({platform.machine()})"
    opencode = find_opencode()
    llama_rt = find_llama_runtime()
    llama_bench = find_llama_bench()
    uvx = find_uvx()
    pandoc = find_pandoc()
    typst = find_typst()
    installed = get_installed_models(models_dir)
    downloadable = [m for m in LOCAL_MODELS if is_model_downloadable(m)]
    hw_profile = hhw.load_hardware_profile()

    section("Harness Environment Doctor")
    field("Workspace", short_path(workspace))
    field("OS", os_name)
    field("Python", f"{platform.python_version()} ({short_path(sys.executable)})")
    field("CPU Threads", f"{detect_threads()} (default for llama.cpp)")
    field("OpenCode", status_badge(bool(opencode), short_path(opencode) if opencode else "", fix="run 'harness setup'"))
    field("llama.cpp", status_badge(bool(llama_rt), short_path(llama_rt[2]) if llama_rt else "", fix="run 'harness setup'"))
    field("llama-bench", status_badge(bool(llama_bench), short_path(llama_bench[2]) if llama_bench else "", "speed benchmark", "run 'harness setup'"))
    field("uv / uvx", status_badge(bool(uvx), short_path(uvx) if uvx else "", fix="run 'harness setup'"))
    field("pandoc", status_badge(bool(pandoc), short_path(pandoc) if pandoc else "", "document export", "run 'harness setup'"))
    field("typst", status_badge(bool(typst), short_path(typst) if typst else "", "PDF export", "run 'harness setup'"))
    if IS_WINDOWS:
        d_ok = (_windows_desktop_dir() / "Harness.lnk").exists()
        p_dir = _windows_start_menu_programs_dir()
        s_ok = (p_dir / "Harness.lnk").exists() if p_dir is not None else False
        field("Shortcuts", f"Desktop {status_badge(d_ok)}  Start menu {status_badge(s_ok)}")
    elif IS_LINUX:
        field("Shortcuts", status_badge(shortcut_exists(workspace)))

    free_str = "unknown"
    probe_dir = models_dir if models_dir.exists() else Path.home()
    try:
        usage = shutil.disk_usage(probe_dir)
        free_str = f"{_format_bytes(usage.free)} free"
    except OSError:
        pass
    field("Models Dir", f"{short_path(models_dir)} ({free_str})")

    section("Hardware Profile")
    if hw_profile:
        field("Hardware", hardware_summary(hw_profile))
        bw_parts = [f"CPU ~{hw_profile.get('cpu_bw_gbs')} GB/s"]
        if hw_profile.get("gpu_has_compute"):
            bw_parts.append(f"GPU ~{hw_profile.get('gpu_bw_gbs')} GB/s")
        bw_parts.append(f"Tested {hw_profile.get('tested_at')}")
        print("  " + " | ".join(bw_parts))
    else:
        print("  (not tested yet - run 'harness bench')")

    section(f"Installed Local Models ({len(installed)})")
    if installed:
        for m in installed:
            if m.get("single_launcher") and has_launcher_installed(m):
                size_str = "local launcher"
            else:
                p = model_file_path(m, models_dir)
                size_str = _format_bytes(p.stat().st_size) if p and p.exists() else "?"
            print(display(f"  {status_badge(True)} {clipped(m['id'], 24):24s} {clipped(m['label'], 26):26s} ({size_str})"))
    else:
        print("  (none installed yet - run 'harness models' or 'harness setup')")

    field("Catalog", f"{len(downloadable)} models on Hugging Face (browse with 'harness models')")
    print("")


def _explain_memory(profile: dict) -> None:
    total = profile.get("ram_total_gib")
    ram = profile.get("ram_avail_gib")
    if isinstance(total, (int, float)) and isinstance(ram, (int, float)):
        ram_text = f"{ram:.2f} GiB free of {total:.1f} GiB"
    elif isinstance(ram, (int, float)):
        ram_text = f"{ram:.2f} GiB"
    else:
        ram_text = "unknown"
    field("RAM", ram_text)
    if profile.get("gpu_has_compute"):
        vram = profile.get("vram_free_gib")
        field("Free VRAM", f"{vram:.2f} GiB" if isinstance(vram, (int, float)) else "unknown")
    print("  Too Big means the model + context exceed usable memory after OS reserves.")


def run_model_installer_menu(
    models_dir: Path,
    on_model_installed: Optional[Callable[[str], None]] = None,
    hw_profile: Optional[dict] = None,
    compute_override: str = "auto",
) -> Optional[str]:
    """Interactive catalog selector/downloader with hardware-aware recommendations & tier tabs."""
    try:
        import harness_plugins as hp
        pools = hp.get_plugin_model_pools(include_catalog_fallback=True)
    except Exception as exc:
        notice(f"WARNING: Plugin model lists are unavailable: {exc}", file=sys.stderr)
        pools = []
    pool_index = 0
    downloadable = [m for m in LOCAL_MODELS if is_model_downloadable(m)]
    profile = hw_profile if hw_profile is not None else hhw.load_hardware_profile()
    last_installed: Optional[str] = None
    active_tab = "r" if profile is not None else "a"
    search_query = ""

    tab_to_tier = {
        "1": "1-Tiny",
        "2": "2-Small",
        "3": "3-Medium",
        "4": "4-Mid",
        "5": "5-Large",
        "6": "6-XL",
        "7": "7-Frontier",
    }
    tier_to_num = {v: k for k, v in tab_to_tier.items()}

    while True:
        clear_screen()
        if pool_index:
            pool = pools[pool_index - 1]
            print_banner(clear=False)
            section(pool["label"])
            field("Save folder", short_path(models_dir / "plugins" / pool["pool"]))
            for idx, model in enumerate(pool["models"], 1):
                status = "Installed" if is_plugin_model_installed(model, models_dir) else "Available"
                gated = " · Gated (HF_TOKEN)" if model["gated"] else ""
                option(idx, f"{model['label']} · {model['task']} · {model['size_gib']:g} GiB · "
                            f"{model['vram_hint']} · {status}{gated}")
            next_label = pools[pool_index]["label"] if pool_index < len(pools) else "LLM Models (GGUF)"
            print(f"  [p] Switch to {next_label}    [s] Back")
            try:
                raw = read_prompt("Download number or choice: ").strip().lower()
            except (EOFError, OSError, ValueError):
                break
            if raw in ("", "s", "skip", "b", "back", "q", "quit"):
                break
            if raw == "p":
                pool_index = (pool_index + 1) % (len(pools) + 1)
            elif raw.isdecimal() and len(raw) <= 9 and 1 <= int(raw) <= len(pool["models"]):
                chosen_model = pool["models"][int(raw) - 1]
                if download_plugin_model(chosen_model, models_dir):
                    install_model_runtime(chosen_model)
                pause_enter()
            continue
        badges: dict[str, str] = {}
        recs: list[tuple[dict, dict, str]] = []
        if profile is not None:
            recs = hhw.recommend_models(downloadable, profile, compute_override=compute_override, limit=8)
            badges = {m["id"]: b for m, _ev, b in recs}
            if active_tab == "r" and not recs and not search_query:
                active_tab = "1"

        if search_query:
            q_low = search_query.lower()
            shown = [
                m
                for m in downloadable
                if q_low in str(m.get("id", "")).lower()
                or q_low in str(m.get("label", "")).lower()
                or q_low in str(m.get("role", "")).lower()
            ]
            heading = f"Search: '{search_query}' ({len(shown)} match(es))"
        elif active_tab == "r" and profile is not None:
            shown = [m for m, _ev, _b in recs]
            heading = f"Recommended for Your Hardware ({len(shown)} of {len(downloadable)})"
        elif active_tab in tab_to_tier:
            tier_key = tab_to_tier[active_tab]
            shown = [m for m in downloadable if m.get("tier") == tier_key]
            heading = f"Tier {active_tab}: {TIER_LABELS[tier_key]}"
        else:
            tier_rank = {tier: idx for idx, tier in enumerate(TIER_LABELS)}
            shown = sorted(
                downloadable,
                key=lambda m: tier_rank.get(str(m.get("tier") or ""), len(tier_rank)),
            )
            heading = f"All Downloadable Models ({len(downloadable)})"

        print_banner(clear=False)
        section(f"Download Offline AI Models — {heading}")
        if pools:
            print(f"  LLM Models (GGUF)    [p] Switch to {pools[0]['label']}")
        if profile is not None:
            field("Hardware", hardware_summary(profile))
        field("Save folder", short_path(models_dir))
        avail = _width()

        def _tab_label(key: str, text: str) -> str:
            if not search_query and active_tab == key:
                return rgb(text, *MINT, bold=True)
            return rgb(text, *LAVENDER)

        t_rec = _tab_label("r", "[r] Recommended")
        t_all = _tab_label("a", f"[a] All ({len(downloadable)})")
        t_tiers = [
            _tab_label("1", "[t1] Tiny 1-2.3B"),
            _tab_label("2", "[t2] Small 3-4.5B"),
            _tab_label("3", "[t3] Med 7-8.2B"),
            _tab_label("4", "[t4] Mid 9-16B"),
            _tab_label("5", "[t5] Large 20-35B"),
            _tab_label("6", "[t6] XL 36-119B"),
            _tab_label("7", "[t7] Frontier 120B+"),
        ]
        if avail >= 148:
            print(f"\n  {t_rec}  {t_all}  |  " + "  ".join(t_tiers) + "\n")
        elif avail >= 108:
            print(f"\n  {t_rec}   {t_all}")
            print("  " + "  ".join(t_tiers) + "\n")
        else:
            print(f"\n  {t_rec}   {t_all}")
            print("  " + "   ".join(t_tiers[:4]))
            print("  " + "   ".join(t_tiers[4:]) + "\n")

        eval_map: dict[str, dict] = {}
        rows: list[dict] = []
        for idx, m in enumerate(shown, start=1):
            installed = is_model_installed(m, models_dir)
            size_str = f"{m['size_gib']:.2f} GiB" if m.get("size_gib") else "unknown"
            status = "[INSTALLED]" if installed else "[Install]"
            if profile is not None:
                ev = hhw.evaluate_model(m, profile, compute_override=compute_override)
                eval_map[m["id"]] = ev
                mode_str = "Combo" if ev["mode"] == "Combined" else ev["mode"]
                if not ev["fits"]:
                    speed_full = display("—")
                    speed_short = speed_full
                else:
                    speed_full = ev["speed_display"]
                    speed_short = speed_full.split("(")[-1].rstrip(")") if "(" in speed_full else speed_full
            else:
                mode_str = "-"
                speed_full = str(m.get("speed") or "-")
                speed_short = speed_full
            role_str = str(m.get("role") or "")
            tools_ok = model_supports_tools(m, models_dir if installed else None)
            badge = badges.get(m["id"], "")
            if badge:
                role_str = f"[{badge}] {role_str}"
            if not tools_ok:
                role_str = ("[TOOLS UNKNOWN] " if m.get("tools") is None else "[NO TOOLS] ") + role_str
            rows.append({
                "idx": idx,
                "model": m,
                "label": display(m["label"]),
                "size": size_str,
                "status": status,
                "mode": mode_str,
                "speed_full": speed_full,
                "speed_short": speed_short,
                "role": display(role_str),
            })

        if any(not ev["fits"] for ev in eval_map.values()) or (active_tab == "r" and profile and not rows):
            _explain_memory(profile)
        if not rows:
            print("  (No models matched your filter. Enter 'a' to show all models.)")
        else:
            w_model = max(len("Model"), max(len(r["label"]) for r in rows))
            w_size = max(len("Size"), max(len(r["size"]) for r in rows))
            w_status = max(len("Status"), max(len(r["status"]) for r in rows))
            w_mode = max(len("Mode"), max(len(r["mode"]) for r in rows))
            w_speed_full = max(len("Speed"), max(len(r["speed_full"]) for r in rows))
            w_speed_short = max(len("Speed"), max(len(r["speed_short"]) for r in rows))
            w_role_nat = max(len("Role"), max(len(r["role"]) for r in rows))

            fixed_base = 6 + w_model + w_size + w_status + w_mode
            role_floor_full = min(w_role_nat, 34)
            role_floor_short = min(w_role_nat, 24)

            if avail >= fixed_base + w_speed_full + role_floor_full + 5 * 2:
                use_full_speed, gap, sub_role = True, 2, False
            elif avail >= fixed_base + w_speed_short + role_floor_short + 5 * 2:
                use_full_speed, gap, sub_role = False, 2, False
            elif avail >= fixed_base + w_speed_short + role_floor_short + 5 * 1:
                use_full_speed, gap, sub_role = False, 1, False
            elif avail >= fixed_base + w_speed_short + 4 * 2:
                use_full_speed, gap, sub_role = False, 2, True
            elif avail >= fixed_base + w_speed_short + 4 * 1:
                use_full_speed, gap, sub_role = False, 1, True
            else:
                use_full_speed, gap, sub_role = False, 1, False

            w_speed = w_speed_full if use_full_speed else w_speed_short
            catalog = MenuTable(
                ("Model", w_model),
                ("Size", w_size),
                ("Status", w_status),
                ("Mode", w_mode),
                ("Speed", w_speed),
                ("Role", 18),
                expand="Model" if sub_role else "Role",
                gap=gap,
                wrap_last=not sub_role,
                sub_last=sub_role,
            )

            current_tier: Optional[str] = None
            for r in rows:
                m = r["model"]
                if active_tab == "a" and not search_query:
                    m_tier = str(m.get("tier") or "")
                    if m_tier in TIER_LABELS and m_tier != current_tier:
                        if current_tier is not None:
                            print("")
                        current_tier = m_tier
                        t_num = tier_to_num.get(m_tier, "")
                        print(rgb(display(f"  Tier {t_num}  {TIER_LABELS[m_tier]}"), *MINT, bold=True))
                speed_val = r["speed_full"] if use_full_speed else r["speed_short"]
                catalog.row(r["idx"], r["label"], r["size"], r["status"], r["mode"], speed_val, r["role"])

        print("\n  Type a number to download (e.g. 2 or 1,3), a filter (a/r/t1-t7 or search word),")
        print("  or 's' to go back.")
        try:
            raw = read_prompt("Choice: ").strip().lower()
        except (EOFError, OSError, ValueError):
            break

        if not raw or raw in ("s", "skip", "b", "back", "q", "quit"):
            break
        if pools and raw == "p":
            pool_index = 1
            continue
        if raw in ("r", "a"):
            search_query = ""
            active_tab = raw
            continue
        if raw in ("t1", "t2", "t3", "t4", "t5", "t6", "t7"):
            search_query = ""
            active_tab = raw[1]
            continue

        parts = [p.strip() for p in raw.split(",") if p.strip()]
        if all(part.isdecimal() and len(part) <= 9 for part in parts):
            selected: list[dict] = []
            valid = True
            for part in parts:
                n = int(part)
                if n < 1 or n > len(shown):
                    valid = False
                    break
                m = shown[n - 1]
                if m not in selected:
                    selected.append(m)
            if not valid or not selected:
                notice(f"WARNING: Invalid model number. Enter 1-{len(shown)}, comma-separated numbers, filter, or 's'.")
                pause_enter()
                continue
        else:
            search_query = raw
            continue

        attempted = False
        for m in selected:
            if m.get("tools") is False:
                notice(
                    f"\nWARNING: {m['label']} cannot use agent tools "
                    "(file editing, web search, and helper agents will not work with this model)."
                )
                if not _ask_yes_no("Download anyway?", default_yes=False):
                    continue
            ev = eval_map.get(m["id"])
            if ev is not None and not ev["fits"]:
                notice(
                    f"\nWARNING: {m['label']} (~{float(m.get('size_gib') or 0):.1f} GiB) "
                    "may be too large for your computer's memory (RAM/GPU) and could run slowly or fail to load."
                )
                if not _ask_yes_no("Download anyway?", default_yes=False):
                    continue
            attempted = True
            ok = download_model(m, models_dir)
            if ok:
                last_installed = m["id"]
                if on_model_installed is not None:
                    on_model_installed(m["id"])

        if attempted and not last_installed:
            pause_enter()
        elif attempted:
            if not _ask_yes_no("\nDownload another model?", default_yes=False):
                break

    return last_installed


def _setup_desktop_app() -> bool:
    env = _setup_env()
    probe = ["-c", "from PySide6.QtWidgets import QApplication"]
    try:
        result = subprocess.run([sys.executable, *probe], env=env, capture_output=True, text=True, errors="replace")
        if result.returncode and "No module named 'PySide6'" in result.stderr:
            uv = shutil.which("uv", path=env.get("PATH"))
            if not uv:
                notice("WARNING: Install uv or PySide6-Essentials to use the Desktop App.")
                return False
            print("  Downloading visual Desktop App components...")
            result = subprocess.run(
                [uv, "run", "--no-project", "--no-config", "--with", "PySide6-Essentials==6.12.1", "python", *probe],
                env=env, capture_output=True, text=True, errors="replace",
            )
    except OSError as exc:
        notice(f"WARNING: Could not check the Desktop App: {exc}")
        return False
    if result.returncode:
        detail = result.stderr.strip() or f"exit code {result.returncode}"
        notice(f"WARNING: QtWidgets could not load: {detail}")
        if IS_LINUX:
            for lib, package in (("libEGL.so", "libegl1"), ("libGL.so", "libgl1"),
                                 ("libxkbcommon.so", "libxkbcommon0"), ("libxcb.so", "libxcb1")):
                if lib in detail:
                    notice(f"Install {package} on Debian/Ubuntu and retry setup.")
        return False
    print("  " + status_badge(True) + " Visual Desktop App components loaded.")
    return True


def run_setup_wizard(
    workspace: Path,
    models_dir: Path,
    on_model_installed: Optional[Callable[[str], None]] = None,
    force: bool = False,
) -> Optional[str]:
    """First-run installer wizard: hardware test + tools + shortcuts + GUI + model download."""
    if not _interactive_stdin():
        notice("WARNING: Setup requires interactive input. Skipping installation.")
        return None
    print_banner()
    section("First-run setup")
    print("Let's get Harness ready on this computer (5 quick steps):")
    option(1, "Hardware check (measures your computer's speed & memory)")
    option(2, "Core tools (AI engine, local model runner & document export)")
    option(3, "App icon & terminal shortcut")
    option(4, "Visual Desktop App (optional windowed interface)")
    option(5, "Download an offline AI model (optional)")
    print("")

    # Ensure default Harness Projects folder exists outside the repo
    try:
        proj_dir = default_projects_dir()
        proj_dir.mkdir(parents=True, exist_ok=True)
        print(f"Projects folder ready: {proj_dir}\n")
    except OSError as exc:
        notice(f"WARNING: Could not create projects folder: {exc}", file=sys.stderr)

    # Step 1/5: Hardware test
    section("Step 1/5 — Hardware Check")
    hw_profile = hhw.load_hardware_profile()
    llama_rt = find_llama_runtime()
    llama_bench_rt = find_llama_bench()
    installed_now = get_installed_models(models_dir)
    if hw_profile is None or force:
        hw_profile = hhw.run_hardware_test(
            llama_server_rt=llama_rt,
            llama_bench_rt=llama_bench_rt,
            installed_models=installed_now,
            models_dir=models_dir,
            threads=detect_threads(),
            run_live_bench=bool(installed_now and llama_bench_rt),
            verbose=True,
        )
    else:
        field("Saved hardware", hardware_summary(hw_profile))

    # Step 2/5: Environment prerequisites
    has_opencode = find_opencode() is not None
    has_llama = find_llama_runtime() is not None
    has_uvx = find_uvx() is not None
    has_pandoc = find_pandoc() is not None
    has_typst = find_typst() is not None
    installed_new_llama = False

    section("Step 2/5 — Core Tools")
    field("OpenCode v2", f"{status_badge(has_opencode)}  (AI coding engine)")
    field("llama.cpp", f"{status_badge(has_llama)}  (runs local AI models)")
    field("uv / uvx", f"{status_badge(has_uvx)}  (web tools & Desktop App helper)")
    field("pandoc", f"{status_badge(has_pandoc)}  (Word & PDF document export)")
    field("typst", f"{status_badge(has_typst)}  (PDF document export)")

    missing_any = not (has_opencode and has_llama and has_uvx and has_pandoc and has_typst)
    if missing_any or force:
        if missing_any:
            if _ask_yes_no("\nDownload and install the missing Harness tools listed above now?", default_yes=True):
                if not has_opencode:
                    install_opencode()
                if not has_llama:
                    if install_llama_cpp():
                        installed_new_llama = True
                if not has_uvx:
                    install_uv()
                if not has_pandoc:
                    install_pandoc()
                if not has_typst:
                    install_typst()
        elif force:
            print("\nAll required Harness tools are already installed.")
            if _ask_yes_no("Re-download and reinstall these tools anyway?", default_yes=False):
                install_opencode()
                if install_llama_cpp():
                    installed_new_llama = True
                install_uv()
                install_pandoc()
                install_typst()

    if installed_new_llama:
        print("\nUpdating hardware check with the newly installed local AI runner...")
        hw_profile = hhw.run_hardware_test(
            llama_server_rt=find_llama_runtime(),
            llama_bench_rt=find_llama_bench(),
            installed_models=get_installed_models(models_dir),
            models_dir=models_dir,
            threads=detect_threads(),
            run_live_bench=False,
            verbose=True,
        )

    # Step 3/5: OS shortcut / PATH integration
    section("Step 3/5 — App Icon & Terminal Shortcut")
    if IS_WINDOWS:
        if not shortcut_exists(workspace) or force:
            if _ask_yes_no("Create Desktop and Start Menu shortcuts?"):
                install_os_shortcuts(workspace)
        else:
            print("  Desktop & Start Menu shortcuts are already set up.")
    elif IS_LINUX:
        if not shortcut_exists(workspace) or force:
            if _ask_yes_no(
                "Add Harness to your Applications menu and let you type 'harness' in any terminal?",
                default_yes=True,
            ):
                install_os_shortcuts(workspace)
        else:
            print("  Applications menu icon & 'harness' terminal command are already set up.")
    else:
        print("  Not needed on this platform.")

    # Step 4/5: Optional Desktop GUI (PySide6)
    section("Step 4/5 — Visual Desktop App (Default)")
    env_cfg = _load_harness_env()
    if not env_cfg.get("INTERFACE") or force:
        install_gui = _ask_yes_no(
            "Install the visual Desktop App (default windowed interface) now? "
            "(Say no to use the text menu in terminal)",
            default_yes=True,
        )
        if install_gui:
            pyside_ok = _setup_desktop_app()
            if not pyside_ok:
                notice("WARNING: Visual Desktop App could not be set up. Using the terminal text menu as fallback.")
            chosen_iface = "frontend" if pyside_ok else "cli"
            _save_harness_env_key("INTERFACE", chosen_iface)
            field("Default mode", "Visual Desktop App" if chosen_iface == "frontend" else "Terminal text menu")
        else:
            _save_harness_env_key("INTERFACE", "cli")
            print("  Using the terminal text menu (you can switch to the visual Desktop App anytime in Settings).")
    else:
        saved_iface = env_cfg.get("INTERFACE", "frontend")
        field("Saved mode", {"frontend": "Visual Desktop App", "cli": "Terminal text menu"}.get(saved_iface, saved_iface))

    # Step 5/5: Starter / recommended model download (optional)
    installed = get_installed_models(models_dir)
    selected_model: Optional[str] = None
    if len(installed) == 0 or force:
        section(f"Step 5/5 — Offline AI Models ({len(installed)} installed, optional)")
        if _ask_yes_no(
            "Download an offline AI model to run on this computer now? "
            "(Optional — skip if you plan to connect an API key or download later)",
            default_yes=False,
        ):
            selected_model = run_model_installer_menu(
                models_dir,
                on_model_installed=on_model_installed,
                hw_profile=hw_profile,
            )
        else:
            print("  Skipped model download. You can connect a cloud API key or download offline models anytime from the main menu.")
    else:
        section(f"Step 5/5 — Offline AI Models: {len(installed)} already installed.")

    still_missing = [
        name
        for name, ok in (
            ("OpenCode v2", find_opencode() is not None),
            ("llama.cpp", find_llama_runtime() is not None),
            ("uv / uvx", find_uvx() is not None),
            ("pandoc", find_pandoc() is not None),
            ("typst", find_typst() is not None),
        )
        if not ok
    ]
    if still_missing:
        notice(
            "WARNING: Setup finished with missing tool(s): "
            + ", ".join(still_missing)
            + ". Re-run 'harness setup' anytime to retry."
        )
    else:
        print("\n  " + status_badge(True) + " Setup complete!")
    print("Note: Harness runs 100% on your computer by default. If you ever want to")
    print("connect a cloud AI API key instead, open Settings (or run 'harness settings').")
    return selected_model
