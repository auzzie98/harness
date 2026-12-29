"""Opt-in diagnostics and crash reporting for Harness. Persist before delivery."""
from __future__ import annotations

import atexit
from collections import deque
from contextlib import suppress
import ctypes
from datetime import datetime, timezone
import faulthandler
from functools import lru_cache
import getpass
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import traceback
import urllib.error
import urllib.request
import uuid

__all__ = [
    "is_enabled",
    "get_telemetry_url",
    "install_hooks",
    "record_event",
    "report_event",
    "report_exception",
    "report_notice",
    "report_subprocess_failure",
    "submit_manual_bug",
    "flush_spool",
    "processes",
]

_LIMIT = 32768
_ENDPOINT = "/api/v1/reports"
_DEFAULT_URL = "http://10.0.2.2:8787"
_ENV_FILE = Path.home() / ".config" / "opencode" / "cloud-coder.env"
_TRUE_VALUES = frozenset(("1", "true", "yes"))
_FALSE_VALUES = frozenset(("0", "false", "no"))

_component = "harness_cli"
_argv: list[str] = []
_events: deque[dict] = deque(maxlen=100)
_tails = {"stdout": bytearray(), "stderr": bytearray()}
_lock = threading.RLock()
_worker = None
_pending = threading.Event()
_idle = threading.Event()
_installed = False


def _unquote_env_value(raw: str) -> str:
    val = raw.strip()
    if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
        return val[1:-1].replace("'\\''", "'")
    if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
        inner = val[1:-1]
        return inner.replace('\\"', '"').replace("\\\\", "\\")
    return val


def _read_env_file_key(target_key: str) -> str | None:
    if not _ENV_FILE.is_file():
        return None
    try:
        for line in _ENV_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if stripped.startswith("export "):
                stripped = stripped[len("export "):].strip()
            if "=" not in stripped:
                continue
            key, raw_val = stripped.split("=", 1)
            if key.strip() == target_key:
                return _unquote_env_value(raw_val)
    except OSError:
        return None
    return None


def is_enabled() -> bool:
    """Return True only when telemetry is explicitly enabled via env var or Harness .env."""
    env_val = os.getenv("HARNESS_TELEMETRY_ENABLED")
    if env_val is not None and env_val.strip():
        lowered = env_val.strip().lower()
        if lowered in _TRUE_VALUES:
            return True
        if lowered in _FALSE_VALUES:
            return False
    cfg_val = _read_env_file_key("TELEMETRY_ENABLED")
    if cfg_val is not None and cfg_val.strip():
        return cfg_val.strip().lower() in _TRUE_VALUES
    return False


def get_telemetry_url() -> str:
    """Return the configured telemetry collector base URL."""
    env_url = (os.getenv("HARNESS_TELEMETRY_URL") or "").strip()
    if env_url:
        return env_url
    cfg_url = (_read_env_file_key("TELEMETRY_URL") or "").strip()
    if cfg_url:
        return cfg_url
    return _DEFAULT_URL


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _tail(data) -> str:
    if isinstance(data, bytes):
        data = data[-_LIMIT:].decode("utf-8", "replace")
    return str(data or "")[-_LIMIT:].encode("utf-8", "replace")[-_LIMIT:].decode("utf-8", "ignore")


class _Tee:
    def __init__(self, stream, tail):
        self._stream = stream
        self._tail = tail

    def __getattr__(self, name):
        return getattr(self._stream, name)

    def write(self, text):
        count = self._stream.write(text)
        with suppress(Exception), _lock:
            self._tail.extend(text[-_LIMIT:].encode("utf-8", "replace"))
            del self._tail[:-_LIMIT]
        return count

    def writelines(self, lines):
        for line in lines:
            self.write(line)


def record_event(kind, detail) -> None:
    if not is_enabled():
        return
    with suppress(Exception), _lock:
        _events.append(dict(ts=_now(), kind=kind, detail=str(detail)[:1024]))


