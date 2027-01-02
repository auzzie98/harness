#!/usr/bin/env python3
"""Built-in hardware detector, micro-benchmark, speed projector, and model recommender.

Uses Python 3 standard library only. Works on Linux, Windows, and macOS.
Persists the latest hardware profile outside the repo at ~/.config/opencode/hardware.json.
"""

from __future__ import annotations

import copy
import json
import os
import platform
import re
import secrets
import signal
import socket
import stat
import statistics
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

IS_WINDOWS = os.name == "nt"
IS_MACOS = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")

HW_PROFILE_FILE = Path.home() / ".config" / "opencode" / "hardware.json"
PROFILE_VERSION = 2

_FIT_SUPPORT_CACHE: dict[str, bool] = {}

_GGUF_TYPE_UINT8 = 0
_GGUF_TYPE_INT8 = 1
_GGUF_TYPE_UINT16 = 2
_GGUF_TYPE_INT16 = 3
_GGUF_TYPE_UINT32 = 4
_GGUF_TYPE_INT32 = 5
_GGUF_TYPE_FLOAT32 = 6
_GGUF_TYPE_BOOL = 7
_GGUF_TYPE_STRING = 8
_GGUF_TYPE_ARRAY = 9
_GGUF_TYPE_UINT64 = 10
_GGUF_TYPE_INT64 = 11
_GGUF_TYPE_FLOAT64 = 12

_GGUF_SCALAR_FORMATS: dict[int, tuple[str, int]] = {
    _GGUF_TYPE_UINT8: ("<B", 1),
    _GGUF_TYPE_INT8: ("<b", 1),
    _GGUF_TYPE_UINT16: ("<H", 2),
    _GGUF_TYPE_INT16: ("<h", 2),
    _GGUF_TYPE_UINT32: ("<I", 4),
    _GGUF_TYPE_INT32: ("<i", 4),
    _GGUF_TYPE_FLOAT32: ("<f", 4),
    _GGUF_TYPE_BOOL: ("<?", 1),
    _GGUF_TYPE_UINT64: ("<Q", 8),
    _GGUF_TYPE_INT64: ("<q", 8),
    _GGUF_TYPE_FLOAT64: ("<d", 8),
}

_GGUF_WANTED_SUFFIXES = (
    "block_count",
    "attention.head_count",
    "attention.head_count_kv",
    "embedding_length",
    "attention.key_length",
    "attention.value_length",
    "context_length",
    "expert_count",
    "expert_used_count",
)

_INTEGRATED_GPU_TOKENS = (
    "radeon(tm) graphics",
    "radeon graphics",
    "610m",
    "660m",
    "680m",
    "740m",
    "760m",
    "780m",
    "880m",
    "890m",
    "vega",
    "uhd graphics",
    "iris",
    "intel(r) graphics",
    "hd graphics",
    "microsoft basic",
    "llvmpipe",
)

_GPU_BW_TABLE: list[tuple[str, float]] = [
    ("5090", 1500.0),
    ("4090", 950.0),
    ("3090", 880.0),
    ("5080", 720.0),
    ("4080", 720.0),
    ("3080", 700.0),
    ("4070 ti", 550.0),
    ("5070", 520.0),
    ("4070", 450.0),
    ("3070", 450.0),
    ("3060 ti", 420.0),
    ("3060", 350.0),
    ("4060 ti", 290.0),
    ("4060", 270.0),
    ("3050", 210.0),
    ("2080", 420.0),
    ("2070", 380.0),
    ("2060", 300.0),
    ("1660", 250.0),
    ("7900", 800.0),
    ("7800", 580.0),
    ("7700", 420.0),
    ("6800", 420.0),
    ("6700", 420.0),
    ("7600", 260.0),
    ("6600", 260.0),
    ("arc a7", 450.0),
    ("arc b5", 420.0),
    ("m4 max", 400.0),
    ("m3 max", 400.0),
    ("m4 pro", 220.0),
    ("m3 pro", 220.0),
    ("m2 max", 350.0),
    ("m1 max", 350.0),
    ("m2 pro", 190.0),
    ("m1 pro", 190.0),
    ("m4", 115.0),
    ("m3", 105.0),
    ("m2", 100.0),
    ("m1", 80.0),
]


# Child tools get only what they need; host secrets are never inherited.
_CHILD_ENV_NAMES = frozenset("""
PATH HOME USER LOGNAME SHELL LANG LANGUAGE TZ TMPDIR TEMP TMP TERM COLORTERM TERM_PROGRAM NO_COLOR FORCE_COLOR
DISPLAY WAYLAND_DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS DESKTOP_SESSION SESSION_MANAGER
LD_LIBRARY_PATH HSA_OVERRIDE_GFX_VERSION
NVIDIA_VISIBLE_DEVICES LLAMA_SERVER_BIN LLAMA_BENCH_BIN LLAMA_THREADS HARNESS_LLAMA_MCP_CONFIG
HTTP_PROXY HTTPS_PROXY NO_PROXY ALL_PROXY SSL_CERT_FILE SSL_CERT_DIR NODE_EXTRA_CA_CERTS
LOCALAPPDATA APPDATA SYSTEMROOT SYSTEMDRIVE WINDIR COMSPEC PATHEXT USERPROFILE USERNAME HOMEDRIVE HOMEPATH
PROGRAMFILES PROGRAMFILES(X86) PROGRAMDATA PSMODULEPATH
""".split())
_CHILD_ENV_PREFIXES = (
    "LC_", "XDG_", "CUDA_", "ROCR_", "HIP_", "VK_", "GGML_",
    "QT_", "GTK_", "GDK_", "GNOME_", "KDE_", "FONTCONFIG_",
)


def child_env(extra: Optional[dict[str, str]] = None) -> dict[str, str]:
    """Return an allowlisted copy of the environment, plus explicit additions."""
    env = {
        k: v for k, v in os.environ.items()
        if k.upper() in _CHILD_ENV_NAMES or k.upper().startswith(_CHILD_ENV_PREFIXES)
    }
    env.update(extra or {})
    return env


def _listening_inodes_for_port(port: int) -> set[str]:
    """Return socket inodes currently listening on TCP `port` (Linux /proc)."""
    inodes: set[str] = set()
    hex_port = f"{int(port):04X}"
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(table, encoding="utf-8", errors="replace") as fh:
                next(fh, None)
                for line in fh:
                    parts = line.split()
                    if len(parts) < 10 or parts[3] != "0A":  # TCP_LISTEN
                        continue
                    local_addr = parts[1]
                    if local_addr.endswith(f":{hex_port}"):
                        inodes.add(f"socket:[{parts[9]}]")
        except OSError:
            continue
    return inodes


def _find_orphan_server_pids(
    token: str = "",
    port: Optional[int] = None,
    exclude_pids: Optional[set[int]] = None,
) -> list[int]:
    """Find surviving detached llama-server children belonging to our UID."""
    if IS_WINDOWS or not Path("/proc").is_dir():
        return []
    my_uid = os.getuid()
    my_pid = os.getpid()
    skip = set(exclude_pids or ())
    skip.add(my_pid)
    token_bytes = f"HARNESS_SERVER_TOKEN={token}".encode("utf-8") if token else b""
    port_str = str(int(port)) if port else ""
    listen_inodes = _listening_inodes_for_port(int(port)) if port else set()
    found: list[int] = []
    try:
        entries = os.listdir("/proc")
    except OSError:
        return []
    for entry in entries:
        if not entry.isdigit():
            continue
        pid = int(entry)
        if pid <= 1 or pid in skip:
            continue
        proc_dir = Path("/proc") / entry
        try:
            if proc_dir.stat().st_uid != my_uid:
                continue
        except OSError:
            continue
        # Only the spawn token proves Harness started it; a matching port may be the owner's own server.
        matched = False
        if token_bytes:
            try:
                raw_env = (proc_dir / "environ").read_bytes()
                if token_bytes in raw_env.split(b"\x00"):
                    matched = True
            except OSError:
                pass
        if matched:
            found.append(pid)
    return found


def spawn_server(
    cmd: list[str],
    *,
    port: Optional[int] = None,
    model_path: Optional[Path | str] = None,
    **kwargs,
) -> subprocess.Popen:
    """Popen a server in its own process group with an orphan-tracking token."""
    token = secrets.token_hex(16)
    base_env = kwargs.get("env")
    env = dict(child_env() if base_env is None else base_env)
    env["HARNESS_SERVER_TOKEN"] = token
    kwargs["env"] = env
    if not IS_WINDOWS:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(cmd, **kwargs)
    setattr(proc, "_harness_token", token)
    setattr(proc, "_harness_port", int(port) if port else None)
    setattr(proc, "_harness_model", str(model_path) if model_path else None)
    return proc


def stop_process_tree(proc: Optional[subprocess.Popen], timeout: float = 15.0) -> None:
    """Terminate, then kill, a spawn_server() process, its group, and detached orphans."""
    if proc is None:
        return

    def _signal_group(sig) -> None:
        pid = getattr(proc, "pid", None)
        if not IS_WINDOWS and isinstance(pid, int) and pid > 1:
            try:
                os.killpg(pid, sig)
            except OSError:
                pass

    def _kill_orphans() -> None:
        if IS_WINDOWS:
            return
        token = str(getattr(proc, "_harness_token", "") or "")
        port = getattr(proc, "_harness_port", None)
        if not token and not port:
            return
        my_pgid = os.getpgrp()
        exclude = {int(proc.pid)} if isinstance(getattr(proc, "pid", None), int) else set()
        orphan_pids = _find_orphan_server_pids(token=token, port=port, exclude_pids=exclude)
        if not orphan_pids:
            return
        for opid in orphan_pids:
            try:
                opgid = os.getpgid(opid)
                if opgid > 1 and opgid != my_pgid:
                    os.killpg(opgid, signal.SIGTERM)
                else:
                    os.kill(opid, signal.SIGTERM)
            except OSError:
                pass
        deadline = time.monotonic() + 3.0
        remaining = list(orphan_pids)
        while remaining and time.monotonic() < deadline:
            still = []
            for opid in remaining:
                try:
                    os.kill(opid, 0)
                    still.append(opid)
                except OSError:
                    pass
            if not still:
                return
            remaining = still
            time.sleep(0.1)
        for opid in remaining:
            try:
                opgid = os.getpgid(opid)
                if opgid > 1 and opgid != my_pgid:
                    os.killpg(opgid, signal.SIGKILL)
                else:
                    os.kill(opid, signal.SIGKILL)
            except OSError:
                pass

    try:
        if IS_WINDOWS:
            if proc.poll() is None:
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                               env=child_env(), capture_output=True, timeout=10, check=False)
        else:
            _signal_group(signal.SIGTERM)
            if proc.poll() is None:
                proc.terminate()
        proc.wait(timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        pass
    finally:
        # Runs even if a second interrupt arrives while waiting.
        if not IS_WINDOWS:
            _signal_group(signal.SIGKILL)
        try:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass
        _kill_orphans()


def open_private_log(path: Path):
    """Open a 0600 log for writing, refusing symlinks, hard links and other users' files."""
    if path.is_symlink():
        raise OSError(f"Refusing to write through symlink: {path}")
    flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags, 0o600)
    try:
        info = os.fstat(fd)
        if not IS_WINDOWS:
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
                raise OSError(f"Refusing unsafe log file: {path}")
            os.fchmod(fd, 0o600)
        os.ftruncate(fd, 0)
        return os.fdopen(fd, "w", encoding="utf-8", errors="replace")
    except BaseException:
        os.close(fd)
        raise


def quarantine_corrupt(path: Path) -> None:
    """Move an unreadable state file aside so a later save cannot destroy it."""
    target = path.with_name(f"{path.name}.corrupt.{time.time_ns()}")
    try:
        os.replace(path, target)
    except OSError as exc:
        print(f"WARNING: {path} is corrupt and could not be moved aside: {exc}", file=sys.stderr)
        return
    print(f"WARNING: {path} is corrupt. It was preserved as {target}. "
          "Fix it and rename it back to recover your settings.", file=sys.stderr)


def load_hardware_profile() -> Optional[dict]:
    """Load persisted hardware profile (v2 or legacy v1), or None if missing/corrupt."""
    if not HW_PROFILE_FILE.is_file():
        return None
    try:
        data = json.loads(HW_PROFILE_FILE.read_text(encoding="utf-8", errors="replace"))
    except json.JSONDecodeError:
        quarantine_corrupt(HW_PROFILE_FILE)
        return None
    except OSError:
        return None
    if not isinstance(data, dict) or data.get("version") not in (1, PROFILE_VERSION):
        return None
    required = ("cpu_name", "cpu_cores", "ram_total_gib", "cpu_bw_gbs", "gpu_bw_gbs")
    if not all(k in data for k in required):
        return None
    if data.get("version") == 1:
        # Upgrade schema marker in memory; legacy model_benchmarks lack hw_fingerprint
        # so is_benchmark_valid / is_benchmark_tuned will handle them conservatively.
        data["version"] = PROFILE_VERSION
        data["_migrated_from_v1"] = True
    return data


def save_hardware_profile(profile: dict) -> None:
    """Atomically save hardware profile JSON outside the repository."""
    HW_PROFILE_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(profile)
    payload["version"] = PROFILE_VERSION
    text = json.dumps(payload, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".hardware.json.", dir=str(HW_PROFILE_FILE.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        if not IS_WINDOWS:
            os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, HW_PROFILE_FILE)
        if not IS_WINDOWS:
            os.chmod(HW_PROFILE_FILE, 0o600)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _run_text(cmd: list[str], timeout: float = 5.0, env: Optional[dict[str, str]] = None) -> str:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            env=child_env() if env is None else env,
        )
        return (proc.stdout or "") + ("\n" + proc.stderr if proc.returncode != 0 and proc.stderr else "")
    except (OSError, subprocess.SubprocessError):
        return ""


def _detect_cpu_name() -> str:
    if IS_LINUX:
        try:
            for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines():
                if line.lower().startswith("model name") and ":" in line:
                    return line.split(":", 1)[1].strip()
        except OSError:
            pass
    elif IS_WINDOWS:
        try:
            import winreg  # type: ignore

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            ) as key:
                val, _ = winreg.QueryValueEx(key, "ProcessorNameString")
                if val:
                    return str(val).strip()
        except Exception:
            pass
    elif IS_MACOS:
        out = _run_text(["sysctl", "-n", "machdep.cpu.brand_string"], timeout=3.0).strip()
        if out:
            return out
    return (platform.processor() or platform.machine() or "Unknown CPU").strip()


