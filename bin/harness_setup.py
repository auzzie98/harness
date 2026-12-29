#!/usr/bin/env python3
"""Cross-platform environment setup, model catalog, and Hugging Face downloader for Harness.

Uses Python 3 standard library only so it runs cleanly on fresh Linux and Windows machines.
"""

from __future__ import annotations

import io
import json
import os
import platform
import re
import shutil
import ssl
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import textwrap
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, Optional

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import harness_hw as hhw  # noqa: E402

IS_WINDOWS = os.name == "nt"
IS_MACOS = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")

MIN_VALID_GGUF_BYTES = 10 * 1024 * 1024
MIN_DOWNLOAD_GGUF_BYTES = 50 * 1024 * 1024
DOWNLOAD_CHUNK_BYTES = 1024 * 1024
USER_AGENT = "harness-installer/1.0"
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
    except OSError:
        pass
    return cfg


def _save_harness_env_key(key: str, value: str) -> None:
    """Update or append a single key in Harness's shared cloud-coder.env config file."""
    HARNESS_ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    if HARNESS_ENV_FILE.is_file():
        try:
            lines = HARNESS_ENV_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = []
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
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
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
                [curl_exe, "-fsSI", "--max-time", "10", origin],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=12,
                check=False,
            )
    except Exception:
        pass


def _urlopen(req, timeout: int = 20):
    """urlopen wrapper that handles fresh Windows 11 on-demand Root CA updates."""
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.URLError as exc:
        if not IS_WINDOWS or "CERTIFICATE_VERIFY_FAILED" not in str(exc):
            raise
        url = req.full_url if isinstance(req, urllib.request.Request) else str(req)
        _warm_windows_root_ca(url)
        try:
            ctx = ssl.create_default_context()
            return urllib.request.urlopen(req, timeout=timeout, context=ctx)
        except urllib.error.URLError as exc2:
            if "CERTIFICATE_VERIFY_FAILED" not in str(exc2):
                raise
            curl_exe = shutil.which("curl.exe") or shutil.which("curl")
            if not curl_exe:
                raise
            cmd = [curl_exe, "-fsSL", "--max-time", str(max(15, int(timeout)))]
            if isinstance(req, urllib.request.Request):
                for k, v in req.header_items():
                    cmd.extend(["-H", f"{k}: {v}"])
            cmd.append(url)
            res = subprocess.run(cmd, capture_output=True, timeout=max(20, int(timeout) + 5))
            if res.returncode != 0:
                raise exc2
            return io.BytesIO(res.stdout)

DEFAULT_QUANT_PREFS = [
    "UD-Q4_K_XL",
    "MXFP4",
    "Q4_K_M",
    "IQ4_XS",
    "Q4_K_S",
    "Q4_0",
    "Q5_K_M",
    "Q6_K",
]

TIER_LABELS = {
    "1-Tiny": "Tiny (1B–2B)",
    "2-Small": "Small (3B–4B)",
    "3-Medium": "Medium (7B–8B)",
    "4-Mid": "Mid (9B–16B)",
    "5-Large": "Large (20B–35B)",
}

CUSTOM_MODELS_FILE = Path.home() / ".config" / "opencode" / "custom-models.json"