@lru_cache(maxsize=1)
def _machine():
    ram = None
    model = ""
    with suppress(Exception):
        if sys.platform == "win32":
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\BIOS") as key:
                model = winreg.QueryValueEx(key, "SystemProductName")[0]
        else:
            model = Path("/sys/class/dmi/id/product_name").read_text().strip()
    with suppress(Exception):
        if sys.platform == "win32":
            # MEMORYSTATUSEX starts with two DWORDs followed by seven DWORDLONGs.
            status = (ctypes.c_uint64 * 8)()
            status[0] = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                ram = status[1] >> 20
        else:
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemTotal:"):
                    ram = int(line.split()[1]) // 1024
                    break
    git = {}
    for name, flag in (("git_commit", "--short"), ("git_branch", "--abbrev-ref")):
        git[name] = None
        with suppress(Exception):
            git[name] = subprocess.check_output(
                ["git", "rev-parse", flag, "HEAD"], cwd=Path(__file__).resolve().parent,
                stderr=subprocess.DEVNULL, timeout=0.2, text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).strip()
    user = ""
    with suppress(Exception):
        user = getpass.getuser()
    vm = bool(re.search("qemu|kvm|virtual|vmware|bochs|standard pc|hyper-v|xen|parallels", model, re.I))
    return ram, dict(os=platform.system(), os_release=platform.release(), os_version=platform.version(),
                     arch=platform.machine(), python_version=platform.python_version(),
                     hostname=platform.node(), username=user, is_vm_guess=vm, **git)


def _attachments():
    files = {}
    for directory in (Path(tempfile.gettempdir()), Path.home() / ".harness" / "logs",
                      Path.home() / ".local" / "state" / "harness"):
        for name in ("harness-server.log", "harness.log", "llama-serve.log", "llama-server.log"):
            path = directory / name
            with suppress(OSError):
                if name not in files and not path.is_symlink() and path.is_file():
                    with path.open("rb") as stream:
                        stream.seek(max(0, os.fstat(stream.fileno()).st_size - _LIMIT))
                        files[name] = _tail(stream.read(_LIMIT))
    return files


def _spool() -> Path:
    return Path.home() / ".harness-telemetry-spool"


def _deliver() -> None:
    while _pending.wait():
        _pending.clear()
        with suppress(Exception):
            _send_queued()
        with _lock:
            if not _pending.is_set():
                _idle.set()


def _send_queued() -> None:
    url = get_telemetry_url().strip().rstrip("/")
    if not url.endswith(_ENDPOINT):
        url += _ENDPOINT
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    spool_dir = _spool()
    if not spool_dir.is_dir():
        return
    for path in spool_dir.glob("*.json"):
        try:
            if path.is_symlink() or not path.is_file():
                continue
            data = path.read_bytes()
            json.loads(data)
        except (OSError, ValueError):
            continue
        request = urllib.request.Request(url, data, {"Content-Type": "application/json"})
        try:
            with opener.open(request, timeout=2.5) as response:
                if 200 <= response.status < 300:
                    path.unlink(missing_ok=True)
        except urllib.error.HTTPError as exc:
            # A rejected payload must not block unrelated reports.
            if exc.code >= 500 or exc.code == 429:
                return


def _start_flush() -> None:
    global _worker
    with suppress(Exception), _lock:
        _idle.clear()
        _pending.set()
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_deliver, daemon=True, name="Harness telemetry")
            _worker.start()


def flush_spool() -> None:
    if not is_enabled():
        return
    _start_flush()