def _cgroup_memory_gib() -> Optional[tuple[float, float]]:
    """Return the tightest cgroup v2 (limit, free) around this process in GiB, or None."""
    try:
        line = next(l for l in Path("/proc/self/cgroup").read_text().splitlines() if l.startswith("0::"))
    except (OSError, StopIteration):
        return None
    root = Path("/sys/fs/cgroup")
    node = root / line[3:].lstrip("/")
    tightest = None
    while node == root or root in node.parents:
        try:
            limit = int((node / "memory.max").read_text())  # "max" means unlimited
            used = int((node / "memory.current").read_text())
        except (OSError, ValueError):
            pass
        else:
            pair = (limit / 1024**3, max(0, limit - used) / 1024**3)
            tightest = pair if tightest is None else (min(tightest[0], pair[0]), min(tightest[1], pair[1]))
        node = node.parent
    return tightest


def _detect_ram_gib() -> tuple[float, float]:
    """Return (ram_total_gib, ram_avail_gib)."""
    if IS_LINUX:
        total_kb = 0
        avail_kb = 0
        try:
            for line in Path("/proc/meminfo").read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("MemTotal:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        total_kb = int(parts[1])
                elif line.startswith("MemAvailable:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        avail_kb = int(parts[1])
        except OSError:
            pass
        if total_kb > 0:
            total_gib = round(total_kb / (1024 * 1024), 2)
            avail_gib = round((avail_kb or int(total_kb * 0.6)) / (1024 * 1024), 2)
            cgroup = _cgroup_memory_gib()
            if cgroup and cgroup[0] < total_gib:
                total_gib, avail_gib = round(cgroup[0], 2), round(min(avail_gib, cgroup[1]), 2)
            return (total_gib, avail_gib)
    elif IS_WINDOWS:
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return (
                    round(stat.ullTotalPhys / (1024 ** 3), 2),
                    round(stat.ullAvailPhys / (1024 ** 3), 2),
                )
        except Exception:
            pass
    elif IS_MACOS:
        total_raw = _run_text(["sysctl", "-n", "hw.memsize"], timeout=3.0).strip()
        if total_raw.isdigit():
            total_gib = round(int(total_raw) / (1024 ** 3), 2)
            return (total_gib, round(total_gib * 0.7, 2))
    return (8.0, 4.0)


def _is_integrated_gpu(name: str, vram_total_gib: float) -> bool:
    lname = (name or "").lower()
    if any(tok in lname for tok in _INTEGRATED_GPU_TOKENS):
        return True
    if 0.0 <= vram_total_gib < 2.5 and not IS_MACOS:
        return True
    return False


def _detect_vendor(name: str) -> str:
    lname = (name or "").lower()
    if any(k in lname for k in ("nvidia", "geforce", "rtx", "gtx", "quadro", "tesla")):
        return "nvidia"
    if any(k in lname for k in ("amd", "radeon", "rx ")):
        return "amd"
    if any(k in lname for k in ("intel", "arc ", "uhd", "iris")):
        return "intel"
    if any(k in lname for k in ("apple", "m1", "m2", "m3", "m4")):
        return "apple"
    return "unknown"


def _probe_nvidia_smi() -> Optional[dict]:
    out = _run_text(
        ["nvidia-smi", "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"],
        timeout=5.0,
    )
    if not out.strip():
        return None
    best = None
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3:
            continue
        name = parts[0]
        try:
            total_mib = float(parts[1])
            free_mib = float(parts[2])
        except ValueError:
            continue
        if best is None or total_mib > best["total_mib"]:
            best = {
                "name": name,
                "total_mib": total_mib,
                "free_mib": free_mib,
                "vendor": "nvidia",
                "backend": "cuda",
            }
    if best is None:
        return None
    return {
        "gpu_name": best["name"],
        "gpu_vendor": "nvidia",
        "gpu_backend": "cuda",
        "vram_total_gib": round(best["total_mib"] / 1024.0, 2),
        "vram_free_gib": round(best["free_mib"] / 1024.0, 2),
    }


def _probe_llama_devices(
    llama_server_cmd: Optional[list[str]],
    llama_env: Optional[dict[str, str]],
) -> tuple[list[str], Optional[dict]]:
    if not llama_server_cmd:
        return ([], None)
    merged_env = child_env()
    if llama_env:
        merged_env.update(llama_env)
    out = _run_text(list(llama_server_cmd) + ["--list-devices"], timeout=10.0, env=merged_env)
    if not out.strip():
        return ([], None)

    devices: list[str] = []
    best_gpu: Optional[dict] = None
    dev_re = re.compile(
        r"^\s*(CUDA|Vulkan|ROCm|HIP|Metal|SYCL|OpenCL)(\d*)\s*:\s*([^(]+?)(?:\s*\(([^)]+)\))?\s*$",
        re.IGNORECASE,
    )
    mib_re = re.compile(r"(\d+(?:\.\d+)?)\s*MiB", re.IGNORECASE)
    for line in out.splitlines():
        s = line.strip()
        if not s:
            continue
        m = dev_re.match(s)
        if not m:
            continue
        devices.append(s)
        backend_raw, _idx, dev_name, mem_part = m.groups()
        dev_name = dev_name.strip()
        backend = backend_raw.lower()
        if backend == "hip":
            backend = "rocm"
        total_gib = 0.0
        free_gib = 0.0
        if mem_part:
            nums = [float(x) for x in mib_re.findall(mem_part)]
            if len(nums) >= 2:
                total_gib = round(nums[0] / 1024.0, 2)
                free_gib = round(nums[1] / 1024.0, 2)
            elif len(nums) == 1:
                total_gib = round(nums[0] / 1024.0, 2)
                free_gib = total_gib
        if best_gpu is None or total_gib > best_gpu["vram_total_gib"]:
            best_gpu = {
                "gpu_name": dev_name,
                "gpu_vendor": _detect_vendor(dev_name),
                "gpu_backend": backend,
                "vram_total_gib": total_gib,
                "vram_free_gib": free_gib,
            }
    return (devices, best_gpu)


def _probe_windows_gpu() -> Optional[dict]:
    if not IS_WINDOWS:
        return None
    best: Optional[dict] = None
    try:
        import winreg  # type: ignore

        class_key = r"SYSTEM\ControlSet001\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, class_key) as root:
            for idx in range(64):
                try:
                    sub_name = winreg.EnumKey(root, idx)
                except OSError:
                    break
                if not sub_name.isdigit():
                    continue
                try:
                    with winreg.OpenKey(root, sub_name) as sub:
                        name, _ = winreg.QueryValueEx(sub, "DriverDesc")
                        name_str = str(name).strip()
                        if not name_str:
                            continue
                        vram_bytes = 0
                        for val_name in ("HardwareInformation.qwMemorySize", "HardwareInformation.MemorySize"):
                            try:
                                raw, _ = winreg.QueryValueEx(sub, val_name)
                                if isinstance(raw, int) and raw > 0:
                                    vram_bytes = raw
                                    break
                                if isinstance(raw, (bytes, bytearray)) and len(raw) in (4, 8):
                                    vram_bytes = int.from_bytes(raw, byteorder="little", signed=False)
                                    if vram_bytes > 0:
                                        break
                            except OSError:
                                pass
                        vram_gib = round(vram_bytes / (1024 ** 3), 2) if vram_bytes > 0 else 0.0
                        cand = {
                            "gpu_name": name_str,
                            "gpu_vendor": _detect_vendor(name_str),
                            "gpu_backend": "vulkan",
                            "vram_total_gib": vram_gib,
                            "vram_free_gib": vram_gib,
                        }
                        if best is None or cand["vram_total_gib"] > best["vram_total_gib"]:
                            best = cand
                except OSError:
                    continue
    except Exception:
        pass

    if best is not None and best["gpu_name"]:
        return best

    ps_out = _run_text(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM | ConvertTo-Json",
        ],
        timeout=8.0,
    ).strip()
    if ps_out:
        try:
            parsed = json.loads(ps_out)
            items = parsed if isinstance(parsed, list) else [parsed]
            for item in items:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("Name") or "").strip()
                if not name:
                    continue
                raw_ram = item.get("AdapterRAM") or 0
                try:
                    ram_bytes = int(raw_ram)
                except (TypeError, ValueError):
                    ram_bytes = 0
                vram_gib = round(max(0, ram_bytes) / (1024 ** 3), 2)
                cand = {
                    "gpu_name": name,
                    "gpu_vendor": _detect_vendor(name),
                    "gpu_backend": "vulkan",
                    "vram_total_gib": vram_gib,
                    "vram_free_gib": vram_gib,
                }
                if best is None or cand["vram_total_gib"] > best["vram_total_gib"]:
                    best = cand
        except json.JSONDecodeError:
            pass
    return best


def _probe_linux_gpu() -> Optional[dict]:
    if not IS_LINUX:
        return None
    vram_total_gib = 0.0
    drm_root = Path("/sys/class/drm")
    if drm_root.is_dir():
        for card_mem in drm_root.glob("card*/device/mem_info_vram_total"):
            try:
                raw = card_mem.read_text(encoding="utf-8", errors="replace").strip()
                if raw.isdigit():
                    gib = round(int(raw) / (1024 ** 3), 2)
                    if gib > vram_total_gib:
                        vram_total_gib = gib
            except OSError:
                pass

    gpu_name = ""
    lspci_out = _run_text(["lspci"], timeout=5.0)
    for line in lspci_out.splitlines():
        if re.search(r"\b(VGA|3D|Display)\b", line, re.IGNORECASE):
            parts = line.split(":", 2)
            cand_name = parts[2].strip() if len(parts) >= 3 else line.strip()
            if not gpu_name or any(k in cand_name.lower() for k in ("nvidia", "amd", "radeon", "intel")):
                gpu_name = cand_name
                if "nvidia" in cand_name.lower():
                    break

    if not gpu_name and vram_total_gib == 0.0:
        return None
    return {
        "gpu_name": gpu_name or "Unknown GPU",
        "gpu_vendor": _detect_vendor(gpu_name),
        "gpu_backend": "vulkan" if gpu_name else "cpu",
        "vram_total_gib": vram_total_gib,
        "vram_free_gib": vram_total_gib,
    }


def detect_hardware(
    llama_server_cmd: Optional[list[str]] = None,
    llama_env: Optional[dict[str, str]] = None,
) -> dict:
    """Detect OS, CPU, RAM, and best GPU/VRAM using stdlib probes."""
    cpu_name = _detect_cpu_name()
    cpu_cores = os.cpu_count() or 4
    ram_total_gib, ram_avail_gib = _detect_ram_gib()

    gpu_info: Optional[dict] = _probe_nvidia_smi()
    llama_devices, llama_gpu = _probe_llama_devices(llama_server_cmd, llama_env)

    if gpu_info is None and llama_gpu is not None:
        gpu_info = llama_gpu
    elif gpu_info is None:
        if IS_WINDOWS:
            gpu_info = _probe_windows_gpu()
        elif IS_LINUX:
            gpu_info = _probe_linux_gpu()
        elif IS_MACOS and platform.machine().lower() in ("arm64", "aarch64"):
            gpu_info = {
                "gpu_name": cpu_name,
                "gpu_vendor": "apple",
                "gpu_backend": "metal",
                "vram_total_gib": round(ram_total_gib * 0.75, 2),
                "vram_free_gib": round(ram_avail_gib * 0.75, 2),
            }

    if gpu_info is None:
        gpu_name = "None detected"
        gpu_vendor = "none"
        gpu_backend = "cpu"
        vram_total_gib = 0.0
        vram_free_gib = 0.0
        gpu_is_integrated = True
        gpu_has_compute = False
    else:
        gpu_name = str(gpu_info.get("gpu_name") or "Unknown GPU")
        gpu_vendor = str(gpu_info.get("gpu_vendor") or _detect_vendor(gpu_name))
        gpu_backend = str(gpu_info.get("gpu_backend") or "cpu")
        vram_total_gib = float(gpu_info.get("vram_total_gib") or 0.0)
        vram_free_gib = float(vram_total_gib if gpu_info.get("vram_free_gib") is None else gpu_info["vram_free_gib"])
        gpu_is_integrated = _is_integrated_gpu(gpu_name, vram_total_gib)
        if IS_MACOS and gpu_vendor == "apple":
            gpu_is_integrated = False
            gpu_has_compute = vram_total_gib >= 2.5
        elif not gpu_is_integrated and vram_total_gib >= 2.5:
            gpu_has_compute = True
        elif llama_gpu is not None and not _is_integrated_gpu(llama_gpu["gpu_name"], llama_gpu["vram_total_gib"]) and llama_gpu["vram_total_gib"] >= 2.5:
            gpu_has_compute = True
        else:
            gpu_has_compute = False

    return {
        "os": platform.system(),
        "os_release": platform.release(),
        "arch": platform.machine(),
        "cpu_name": cpu_name,
        "cpu_cores": int(cpu_cores),
        "ram_total_gib": float(ram_total_gib),
        "ram_avail_gib": float(ram_avail_gib),
        "gpu_name": gpu_name,
        "gpu_vendor": gpu_vendor,
        "gpu_backend": gpu_backend if gpu_has_compute else "cpu",
        "vram_total_gib": float(vram_total_gib),
        "vram_free_gib": float(vram_free_gib),
        "gpu_is_integrated": bool(gpu_is_integrated),
        "gpu_has_compute": bool(gpu_has_compute),
        "llama_devices": llama_devices,
    }