# Unified local model catalog (all 9 existing model IDs and rel_paths preserved).
# Every model includes verified Hugging Face GGUF source info for on-demand download.
BUILTIN_LOCAL_MODELS: list[dict] = [
    # --- Tier 1: Tiny (1B–2B) ---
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
        "extra_flags": ["--top-p", "0.9", "--repeat-penalty", "1.05"],
        "starter": False,
        "hf_repo": "unsloth/Llama-3.2-1B-Instruct-GGUF",
        "hf_fallback_repos": ["bartowski/Llama-3.2-1B-Instruct-GGUF"],
        "hf_file": "Llama-3.2-1B-Instruct-Q4_K_M.gguf",
        "size_gib": 0.81,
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
        "extra_flags": ["--top-p", "0.9", "--repeat-penalty", "1.05"],
        "starter": False,
        "hf_repo": "unsloth/LFM2-1.2B-GGUF",
        "hf_fallback_repos": [],
        "hf_file": "LFM2-1.2B-Q4_K_M.gguf",
        "size_gib": 0.75,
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
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "unsloth/Qwen3-1.7B-GGUF",
        "hf_fallback_repos": ["bartowski/Qwen_Qwen3-1.7B-GGUF"],
        "hf_file": "Qwen3-1.7B-UD-Q4_K_XL.gguf",
        "size_gib": 1.15,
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
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "AtomicChat/Aion-1.0-Instruct-2.3B-GGUF",
        "hf_fallback_repos": ["mradermacher/Aion-1.0-Instruct-2.3B-GGUF"],
        "hf_file": "Aion-1.0-Instruct-2.3B-Q4_K_M.gguf",
        "size_gib": 1.60,
        "vram_hint": "~2.2 GiB",
        "starter_blurb": "Microsoft Aion-1.0-Instruct (2.3B release) · compact edge model",
    },
    # --- Tier 2: Small (3B–4B) ---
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
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "bartowski/Qwen2.5-Coder-3B-Instruct-GGUF",
        "hf_fallback_repos": ["Qwen/Qwen2.5-Coder-3B-Instruct-GGUF"],
        "hf_file": "Qwen2.5-Coder-3B-Instruct-Q4_K_M.gguf",
        "size_gib": 1.93,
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
        "tier": "2-Small",
        "role": "Daily chat, lightweight tasks",
        "speed": "Fast",
        "reasoning": "Moderate",
        "orch": "Moderate",
        "review": "Moderate",
        "extra_flags": ["--top-p", "0.95", "--top-k", "64", "--min-p", "0.0", "--reasoning-budget", "1024"],
        "starter": False,
        "hf_repo": "unsloth/gemma-4-E2B-it-GGUF",
        "hf_fallback_repos": ["bartowski/google_gemma-4-E2B-it-GGUF"],
        "hf_file": "gemma-4-E2B-it-UD-Q4_K_XL.gguf",
        "size_gib": 3.10,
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
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "unsloth/Phi-4-mini-instruct-GGUF",
        "hf_fallback_repos": ["bartowski/microsoft_Phi-4-mini-instruct-GGUF"],
        "hf_file": "Phi-4-mini-instruct-Q4_K_M.gguf",
        "size_gib": 2.49,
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
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0"],
        "starter": True,
        "hf_repo": "unsloth/Qwen3-4B-GGUF",
        "hf_fallback_repos": ["bartowski/Qwen_Qwen3-4B-GGUF"],
        "hf_file": "Qwen3-4B-UD-Q4_K_XL.gguf",
        "size_gib": 2.50,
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
        "extra_flags": ["--top-p", "0.95", "--top-k", "64", "--min-p", "0.0", "--reasoning-budget", "2048"],
        "starter": True,
        "hf_repo": "unsloth/gemma-4-E4B-it-GGUF",
        "hf_fallback_repos": ["bartowski/google_gemma-4-E4B-it-GGUF"],
        "hf_file": "gemma-4-E4B-it-UD-Q6_K_XL.gguf",
        "size_gib": 6.95,
        "vram_hint": "~6.2 GiB VRAM",
        "starter_blurb": "Lightest Gemma · 128K ctx · fastest on laptops / 8 GB GPUs",
    },
    # --- Tier 3: Medium (7B–8B) ---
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
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "bartowski/Qwen2.5-Coder-7B-Instruct-GGUF",
        "hf_fallback_repos": [],
        "hf_file": "Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf",
        "size_gib": 4.68,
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
        "hf_fallback_repos": ["bartowski/DeepSeek-R1-Distill-Qwen-7B-GGUF"],
        "hf_file": "DeepSeek-R1-Distill-Qwen-7B-Q4_K_M.gguf",
        "size_gib": 4.68,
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
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "unsloth/DeepSeek-R1-0528-Qwen3-8B-GGUF",
        "hf_fallback_repos": ["bartowski/deepseek-ai_DeepSeek-R1-0528-Qwen3-8B-GGUF"],
        "hf_file": "DeepSeek-R1-0528-Qwen3-8B-UD-Q4_K_XL.gguf",
        "size_gib": 5.03,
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
        "hf_fallback_repos": ["bartowski/DeepSeek-R1-Distill-Llama-8B-GGUF"],
        "hf_file": "DeepSeek-R1-Distill-Llama-8B-Q4_K_M.gguf",
        "size_gib": 4.92,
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
        "extra_flags": ["--top-p", "0.9", "--repeat-penalty", "1.05"],
        "starter": False,
        "hf_repo": "bartowski/Meta-Llama-3.1-8B-Instruct-GGUF",
        "hf_fallback_repos": [],
        "hf_file": "Meta-Llama-3.1-8B-Instruct-Q4_K_M.gguf",
        "size_gib": 4.92,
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
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "unsloth/Qwen3-8B-GGUF",
        "hf_fallback_repos": ["bartowski/Qwen_Qwen3-8B-GGUF"],
        "hf_file": "Qwen3-8B-UD-Q4_K_XL.gguf",
        "size_gib": 5.03,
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
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0", "--repeat-penalty", "1.0"],
        "starter": True,
        "hf_repo": "unsloth/Qwen3.5-9B-GGUF",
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
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "ornith-ai/Ornith-1.5-9B-GGUF",
        "hf_fallback_repos": ["ornith-ai/Ornith-1.0-9B-GGUF", "AtomicChat/Ornith-9B-GGUF"],
        "hf_file": "Ornith-1.5-9B-Q4_K_M.gguf",
        "size_gib": 5.60,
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
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "ggml-org/MiMo-V2.6-Distill-Qwen-9B-GGUF",
        "hf_fallback_repos": ["bartowski/MiMo-V2.6-Distill-Qwen-9B-GGUF"],
        "hf_file": "MiMo-V2.6-Distill-Qwen-9B-Q4_K_M.gguf",
        "size_gib": 5.60,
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
        "extra_flags": ["--top-p", "0.95", "--top-k", "64", "--min-p", "0.0", "--reasoning-budget", "2048"],
        "starter": True,
        "hf_repo": "unsloth/gemma-4-12B-it-qat-GGUF",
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
        "hf_fallback_repos": ["bartowski/google_gemma-3-12b-it-GGUF"],
        "hf_file": "gemma-3-12b-it-UD-Q4_K_XL.gguf",
        "size_gib": 7.30,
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
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "bartowski/Mistral-Nemo-Instruct-2407-GGUF",
        "hf_fallback_repos": [],
        "hf_file": "Mistral-Nemo-Instruct-2407-Q4_K_M.gguf",
        "size_gib": 7.48,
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
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01", "--repeat-penalty", "1.0"],
        "starter": False,
        "hf_repo": "unsloth/Ministral-3-14B-Instruct-2512-GGUF",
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
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "bartowski/Qwen2.5-Coder-14B-Instruct-GGUF",
        "hf_fallback_repos": [],
        "hf_file": "Qwen2.5-Coder-14B-Instruct-Q4_K_M.gguf",
        "size_gib": 8.99,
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
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "unsloth/Qwen3-14B-GGUF",
        "hf_fallback_repos": ["bartowski/Qwen_Qwen3-14B-GGUF"],
        "hf_file": "Qwen3-14B-UD-Q4_K_XL.gguf",
        "size_gib": 9.00,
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
        "hf_fallback_repos": ["bartowski/phi-4-GGUF"],
        "hf_file": "phi-4-Q4_K_M.gguf",
        "size_gib": 9.05,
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
        "hf_fallback_repos": ["bartowski/DeepSeek-R1-Distill-Qwen-14B-GGUF"],
        "hf_file": "DeepSeek-R1-Distill-Qwen-14B-Q4_K_M.gguf",
        "size_gib": 8.99,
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
        "hf_fallback_repos": [],
        "hf_file": "DeepSeek-Coder-V2-Lite-Instruct-Q4_K_M.gguf",
        "size_gib": 10.36,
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
        "extra_flags": ["--top-p", "1.0", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "unsloth/gpt-oss-20b-GGUF",
        "hf_fallback_repos": ["bartowski/openai_gpt-oss-20b-GGUF"],
        "hf_file": "gpt-oss-20b-MXFP4.gguf",
        "quant_prefs": ["MXFP4", "Q4_K_M", "UD-Q4_K_XL"],
        "size_gib": 11.60,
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
        "hf_fallback_repos": [],
        "hf_file": "Codestral-22B-v0.1-Q4_K_M.gguf",
        "size_gib": 13.30,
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
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01", "--repeat-penalty", "1.0"],
        "starter": False,
        "hf_repo": "unsloth/Devstral-Small-2-24B-Instruct-2512-GGUF",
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
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.01"],
        "starter": False,
        "hf_repo": "bartowski/mistralai_Mistral-Small-3.1-24B-Instruct-2503-GGUF",
        "hf_fallback_repos": [],
        "hf_file": "mistralai_Mistral-Small-3.1-24B-Instruct-2503-Q4_K_M.gguf",
        "size_gib": 14.34,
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
        "extra_flags": ["--top-p", "0.95", "--top-k", "64", "--min-p", "0.0", "--reasoning-budget", "2048"],
        "starter": False,
        "hf_repo": "unsloth/gemma-4-26B-A4B-it-qat-GGUF",
        "hf_fallback_repos": ["unsloth/gemma-4-26B-A4B-it-GGUF"],
        "hf_file": "gemma-4-26B-A4B-it-qat-UD-Q4_K_XL.gguf",
        "size_gib": 15.80,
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
        "extra_flags": ["--top-p", "0.95", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "unsloth/Inkling-2-Mini-GGUF",
        "hf_fallback_repos": ["ggml-org/Inkling-2-Mini-GGUF"],
        "hf_file": "Inkling-2-Mini-UD-Q4_K_XL.gguf",
        "size_gib": 15.50,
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
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0", "--repeat-penalty", "1.0"],
        "starter": False,
        "hf_repo": "unsloth/Qwen3.8-27B-GGUF",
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
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0", "--repeat-penalty", "1.0"],
        "starter": False,
        "hf_repo": "unsloth/Qwen3.8-27B-GGUF",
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
        "extra_flags": ["--top-p", "0.95", "--top-k", "20", "--min-p", "0.0"],
        "starter": False,
        "hf_repo": "unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF",
        "hf_fallback_repos": [],
        "hf_file": "Qwen3-Coder-30B-A3B-Instruct-UD-Q4_K_XL.gguf",
        "size_gib": 17.70,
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
        "extra_flags": ["--reasoning-effort", "high"],
        "starter": False,
        "hf_repo": "meta-models/Muse-Glimmer-1.5-30B-GGUF",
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
        "extra_flags": ["--top-p", "0.95", "--top-k", "64", "--min-p", "0.0", "--reasoning-budget", "2048"],
        "starter": False,
        "hf_repo": "unsloth/gemma-4-31B-it-GGUF",
        "hf_fallback_repos": ["bartowski/google_gemma-4-31B-it-GGUF"],
        "hf_file": "gemma-4-31B-it-UD-Q4_K_XL.gguf",
        "size_gib": 18.60,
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
        "hf_fallback_repos": ["bartowski/DeepSeek-R1-Distill-Qwen-32B-GGUF"],
        "hf_file": "DeepSeek-R1-Distill-Qwen-32B-Q4_K_M.gguf",
        "size_gib": 19.85,
        "vram_hint": "~22 GiB (or GPU+RAM)",
        "starter_blurb": "Heavyweight 32B R1 distill · hybrid GPU+RAM for tough reasoning",
    },
    {
        "id": "qwen4-35b",
        "label": "Qwen4-35B-A3B Q4_K_M",
        "kind": "launcher",
        "rel_path": "Qwen4-35B-A3B-UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL.gguf",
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
        "extra_flags": [],
        "starter": False,
        "hf_repo": "unsloth/Qwen4-35B-A3B-GGUF",
        "hf_fallback_repos": ["ggml-org/Qwen4-35B-A3B-GGUF", "bartowski/Qwen4-35B-A3B-GGUF"],
        "hf_file": "Qwen4-35B-A3B-UD-Q4_K_XL.gguf",
        "size_gib": 19.80,
        "vram_hint": "~10.3–21 GiB",
        "starter_blurb": "Qwen4 35B MoE (3B active) · Harness default workstation model",
    },
]