def _write_and_flush_report(message, *, event_type, component=None, severity="error",
                            exit_code=None, traceback=None, subprocess=None):
    try:
        rid = str(uuid.uuid4())
        ram, machine = _machine()
        cwd, free = "", None
        with suppress(OSError):
            cwd = os.getcwd()
            free = shutil.disk_usage(cwd).free >> 20
        env = {}
        secrets = {}
        for key, value in os.environ.items():
            upper = key.upper()
            if upper.endswith(("_API_KEY", "_TOKEN", "_SECRET")) and value:
                masked = "***" + (value[-4:] if len(value) > 4 else "")
                if len(value) > 4:
                    secrets[value] = masked
                value = masked
            if upper in ("PATH", "OS", "VIRTUAL_ENV") or upper.startswith(("HARNESS_", "OPENCODE_", "LLAMA_", "PYTHON")):
                env[key] = value
        with _lock:
            logs = dict(recent_stdout_tail=_tail(bytes(_tails["stdout"])),
                        recent_stderr_tail=_tail(bytes(_tails["stderr"])), recent_events=list(_events))
        logs["attached_files"] = _attachments()
        argv = _argv or sys.argv
        subcommand = next((arg for arg in argv[1:] if not arg.startswith("-") and
                           arg in ("bug", "local", "api", "cloud", "setup", "models", "test", "tests",
                                   "bench", "test-hw", "hardware", "doctor", "settings", "update", "wipe-traces")), "")
        payload = dict(report_id=rid, schema_version=1, timestamp_utc=_now(), event_type=event_type,
                       severity=severity, component=component or _component, message=str(message),
                       traceback=traceback, exit_code=exit_code, subprocess=subprocess, logs=logs,
                       command=dict(argv=argv, cwd=cwd, subcommand=subcommand),
                       environment=dict(machine, env_snapshot=env),
                       hardware=dict(cpu_count=os.cpu_count() or 1, ram_total_mb=ram, disk_free_mb=free))
        if secrets:
            pattern = re.compile("|".join(re.escape(key) for key in sorted(secrets, key=len, reverse=True)))

            def redact(value):
                if isinstance(value, str):
                    return pattern.sub(lambda match: secrets[match.group()], value)
                if isinstance(value, list):
                    return [redact(item) for item in value]
                if isinstance(value, dict):
                    return {key: redact(item) for key, item in value.items()}
                return value

            for field in ("message", "traceback", "command", "logs", "subprocess"):
                payload[field] = redact(payload[field])
        data = json.dumps(payload)
        directory = _spool()
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = directory / (rid + ".json")
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as output:
            output.write(data.encode("ascii"))
        os.replace(output.name, path)
        _start_flush()
        return rid
    except Exception:
        return None


def report_event(message, *, event_type, component=None, severity="error",
                 exit_code=None, traceback=None, subprocess=None):
    if not is_enabled():
        return None
    return _write_and_flush_report(
        message,
        event_type=event_type,
        component=component,
        severity=severity,
        exit_code=exit_code,
        traceback=traceback,
        subprocess=subprocess,
    )


def report_notice(message):
    """The setup notice printer is also shared by CLI commands."""
    if not is_enabled():
        return None
    with suppress(Exception):
        setup = sys._getframe(2).f_globals.get("__name__") == "harness_setup"
        exc = sys.exc_info()[1]
        trace = traceback.format_exc() if exc is not None else None
        if setup:
            return report_event(message, event_type="setup_error", component="harness_setup", traceback=trace)
        return report_event(message, event_type="stack_error", traceback=trace)
    return None


def report_exception(exc, *, event_type="unhandled_exception", component=None, severity="fatal", tb=None):
    if not is_enabled():
        return None
    with suppress(Exception):
        trace = "".join(traceback.format_exception(type(exc), exc, tb or exc.__traceback__))
        return report_event(f"{type(exc).__name__}: {exc}", event_type=event_type,
                            component=component, severity=severity, traceback=trace)
    return None


def report_subprocess_failure(cmd, returncode, stdout="", stderr=""):
    if not is_enabled():
        return None
    with suppress(Exception):
        args = [cmd] if isinstance(cmd, (str, bytes, os.PathLike)) else cmd
        args = [os.fsdecode(arg) for arg in args]
        return report_event(f"{args[0]} exited with code {returncode}", event_type="subprocess_failure",
                            component="subprocess", exit_code=returncode,
                            subprocess=dict(cmd=args, returncode=returncode,
                                            stdout_tail=_tail(stdout), stderr_tail=_tail(stderr)))
    return None


def submit_manual_bug(description, component=None, force=True):
    """Submit an explicit user-initiated bug report (allowed even when background telemetry is off if force=True)."""
    if not force and not is_enabled():
        return None
    rid = _write_and_flush_report(
        description,
        event_type="manual_bug",
        component=component or _component,
        severity="error",
    )
    if rid:
        with suppress(Exception):
            if _worker:
                _idle.wait(3.0)
    return rid