def _estimate_gpu_bw_gbs(gpu_name: str, vram_total_gib: float, is_integrated: bool, cpu_bw_gbs: float) -> float:
    if is_integrated and not (IS_MACOS and "apple" in (gpu_name or "").lower()):
        return round(min(cpu_bw_gbs * 1.15, 70.0), 1)
    lname = (gpu_name or "").lower()
    for token, bw in _GPU_BW_TABLE:
        if token in lname:
            return bw
    if vram_total_gib >= 20.0:
        return 750.0
    if vram_total_gib >= 16.0:
        return 500.0
    if vram_total_gib >= 12.0:
        return 340.0
    if vram_total_gib >= 8.0:
        return 260.0
    if vram_total_gib >= 6.0:
        return 210.0
    if vram_total_gib >= 4.0:
        return 170.0
    return round(min(cpu_bw_gbs * 1.15, 70.0), 1)


def _run_cpu_microbench(cpu_name: str = "", cpu_cores: int = 4) -> dict:
    """Fast (~0.6-1.2s) stdlib memory-copy + compute micro-benchmark."""
    buf_bytes = 32 * 1024 * 1024
    src = bytearray(b"\x5a" * buf_bytes)
    dst = bytearray(buf_bytes)

    # Warmup pass
    dst[:] = src
    passes = 8
    t0 = time.perf_counter()
    for _ in range(passes):
        dst[:] = src
    mem_elapsed = max(time.perf_counter() - t0, 1e-4)
    mem_copy_gbs = (buf_bytes * passes) / mem_elapsed / (1024 ** 3)

    t1 = time.perf_counter()
    acc = 0.0
    for i in range(1, 250000):
        acc += (i * 0.12345) / (i + 1.0)
    compute_ms = (time.perf_counter() - t1) * 1000.0
    if acc < 0:
        mem_copy_gbs += 0.0  # keep acc live

    # Convert single-threaded bytearray copy + core/brand hints into realistic
    # effective multi-threaded CPU LLM decode memory bandwidth (GB/s).
    lname = (cpu_name or "").lower()
    cores = max(1, int(cpu_cores))
    base_bw = mem_copy_gbs * 1.85 + min(cores, 16) * 1.45

    if any(tok in lname for tok in ("7520u", "7320u", "7530u", "n100", "n200", "n95", "celeron", "pentium", "athlon")):
        base_bw = min(base_bw, 26.0)
        base_bw = max(base_bw, 19.0)
    elif re.search(r"\b\d{4}u\b", lname) or "u-series" in lname:
        base_bw = min(base_bw, 34.0)
    elif any(tok in lname for tok in ("9950x", "9900x", "9700x", "9600x", "7950x", "7900x", "7800x3d", "7700x", "7600x", "13900", "14900", "13700", "14700", "ultra 7", "ultra 9")):
        base_bw = max(base_bw, 52.0)
    elif any(tok in lname for tok in ("5950x", "5900x", "5800x", "5700x", "5600x", "3900x", "3800x", "3700x", "12700", "12900")):
        base_bw = max(base_bw, 38.0)

    # Slight scaling adjustment for single-core speed
    if compute_ms > 45.0:
        base_bw *= 0.92
    elif compute_ms < 15.0:
        base_bw *= 1.08

    cpu_bw_gbs = round(min(95.0, max(12.0, base_bw)), 1)
    return {
        "mem_copy_gbs": round(mem_copy_gbs, 2),
        "compute_ms": round(compute_ms, 1),
        "cpu_bw_gbs": cpu_bw_gbs,
    }


def _parse_llama_bench_metrics(output: str) -> Optional[dict]:
    """Extract prompt (pp) and generation (tg) tok/s metrics from llama-bench output."""
    text = (output or "").strip()
    if not text:
        return None

    tg_tps: Optional[float] = None
    tg_stddev: Optional[float] = None
    pp_tps: Optional[float] = None
    pp_stddev: Optional[float] = None

    for start_char in ("[", "{"):
        idx = text.find(start_char)
        if idx == -1:
            continue
        try:
            parsed = json.loads(text[idx:])
            rows = parsed if isinstance(parsed, list) else [parsed]
            for row in rows:
                if not isinstance(row, dict):
                    continue
                avg = row.get("avg_ts")
                if avg is None:
                    continue
                avg_val = round(float(avg), 2)
                std_raw = row.get("stddev_ts")
                std_val = round(float(std_raw), 2) if std_raw is not None else None
                n_gen = int(row.get("n_gen") or 0)
                n_prompt = int(row.get("n_prompt") or 0)
                if n_gen > 0:
                    tg_tps = avg_val
                    tg_stddev = std_val
                elif n_prompt > 0 and n_gen == 0:
                    pp_tps = avg_val
                    pp_stddev = std_val
            if tg_tps is not None or pp_tps is not None:
                return {
                    "tg_tps": tg_tps,
                    "tg_stddev": tg_stddev,
                    "pp_tps": pp_tps,
                    "pp_stddev": pp_stddev,
                }
        except (json.JSONDecodeError, TypeError, ValueError):
            pass

    m_tg = re.search(r"\btg\d+\s*\|\s*([0-9]+(?:\.[0-9]+)?)\s*(?:±|t/s|\|)", text)
    if m_tg:
        tg_tps = round(float(m_tg.group(1)), 2)
    m_pp = re.search(r"\bpp\d+\s*\|\s*([0-9]+(?:\.[0-9]+)?)\s*(?:±|t/s|\|)", text)
    if m_pp:
        pp_tps = round(float(m_pp.group(1)), 2)

    if tg_tps is None and pp_tps is None:
        return None
    return {
        "tg_tps": tg_tps,
        "tg_stddev": tg_stddev,
        "pp_tps": pp_tps,
        "pp_stddev": pp_stddev,
    }


def _parse_llama_bench_tps(output: str) -> Optional[float]:
    """Extract token generation (tg) tok/s from llama-bench JSON or table output."""
    metrics = _parse_llama_bench_metrics(output)
    return metrics.get("tg_tps") if metrics else None


def _gguf_read_str(fh) -> str:
    raw_len = fh.read(8)
    if len(raw_len) != 8:
        raise EOFError("Truncated GGUF string length")
    (length,) = struct.unpack("<Q", raw_len)
    if length > 16 * 1024 * 1024:
        raise ValueError("Unreasonable GGUF string length")
    raw = fh.read(length)
    if len(raw) != length:
        raise EOFError("Truncated GGUF string bytes")
    return raw.decode("utf-8", errors="replace")


def _gguf_skip_str(fh) -> None:
    raw_len = fh.read(8)
    if len(raw_len) != 8:
        raise EOFError("Truncated GGUF string length")
    (length,) = struct.unpack("<Q", raw_len)
    if length > 256 * 1024 * 1024:
        raise ValueError("Unreasonable GGUF string length")
    fh.seek(length, os.SEEK_CUR)


def _gguf_skip_strs(fh, count: int) -> None:
    """Skip many strings. Token lists hold 100k+ entries, so walk a buffer instead of seeking for each."""
    unpack_from = struct.Struct("<Q").unpack_from
    buf, pos = b"", 0
    for _ in range(count):
        if len(buf) - pos < 8:
            buf, pos = buf[pos:] + fh.read(1024 * 1024), 0
            if len(buf) < 8:
                raise EOFError("Truncated GGUF string length")
        (length,) = unpack_from(buf, pos)
        if length > 256 * 1024 * 1024:
            raise ValueError("Unreasonable GGUF string length")
        pos += 8 + length
        if pos > len(buf):
            fh.seek(pos - len(buf), os.SEEK_CUR)
            buf, pos = b"", 0
    fh.seek(pos - len(buf), os.SEEK_CUR)


def _gguf_read_value(fh, val_type: int, keep: bool):
    if val_type in _GGUF_SCALAR_FORMATS:
        fmt, size = _GGUF_SCALAR_FORMATS[val_type]
        if not keep:
            fh.seek(size, os.SEEK_CUR)
            return None
        raw = fh.read(size)
        if len(raw) != size:
            raise EOFError("Truncated GGUF scalar")
        return struct.unpack(fmt, raw)[0]
    if val_type == _GGUF_TYPE_STRING:
        if keep:
            return _gguf_read_str(fh)
        _gguf_skip_str(fh)
        return None
    if val_type == _GGUF_TYPE_ARRAY:
        header = fh.read(12)
        if len(header) != 12:
            raise EOFError("Truncated GGUF array header")
        elem_type, count = struct.unpack("<IQ", header)
        if count > 50_000_000:
            raise ValueError("Unreasonable GGUF array count")
        if elem_type in _GGUF_SCALAR_FORMATS:
            fmt, elem_size = _GGUF_SCALAR_FORMATS[elem_type]
            if not keep:
                fh.seek(elem_size * count, os.SEEK_CUR)
                return None
            # Only keep reasonably small arrays (e.g. per-layer KV head counts).
            if count > 4096:
                fh.seek(elem_size * count, os.SEEK_CUR)
                return None
            raw = fh.read(elem_size * count)
            if len(raw) != elem_size * count:
                raise EOFError("Truncated GGUF scalar array")
            return list(struct.unpack(f"<{count}{fmt[1:]}", raw))
        if elem_type == _GGUF_TYPE_STRING:
            if keep and count <= 512:
                return [_gguf_read_str(fh) for _ in range(count)]
            _gguf_skip_strs(fh, count)
            return None
        out = [] if keep and count <= 512 else None
        for _ in range(count):
            val = _gguf_read_value(fh, elem_type, out is not None)
            if out is not None:
                out.append(val)
        return out
    raise ValueError(f"Unsupported GGUF value type: {val_type}")


def _gguf_total_bytes(path: Path, own_size: int) -> int:
    """Bytes across all shards of a split GGUF; 0 (unknown) if any shard is missing."""
    match = re.fullmatch(r"(.+)-(\d{5})-of-(\d{5})\.gguf", path.name, re.I)
    if not match:
        return own_size
    prefix, count = match[1], int(match[3])
    try:
        return sum(path.with_name(f"{prefix}-{i:05d}-of-{match[3]}.gguf").stat().st_size
                   for i in range(1, count + 1))
    except OSError:
        return 0


_GGUF_METADATA: dict[str, tuple[tuple, dict]] = {}


def read_gguf_metadata(model_path: Optional[Path]) -> Optional[dict]:
    """Read key architectural metadata from a GGUF header, once per file version."""
    if model_path is None:
        return None
    path = Path(model_path)
    try:
        st = path.stat()
    except OSError:
        return None
    identity = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    known = _GGUF_METADATA.get(str(path))
    if known is None or known[0] != identity:
        meta = _parse_gguf_metadata(path)
        if meta is None:
            return None
        known = _GGUF_METADATA[str(path)] = (identity, meta)
    meta = copy.deepcopy(known[1])
    # Other shards can appear or vanish without changing this file.
    meta["size_gib"] = round(_gguf_total_bytes(path, st.st_size) / (1024 ** 3), 2)
    return meta


def _parse_gguf_metadata(p: Path) -> Optional[dict]:
    """Parse a GGUF v2/v3 header using stdlib only."""
    try:
        st = p.stat()
        if st.st_size < 24:
            return None
        with p.open("rb") as fh:
            magic = fh.read(4)
            if magic != b"GGUF":
                return None
            hdr = fh.read(20)
            if len(hdr) != 20:
                return None
            version, _tensor_count, kv_count = struct.unpack("<IQQ", hdr)
            if version not in (2, 3) or kv_count > 100_000:
                return None

            raw_kv: dict[str, object] = {}
            for _ in range(kv_count):
                key = _gguf_read_str(fh)
                raw_type = fh.read(4)
                if len(raw_type) != 4:
                    break
                (val_type,) = struct.unpack("<I", raw_type)
                keep = key == "general.architecture" or any(key.endswith("." + suf) for suf in _GGUF_WANTED_SUFFIXES)
                val = _gguf_read_value(fh, val_type, keep)
                if keep and val is not None:
                    raw_kv[key] = val
    except (OSError, struct.error, EOFError, ValueError):
        return None

    arch_raw = raw_kv.get("general.architecture")
    arch = str(arch_raw) if isinstance(arch_raw, str) else ""

    def _lookup(suffix: str):
        if arch:
            pref = f"{arch}.{suffix}"
            if pref in raw_kv:
                return raw_kv[pref]
        for k, v in raw_kv.items():
            if k.endswith("." + suffix):
                return v
        return None

    def _as_int(val, default: int = 0) -> int:
        if isinstance(val, bool):
            return default
        if isinstance(val, int):
            return val
        if isinstance(val, float):
            return int(val)
        return default

    n_layers = _as_int(_lookup("block_count"), 0)
    n_heads = _as_int(_lookup("attention.head_count"), 0)
    n_embd = _as_int(_lookup("embedding_length"), 0)
    train_ctx = _as_int(_lookup("context_length"), 0)
    n_experts = _as_int(_lookup("expert_count"), 0)
    n_experts_used = _as_int(_lookup("expert_used_count"), 0)

    kv_heads_raw = _lookup("attention.head_count_kv")
    n_kv_heads: object = 0
    if isinstance(kv_heads_raw, list) and kv_heads_raw:
        n_kv_heads = [int(x) for x in kv_heads_raw if isinstance(x, (int, float))]
    elif isinstance(kv_heads_raw, (int, float)):
        n_kv_heads = int(kv_heads_raw)
    elif n_heads > 0:
        n_kv_heads = n_heads

    head_dim_k = _as_int(_lookup("attention.key_length"), 0)
    if head_dim_k <= 0 and n_embd > 0 and n_heads > 0:
        head_dim_k = n_embd // n_heads
    head_dim_v = _as_int(_lookup("attention.value_length"), 0)
    if head_dim_v <= 0:
        head_dim_v = head_dim_k

    return {
        "arch": arch,
        "n_layers": n_layers,
        "n_heads": n_heads,
        "n_kv_heads": n_kv_heads,
        "n_embd": n_embd,
        "head_dim_k": head_dim_k,
        "head_dim_v": head_dim_v,
        "train_ctx": train_ctx,
        "n_experts": n_experts,
        "n_experts_used": n_experts_used,
        "file_size_bytes": int(st.st_size),
        "file_mtime": int(st.st_mtime),
        "size_gib": round(_gguf_total_bytes(p, st.st_size) / (1024 ** 3), 2),
    }