LOCAL_MODELS: list[dict] = []


def _normalize_custom_model(entry: object) -> Optional[dict]:
    """Validate and normalize a user-defined custom model entry from custom-models.json."""
    if not isinstance(entry, dict):
        return None
    mid = str(entry.get("id") or "").strip()
    label = str(entry.get("label") or "").strip()
    rel_path = str(entry.get("rel_path") or "").strip()
    if not mid or not label or not rel_path:
        return None
    params_b = float(entry.get("params_b") or 8.0)
    active_b = float(entry.get("active_b") or params_b)
    tier = str(entry.get("tier") or "5-Large")
    if tier not in TIER_LABELS:
        tier = "5-Large"
    return {
        "id": mid,
        "label": label,
        "kind": str(entry.get("kind") or "gguf"),
        "rel_path": rel_path,
        "single_launcher": entry.get("single_launcher"),
        "parallel_launcher": entry.get("parallel_launcher"),
        "single_ctx": int(entry.get("single_ctx") or 65536),
        "parallel_ctx": int(entry.get("parallel_ctx") or 32768),
        "params_b": params_b,
        "active_b": active_b,
        "tier": tier,
        "role": str(entry.get("role") or "Custom user model"),
        "speed": str(entry.get("speed") or "Fast"),
        "reasoning": str(entry.get("reasoning") or "Very Good"),
        "orch": str(entry.get("orch") or "Very Good"),
        "review": str(entry.get("review") or "Very Good"),
        "tools": bool(entry.get("tools", True)),
        "extra_flags": list(entry.get("extra_flags") or []),
        "starter": bool(entry.get("starter", False)),
        "hf_repo": str(entry.get("hf_repo") or "").strip(),
        "hf_fallback_repos": list(entry.get("hf_fallback_repos") or []),
        "hf_file": str(entry.get("hf_file") or "").strip(),
        "quant_prefs": list(entry.get("quant_prefs") or []),
        "size_gib": float(entry.get("size_gib") or 0.0),
        "vram_hint": str(entry.get("vram_hint") or ""),
        "starter_blurb": str(entry.get("starter_blurb") or "Custom user model"),
        "custom": True,
    }