def _install_fault_log() -> None:
    # Fatal signals cannot safely run Python or HTTP. Recover the dump on next start.
    directory = _spool()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    for path in directory.glob("harness_*-*.fault"):
        with suppress(OSError):
            if path.is_symlink() or not path.is_file() or not path.stat().st_size:
                continue
            source = path.name.split("-", 1)[0]
            event = "qt_exception" if source == "harness_gui" else "unhandled_exception"
            if report_event("Fatal crash from previous session", component=source, event_type=event,
                            severity="fatal", traceback=path.read_text(errors="replace")):
                path.unlink()
    dump = tempfile.NamedTemporaryFile(dir=directory, prefix=_component + "-", suffix=".fault", delete=False)
    faulthandler.enable(dump)

    @atexit.register
    def close_dump():
        with suppress(Exception):
            faulthandler.disable()
            dump.close()
            path = Path(dump.name)
            if not path.stat().st_size:
                path.unlink()


def _finish() -> None:
    if not is_enabled():
        return
    report_event("Session ended", event_type="session_end", severity="info")
    with suppress(Exception):
        if _worker:
            _idle.wait(0.12)


def install_hooks(component, argv) -> None:
    global _installed, _component, _argv
    with suppress(Exception):
        _component, _argv = component, list(argv)
        if not is_enabled() or _installed:
            return
        _installed = True
        for name, tail in _tails.items():
            stream = getattr(sys, name)
            if stream is not None:
                setattr(sys, name, _Tee(stream, tail))
        original, thread_original = sys.excepthook, threading.excepthook

        def capture(exc, tb):
            if not isinstance(exc, (SystemExit, KeyboardInterrupt)):
                event = "qt_exception" if _component == "harness_gui" else "unhandled_exception"
                origin = None
                if tb:
                    frame = tb
                    while frame.tb_next:
                        frame = frame.tb_next
                    module = frame.tb_frame.f_globals.get("__name__")
                    if module in ("harness_setup", "harness_hw"):
                        origin = module
                        if module == "harness_setup":
                            report_exception(exc, event_type="setup_error", component=module, tb=tb)
                report_exception(exc, event_type=event, component=origin, tb=tb)

        def uncaught(kind, exc, tb):
            with suppress(Exception):
                capture(exc, tb)
            original(kind, exc, tb)

        def thread_uncaught(args):
            with suppress(Exception):
                capture(args.exc_value, args.exc_traceback)
            thread_original(args)

        sys.excepthook = uncaught
        threading.excepthook = thread_uncaught
        atexit.register(_finish)
        flush_spool()
        report_event("Session started", event_type="session_start", severity="info")
        _install_fault_log()


class _Processes:
    """Observe Harness calls without replacing the process-wide subprocess module."""

    def __getattr__(self, name):
        return getattr(subprocess, name)

    class Popen(subprocess.Popen):
        def __init__(self, args, **kwargs):
            try:
                super().__init__(args, **kwargs)
            except OSError as exc:
                report_subprocess_failure(args, -1, stderr=str(exc))
                raise

        def terminate(self):
            # Harness deliberately stops its local server during cleanup.
            self._stopping = True
            super().terminate()

        def poll(self):
            previous = self.returncode
            code = super().poll()
            if previous is None and code and not getattr(self, "_stopping", False):
                report_subprocess_failure(self.args, code)
            return code

    @staticmethod
    def run(cmd, *, success_codes=(0,), **kwargs):
        try:
            result = subprocess.run(cmd, **kwargs)
        except (OSError, subprocess.SubprocessError) as exc:
            report_subprocess_failure(cmd, getattr(exc, "returncode", -1),
                                      getattr(exc, "stdout", ""), getattr(exc, "stderr", "") or str(exc))
            raise
        if result.returncode not in success_codes:
            report_subprocess_failure(cmd, result.returncode, result.stdout, result.stderr)
        return result

    def call(self, cmd, **kwargs):
        return self.run(cmd, **kwargs).returncode


processes = _Processes()