def estimate_kv_and_runtime_gib(
    model: dict,
    ctx_total: int,
    slots: int = 2,
    gguf_meta: Optional[dict] = None,
    cache_type: str = "q8_0",
) -> dict:
    """Estimate KV cache + compute buffer memory (GiB) for given context and slot count."""
    ctype = (cache_type or "q8_0").strip().lower()
    if ctype == "f16":
        bytes_per_elem = 2.0
    elif ctype.startswith("q4"):
        bytes_per_elem = 0.5625
    else:
        bytes_per_elem = 1.0625  # q8_0

    ctx = max(512, int(ctx_total or 4096))
    eff_slots = max(1, int(slots or 1))
    params_b = float(model.get("params_b") or 9.0)

    kv_gib: Optional[float] = None
    if isinstance(gguf_meta, dict):
        n_layers = int(gguf_meta.get("n_layers") or 0)
        n_kv_heads = gguf_meta.get("n_kv_heads")
        h_k = int(gguf_meta.get("head_dim_k") or 0)
        h_v = int(gguf_meta.get("head_dim_v") or 0)
        if n_layers > 0 and h_k > 0 and h_v > 0:
            if isinstance(n_kv_heads, list) and n_kv_heads:
                kv_bytes_per_tok = sum(int(h) * (h_k + h_v) for h in n_kv_heads) * bytes_per_elem
                kv_gib = (kv_bytes_per_tok * ctx) / (1024 ** 3)
            elif isinstance(n_kv_heads, (int, float)) and int(n_kv_heads) > 0:
                kv_bytes_per_tok = n_layers * int(n_kv_heads) * (h_k + h_v) * bytes_per_elem
                kv_gib = (kv_bytes_per_tok * ctx) / (1024 ** 3)

    if kv_gib is None:
        if params_b <= 2.5:
            gib_per_1k = 0.016
        elif params_b <= 5.0:
            gib_per_1k = 0.035
        elif params_b <= 10.0:
            gib_per_1k = 0.055
        elif params_b <= 16.0:
            gib_per_1k = 0.082
        else:
            gib_per_1k = 0.095
        kv_gib = (ctx / 1000.0) * gib_per_1k * (bytes_per_elem / 1.0625)

    compute_gib = 0.25 + 0.015 * min(params_b, 35.0) + 0.08 * max(0, eff_slots - 1)
    return {
        "kv_gib": round(kv_gib, 2),
        "compute_gib": round(compute_gib, 2),
        "overhead_gib": round(kv_gib + compute_gib, 2),
    }


def probe_live_memory(hw_profile: Optional[dict] = None) -> dict:
    """Query current free system RAM and GPU VRAM without overwriting the saved profile."""
    ram_total_gib, ram_avail_gib = _detect_ram_gib()
    vram_total_gib = float((hw_profile or {}).get("vram_total_gib") or 0.0)
    saved_free = (hw_profile or {}).get("vram_free_gib")
    vram_free_gib = float(vram_total_gib if saved_free is None else saved_free)

    vendor = str((hw_profile or {}).get("gpu_vendor") or "").lower()
    if hw_profile is None or vendor == "nvidia":
        nv = _probe_nvidia_smi()
        if nv is not None:
            vram_total_gib = float(nv.get("vram_total_gib") or vram_total_gib)
            vram_free_gib = float(vram_free_gib if nv.get("vram_free_gib") is None else nv["vram_free_gib"])

    return {
        "ram_total_gib": ram_total_gib,
        "ram_avail_gib": ram_avail_gib,
        "vram_total_gib": vram_total_gib,
        "vram_free_gib": vram_free_gib,
    }


def compute_hw_fingerprint(hw_profile: dict, llama_server_cmd: Optional[list[str]] = None) -> dict:
    """Build a compact hardware/runtime fingerprint for benchmark staleness checks."""
    vram_raw = float(hw_profile.get("vram_total_gib") or 0.0)
    ram_raw = float(hw_profile.get("ram_total_gib") or 0.0)
    llama_bin = ""
    if llama_server_cmd:
        llama_bin = str(llama_server_cmd[0])
    return {
        "gpu_name": str(hw_profile.get("gpu_name") or ""),
        "gpu_backend": str(hw_profile.get("gpu_backend") or "cpu"),
        "gpu_has_compute": bool(hw_profile.get("gpu_has_compute")),
        "vram_total_gib": round(vram_raw * 2.0) / 2.0,
        "ram_total_gib": round(ram_raw),
        "cpu_name": str(hw_profile.get("cpu_name") or ""),
        "llama_bin": llama_bin,
    }


def compute_gguf_signature(model_path: Optional[Path]) -> Optional[dict]:
    """Return a cheap file signature (name, size, mtime) for a GGUF file."""
    if model_path is None:
        return None
    try:
        p = Path(model_path)
        st = p.stat()
        return {
            "filename": p.name,
            "size_bytes": int(st.st_size),
            "mtime": int(st.st_mtime),
        }
    except OSError:
        return None


def is_benchmark_valid(
    record: object,
    hw_profile: dict,
    model_path: Optional[Path] = None,
    llama_server_cmd: Optional[list[str]] = None,
) -> bool:
    """Return True if a saved per-model benchmark matches current hardware, runtime, and GGUF."""
    if not isinstance(record, dict):
        return False
    best_mode = record.get("best_mode")
    best_tg = record.get("best_tg_tps")
    if best_mode not in ("GPU", "Combined", "CPU"):
        return False
    try:
        if not best_tg or float(best_tg) <= 0:
            return False
    except (TypeError, ValueError):
        return False

    gpu_has_compute = bool(hw_profile.get("gpu_has_compute"))
    if best_mode in ("GPU", "Combined") and not gpu_has_compute:
        return False

    # Require v2 tuning metadata so legacy llama-bench entries without KV/ctx/launch config are rejected.
    fp = record.get("hw_fingerprint")
    if not isinstance(fp, dict):
        return False
    if not isinstance(record.get("best_launch_config"), dict):
        return False
    try:
        if int(record.get("ctx_total") or 0) <= 0:
            return False
    except (TypeError, ValueError):
        return False

    if bool(fp.get("gpu_has_compute")) != gpu_has_compute:
        return False
    if str(fp.get("gpu_name") or "") != str(hw_profile.get("gpu_name") or ""):
        return False
    if str(fp.get("gpu_backend") or "cpu") != str(hw_profile.get("gpu_backend") or "cpu"):
        return False
    fp_vram = float(fp.get("vram_total_gib") or 0.0)
    cur_vram = float(hw_profile.get("vram_total_gib") or 0.0)
    if abs(fp_vram - cur_vram) > 1.0:
        return False
    fp_bin = str(fp.get("llama_bin") or "")
    if llama_server_cmd and fp_bin:
        cur_bin = str(llama_server_cmd[0])
        if fp_bin != cur_bin and Path(fp_bin).name != Path(cur_bin).name:
            return False

    sig = record.get("gguf_sig")
    if model_path is not None and isinstance(sig, dict):
        cur_sig = compute_gguf_signature(model_path)
        if cur_sig is None:
            return False
        if int(sig.get("size_bytes") or -1) != cur_sig["size_bytes"]:
            return False
        if int(sig.get("mtime") or -1) != cur_sig["mtime"]:
            return False

    return True


def is_benchmark_tuned(
    record: object,
    hw_profile: dict,
    model_path: Optional[Path] = None,
    llama_server_cmd: Optional[list[str]] = None,
) -> bool:
    """Return True if a saved benchmark is valid AND carries a verified v2 launch config."""
    if not is_benchmark_valid(record, hw_profile, model_path=model_path, llama_server_cmd=llama_server_cmd):
        return False
    assert isinstance(record, dict)
    return isinstance(record.get("hw_fingerprint"), dict) and isinstance(record.get("best_launch_config"), dict)


def _probe_llama_server_supports_fit(
    server_cmd: list[str],
    extra_env: Optional[dict[str, str]] = None,
) -> bool:
    """Check (and cache) whether llama-server supports --fit / --fit-target."""
    if not server_cmd:
        return False
    cache_key = " ".join(str(x) for x in server_cmd)
    if cache_key in _FIT_SUPPORT_CACHE:
        return _FIT_SUPPORT_CACHE[cache_key]
    merged_env = child_env()
    if extra_env:
        merged_env.update(extra_env)
    out = _run_text(list(server_cmd) + ["--help"], timeout=8.0, env=merged_env)
    supported = "--fit" in out
    _FIT_SUPPORT_CACHE[cache_key] = supported
    return supported


def parse_llama_server_log_offload(log_text: str) -> dict:
    """Parse actual offloaded GPU layers, n_ctx, and --fit adjustments from llama-server logs."""
    text = log_text or ""
    offloaded_layers: Optional[int] = None
    total_layers: Optional[int] = None
    matches = re.findall(r"offloaded\s+(\d+)\s*/\s*(\d+)\s+layers\s+to\s+GPU", text, re.IGNORECASE)
    if matches:
        last_off, last_tot = matches[-1]
        offloaded_layers = int(last_off)
        total_layers = int(last_tot)

    n_ctx: Optional[int] = None
    ctx_matches = re.findall(r"\bn_ctx\s*=\s*(\d+)", text)
    if ctx_matches:
        n_ctx = int(ctx_matches[-1])

    fit_adjusted = bool(re.search(r"llama_params_fit|fit_params|fit:\s+reducing|projected to use", text, re.IGNORECASE))
    return {
        "offloaded_layers": offloaded_layers,
        "total_layers": total_layers,
        "n_ctx": n_ctx,
        "fit_adjusted": fit_adjusted,
    }


def compute_composite_score(tg_tps: Optional[float], pp_tps: Optional[float]) -> float:
    """Score a config by effective throughput for a typical coding turn (512 prompt + 128 gen)."""
    if tg_tps is None or float(tg_tps) <= 0.0:
        return 0.0
    tg = float(tg_tps)
    if pp_tps is None or float(pp_tps) <= 0.0:
        return round(tg, 2)
    pp = float(pp_tps)
    turn_s = (512.0 / pp) + (128.0 / tg)
    return round(128.0 / max(turn_s, 1e-6), 2)


def detect_running_llama_server(port: int = 8080) -> Optional[list[str]]:
    """Return served model IDs if a llama-server is already listening on localhost:<port>, else None."""
    url = f"http://127.0.0.1:{int(port)}/v1/models"
    try:
        with urllib.request.urlopen(url, timeout=2) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None
    ids: list[str] = []
    if isinstance(payload, dict):
        for item in payload.get("data", []):
            if isinstance(item, dict) and item.get("id"):
                ids.append(str(item["id"]))
        for item in payload.get("models", []):
            if isinstance(item, dict):
                for key in ("model", "name", "id"):
                    val = item.get(key)
                    if val:
                        ids.append(str(val))
    seen: list[str] = []
    for mid in ids:
        if mid not in seen:
            seen.append(mid)
    return seen


def _pick_ephemeral_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _bench_via_llama_server(
    server_cmd: list[str],
    extra_env: dict[str, str],
    model_path: Path,
    threads: int,
    ngl: Optional[int],
    n_gen: int = 48,
    timeout: float = 120.0,
    ctx_total: int = 2048,
    slots: int = 1,
    fit: bool = False,
    fit_target: Optional[int] = 1024,
    cache_type_k: str = "q8_0",
    cache_type_v: str = "q8_0",
    extra_flags: Optional[list[str]] = None,
    n_prompt_tokens: int = 256,
    reps: int = 1,
    supports_fit: bool = True,
) -> Optional[dict]:
    """Benchmark a model using llama-server with realistic runtime context, KV, and slot flags."""
    port = _pick_ephemeral_port()
    merged_env = child_env()
    if extra_env:
        merged_env.update(extra_env)

    cmd = list(server_cmd) + [
        "--model",
        str(model_path),
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--ctx-size",
        str(int(ctx_total)),
        "--threads",
        str(threads),
        "--threads-batch",
        str(threads),
        "--batch-size",
        "512",
        "--ubatch-size",
        "256",
        "--parallel",
        str(max(1, int(slots))),
        "--kv-unified",
        "--slot-prompt-similarity",
        "0.5",
        "--flash-attn",
        "on",
        "--cache-type-k",
        str(cache_type_k),
        "--cache-type-v",
        str(cache_type_v),
        "--jinja",
    ]
    if fit and supports_fit:
        cmd.extend(["--fit", "on", "--fit-target", str(int(fit_target or 1024))])
    else:
        if ngl is not None:
            cmd.extend(["--n-gpu-layers", str(int(ngl))])
        if supports_fit:
            cmd.extend(["--fit", "off"])
    if extra_flags:
        cmd.extend(list(extra_flags))

    proc: Optional[subprocess.Popen] = None
    log_path: Optional[Path] = None
    try:
        fd, tmp_log = tempfile.mkstemp(prefix="harness-bench-", suffix=".log")
        os.close(fd)
        log_path = Path(tmp_log)
        with log_path.open("w", encoding="utf-8", errors="replace") as log_fh:
            proc = spawn_server(
                cmd,
                port=port,
                model_path=model_path,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                env=merged_env,
            )
        models_url = f"http://127.0.0.1:{port}/v1/models"
        ready = False
        deadline = time.monotonic() + min(120.0, timeout)
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                return None
            try:
                with urllib.request.urlopen(models_url, timeout=2) as resp:
                    if resp.status == 200:
                        ready = True
                        break
            except Exception:
                time.sleep(0.5)
        if not ready:
            return None

        base_block = (
            "Summarize the engineering tradeoffs of running local large language models "
            "on consumer laptops versus desktops. Consider memory bandwidth, VRAM capacity, "
            "quantization formats such as Q4_K_M and IQ3_XXS, prompt ingestion latency, "
            "token generation throughput, and KV cache sizing for multi-agent coding workflows. "
        )
        # ~64 tokens per block
        repeats = max(1, min(16, int(round(max(64, n_prompt_tokens) / 64.0))))
        prompt_text = base_block * repeats

        tg_samples: list[float] = []
        pp_samples: list[float] = []
        eff_reps = max(1, int(reps))
        for rep_idx in range(eff_reps):
            # Vary trailing nonce slightly so prompt processing is genuinely measured across reps.
            content = prompt_text if rep_idx == 0 else f"{prompt_text} (pass {rep_idx + 1})"
            payload = json.dumps(
                {
                    "messages": [{"role": "user", "content": content}],
                    "max_tokens": int(n_gen),
                    "temperature": 0,
                    "cache_prompt": False,
                }
            ).encode("utf-8")
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/v1/chat/completions",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            t0 = time.monotonic()
            with urllib.request.urlopen(req, timeout=max(30.0, timeout)) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            wall_s = max(time.monotonic() - t0, 1e-3)

            timings = data.get("timings") if isinstance(data, dict) else None
            tg_val: Optional[float] = None
            pp_val: Optional[float] = None
            if isinstance(timings, dict):
                if timings.get("predicted_per_second"):
                    tg_val = float(timings["predicted_per_second"])
                if timings.get("prompt_per_second"):
                    pp_val = float(timings["prompt_per_second"])
            if tg_val is None and isinstance(data, dict):
                usage = data.get("usage") or {}
                comp_toks = int(usage.get("completion_tokens") or 0)
                if comp_toks > 0:
                    tg_val = comp_toks / wall_s
            if tg_val is not None and tg_val > 0:
                tg_samples.append(tg_val)
            if pp_val is not None and pp_val > 0:
                pp_samples.append(pp_val)

        if not tg_samples and not pp_samples:
            return None

        log_text = ""
        try:
            log_text = log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass
        offload = parse_llama_server_log_offload(log_text)

        return {
            "tg_tps": round(statistics.mean(tg_samples), 2) if tg_samples else None,
            "tg_stddev": round(statistics.stdev(tg_samples), 2) if len(tg_samples) > 1 else None,
            "pp_tps": round(statistics.mean(pp_samples), 2) if pp_samples else None,
            "pp_stddev": round(statistics.stdev(pp_samples), 2) if len(pp_samples) > 1 else None,
            "actual_gpu_layers": offload["offloaded_layers"],
            "total_layers": offload["total_layers"],
            "actual_ctx": offload["n_ctx"],
            "fit_adjusted": offload["fit_adjusted"],
        }
    except Exception:
        return None
    finally:
        stop_process_tree(proc, timeout=10)
        if log_path is not None:
            try:
                log_path.unlink()
            except OSError:
                pass