def load_custom_models(path: Optional[Path] = None) -> list[dict]:
    """Load private user-defined local models from ~/.config/opencode/custom-models.json."""
    target = path or CUSTOM_MODELS_FILE
    if not target.is_file():
        return []
    try:
        raw = json.loads(target.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return []
    items = raw.get("models") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for item in items:
        norm = _normalize_custom_model(item)
        if norm is not None and norm["id"] not in seen:
            seen.add(norm["id"])
            out.append(norm)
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


def clear_screen() -> None:
    if not sys.stdout.isatty():
        return
    if IS_WINDOWS:
        os.system("cls")
    else:
        sys.stdout.write("\033[2J\033[3J\033[H")
        sys.stdout.flush()


def show_launch_splash() -> None:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return
    clear_screen()
    columns, rows = shutil.get_terminal_size()
    width = max(1, columns - 1)

    def center(line: str) -> None:
        size = len(re.sub(r"\033\[[0-9;]+m", "", line))
        print(" " * ((columns - size) // 2) + line)

    # Each ridge frames a 17-column climbing clip. Crop around the summits
    # on smaller screens, keeping the gate and terminal prompt intact.
    scene = (
        (SNOW,            "     +                 ·",          "            ✦"),
        (LAVENDER,        "          ·       ✦          ·",    "  ·"),
        (SNOW,           r"             /\/\ ",                "        ▄█████▄"),
        ((219, 206, 255), r"       ·    /▟  ▜\    +",           "      ▄██▀   ▀██"),
        ((193, 169, 253), r"      /\   /▟ ▞\ ▜\_     ·",        "     ██▀      ▀▀"),
        ((167, 139, 250), r"    _/▞ \_/▟ ▞ ░\ ▓█\  /˄\ ",       "    ██       ▄█"),
        ((146, 116, 253), r"  /\/░ ░▟█▀ ▞ ▒▒ ▚ ▀█\/▞ ▜\ ",      "   ██  >_   ██"),
        (ROYAL,          r"_/▞ ░▒▄█▀ ▄▀▄▄▓▓▄ ▚ ▀█▙ ░ ▜\_ ",     "  ██       ██"),
        ((106, 75, 219), r"▞ ▒▄██▀ ▄█▀▀ ░ ▀██▄ ▚ ▀▓▄ ░▜█\_ ",    "  ██      ▀▀"),
        ((83, 57, 179),  r"▄██▀░▄▓▀▀ ▒▄▄▓▄  ▀█▓▄ ░ ▀█▄ ▀▓▄\ ",   "  ▀██▄  ▄██"),
        (INDIGO,          "▀▀▄▓▀▀░▄▓█▀▀░▀▓▓▄▄ ▀▀█▓▄▄░▀▓▄▄▂▁", "    ▀████▀"),
    )
    wordmark = (
        "██   ██  ▄███▄  ██████  ██   ██ ███████  ▄█████  ▄█████",
        "██   ██ ██   ██ ██   ██ ███  ██ ██      ██      ██     ",
        "███████ ██   ██ ██████  ████ ██ ██████  ▀█████▄ ▀█████▄",
        "██   ██ ███████ ██ ██   ██ ████ ██           ██      ██",
        "██   ██ ██   ██ ██  ██  ██  ███ ██           ██      ██",
        "██   ██ ██   ██ ██   ██ ██   ██ ███████ ██████▀ ██████▀",
    )
    unicode_art = (sys.stdout.encoding or "").lower().replace("-", "") in ("utf8", "utf_8")
    print("\n" * max(0, (rows - 22) // 2), end="")
    if unicode_art and width >= 17:
        span = 32 if columns >= 84 else min(27, (width - 17) // 2)
        start = max(0, 14 - span // 2)
        mirror = str.maketrans("/\\▟▜▞▚", "\\/▙▛▚▞")
        for i, (color, ridge, clip) in enumerate(scene):
            left = ridge.ljust(32)[start:start + span]
            right = left[::-1].translate(mirror)
            clip = clip.ljust(17)
            if i < 2:
                icon = rgb(clip, *color)
            elif 5 <= i <= 7:
                icon = rgb(clip[:6], *MINT, bold=True) + rgb(clip[6:], *SNOW, bold=True)
            else:
                icon = rgb(clip, *MINT, bold=True)
            center(rgb(left, *color) + icon + rgb(right, *color))
        print()

    if unicode_art and width >= len(wordmark[0]) + 1:
        fade = (SNOW, (224, 247, 246), (196, 247, 237), (167, 247, 224), (137, 247, 211), MINT)
        shadow = rgb("▌", *INDIGO) if _supports_color() else " "
        for line, color in zip(wordmark, fade):
            center(re.sub(r"(\S+) ", lambda m: rgb(m[1], *color, bold=True) + shadow, line + " "))
        if _supports_color():
            center(rgb(" " + wordmark[-1].replace("█", "▀"), *INDIGO))
    else:
        center(rgb(("HARNESS" if unicode_art else ">_  HARNESS")[:width], *MINT, bold=True))
    print()

    prompt = rgb("Press  ", *SNOW) + rgb("[ENTER]", *MIDNIGHT, bold=True, bg=MINT)
    if width >= 36:
        prompt += rgb("  to launch Harness ", *SNOW) + rgb("█" if unicode_art else "_", *MINT)
    elif width < 14:
        prompt = rgb("ENTER"[:width], *MINT, bold=True)
    if unicode_art and width >= 53:
        rule = "─" * (12 if columns >= 84 else 4)
        prompt = rgb("◆ " + rule + "   ", *ROYAL) + prompt + rgb("   " + rule + " ◆", *ROYAL)
    center(prompt)
    try:
        input()
    except (EOFError, KeyboardInterrupt):
        pass
    clear_screen()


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
    marker = "›" if _unicode() else ">"
    spacing = "\n  " if label.startswith("\n") else "  "
    return input(spacing + rgb(marker, *MINT, bold=True) + " " + rgb(display(label).strip(), *SNOW) + " ")


def pause_enter() -> None:
    if sys.stdout.isatty() and sys.stdin.isatty():
        try:
            read_prompt("Press Enter to continue...")
        except EOFError:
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


def status_badge(ready: bool, detail="", optional="") -> str:
    if ready:
        return rgb("[OK]", *GLACIER, bold=True) + (f"  {detail}" if detail else "")
    return rgb("[MISSING]", *ALPINE, bold=True) + (f"  (optional: {optional})" if optional else "")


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


def is_model_downloadable(model: dict) -> bool:
    return bool(model.get("hf_repo"))


def model_file_path(model: dict, models_dir: Path) -> Optional[Path]:
    rel = model.get("rel_path")
    if not rel:
        return None
    return Path(models_dir) / Path(rel)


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


def is_model_installed(model: dict, models_dir: Path) -> bool:
    if model.get("single_launcher") and model.get("parallel_launcher") and has_launcher_installed(model):
        return True
    p = model_file_path(model, models_dir)
    if p is not None:
        try:
            return p.is_file() and p.stat().st_size > MIN_VALID_GGUF_BYTES
        except OSError:
            return False
    return False


def get_installed_models(models_dir: Path) -> list[dict]:
    return [m for m in LOCAL_MODELS if is_model_installed(m, models_dir)]


def resolve_model_gguf_for_bench(model: dict, models_dir: Path) -> Optional[Path]:
    """Return a valid GGUF path for benchmarking, including from local launcher scripts."""
    direct = model_file_path(model, models_dir)
    if direct is not None:
        try:
            if direct.is_file() and direct.stat().st_size > MIN_VALID_GGUF_BYTES:
                return direct
        except OSError:
            pass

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
            if detected is False:
                return False
    return bool(model.get("tools", True))


def get_hf_url(model: dict, repo: Optional[str] = None, filename: Optional[str] = None) -> Optional[str]:
    use_repo = repo or model.get("hf_repo")
    use_file = filename or model.get("hf_file")
    if not use_repo or not use_file:
        return None
    encoded_file = urllib.parse.quote(str(use_file), safe="/")
    return f"https://huggingface.co/{use_repo}/resolve/main/{encoded_file}"


def _pick_hf_gguf_from_repo(
    repo: str,
    preferred_file: Optional[str],
    quant_prefs: list[str],
    hf_token: str = "",
) -> Optional[tuple[str, str, str]]:
    """Query Hugging Face tree API and pick the best matching GGUF file in repo."""
    api_url = f"https://huggingface.co/api/models/{repo}/tree/main"
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if hf_token:
        headers["Authorization"] = f"Bearer {hf_token}"
    try:
        req = urllib.request.Request(api_url, headers=headers)
        with _urlopen(req, timeout=15) as resp:
            entries = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None

    if not isinstance(entries, list):
        return None

    ggufs: list[str] = []
    split_ggufs: list[str] = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("type") != "file":
            continue
        path = str(entry.get("path") or "")
        low = path.lower()
        if not low.endswith(".gguf"):
            continue
        if "mmproj" in low or "imatrix" in low:
            continue
        if re.search(r"-\d{5}-of-\d{5}\.gguf$", low):
            split_ggufs.append(path)
        else:
            ggufs.append(path)

    pool = ggufs if ggufs else split_ggufs
    if not pool:
        return None

    # Exact case-insensitive filename match first.
    if preferred_file:
        pref_low = preferred_file.lower()
        for fname in pool:
            if fname.lower() == pref_low or Path(fname).name.lower() == Path(pref_low).name:
                return (repo, fname, get_hf_url({}, repo=repo, filename=fname) or "")

    # Otherwise match quant preference tokens in order.
    prefs = quant_prefs or DEFAULT_QUANT_PREFS
    for tok in prefs:
        tok_low = tok.lower()
        matches = [f for f in pool if tok_low in f.lower()]
        if matches:
            chosen = sorted(matches, key=len)[0]
            return (repo, chosen, get_hf_url({}, repo=repo, filename=chosen) or "")

    # Final fallback: smallest-name q4 file or first available GGUF.
    q4_matches = [f for f in pool if "q4" in f.lower() or "mxfp4" in f.lower()]
    chosen = sorted(q4_matches if q4_matches else pool, key=len)[0]
    return (repo, chosen, get_hf_url({}, repo=repo, filename=chosen) or "")


def resolve_hf_source(
    model: dict,
    hf_token: str = "",
    skip_direct: bool = False,
) -> Optional[tuple[str, str, str]]:
    """Return (repo, filename, download_url) for a model, using HF tree API fallback."""
    primary_repo = model.get("hf_repo")
    preferred_file = model.get("hf_file")
    if not skip_direct and primary_repo and preferred_file:
        url = get_hf_url(model, repo=primary_repo, filename=preferred_file)
        if url:
            return (str(primary_repo), str(preferred_file), url)

    repos: list[str] = []
    if primary_repo:
        repos.append(str(primary_repo))
    for alt in model.get("hf_fallback_repos") or []:
        if alt and str(alt) not in repos:
            repos.append(str(alt))

    quant_prefs = list(model.get("quant_prefs") or DEFAULT_QUANT_PREFS)
    for repo in repos:
        hit = _pick_hf_gguf_from_repo(repo, preferred_file, quant_prefs, hf_token=hf_token)
        if hit is not None:
            return hit
    return None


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


def find_llama_bench() -> Optional[tuple[list[str], dict[str, str], str]]:
    """Return (cmd_prefix, extra_env, label) for llama-bench, or None."""
    env_override = os.environ.get("LLAMA_BENCH_BIN", "").strip()
    if env_override:
        p = Path(os.path.expanduser(env_override))
        if _is_executable_file(p):
            return ([str(p)], {}, f"LLAMA_BENCH_BIN ({p})")

    home = Path.home()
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

    path_str = augmented_env().get("PATH", "")
    bench_exe = "llama-bench.exe" if IS_WINDOWS else "llama-bench"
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


def _run_install_cmd(cmd: list[str], label: str) -> bool:
    section(f"Installing {label}")
    try:
        rc = subprocess.call(cmd, env=augmented_env())
    except OSError as exc:
        notice(f"ERROR: Could not run installer for {label}: {exc}", file=sys.stderr)
        return False
    except KeyboardInterrupt:
        print(f"\nCancelled {label} installation.")
        return False
    if rc != 0:
        notice(f"ERROR: {label} installer exited with code {rc}.", file=sys.stderr)
        return False
    return True


def _install_opencode_windows() -> bool:
    machine = platform.machine().lower()
    arch_tokens = ("arm64", "aarch64") if "arm" in machine or "aarch64" in machine else ("x64", "amd64", "x86_64")
    api_url = "https://api.github.com/repos/anomalyco/opencode/releases/latest"
    section("Installing OpenCode v2 (AI coding engine)")
    try:
        req = urllib.request.Request(api_url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
        with _urlopen(req, timeout=20) as resp:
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
                with _urlopen(dl_req, timeout=120) as dl_resp, open(zip_path, "wb") as out:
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
        notice(f"NOTE: Direct download failed ({exc}). Trying npm installer instead...", file=sys.stderr)

    npm_bin = shutil.which("npm", path=augmented_env().get("PATH", ""))
    if npm_bin:
        return _run_install_cmd([npm_bin, "install", "-g", "@opencode/cli"], "OpenCode v2 (AI coding engine via npm)")

    notice(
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
        notice("ERROR: 'curl' is required to install OpenCode. Install curl and retry.", file=sys.stderr)
        return False
    ok = _run_install_cmd(["bash", "-c", "curl -fsSL https://opencode.ai/v2/install | bash"], "OpenCode v2 (AI coding engine)")
    return ok and find_opencode() is not None


def install_llama_cpp() -> bool:
    if IS_WINDOWS:
        ok = _run_install_cmd(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", "irm https://llama.app/install.ps1 | iex"],
            "llama.cpp (runs local AI models)",
        )
        return ok and find_llama_runtime() is not None
    if not shutil.which("curl"):
        notice("ERROR: 'curl' is required to install llama.cpp. Install curl and retry.", file=sys.stderr)
        return False
    ok = _run_install_cmd(["sh", "-c", "curl -LsSf https://llama.app/install.sh | sh"], "llama.cpp (runs local AI models)")
    return ok and find_llama_runtime() is not None


def install_uv() -> bool:
    if IS_WINDOWS:
        ok = _run_install_cmd(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", "irm https://astral.sh/uv/install.ps1 | iex"],
            "uv / uvx (web tools, Word docs & Desktop App helper)",
        )
        return ok and find_uvx() is not None
    if not shutil.which("curl"):
        notice("ERROR: 'curl' is required to install uv. Install curl and retry.", file=sys.stderr)
        return False
    ok = _run_install_cmd(["sh", "-c", "curl -LsSf https://astral.sh/uv/install.sh | sh"], "uv / uvx (web tools, Word docs & Desktop App helper)")
    return ok and find_uvx() is not None


def _install_github_release_binary(
    repo: str,
    binary_name: str,
    asset_matcher: Callable[[str], bool],
    label: str,
) -> bool:
    """Download a prebuilt binary archive from GitHub Releases into the managed bin dir."""
    exe_name = f"{binary_name}.exe" if IS_WINDOWS else binary_name
    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    print(f"\nInstalling {label}...")
    try:
        req = urllib.request.Request(api_url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
        with _urlopen(req, timeout=20) as resp:
            release = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        notice(f"ERROR: Could not query {repo} releases ({exc}).", file=sys.stderr)
        return False

    download_url = ""
    asset_name = ""
    for asset in release.get("assets", []):
        name = str(asset.get("name", ""))
        if asset_matcher(name):
            download_url = str(asset.get("browser_download_url", ""))
            asset_name = name
            break
    if not download_url:
        notice(f"ERROR: No matching {label} release asset found for this OS/architecture.", file=sys.stderr)
        return False

    bin_dir = _managed_bin_dir()
    bin_dir.mkdir(parents=True, exist_ok=True)
    dest = bin_dir / exe_name

    with tempfile.TemporaryDirectory(prefix=f"harness-{binary_name}-") as tmp_dir:
        archive_path = Path(tmp_dir) / asset_name
        try:
            dl_req = urllib.request.Request(download_url, headers={"User-Agent": USER_AGENT})
            with _urlopen(dl_req, timeout=120) as resp, open(archive_path, "wb") as out:
                shutil.copyfileobj(resp, out)
        except Exception as exc:
            notice(f"ERROR: Failed downloading {asset_name} ({exc}).", file=sys.stderr)
            return False

        extracted_bytes: Optional[bytes] = None
        try:
            if asset_name.endswith(".zip"):
                with zipfile.ZipFile(archive_path) as zf:
                    for info in zf.infolist():
                        if not info.is_dir() and Path(info.filename).name.lower() == exe_name.lower():
                            extracted_bytes = zf.read(info)
                            break
            else:
                with tarfile.open(archive_path, "r:*") as tf:
                    for member in tf.getmembers():
                        if member.isfile() and Path(member.name).name.lower() == exe_name.lower():
                            fobj = tf.extractfile(member)
                            if fobj is not None:
                                extracted_bytes = fobj.read()
                            break
        except Exception as exc:
            notice(f"ERROR: Failed extracting {asset_name} ({exc}).", file=sys.stderr)
            return False

        if not extracted_bytes:
            notice(f"ERROR: Could not locate '{exe_name}' inside {asset_name}.", file=sys.stderr)
            return False

        tmp_dest = bin_dir / f".{exe_name}.tmp-{os.getpid()}"
        tmp_dest.write_bytes(extracted_bytes)
        if not IS_WINDOWS:
            os.chmod(tmp_dest, 0o755)
        os.replace(tmp_dest, dest)

    print(f"  Installed {label} -> {dest}")
    return True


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
    return _install_github_release_binary("jgm/pandoc", "pandoc", matcher, "Pandoc (Word & PDF documents)") and (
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
    return _install_github_release_binary("typst/typst", "typst", matcher, "Typst (PDF documents)") and (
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
                "Comment=Local multi-agent desktop & terminal platform",
                f'Exec="{target}"',
                "Terminal=false",
                "Categories=Development;",
            ]
            if icon_path.is_file():
                lines.append(f"Icon={icon_path}")
            desktop_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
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
            cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script]
            try:
                rc = subprocess.call(cmd)
            except OSError as exc:
                notice(f"ERROR: Could not run PowerShell: {exc}", file=sys.stderr)
                return False
            if rc == 0:
                print(f"Created Windows shortcut: {lnk_path}")
            else:
                notice(f"ERROR: Could not create Windows shortcut: {lnk_path}", file=sys.stderr)
                all_ok = False
        _notify_windows_shell_icon_change()
        return all_ok

    return True


def ensure_windows_shortcuts_auto(workspace: Path) -> None:
    """Automatically create Desktop & Start Menu shortcuts (with icon) on Windows."""
    if not IS_WINDOWS:
        return
    if not shortcut_exists(workspace):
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
    try:
        ans = read_prompt(prompt + suffix).strip().lower()
    except EOFError:
        return default_yes
    if not ans:
        return default_yes
    return ans in ("y", "yes")


def download_model(model: dict, models_dir: Path) -> bool:
    """Download a GGUF model from Hugging Face with resume & Tree API fallback."""
    dest = model_file_path(model, models_dir)
    if dest is None:
        notice(f"ERROR: Model '{model['id']}' does not have a configured local storage path.", file=sys.stderr)
        return False

    if is_model_installed(model, models_dir):
        print(f"Already installed: {model['label']}")
        return True

    hf_token = (os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN") or "").strip()
    source = resolve_hf_source(model, hf_token=hf_token, skip_direct=False)
    if source is None:
        notice(f"ERROR: Could not find a downloadable model file on Hugging Face for '{model['id']}'.", file=sys.stderr)
        return False

    dest.parent.mkdir(parents=True, exist_ok=True)
    size_gib = float(model.get("size_gib") or 0.0)
    if size_gib > 0:
        try:
            usage = shutil.disk_usage(dest.parent)
            needed_bytes = int((size_gib + 1.0) * (1024 ** 3))
            if usage.free < needed_bytes:
                notice(
                    f"WARNING: Low disk space at {dest.parent} "
                    f"(free: {_format_bytes(usage.free)}, recommended: {_format_bytes(needed_bytes)})."
                )
                if not _ask_yes_no("Continue downloading anyway?", default_yes=False):
                    return False
        except OSError:
            pass

    part = dest.with_suffix(dest.suffix + ".part")
    repo, filename, url = source

    print("")
    section(f"Downloading {model['label']} from Hugging Face")
    field("Source", f"{repo} / {filename}")
    field("Target", dest)
    if size_gib > 0:
        field("Size", f"~{size_gib:.2f} GiB")

    def _open_stream(target_url: str, offset: int):
        headers = {"User-Agent": USER_AGENT}
        if hf_token:
            headers["Authorization"] = f"Bearer {hf_token}"
        if offset > 0:
            headers["Range"] = f"bytes={offset}-"
        req = urllib.request.Request(target_url, headers=headers)
        return _urlopen(req, timeout=60)

    try:
        offset = part.stat().st_size if part.exists() else 0
        try:
            resp = _open_stream(url, offset)
        except urllib.error.HTTPError as exc:
            if exc.code == 416 and offset > 0:
                print("Previous partial download could not be resumed; restarting cleanly...")
                offset = 0
                if part.exists():
                    part.unlink()
                resp = _open_stream(url, 0)
            elif exc.code == 404:
                print("Direct download link not found; searching Hugging Face for a matching model file...")
                fallback = resolve_hf_source(model, hf_token=hf_token, skip_direct=True)
                if fallback is None:
                    raise
                repo, filename, url = fallback
                print(f"  Fallback source: {repo} / {filename}")
                offset = 0
                if part.exists():
                    part.unlink()
                resp = _open_stream(url, 0)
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
                            bar_w = max(6, min(24, _width() - 60))
                            filled = int(bar_w * pct / 100.0)
                            full, empty = ("━", "─") if _unicode() else ("#", "-")
                            bar = rgb(full * filled, *GLACIER) + empty * (bar_w - filled)
                            eta = _format_eta((total_bytes - downloaded) / speed_bps) if speed_bps > 0 else "--:--"
                            line = (
                                f"\r  [{bar}] {pct:5.1f}%  "
                                f"{_format_bytes(downloaded)} / {_format_bytes(total_bytes)}  "
                                f"{speed_mbps:5.1f} MB/s  ETA {eta}   "
                            )
                        else:
                            line = f"\r  {_format_bytes(downloaded)}  {speed_mbps:5.1f} MB/s   "
                        sys.stdout.write(line if sys.stdout.isatty() else line.strip() + "\n")
                        sys.stdout.flush()
                        last_print = now

        print("")
        final_size = part.stat().st_size
        if final_size < MIN_DOWNLOAD_GGUF_BYTES:
            notice(
                f"ERROR: Downloaded file is unexpectedly small ({final_size} bytes). "
                "Check the Hugging Face URL or network connection.",
                file=sys.stderr,
            )
            return False
        if total_bytes > 0 and final_size != total_bytes:
            notice(
                f"ERROR: Incomplete download ({final_size} of {total_bytes} bytes). "
                f"Partial file kept at {part} — re-run to resume.",
                file=sys.stderr,
            )
            return False

        os.replace(part, dest)
        print(f"  {status_badge(True)} {model['label']} ({_format_bytes(final_size)}) -> {dest}")
        print(
            f"Tip: Run 'harness bench --local-model {model['id']}' "
            "(or Tests & Benchmarks) to optimize speed for your computer."
        )
        return True

    except KeyboardInterrupt:
        print(f"\nDownload paused. Partial file kept at:\n  {part}\nRe-run to resume.")
        return False
    except urllib.error.HTTPError as exc:
        notice(
            f"\nERROR: Hugging Face download failed (HTTP {exc.code}: {exc.reason}).\n"
            f"URL: {url}\nPartial file (if any) kept at {part} for resume.",
            file=sys.stderr,
        )
        return False
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        notice(
            f"\nERROR: Network or disk error during download: {exc}\n"
            f"Partial file (if any) kept at {part} — re-run to resume.",
            file=sys.stderr,
        )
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
    field("Workspace", workspace)
    field("OS", os_name)
    field("Python", f"{platform.python_version()} ({sys.executable})")
    field("CPU Threads", f"{detect_threads()} (default for llama.cpp)")
    field("OpenCode", status_badge(bool(opencode), opencode))
    field("llama.cpp", status_badge(bool(llama_rt), llama_rt[2] if llama_rt else ""))
    field("llama-bench", status_badge(bool(llama_bench), llama_bench[2] if llama_bench else "", "speed benchmark"))
    field("uv / uvx", status_badge(bool(uvx), uvx))
    field("pandoc", status_badge(bool(pandoc), pandoc))
    field("typst", status_badge(bool(typst), typst))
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
    field("Models Dir", f"{models_dir} ({free_str})")

    section("Hardware Profile")
    if hw_profile:
        field("Hardware", hardware_summary(hw_profile))
        print(f"  CPU ~{hw_profile.get('cpu_bw_gbs')} GB/s | GPU ~{hw_profile.get('gpu_bw_gbs')} GB/s | Tested {hw_profile.get('tested_at')}")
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


def run_model_installer_menu(
    models_dir: Path,
    on_model_installed: Optional[Callable[[str], None]] = None,
    hw_profile: Optional[dict] = None,
    compute_override: str = "auto",
) -> Optional[str]:
    """Interactive catalog selector/downloader with hardware-aware recommendations & tier tabs."""
    downloadable = [m for m in LOCAL_MODELS if is_model_downloadable(m)]
    profile = hw_profile if hw_profile is not None else hhw.load_hardware_profile()
    last_installed: Optional[str] = None
    active_tab = "a"
    search_query = ""

    tab_to_tier = {
        "1": "1-Tiny",
        "2": "2-Small",
        "3": "3-Medium",
        "4": "4-Mid",
        "5": "5-Large",
    }
    tier_to_num = {v: k for k, v in tab_to_tier.items()}

    while True:
        clear_screen()
        badges: dict[str, str] = {}
        recs: list[tuple[dict, dict, str]] = []
        if profile is not None:
            recs = hhw.recommend_models(downloadable, profile, compute_override=compute_override, limit=8)
            badges = {m["id"]: b for m, _ev, b in recs}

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
            heading = "Recommended for Your Hardware"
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
        if profile is not None:
            field("Hardware", hardware_summary(profile))
        field("Save folder", models_dir)
        avail = _width()
        if avail >= 112:
            print("\n  [a] All  [r] Recommended  |  [t1] Tiny 1-2B  [t2] Small 3-4B  [t3] Med 7-8B  [t4] Mid 9-16B  [t5] Large 20-35B\n")
        elif avail >= 76:
            print("\n  [a] All   [r] Recommended")
            print("  [t1] Tiny 1-2B  [t2] Small 3-4B  [t3] Med 7-8B  [t4] Mid 9-16B  [t5] Large 20-35B\n")
        else:
            print("\n  [a] All        [r] Recommended")
            print("  [t1] Tiny 1-2B   [t2] Small 3-4B   [t3] Med 7-8B")
            print("  [t4] Mid 9-16B   [t5] Large 20-35B\n")

        eval_map: dict[str, dict] = {}
        rows: list[dict] = []
        for idx, m in enumerate(shown, start=1):
            installed = is_model_installed(m, models_dir)
            size_str = f"{float(m.get('size_gib') or 0):.1f}G"
            status = "[INSTALLED]" if installed else "[Install]"
            if profile is not None:
                ev = hhw.evaluate_model(m, profile, compute_override=compute_override)
                eval_map[m["id"]] = ev
                mode_str = "Combo" if ev["mode"] == "Combined" else ev["mode"]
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
                role_str = f"[NO TOOLS] {role_str}"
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

        print("\n  Type a number to download (e.g. 2 or 1,3), a filter (a/r/t1-t5 or search word),")
        print("  or 's' to go back.")
        try:
            raw = read_prompt("Choice: ").strip().lower()
        except EOFError:
            break

        if not raw or raw in ("s", "skip", "b", "back", "q", "quit"):
            break
        if raw in ("r", "a"):
            search_query = ""
            active_tab = raw
            continue
        if raw in ("t1", "t2", "t3", "t4", "t5"):
            search_query = ""
            active_tab = raw[1]
            continue

        parts = [p.strip() for p in raw.split(",") if p.strip()]
        if all(part.isdigit() for part in parts):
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
            if not model_supports_tools(m):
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


def run_setup_wizard(
    workspace: Path,
    models_dir: Path,
    on_model_installed: Optional[Callable[[str], None]] = None,
    force: bool = False,
) -> Optional[str]:
    """First-run installer wizard: hardware test + tools + shortcuts + GUI + model download."""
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
    section("Step 4/5 — Visual Desktop App (Optional)")
    env_cfg = _load_harness_env()
    if not env_cfg.get("INTERFACE") or force:
        install_gui = _ask_yes_no(
            "Install the visual Desktop App (windowed interface) now? "
            "(Optional — skip to use the text menu in terminal)",
            default_yes=False,
        )
        if install_gui:
            pyside_ok = False
            try:
                probe = subprocess.run(
                    [sys.executable, "-c", "import PySide6"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                pyside_ok = probe.returncode == 0
            except OSError:
                pyside_ok = False
            if pyside_ok:
                print("  " + status_badge(True) + " Visual Desktop App components are already installed.")
            else:
                aug_env = augmented_env()
                uv_bin = shutil.which("uv", path=aug_env.get("PATH"))
                if uv_bin:
                    print("  Downloading visual Desktop App components (first time may take a minute)...")
                    try:
                        res = subprocess.run(
                            [uv_bin, "run", "--with", "PySide6-Essentials", "python", "-c", "import PySide6"],
                            env=aug_env,
                        )
                        if res.returncode == 0:
                            pyside_ok = True
                            print("  " + status_badge(True) + " Visual Desktop App is ready.")
                        else:
                            notice(
                                f"WARNING: Could not finish installing Desktop App components (exit code {res.returncode}). "
                                "You can retry later from Settings."
                            )
                    except OSError as exc:
                        notice(f"WARNING: Could not run the 'uv' helper to install the Desktop App: {exc}")
                else:
                    notice(
                        "WARNING: The 'uv' helper tool is not installed, so the Desktop App could not be set up automatically."
                    )
            if not pyside_ok:
                notice("WARNING: Visual Desktop App could not be set up. Using the terminal text menu as default.")
            use_gui_default = pyside_ok and _ask_yes_no(
                "Open the visual Desktop App by default when you launch Harness?",
                default_yes=True,
            )
            chosen_iface = "frontend" if use_gui_default else "cli"
            _save_harness_env_key("INTERFACE", chosen_iface)
            field("Default mode", "Visual Desktop App" if chosen_iface == "frontend" else "Terminal text menu")
        else:
            _save_harness_env_key("INTERFACE", "cli")
            print("  Using the terminal text menu (you can switch to the visual Desktop App anytime in Settings).")
    else:
        saved_iface = env_cfg.get("INTERFACE", "cli")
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

    print("\n  " + status_badge(True) + " Setup complete!")
    print("Note: Harness runs 100% on your computer by default. If you ever want to")
    print("connect a cloud AI API key instead, open Settings (or run 'harness settings').")
    return selected_model