def _run_llama_bench_once(
    llama_bench_cmd: list[str],
    extra_env: dict[str, str],
    model_path: Path,
    threads: int,
    ngl: int,
    n_prompt: int,
    n_gen: int,
    reps: int,
    timeout: float,
) -> Optional[dict]:
    merged_env = child_env()
    if extra_env:
        merged_env.update(extra_env)

    base_cmd = list(llama_bench_cmd) + [
        "-m",
        str(model_path),
        "-p",
        str(n_prompt),
        "-n",
        str(n_gen),
        "-r",
        str(reps),
        "-t",
        str(threads),
        "-ngl",
        str(ngl),
        "-o",
        "json",
    ]
    for extra in (["-fa", "1"], []):
        try:
            proc = subprocess.run(
                base_cmd + extra,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=timeout,
                env=merged_env,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if proc.returncode == 0:
            metrics = _parse_llama_bench_metrics(proc.stdout)
            if metrics is not None:
                return metrics
    return None


def _compute_speed_label(est_tps: float) -> str:
    if est_tps >= 35.0:
        return "Very Fast"
    if est_tps >= 18.0:
        return "Fast"
    if est_tps >= 8.0:
        return "Moderate"
    if est_tps >= 3.0:
        return "Slow"
    return "Stretch"


def _build_split_ngls(
    n_layers: int,
    est_fit_layers: int,
    use_thorough: bool,
) -> list[int]:
    """Generate distinct explicit layer counts around est_fit_layers, bounded to [1, n_layers - 1]."""
    if n_layers <= 2:
        return [1] if n_layers == 2 else []
    hi_step = max(2, n_layers // 10)
    lo_step = max(3, n_layers // 6)
    high = min(n_layers - 1, max(1, est_fit_layers + hi_step))
    mid = min(n_layers - 1, max(1, est_fit_layers))
    low = max(1, min(n_layers - 1, est_fit_layers - lo_step))
    raw = [high, mid, low] if use_thorough else [high, mid]
    out: list[int] = []
    for val in raw:
        if val not in out:
            out.append(val)
    return out


def _rebuild_modes_summary(candidates: dict[str, dict]) -> dict[str, dict]:
    """Pick the highest-composite-score candidate within each of GPU / Combined / CPU."""
    modes_out: dict[str, dict] = {}
    for _key, cand in candidates.items():
        if not isinstance(cand, dict):
            continue
        m_name = str(cand.get("mode") or "")
        if m_name not in ("GPU", "Combined", "CPU"):
            continue
        score = float(cand.get("score") or compute_composite_score(cand.get("tg_tps"), cand.get("pp_tps")))
        prev = modes_out.get(m_name)
        prev_score = float(prev.get("score") or 0.0) if isinstance(prev, dict) else -1.0
        if prev is None or score > prev_score or (score == prev_score and float(cand.get("tg_tps") or 0.0) > float(prev.get("tg_tps") or 0.0)):
            modes_out[m_name] = dict(cand)
    return modes_out


def benchmark_model(
    model_meta: dict,
    model_path: Path,
    hw_profile: dict,
    llama_bench_rt: Optional[tuple[list[str], dict[str, str], str]] = None,
    llama_server_rt: Optional[tuple[list[str], dict[str, str], str]] = None,
    threads: int = 4,
    preset: str = "quick",
    mode_scope: str = "compare",
    verbose: bool = True,
    slots: Optional[int] = None,
    ctx_total: Optional[int] = None,
) -> Optional[dict]:
    """Tune an installed GGUF model across CPU / Combined (auto-fit & explicit splits) / GPU modes."""
    if not model_path.is_file():
        if verbose:
            print(f"ERROR: Model file not found: {model_path}", file=sys.stderr)
        return None
    if llama_server_rt is None and llama_bench_rt is None:
        if verbose:
            print("ERROR: Neither llama-server nor llama-bench is available.", file=sys.stderr)
        return None

    use_thorough = preset.lower() == "thorough"
    n_prompt = 512 if use_thorough else 256
    n_gen = 96 if use_thorough else 48
    reps = 2 if use_thorough else 1
    timeout = 210.0 if use_thorough else 120.0

    # Prefer realistic llama-server tuning so ctx, parallel slots, and q8_0 KV match launch.
    use_server = llama_server_rt is not None
    engine = "llama-server" if use_server else "llama-bench"
    server_cmd = llama_server_rt[0] if llama_server_rt else None
    server_env = llama_server_rt[1] if llama_server_rt else {}
    supports_fit = _probe_llama_server_supports_fit(server_cmd, server_env) if (use_server and server_cmd) else False

    if use_server or bool(hw_profile.get("gpu_has_compute")):
        running = detect_running_llama_server()
        if running is not None:
            served = ", ".join(running) if running else "unknown"
            if verbose:
                print(
                    f"ERROR: An existing llama-server is already running on http://127.0.0.1:8080 ({served}), "
                    "occupying GPU memory. Stop it before benchmarking to avoid OOM or skewed results.",
                    file=sys.stderr,
                )
            return None

    gguf_meta = read_gguf_metadata(model_path)
    gguf_sig = compute_gguf_signature(model_path)
    live_mem = probe_live_memory(hw_profile)

    size_gib = float((gguf_meta or {}).get("size_gib") or model_meta.get("size_gib") or (model_path.stat().st_size / (1024 ** 3)))
    n_layers = int((gguf_meta or {}).get("n_layers") or 32)

    tmp_hw = dict(hw_profile)
    tmp_hw["model_benchmarks"] = {}
    base_ev = evaluate_model(
        model_meta,
        tmp_hw,
        compute_override="auto",
        slots=slots,
        model_path=model_path,
        live_vram_free_gib=live_mem["vram_free_gib"],
        live_ram_avail_gib=live_mem["ram_avail_gib"],
    )
    eff_slots = int(slots if slots is not None else base_ev["rec_slots"])
    if ctx_total is not None and int(ctx_total) > 0:
        eff_ctx_total = int(ctx_total)
    else:
        eff_ctx_per_slot = int(base_ev["rec_single_ctx"]) if eff_slots == 1 else int(base_ev["rec_parallel_ctx"])
        eff_ctx_total = eff_ctx_per_slot * eff_slots

    cache_type_k = "q8_0"
    cache_type_v = "q8_0"
    extra_flags = list(model_meta.get("extra_flags") or [])
    mem_est = estimate_kv_and_runtime_gib(model_meta, eff_ctx_total, eff_slots, gguf_meta=gguf_meta, cache_type=cache_type_k)

    gpu_has_compute = bool(hw_profile.get("gpu_has_compute"))
    vram_total = float(live_mem.get("vram_total_gib") or hw_profile.get("vram_total_gib") or 0.0)
    vram_free = float(vram_total if live_mem.get("vram_free_gib") is None else live_mem["vram_free_gib"])
    usable_vram = max(0.0, min(vram_total - 0.9, vram_free - 0.45)) if gpu_has_compute else 0.0
    est_fit_layers = int(n_layers * max(0.0, usable_vram - mem_est["compute_gib"]) / max(size_gib + mem_est["kv_gib"], 0.1))
    split_ngls = _build_split_ngls(n_layers, est_fit_layers, use_thorough)
    trivially_fits_vram = size_gib + mem_est["overhead_gib"] <= usable_vram * 0.90

    # Each candidate is (key, mode_name, cfg_dict).
    targets: list[tuple[str, str, dict]] = []
    scope = (mode_scope or "compare").strip().lower()
    if scope == "compare":
        if gpu_has_compute:
            if size_gib + mem_est["overhead_gib"] * 0.5 <= vram_total:
                targets.append(("GPU", "GPU", {"mode": "GPU", "ngl": 999, "fit": False, "fit_target": None}))
            if use_server and supports_fit:
                targets.append(("Combined:auto-fit", "Combined", {"mode": "Combined", "ngl": None, "fit": True, "fit_target": 1024}))
            if not trivially_fits_vram:
                for g in split_ngls:
                    targets.append((f"Combined:ngl={g}", "Combined", {"mode": "Combined", "ngl": g, "fit": False, "fit_target": None}))
            elif not (use_server and supports_fit) and split_ngls:
                g = split_ngls[0]
                targets.append((f"Combined:ngl={g}", "Combined", {"mode": "Combined", "ngl": g, "fit": False, "fit_target": None}))
        targets.append(("CPU", "CPU", {"mode": "CPU", "ngl": 0, "fit": False, "fit_target": None}))
    elif scope == "best":
        if base_ev["mode"] == "GPU" and gpu_has_compute:
            targets.append(("GPU", "GPU", {"mode": "GPU", "ngl": 999, "fit": False, "fit_target": None}))
        elif base_ev["mode"] == "Combined" and gpu_has_compute:
            if use_server and supports_fit:
                targets.append(("Combined:auto-fit", "Combined", {"mode": "Combined", "ngl": None, "fit": True, "fit_target": 1024}))
            est_clamped = max(1, min(n_layers - 1, est_fit_layers if est_fit_layers > 0 else n_layers // 2))
            targets.append((f"Combined:ngl={est_clamped}", "Combined", {"mode": "Combined", "ngl": est_clamped, "fit": False, "fit_target": None}))
        else:
            targets.append(("CPU", "CPU", {"mode": "CPU", "ngl": 0, "fit": False, "fit_target": None}))
    elif scope == "gpu":
        targets.append(("GPU", "GPU", {"mode": "GPU", "ngl": 999, "fit": False, "fit_target": None}))
    elif scope == "combined":
        if use_server and supports_fit:
            targets.append(("Combined:auto-fit", "Combined", {"mode": "Combined", "ngl": None, "fit": True, "fit_target": 1024}))
        for g in split_ngls or [max(1, n_layers // 2)]:
            targets.append((f"Combined:ngl={g}", "Combined", {"mode": "Combined", "ngl": g, "fit": False, "fit_target": None}))
    else:
        targets.append(("CPU", "CPU", {"mode": "CPU", "ngl": 0, "fit": False, "fit_target": None}))

    label = str(model_meta.get("label") or model_path.stem)
    if verbose:
        print(
            f"\nSpeed-testing {label} ({size_gib:.2f} GiB, {n_layers} layers) via {engine} "
            f"[{preset}: ctx={eff_ctx_total}, slots={eff_slots}, p={n_prompt}, n={n_gen}, r={reps}]..."
        )

    candidates_out: dict[str, dict] = {}
    failed_candidates: list[str] = []
    skip_partial_splits = False
    total = len(targets)
    for idx, (cand_key, mode_name, cfg) in enumerate(targets, start=1):
        if skip_partial_splits and cand_key.startswith("Combined:ngl="):
            if verbose:
                print(f"  [{idx}/{total}] Skipping {cand_key} (full GPU offload already verified)")
            continue
        ngl = cfg.get("ngl")
        fit = bool(cfg.get("fit"))
        fit_target = cfg.get("fit_target")
        if verbose:
            desc = "fit=on" if fit else f"-ngl {ngl}"
            print(f"  [{idx}/{total}] Testing {cand_key} ({desc})...", end="", flush=True)
        t0 = time.monotonic()
        if use_server:
            assert llama_server_rt is not None
            metrics = _bench_via_llama_server(
                llama_server_rt[0],
                llama_server_rt[1],
                model_path,
                threads,
                ngl,
                n_gen=n_gen,
                timeout=timeout,
                ctx_total=eff_ctx_total,
                slots=eff_slots,
                fit=fit,
                fit_target=fit_target,
                cache_type_k=cache_type_k,
                cache_type_v=cache_type_v,
                extra_flags=extra_flags,
                n_prompt_tokens=n_prompt,
                reps=reps,
                supports_fit=supports_fit,
            )
        else:
            assert llama_bench_rt is not None
            metrics = _run_llama_bench_once(
                llama_bench_rt[0],
                llama_bench_rt[1],
                model_path,
                threads,
                int(ngl if ngl is not None else 0),
                n_prompt,
                n_gen,
                reps,
                timeout,
            )
        elapsed_s = round(time.monotonic() - t0, 1)

        if metrics is None:
            failed_candidates.append(cand_key)
            if verbose:
                print(f" FAILED ({elapsed_s}s)")
            continue

        tg = metrics.get("tg_tps")
        pp = metrics.get("pp_tps")
        ttft_ms = int(round((512.0 / pp) * 1000.0)) if pp and pp > 0 else None
        score = compute_composite_score(tg, pp)
        actual_gpu = metrics.get("actual_gpu_layers")
        tot_layers = metrics.get("total_layers")
        candidates_out[cand_key] = {
            "key": cand_key,
            "mode": mode_name,
            "ngl": ngl,
            "fit": fit,
            "fit_target": fit_target,
            "actual_gpu_layers": actual_gpu,
            "total_layers": tot_layers,
            "actual_ctx": metrics.get("actual_ctx"),
            "fit_adjusted": bool(metrics.get("fit_adjusted")),
            "tg_tps": tg,
            "tg_stddev": metrics.get("tg_stddev"),
            "pp_tps": pp,
            "pp_stddev": metrics.get("pp_stddev"),
            "ttft_512_ms": ttft_ms,
            "score": score,
            "elapsed_s": elapsed_s,
        }
        if verbose:
            tg_s = f"{tg:.1f} tok/s gen" if tg is not None else "n/a gen"
            pp_s = f"{pp:,.0f} tok/s prompt" if pp is not None else "n/a prompt"
            off_s = f" [{actual_gpu}/{tot_layers}L]" if actual_gpu is not None and tot_layers is not None else ""
            print(f" {tg_s} | {pp_s} | score {score:.1f}{off_s} ({elapsed_s}s)")

        if (
            scope == "compare"
            and cand_key == "GPU"
            and actual_gpu is not None
            and tot_layers is not None
            and tot_layers > 0
            and actual_gpu >= tot_layers
        ):
            skip_partial_splits = True

    if not candidates_out:
        if verbose:
            print(f"ERROR: All benchmark modes failed for {label}.", file=sys.stderr)
        return None

    model_id = str(model_meta.get("id") or model_path.stem)
    hw_fp = compute_hw_fingerprint(hw_profile, server_cmd)
    existing_benches = dict(hw_profile.get("model_benchmarks") or {})
    existing_rec = existing_benches.get(model_id)

    # Non-destructive merge for partial/single-mode runs on matching hardware, GGUF, ctx, and slots.
    merged_candidates = dict(candidates_out)
    if (
        scope == "compare"
        and failed_candidates
        and isinstance(existing_rec, dict)
        and is_benchmark_valid(existing_rec, hw_profile, model_path=model_path, llama_server_cmd=server_cmd)
        and int(existing_rec.get("ctx_total") or 0) == eff_ctx_total
        and int(existing_rec.get("slots") or 0) == eff_slots
        and existing_rec.get("best_mode") in ("GPU", "Combined")
        and not any(c.get("mode") in ("GPU", "Combined") for c in candidates_out.values())
    ):
        if verbose:
            print(
                f"WARNING: GPU/Combined candidates failed ({', '.join(failed_candidates)}); "
                f"preserving existing tuned {existing_rec.get('best_mode')} benchmark for {label}.",
                file=sys.stderr,
            )
        return None
    if (
        scope != "compare"
        and isinstance(existing_rec, dict)
        and is_benchmark_valid(existing_rec, hw_profile, model_path=model_path, llama_server_cmd=server_cmd)
        and isinstance(existing_rec.get("hw_fingerprint"), dict)
        and int(existing_rec.get("ctx_total") or 0) == eff_ctx_total
        and int(existing_rec.get("slots") or 0) == eff_slots
    ):
        prev_cands = existing_rec.get("candidates")
        if isinstance(prev_cands, dict):
            combined_cands = dict(prev_cands)
            combined_cands.update(candidates_out)
            merged_candidates = combined_cands

    modes_out = _rebuild_modes_summary(merged_candidates)
    ranked = sorted(
        merged_candidates.items(),
        key=lambda item: (
            float(item[1].get("score") or compute_composite_score(item[1].get("tg_tps"), item[1].get("pp_tps"))),
            float(item[1].get("tg_tps") or 0.0),
        ),
        reverse=True,
    )
    best_key, best_data = ranked[0]
    best_mode = str(best_data.get("mode") or "CPU")
    best_tg = best_data.get("tg_tps")
    best_pp = best_data.get("pp_tps")
    best_score = float(best_data.get("score") or compute_composite_score(best_tg, best_pp))
    ttft_512_ms = best_data.get("ttft_512_ms")

    best_launch_config = {
        "mode": best_mode,
        "ngl": best_data.get("ngl"),
        "fit": bool(best_data.get("fit")),
        "fit_target": best_data.get("fit_target"),
        "ctx_total": eff_ctx_total,
        "slots": eff_slots,
        "cache_type_k": cache_type_k,
        "cache_type_v": cache_type_v,
        "actual_gpu_layers": best_data.get("actual_gpu_layers"),
        "total_layers": best_data.get("total_layers"),
        "vram_free_gib": round(vram_free, 2),
    }

    record = {
        "model_id": model_id,
        "label": label,
        "size_gib": round(size_gib, 2),
        "n_layers": n_layers,
        "ctx_total": eff_ctx_total,
        "slots": eff_slots,
        "preset": preset,
        "engine": engine,
        "tested_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "hw_fingerprint": hw_fp,
        "gguf_sig": gguf_sig,
        "best_config_key": best_key,
        "best_mode": best_mode,
        "best_tg_tps": best_tg,
        "best_pp_tps": best_pp,
        "best_score": best_score,
        "ttft_512_ms": ttft_512_ms,
        "best_launch_config": best_launch_config,
        "failed_candidates": failed_candidates,
        "candidates": merged_candidates,
        "modes": modes_out,
    }

    existing_benches[model_id] = record
    hw_profile["model_benchmarks"] = existing_benches
    # Deliberately do NOT overwrite global cpu_bw_gbs / gpu_bw_gbs from a single model benchmark.
    save_hardware_profile(hw_profile)
    return record


def clear_model_benchmarks(hw_profile: dict) -> None:
    """Remove all saved per-model speed benchmarks and persist hardware.json."""
    hw_profile["model_benchmarks"] = {}
    save_hardware_profile(hw_profile)


def print_model_benchmark_report(model_meta: dict, result: dict) -> None:
    label = str(result.get("label") or model_meta.get("label") or model_meta.get("id"))
    print(f"\n=== Speed Test Results: {label} ===")
    ctx_info = f" · ctx {result.get('ctx_total')} ({result.get('slots')} slot(s))" if result.get("ctx_total") else ""
    print(
        f"Engine: {result.get('engine')} · Preset: {result.get('preset')}{ctx_info} · "
        f"Tested: {result.get('tested_at')}"
    )
    print(
        f"\n  {'Config':<20s} {'Offload':<10s} {'Gen (tok/s)':<14s} "
        f"{'Prompt (tok/s)':<15s} {'TTFT 512t':<11s} {'Score':<8s} Time"
    )
    print("  " + "-" * 90)
    candidates = result.get("candidates")
    rows: list[tuple[str, dict]] = []
    if isinstance(candidates, dict) and candidates:
        rows = sorted(
            candidates.items(),
            key=lambda item: float(item[1].get("score") or 0.0),
            reverse=True,
        )
    else:
        modes = result.get("modes") or {}
        for mode_name in ("GPU", "Combined", "CPU"):
            if isinstance(modes.get(mode_name), dict):
                rows.append((mode_name, modes[mode_name]))

    best_key = result.get("best_config_key") or result.get("best_mode")
    for cfg_key, data in rows:
        ag = data.get("actual_gpu_layers")
        tl = data.get("total_layers")
        if ag is not None and tl is not None:
            off_str = f"{ag}/{tl}"
        elif data.get("fit"):
            off_str = "auto-fit"
        elif data.get("ngl") is not None:
            off_str = f"ngl={data['ngl']}"
        else:
            off_str = "-"
        tg = data.get("tg_tps")
        tg_std = data.get("tg_stddev")
        if tg is not None:
            tg_str = f"{tg:.2f}" + (f" ±{tg_std:.1f}" if tg_std is not None and tg_std > 0 else "")
        else:
            tg_str = "n/a"
        pp = data.get("pp_tps")
        pp_str = f"{pp:,.1f}" if pp is not None else "n/a"
        ttft = data.get("ttft_512_ms")
        ttft_str = f"{ttft} ms" if ttft is not None else "n/a"
        score = data.get("score")
        score_str = f"{float(score):.1f}" if score is not None else "-"
        elapsed_str = f"{data.get('elapsed_s', 0):.1f}s"
        mark = "  *" if cfg_key == best_key else ""
        print(
            f"  {cfg_key:<20s} {off_str:<10s} {tg_str:<14s} "
            f"{pp_str:<15s} {ttft_str:<11s} {score_str:<8s} {elapsed_str}{mark}"
        )

    best_tg = result.get("best_tg_tps")
    best_tg_str = f"{best_tg:.2f} tok/s" if best_tg is not None else "n/a"
    best_score = result.get("best_score")
    score_note = f", score {float(best_score):.1f}" if best_score is not None else ""
    print(f"\nWinner: {best_key} -> {result.get('best_mode')} ({best_tg_str} gen{score_note})")
    lcfg = result.get("best_launch_config")
    if isinstance(lcfg, dict):
        if lcfg.get("fit"):
            flags = f"--fit on --fit-target {lcfg.get('fit_target') or 1024}"
        else:
            flags = f"--n-gpu-layers {lcfg.get('ngl')} --fit off"
        print(f"Saved launch flags: {flags} (ctx {lcfg.get('ctx_total')}, slots {lcfg.get('slots')})")
    failed_cands = result.get("failed_candidates") or []
    if failed_cands:
        print(f"Failed candidate(s): {', '.join(str(x) for x in failed_cands)}")
    print("")


def print_benchmark_leaderboard(hw_profile: dict, models: list[dict]) -> None:
    benches = hw_profile.get("model_benchmarks") or {}
    if not isinstance(benches, dict) or not benches:
        print("\n=== Saved Model Speed Leaderboard ===")
        print("  (No models speed-tested yet. Run a speed test from Tests & Benchmarks.)\n")
        return

    model_lookup = {m["id"]: m for m in models}
    rows = []
    for mid, rec in benches.items():
        if not isinstance(rec, dict):
            continue
        lbl = str(rec.get("label") or (model_lookup.get(mid) or {}).get("label") or mid)
        score = float(rec.get("best_score") or compute_composite_score(rec.get("best_tg_tps"), rec.get("best_pp_tps")))
        rows.append((score, float(rec.get("best_tg_tps") or 0.0), lbl, rec))
    rows.sort(key=lambda item: (item[0], item[1]), reverse=True)

    print("\n=== Saved Model Speed Leaderboard ===")
    print(
        f"  {'Rank':<5s} {'Model':<26s} {'Best Config':<18s} {'Gen tok/s':<11s} "
        f"{'Prompt tok/s':<13s} {'Score':<8s} Tested"
    )
    print("  " + "-" * 98)
    for rank, (score_val, tg_val, lbl, rec) in enumerate(rows, start=1):
        cfg_lbl = str(rec.get("best_config_key") or rec.get("best_mode") or "-")
        if not is_benchmark_valid(rec, hw_profile):
            cfg_lbl += " [stale]"
        tg_str = f"{tg_val:.1f}" if tg_val > 0 else "n/a"
        pp = rec.get("best_pp_tps")
        pp_str = f"{pp:,.0f}" if pp is not None and pp > 0 else "n/a"
        score_str = f"{score_val:.1f}" if score_val > 0 else "n/a"
        tested = str(rec.get("tested_at") or "-")
        print(f"  #{rank:<4d} {lbl:<26s} {cfg_lbl:<18s} {tg_str:<11s} {pp_str:<13s} {score_str:<8s} {tested}")
    print("")


def run_llama_bench_comparison(
    llama_bench_cmd: list[str],
    extra_env: dict[str, str],
    model_path: Path,
    model_meta: dict,
    hw_info: dict,
    threads: int,
) -> Optional[dict]:
    """Run short llama-bench tests comparing CPU / Combined / GPU on an installed GGUF."""
    if not llama_bench_cmd or not model_path.is_file():
        return None
    merged_env = child_env()
    if extra_env:
        merged_env.update(extra_env)

    size_gib = float(model_meta.get("size_gib") or (model_path.stat().st_size / (1024 ** 3)))
    params_b = max(float(model_meta.get("params_b") or 9.0), 0.5)
    active_b = max(float(model_meta.get("active_b") or params_b), 0.5)
    active_gib = max(0.45, size_gib * max(0.22, min(1.0, active_b / params_b)))

    def _bench_ngl(ngl: int) -> Optional[float]:
        cmd = list(llama_bench_cmd) + [
            "-m",
            str(model_path),
            "-p",
            "64",
            "-n",
            "16",
            "-r",
            "1",
            "-t",
            str(threads),
            "-ngl",
            str(ngl),
            "-o",
            "json",
        ]
        out = _run_text(cmd, timeout=60.0, env=merged_env)
        return _parse_llama_bench_tps(out)

    cpu_tps = _bench_ngl(0)
    gpu_tps: Optional[float] = None
    combined_tps: Optional[float] = None

    if hw_info.get("gpu_has_compute"):
        vram_total = float(hw_info.get("vram_total_gib") or 0.0)
        # Admit on free VRAM: another server or app may already hold the GPU.
        vram_free = float(hw_info.get("vram_free_gib", vram_total))
        usable_vram = max(0.0, min(vram_total - 0.9, vram_free - 0.45))
        if size_gib + 1.0 <= vram_free:
            gpu_tps = _bench_ngl(99)
        if usable_vram >= 1.0 and (vram_total < 10.0 or size_gib > usable_vram):
            split_layers = max(4, min(28, int(32 * usable_vram / max(size_gib, 1.0))))
            combined_tps = _bench_ngl(split_layers)

    if cpu_tps is None and gpu_tps is None and combined_tps is None:
        return None

    candidates = []
    if gpu_tps is not None:
        candidates.append(("GPU", gpu_tps))
    if combined_tps is not None:
        candidates.append(("Combined", combined_tps))
    if cpu_tps is not None:
        candidates.append(("CPU", cpu_tps))
    winner = max(candidates, key=lambda x: x[1])[0]

    result = {
        "tested_model_id": str(model_meta.get("id") or model_path.stem),
        "active_gib": round(active_gib, 2),
        "cpu_tps": cpu_tps,
        "gpu_tps": gpu_tps,
        "combined_tps": combined_tps,
        "winner": winner,
    }
    return result


def run_hardware_test(
    llama_server_rt: Optional[tuple[list[str], dict[str, str], str]] = None,
    llama_bench_rt: Optional[tuple[list[str], dict[str, str], str]] = None,
    installed_models: Optional[list[dict]] = None,
    models_dir: Optional[Path] = None,
    threads: int = 4,
    run_live_bench: bool = True,
    verbose: bool = True,
) -> dict:
    """Detect hardware, run microbench (+ optional llama-bench), save & return profile."""
    if verbose:
        print("\nRunning Harness hardware test...")

    server_cmd = llama_server_rt[0] if llama_server_rt else None
    server_env = llama_server_rt[1] if llama_server_rt else None
    hw_info = detect_hardware(llama_server_cmd=server_cmd, llama_env=server_env)

    micro = _run_cpu_microbench(cpu_name=hw_info["cpu_name"], cpu_cores=hw_info["cpu_cores"])
    cpu_bw_gbs = micro["cpu_bw_gbs"]
    gpu_bw_gbs = _estimate_gpu_bw_gbs(
        hw_info["gpu_name"],
        hw_info["vram_total_gib"],
        hw_info["gpu_is_integrated"],
        cpu_bw_gbs,
    )
    bench_source = "microbench"
    live_bench: Optional[dict] = None

    if run_live_bench and llama_bench_rt and installed_models and models_dir is not None:
        gguf_candidates = []
        for m in installed_models:
            rel = m.get("rel_path")
            if not rel:
                continue
            p = Path(models_dir) / Path(rel)
            if p.is_file() and p.stat().st_size > 10 * 1024 * 1024:
                gguf_candidates.append((float(m.get("size_gib") or (p.stat().st_size / (1024 ** 3))), m, p))
        if gguf_candidates:
            gguf_candidates.sort(key=lambda x: x[0])
            _sz, chosen_meta, chosen_path = gguf_candidates[0]
            if verbose:
                print(f"  Live-benchmarking {chosen_meta.get('label', chosen_path.name)} with llama-bench...")
            live_bench = run_llama_bench_comparison(
                llama_bench_rt[0],
                llama_bench_rt[1],
                chosen_path,
                chosen_meta,
                hw_info,
                threads,
            )
            if live_bench:
                active_gib = float(live_bench["active_gib"])
                if live_bench.get("cpu_tps") and live_bench["cpu_tps"] > 0:
                    measured = (live_bench["cpu_tps"] * max(active_gib, 0.5)) / 0.55
                    cpu_bw_gbs = round(min(2000.0, max(8.0, measured)), 1)
                if live_bench.get("gpu_tps") and live_bench["gpu_tps"] > 0:
                    measured = (live_bench["gpu_tps"] * max(active_gib, 0.5)) / 0.65
                    gpu_bw_gbs = round(min(2000.0, max(8.0, measured)), 1)
                bench_source = "llama-bench"

    if isinstance(live_bench, dict) and live_bench.get("winner") in ("GPU", "Combined", "CPU"):
        lb_winner = str(live_bench["winner"])
        if lb_winner == "CPU" or hw_info["gpu_has_compute"]:
            default_strategy = lb_winner
        else:
            default_strategy = "CPU"
    elif hw_info["gpu_has_compute"] and hw_info["vram_total_gib"] >= 8.0:
        default_strategy = "GPU"
    elif hw_info["gpu_has_compute"] and hw_info["vram_total_gib"] >= 3.0:
        default_strategy = "Combined"
    else:
        default_strategy = "CPU"

    hw_fp = compute_hw_fingerprint(hw_info, server_cmd)
    existing = load_hardware_profile()
    preserved_benches: dict[str, dict] = {}
    dropped_stale: list[str] = []
    if isinstance(existing, dict) and isinstance(existing.get("model_benchmarks"), dict):
        for mid, rec in existing["model_benchmarks"].items():
            if is_benchmark_valid(rec, hw_info, llama_server_cmd=server_cmd):
                preserved_benches[mid] = rec
            else:
                dropped_stale.append(str(mid))
    if verbose and dropped_stale:
        print(f"  Invalidated {len(dropped_stale)} stale benchmark(s) after hardware/runtime change: {', '.join(dropped_stale)}")

    profile = dict(hw_info)
    profile.update(
        {
            "version": PROFILE_VERSION,
            "tested_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "hw_fingerprint": hw_fp,
            "mem_copy_gbs": micro["mem_copy_gbs"],
            "compute_ms": micro["compute_ms"],
            "cpu_bw_gbs": cpu_bw_gbs,
            "gpu_bw_gbs": gpu_bw_gbs,
            "default_strategy": default_strategy,
            "bench_source": bench_source,
            "live_bench": live_bench,
            "model_benchmarks": preserved_benches,
        }
    )
    save_hardware_profile(profile)
    if verbose:
        print(f"  {format_hardware_summary(profile)}")
    return profile


def _project_tps(
    size_gib: float,
    params_b: float,
    active_b: float,
    gpu_fraction: float,
    mode: str,
    cpu_bw_gbs: float,
    gpu_bw_gbs: float,
) -> float:
    active_ratio = max(0.22, min(1.0, active_b / max(params_b, 0.5)))
    active_gib = max(0.45, size_gib * active_ratio)
    inv_bw = (gpu_fraction / max(gpu_bw_gbs, 10.0)) + ((1.0 - gpu_fraction) / max(cpu_bw_gbs, 8.0))
    eff_bw = 1.0 / inv_bw
    eff_factor = 0.65 if mode == "GPU" else (0.50 if mode == "Combined" else 0.55)
    return round((eff_bw * eff_factor) / active_gib, 1)


def _fit_ctx_per_slot(
    model: dict,
    size_gib: float,
    start_ctx: int,
    slots: int,
    mem_budget_gib: float,
    gguf_meta: Optional[dict] = None,
) -> int:
    """Step down context-per-slot until weights + KV + compute overhead fit in mem_budget_gib."""
    ctx = int(start_ctx)
    while ctx > 8192:
        est = estimate_kv_and_runtime_gib(model, ctx * slots, slots, gguf_meta=gguf_meta)
        if size_gib + est["overhead_gib"] <= mem_budget_gib:
            return ctx
        ctx = max(8192, ctx // 2)
    return ctx


def evaluate_model(
    model: dict,
    hw_profile: dict,
    compute_override: str = "auto",
    slots: Optional[int] = None,
    model_path: Optional[Path] = None,
    live_vram_free_gib: Optional[float] = None,
    live_ram_avail_gib: Optional[float] = None,
) -> dict:
    """Project fit, compute mode (GPU/Combined/CPU), speed, safe ctx limits, and tuned launch config."""
    override = (compute_override or "auto").strip().lower()
    if override not in ("auto", "gpu", "combined", "cpu"):
        override = "auto"

    gguf_meta = read_gguf_metadata(model_path) if model_path is not None else None
    size_gib = float((gguf_meta or {}).get("size_gib") or model.get("size_gib") or 6.0)
    params_b = float(model.get("params_b") or 9.0)
    active_b = float(model.get("active_b") or params_b)
    n_layers = int((gguf_meta or {}).get("n_layers") or 0) or None

    gpu_has_compute = bool(hw_profile.get("gpu_has_compute"))
    gpu_is_integrated = bool(hw_profile.get("gpu_is_integrated", True))
    vram_total_gib = float(hw_profile.get("vram_total_gib") or 0.0)
    ram_total_gib = float(hw_profile.get("ram_total_gib") or 8.0)
    cpu_bw_gbs = float(hw_profile.get("cpu_bw_gbs") or 22.0)
    gpu_bw_gbs = float(hw_profile.get("gpu_bw_gbs") or cpu_bw_gbs)

    if live_vram_free_gib is not None:
        usable_vram = max(0.0, float(live_vram_free_gib) - 0.45) if gpu_has_compute else 0.0
    elif gpu_has_compute:
        raw_vram_free = hw_profile.get("vram_free_gib")
        if raw_vram_free is not None and float(raw_vram_free) >= vram_total_gib * 0.20:
            usable_vram = max(0.0, min(vram_total_gib - 0.9, float(raw_vram_free) - 0.45))
        else:
            usable_vram = max(0.0, vram_total_gib - 0.9)
    else:
        usable_vram = 0.0

    raw_ram_avail = live_ram_avail_gib if live_ram_avail_gib is not None else hw_profile.get("ram_avail_gib")
    if live_ram_avail_gib is not None:
        usable_ram = max(1.0, min(ram_total_gib - 2.5, float(live_ram_avail_gib) - 1.0))
    elif raw_ram_avail is not None and float(raw_ram_avail) >= ram_total_gib * 0.20:
        usable_ram = max(1.0, min(ram_total_gib - 2.5, float(raw_ram_avail) - 1.0))
    else:
        usable_ram = max(1.0, ram_total_gib - 2.5)

    if gpu_has_compute and hw_profile.get("gpu_vendor") == "apple":
        total_mem = max(usable_vram, usable_ram)  # unified memory: one pool, not two
    elif gpu_has_compute and not gpu_is_integrated:
        total_mem = usable_vram + usable_ram
    else:
        total_mem = usable_ram

    base_single = int(model.get("single_ctx") or 65536)
    base_parallel = int(model.get("parallel_ctx") or 32768)
    if total_mem < 12.0 or (not gpu_has_compute and ram_total_gib < 18.0):
        rec_slots = 1
        rec_single_ctx = _fit_ctx_per_slot(model, size_gib, min(base_single, 32768), 1, total_mem * 0.95, gguf_meta)
        rec_parallel_ctx = _fit_ctx_per_slot(model, size_gib, min(base_parallel, 16384), 1, total_mem * 0.95, gguf_meta)
    else:
        rec_slots = 2
        rec_single_ctx = _fit_ctx_per_slot(model, size_gib, base_single, 1, total_mem * 0.95, gguf_meta)
        rec_parallel_ctx = _fit_ctx_per_slot(model, size_gib, base_parallel, 2, total_mem * 0.95, gguf_meta)
        est_par = estimate_kv_and_runtime_gib(model, rec_parallel_ctx * 2, 2, gguf_meta=gguf_meta)
        if size_gib + est_par["overhead_gib"] > total_mem * 0.95:
            rec_slots = 1
            rec_parallel_ctx = _fit_ctx_per_slot(model, size_gib, base_parallel, 1, total_mem * 0.95, gguf_meta)

    eff_slots = int(slots) if (slots is not None and int(slots) > 0) else rec_slots
    eff_ctx_total = (rec_single_ctx if eff_slots == 1 else rec_parallel_ctx) * eff_slots
    mem_est = estimate_kv_and_runtime_gib(model, eff_ctx_total, eff_slots, gguf_meta=gguf_meta)
    kv_gib = float(mem_est["kv_gib"])
    compute_gib = float(mem_est["compute_gib"])
    kv_overhead_gib = float(mem_est["overhead_gib"])
    total_needed_gib = size_gib + kv_overhead_gib

    saved_bench = (hw_profile.get("model_benchmarks") or {}).get(model.get("id"))
    bench_exists = isinstance(saved_bench, dict)
    bench_valid = is_benchmark_valid(saved_bench, hw_profile, model_path=model_path) if bench_exists else False
    bench_stale = bool(bench_exists and not bench_valid)

    fits = True
    mode = "CPU"
    gpu_fraction = 0.0
    measured = False
    pp_tps: Optional[float] = None
    est_tps = 0.0
    launch_config: Optional[dict] = None

    # 1) Fit check comes first; stale benchmarks can never force fits=True.
    if total_needed_gib > total_mem * 1.05:
        fits = False
        mode = "Too Big"
        gpu_fraction = 0.0
    # 2) Explicit user overrides take strict precedence over auto heuristics.
    elif override == "cpu":
        mode = "CPU"
        gpu_fraction = 0.0
    elif override == "combined":
        if gpu_has_compute and usable_vram >= 1.5:
            mode = "Combined"
            gpu_fraction = min(0.85, max(0.0, (usable_vram - compute_gib) / max(size_gib + kv_gib, 0.1)))
        else:
            mode = "CPU"
            gpu_fraction = 0.0
    elif override == "gpu":
        if gpu_has_compute and usable_vram >= total_needed_gib * 0.95 and usable_vram >= size_gib * 0.92:
            mode = "GPU"
            gpu_fraction = 1.0
        elif gpu_has_compute and usable_vram >= 1.5:
            mode = "Combined"
            gpu_fraction = min(0.92, max(0.20, (usable_vram - compute_gib) / max(size_gib + kv_gib, 0.1)))
        else:
            mode = "CPU"
            gpu_fraction = 0.0
    # 3) Auto mode: valid saved benchmark wins (when feasible for ctx/VRAM); otherwise compare projected speeds.
    else:
        use_bench = False
        if bench_valid:
            assert isinstance(saved_bench, dict)
            b_mode = str(saved_bench["best_mode"])
            bench_tuned = is_benchmark_tuned(saved_bench, hw_profile, model_path=model_path)
            bench_ctx = int(saved_bench.get("ctx_total") or 0)
            if (
                b_mode == "GPU"
                and usable_vram < total_needed_gib * 0.95
                and not (bench_tuned and bench_ctx >= eff_ctx_total)
            ):
                bench_stale = True
            else:
                use_bench = True
                mode = b_mode
                est_tps = round(float(saved_bench["best_tg_tps"]), 1)
                pp_raw = saved_bench.get("best_pp_tps")
                pp_tps = round(float(pp_raw), 1) if pp_raw else None
                measured = True
                if bench_tuned:
                    launch_config = dict(saved_bench["best_launch_config"])
                    bench_vram = launch_config.get("vram_free_gib")
                    vram_dropped_below_bench = (
                        bench_vram is not None
                        and live_vram_free_gib is not None
                        and float(live_vram_free_gib) < float(bench_vram) - 0.5
                    )
                    if (
                        mode == "GPU"
                        and usable_vram < total_needed_gib * 0.95
                        and (vram_dropped_below_bench or usable_vram < size_gib + compute_gib)
                    ):
                        mode = "Combined"
                        measured = False
                        launch_config["mode"] = "Combined"
                        launch_config["ngl"] = None
                        launch_config["fit"] = True
                        launch_config["fit_target"] = 1024
                    elif (
                        not launch_config.get("fit")
                        and launch_config.get("mode") != "CPU"
                        and bench_ctx > 0
                        and bench_ctx < eff_ctx_total
                    ):
                        launch_config["ngl"] = None
                        launch_config["fit"] = True
                        launch_config["fit_target"] = 1024
                gpu_fraction = (
                    1.0
                    if mode == "GPU"
                    else (
                        0.0
                        if mode == "CPU"
                        else min(0.92, max(0.20, (usable_vram - compute_gib) / max(size_gib + kv_gib, 0.1)))
                    )
                )

        if not use_bench:
            candidates: list[tuple[str, float, float]] = []
            cpu_tps = _project_tps(size_gib, params_b, active_b, 0.0, "CPU", cpu_bw_gbs, gpu_bw_gbs)
            candidates.append(("CPU", 0.0, cpu_tps))

            if gpu_has_compute and usable_vram >= max(1.5, size_gib * 0.20):
                comb_frac = min(0.92, max(0.20, (usable_vram - compute_gib) / max(size_gib + kv_gib, 0.1)))
                comb_tps = _project_tps(size_gib, params_b, active_b, comb_frac, "Combined", cpu_bw_gbs, gpu_bw_gbs)
                candidates.append(("Combined", comb_frac, comb_tps))

            if gpu_has_compute and usable_vram >= total_needed_gib * 0.95 and usable_vram >= size_gib * 0.92:
                gpu_tps = _project_tps(size_gib, params_b, active_b, 1.0, "GPU", cpu_bw_gbs, gpu_bw_gbs)
                candidates.append(("GPU", 1.0, gpu_tps))

            pref_order = {"GPU": 2, "Combined": 1, "CPU": 0}
            mode, gpu_fraction, est_tps = max(candidates, key=lambda item: (item[2], pref_order.get(item[0], 0)))

    # If an explicit override was requested and we have a valid measured entry for that exact mode, use it.
    if fits and override != "auto" and bench_valid:
        assert isinstance(saved_bench, dict)
        saved_modes = saved_bench.get("modes") or {}
        m_data = saved_modes.get(mode)
        if isinstance(m_data, dict):
            m_tg = m_data.get("tg_tps")
            if m_tg and float(m_tg) > 0:
                est_tps = round(float(m_tg), 1)
                pp_raw = m_data.get("pp_tps")
                pp_tps = round(float(pp_raw), 1) if pp_raw else None
                measured = True
                if isinstance(saved_bench.get("hw_fingerprint"), dict) and (m_data.get("ngl") is not None or m_data.get("fit")):
                    bench_ctx = int(saved_bench.get("ctx_total") or 0)
                    use_fit = bool(m_data.get("fit"))
                    cfg_ngl = m_data.get("ngl")
                    cfg_fit_target = m_data.get("fit_target")
                    if not use_fit and mode != "CPU" and bench_ctx > 0 and bench_ctx < eff_ctx_total:
                        cfg_ngl = None
                        use_fit = True
                        cfg_fit_target = 1024
                    launch_config = {
                        "mode": mode,
                        "ngl": cfg_ngl,
                        "fit": use_fit,
                        "fit_target": cfg_fit_target,
                        "ctx_total": saved_bench.get("ctx_total"),
                        "slots": saved_bench.get("slots"),
                        "cache_type_k": (saved_bench.get("best_launch_config") or {}).get("cache_type_k", "q8_0"),
                        "cache_type_v": (saved_bench.get("best_launch_config") or {}).get("cache_type_v", "q8_0"),
                        "actual_gpu_layers": m_data.get("actual_gpu_layers"),
                        "total_layers": m_data.get("total_layers"),
                        "vram_free_gib": (saved_bench.get("best_launch_config") or {}).get("vram_free_gib"),
                    }

    if measured:
        speed_label = _compute_speed_label(est_tps)
        speed_display = f"{speed_label} ({int(round(est_tps))}t/s)"
    elif not fits:
        est_tps = 0.0
        speed_label = "Won't Fit"
        speed_display = "Won't Fit"
    else:
        if est_tps <= 0.0:
            est_tps = _project_tps(size_gib, params_b, active_b, gpu_fraction, mode, cpu_bw_gbs, gpu_bw_gbs)
        speed_label = _compute_speed_label(est_tps)
        speed_display = f"{speed_label} (~{int(round(est_tps))}t/s)"

    return {
        "fits": fits,
        "mode": mode,
        "gpu_fraction": round(gpu_fraction, 2),
        "est_tps": est_tps,
        "speed_label": speed_label,
        "speed_display": speed_display,
        "measured": measured,
        "pp_tps": pp_tps,
        "rec_slots": rec_slots,
        "rec_single_ctx": rec_single_ctx,
        "rec_parallel_ctx": rec_parallel_ctx,
        "kv_overhead_gib": round(kv_overhead_gib, 2),
        "launch_config": launch_config,
        "bench_stale": bench_stale,
        "n_layers": n_layers,
    }


def _pick_from_tier(
    evaluated: list[tuple[dict, dict]],
    tier: str,
    limit: int,
    preferred_ids: tuple[str, ...] = (),
    already: Optional[set[str]] = None,
) -> list[tuple[dict, dict]]:
    seen = already if already is not None else set()
    pool = [(m, ev) for m, ev in evaluated if m.get("tier") == tier and ev["fits"] and m["id"] not in seen]
    pref_rank = {mid: idx for idx, mid in enumerate(preferred_ids)}
    pool.sort(key=lambda item: (pref_rank.get(item[0]["id"], 999), -item[1]["est_tps"]))
    return pool[:limit]


def recommend_models(
    models: list[dict],
    hw_profile: dict,
    compute_override: str = "auto",
    limit: int = 6,
) -> list[tuple[dict, dict, str]]:
    """Return a balanced hardware-tailored list of (model, eval_dict, badge)."""
    eligible = [m for m in models if m.get("tools", True) is not False]
    evaluated = [(m, evaluate_model(m, hw_profile, compute_override)) for m in eligible]
    gpu_has_compute = bool(hw_profile.get("gpu_has_compute"))
    vram_total = float(hw_profile.get("vram_total_gib") or 0.0)
    override = (compute_override or "auto").strip().lower()

    picks: list[tuple[dict, dict, str]] = []
    seen: set[str] = set()

    def _add(items: list[tuple[dict, dict]], badge: str) -> None:
        for m, ev in items:
            if len(picks) >= limit or m["id"] in seen:
                continue
            seen.add(m["id"])
            picks.append((m, ev, badge))

    if override == "cpu" or not gpu_has_compute or vram_total <= 4.5:
        _add(
            _pick_from_tier(
                evaluated,
                "1-Tiny",
                1,
                ("llama-3.2-1b", "qwen3-1.7b", "lfm2-1.2b"),
                seen,
            ),
            "Fastest",
        )
        _add(
            _pick_from_tier(
                evaluated,
                "2-Small",
                2,
                ("qwen3-4b", "qwen2.5-coder-3b", "phi-4-mini", "gemma-4-e2b"),
                seen,
            ),
            "Best Balance",
        )
        _add(
            _pick_from_tier(
                evaluated,
                "3-Medium",
                2,
                ("qwen2.5-coder-7b", "qwen3-8b", "llama-3.1-8b"),
                seen,
            ),
            "Capable",
        )
        _add(
            _pick_from_tier(
                evaluated,
                "4-Mid",
                1,
                ("qwen3.5-9b", "gemma-4-12b", "gemma-3-12b"),
                seen,
            ),
            "Stretch",
        )
    elif vram_total < 11.0:
        _add(
            _pick_from_tier(
                evaluated,
                "2-Small",
                1,
                ("qwen3-4b", "phi-4-mini", "qwen2.5-coder-3b"),
                seen,
            ),
            "Fastest",
        )
        _add(
            _pick_from_tier(
                evaluated,
                "3-Medium",
                1,
                ("qwen2.5-coder-7b", "qwen3-8b"),
                seen,
            ),
            "Coder",
        )
        _add(
            _pick_from_tier(
                evaluated,
                "4-Mid",
                3,
                ("gemma-4-12b", "qwen3.5-9b", "gemma-4-e4b", "qwen2.5-coder-14b", "qwen3-14b"),
                seen,
            ),
            "Best Match",
        )
        _add(
            _pick_from_tier(
                evaluated,
                "5-Large",
                1,
                ("gpt-oss-20b", "deepseek-coder-v2-lite", "gemma-4-26b-a4b"),
                seen,
            ),
            "Stretch",
        )
    else:
        _add(
            _pick_from_tier(
                evaluated,
                "2-Small",
                1,
                ("gemma-4-e4b", "qwen3-4b"),
                seen,
            ),
            "Fastest",
        )
        _add(
            _pick_from_tier(
                evaluated,
                "4-Mid",
                3,
                ("gemma-4-12b", "qwen3.5-9b", "qwen2.5-coder-14b", "qwen3-14b"),
                seen,
            ),
            "Best Match",
        )
        _add(
            _pick_from_tier(
                evaluated,
                "5-Large",
                2,
                ("qwen4-35b", "qwen3.5-35b-a3b", "qwen3-coder-30b-a3b", "gemma-4-26b-a4b", "gpt-oss-20b", "devstral-small-2-24b"),
                seen,
            ),
            "Powerhouse",
        )
        _add(
            _pick_from_tier(
                evaluated,
                "6-XL",
                1,
                ("qwen3-coder-next-80b", "llama-3.3-70b", "nemotron-super-49b", "qwen2.5-72b"),
                seen,
            ),
            "Workstation",
        )
        _add(
            _pick_from_tier(
                evaluated,
                "7-Frontier",
                1,
                ("gpt-oss-120b", "qwen3.5-122b-a10b", "qwen3-235b-a22b", "minimax-m2.5", "qwen3-coder-480b", "deepseek-r1-0528-671b"),
                seen,
            ),
            "Frontier",
        )

    # Top up if any tier had fewer matches than desired.
    if len(picks) < limit:
        remaining = [(m, ev) for m, ev in evaluated if ev["fits"] and m["id"] not in seen]
        remaining.sort(key=lambda item: (0 if item[1]["mode"] == "GPU" else 1 if item[1]["mode"] == "Combined" else 2, -item[1]["est_tps"]))
        for m, ev in remaining:
            if len(picks) >= limit:
                break
            seen.add(m["id"])
            picks.append((m, ev, "Recommended"))

    return picks


def format_hardware_summary(hw_profile: dict) -> str:
    cpu = str(hw_profile.get("cpu_name") or "Unknown CPU")
    if len(cpu) > 26:
        cpu = cpu[:23] + "..."
    ram = float(hw_profile.get("ram_total_gib") or 0.0)
    gpu_name = str(hw_profile.get("gpu_name") or "None")
    vram = float(hw_profile.get("vram_total_gib") or 0.0)
    strategy = str(hw_profile.get("default_strategy") or "CPU")
    has_gpu = bool(hw_profile.get("gpu_has_compute"))
    if has_gpu:
        gpu_short = gpu_name if len(gpu_name) <= 24 else gpu_name[:21] + "..."
        return f"Hardware: {cpu} · {ram:.0f}G RAM · {gpu_short} ({vram:.1f}G) · {strategy}"
    return f"Hardware: {cpu} · {ram:.0f}G RAM · CPU-only"


def print_hardware_report(hw_profile: dict, models: list[dict], compute_override: str = "auto") -> None:
    print("\n=== Harness Hardware Report ===")
    print(f"OS:            {hw_profile.get('os')} {hw_profile.get('os_release')} ({hw_profile.get('arch')})")
    print(f"CPU:           {hw_profile.get('cpu_name')} ({hw_profile.get('cpu_cores')} logical cores)")
    print(f"RAM:           {hw_profile.get('ram_total_gib'):.2f} GiB total ({hw_profile.get('ram_avail_gib'):.2f} GiB free)")
    gpu_tag = "integrated / CPU recommended" if hw_profile.get("gpu_is_integrated") else "discrete compute"
    print(
        f"GPU:           {hw_profile.get('gpu_name')} "
        f"({hw_profile.get('vram_total_gib'):.2f} GiB VRAM, {gpu_tag}, backend: {hw_profile.get('gpu_backend')})"
    )
    if hw_profile.get("gpu_has_compute"):
        bw_line = f"CPU ~{hw_profile.get('cpu_bw_gbs')} GB/s · GPU ~{hw_profile.get('gpu_bw_gbs')} GB/s"
    else:
        bw_line = f"CPU ~{hw_profile.get('cpu_bw_gbs')} GB/s"
    print(f"Bandwidth:     {bw_line} (source: {hw_profile.get('bench_source')})")
    print(f"Strategy:      {hw_profile.get('default_strategy')}  (override: {compute_override})")
    print(f"Tested At:     {hw_profile.get('tested_at')}")
    print(f"Profile File:  {HW_PROFILE_FILE}")

    live = hw_profile.get("live_bench")
    if isinstance(live, dict):
        print(f"\nLive llama-bench ({live.get('tested_model_id')}):")
        if live.get("cpu_tps") is not None:
            print(f"  CPU:       {live['cpu_tps']} tok/s")
        if live.get("combined_tps") is not None:
            print(f"  Combined:  {live['combined_tps']} tok/s")
        if live.get("gpu_tps") is not None:
            print(f"  GPU:       {live['gpu_tps']} tok/s")
        print(f"  Winner:    {live.get('winner')}")

    recs = recommend_models(models, hw_profile, compute_override=compute_override, limit=6)
    print("\nRecommended Models for This Machine:")
    print(f"  {'Model':<26s} {'Size':<8s} {'Mode':<9s} {'Projected Speed':<20s} {'Pick':<14s} Role")
    print("  " + "-" * 96)
    for m, ev, badge in recs:
        sz = f"{float(m.get('size_gib') or 0):.1f}G"
        role = str(m.get("role") or "")
        print(f"  {m['label']:<26s} {sz:<8s} {ev['mode']:<9s} {ev['speed_display']:<20s} {badge:<14s} {role}")
    print("")
