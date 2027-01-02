#!/usr/bin/env python3
"""OS-driven scheduled tasks for Harness (storage, validation, OS sync, redaction, CLI)."""

from __future__ import annotations

import argparse
import base64
import calendar
import contextlib
import csv
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable, Optional
import urllib.parse
from xml.etree import ElementTree as ET

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

try:
    import msvcrt
except ImportError:  # pragma: no cover - POSIX
    msvcrt = None  # type: ignore[assignment]

CONFIG_DIR = Path.home() / ".config" / "opencode"
SCHEDULES_FILE = CONFIG_DIR / "schedules.json"
SCHEDULE_STATE_FILE = CONFIG_DIR / "schedule-state.json"
SCHEDULE_LOGS_DIR = CONFIG_DIR / "schedule-logs"
SCHEDULE_LOCKS_DIR = CONFIG_DIR / "schedule-locks"
ACTIVE_SESSIONS_DIR = CONFIG_DIR / "active-sessions"
_DEFAULT_ACTIVE_SESSIONS_DIR = ACTIVE_SESSIONS_DIR

VALID_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
VALID_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY_TO_CRON = {"sun": "0", "mon": "1", "tue": "2", "wed": "3", "thu": "4", "fri": "5", "sat": "6"}
CRON_DOW_TO_SYSTEMD = {0: "Sun", 1: "Mon", 2: "Tue", 3: "Wed", 4: "Thu", 5: "Fri", 6: "Sat", 7: "Sun"}
DAY_TO_SYSTEMD = {"mon": "Mon", "tue": "Tue", "wed": "Wed", "thu": "Thu", "fri": "Fri", "sat": "Sat", "sun": "Sun"}
DAY_TO_WIN_XML = {
    "mon": "Monday",
    "tue": "Tuesday",
    "wed": "Wednesday",
    "thu": "Thursday",
    "fri": "Friday",
    "sat": "Saturday",
    "sun": "Sunday",
}
DAY_LABEL = {"mon": "Mon", "tue": "Tue", "wed": "Wed", "thu": "Thu", "fri": "Fri", "sat": "Sat", "sun": "Sun"}
DOW_NAME_MAP = {name: idx for idx, name in enumerate(("sun", "mon", "tue", "wed", "thu", "fri", "sat"))}

VALID_KINDS = ("daily", "weekly", "interval", "once", "cron", "infinite")
VALID_MODES = ("local", "api", "cloud")
VALID_EXEC_MODES = ("focused", "parallel")
VALID_RUN_WHEN = ("background", "session_only")
VISIBLE_WINDOW_MODES = ("open", "terminal", "minimized")
VALID_WINDOW_MODES = ("hidden", *VISIBLE_WINDOW_MODES)
VALID_BACKENDS = ("auto", "systemd", "cron", "windows", "none")

DEFAULT_CYCLE_PAUSE_SECONDS = 30
MIN_CYCLE_PAUSE_SECONDS = 5
MAX_CYCLE_PAUSE_SECONDS = 3600
INFINITE_MAX_CONSECUTIVE_FAILURES = 3

DEFAULT_TIMEOUT_MINUTES = 20
DEFAULT_MAX_STEPS = 30
MIN_TIMEOUT_MINUTES = 1
MAX_TIMEOUT_MINUTES = 240
MIN_MAX_STEPS = 1
MAX_MAX_STEPS = 100
MAX_PROMPT_CHARS = 16000
MAX_PROMPT_FILE_BYTES = MAX_PROMPT_CHARS * 4
MAX_LOG_BYTES = 2 * 1024 * 1024
MAX_LOGS_PER_SCHEDULE = 30
MAX_TOTAL_LOG_BYTES = 100 * 1024 * 1024
MAX_NAME_CHARS = 80
DEFAULT_STACK = "solo"
DEFAULT_MODE = "local"
DEFAULT_EXEC_MODE = "focused"
DEFAULT_RUN_WHEN = "background"
DEFAULT_WINDOW_MODE = "hidden"

SYSTEMD_MARKER = "# Managed-By: harness-schedule"
CRON_BEGIN = "# BEGIN HARNESS SCHEDULES"
CRON_END = "# END HARNESS SCHEDULES"
WIN_TASK_FOLDER = "\\Harness\\"

_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_CRON_TOKEN_RE = re.compile(r"^[A-Za-z0-9*,/\-]+$")
_SINGLE_LINE_CTRL_RE = re.compile(r"[\x00-\x1f\x7f\u2028\u2029]")
_PROMPT_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u2028\u2029]")
_NO_VALUE = object()

_HELD_LOCKS = threading.local()

class CorruptSchedulesError(ValueError):
    """Raised when schedules.json exists but cannot be safely parsed or validated."""


def _scheduler_child_env() -> dict[str, str]:
    """Return a minimal allowlisted environment for OS scheduler subprocess calls."""
    extra_keys = (
        "XDG_RUNTIME_DIR",
        "DBUS_SESSION_BUS_ADDRESS",
        "XDG_CONFIG_HOME",
        "USER",
        "LOGNAME",
        "SYSTEMROOT",
        "COMSPEC",
        "APPDATA",
        "LOCALAPPDATA",
        "WINDIR",
    )
    try:
        import harness_hw as _hw  # noqa: PLC0415
        env = dict(_hw.child_env())
    except Exception:
        base_keys = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TEMP", "TMP", "USERPROFILE", "PATHEXT")
        env = {k: os.environ[k] for k in base_keys if k in os.environ}
    for key in extra_keys:
        if key in os.environ:
            env[key] = os.environ[key]
    return env


_BASE58 = r"[1-9A-HJ-NP-Za-km-z]"
_PRIVATE_BLOCK = re.compile(
    r"-----BEGIN (?:PGP )?PRIVATE KEY(?: BLOCK)?-----[\s\S]*?"
    r"(?:-----END (?:PGP )?PRIVATE KEY(?: BLOCK)?-----|\Z)"
    r"|(?:PuTTY-User-Key-File-[^\r\n]*|Private-Lines:[^\r\n]*)[\s\S]*?(?:Private-MAC:[^\r\n]*|\Z)"
    r"|Private-MAC:[^\r\n]*", re.I,
)
_CREDENTIAL = re.compile(
    r"(?<![\w-])((?:AccountKey|sig|token|access_token|api_key|secret|key|auth|password|passwd)"
    r"""["']?[ \t]*[:=][ \t]*(?:\r?\n[ \t]*)?)"""
    r"""(?:"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*'|[^\s"'&,;{}\[\]]+)""", re.I,
)
_PGPASS = re.compile(r"(?m)^(?:\\.|[^:\\\r\n])+:(?:\d+|\*|port):(?:(?:\\.|[^:\\\r\n])+:){2}[^\r\n]+")
_PRIVATE_VALUE = re.compile(
    rf"(?<!\w)(?:AGE-SECRET-KEY-1[a-zA-Z0-9]+|[5KL]{_BASE58}{{50,51}}(?!\w)|[xtyz]prv{_BASE58}{{16,}})"
)


def redact_credentials(text: str) -> str:
    """Shared multiline credential filtering for diagnostics and scheduler output."""
    text = _PRIVATE_BLOCK.sub("[REDACTED]", text)
    text = _PGPASS.sub("[REDACTED]", text)
    text = _PRIVATE_VALUE.sub("[REDACTED]", text)
    return _CREDENTIAL.sub(r"\1[REDACTED]", text)


_REDACT_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY-----"
            r"(?:[\s\S]{0,20000}?-----END [A-Z0-9 ]{0,40}PRIVATE KEY-----"
            r"|(?:\s*(?:Line \d+: |\d+: )?[A-Za-z0-9+/=]{16,})*)"
        ),
        "[REDACTED]",
    ),
    (
        re.compile(r"(?<![A-Za-z0-9+.-])([A-Za-z][A-Za-z0-9+.-]{0,31}://)(?!\[REDACTED\]@)[^\s/?#'\"`<>]+@"),
        r"\1[REDACTED]@",
    ),
    (
        re.compile(
            r"\b(authorization[\"']?[ \t]*[:=][ \t]*[\"']?(?:[A-Za-z0-9_-]+[ \t]+)?)"
            r"(?!Bearer\b|Basic\b|Token\b|ApiKey\b|Api-Key\b|Digest\b|OAuth\b)[A-Za-z0-9._~+/=-]{6,}",
            re.IGNORECASE,
        ),
        r"\1[REDACTED]",
    ),
    (re.compile(r"\b(Bearer[ \t]+)[A-Za-z0-9._~+/=-]{16,}", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"\b(ApiKey[ \t]+)[A-Za-z0-9._~+/=-]{6,}", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"\b(Api-Key[ \t]+)[A-Za-z0-9._~+/=-]{6,}", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{2,}\.[A-Za-z0-9_-]{2,}(?:\.[A-Za-z0-9_-]*)?"), "[REDACTED]"),
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "[REDACTED]"),
    (
        re.compile(
            r"\b(?:(?:sk|pk|rk)-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{10,}|"
            r"github_pat_[A-Za-z0-9_]{10,}|hf_[A-Za-z0-9]{16,}|xox[baprs]-[A-Za-z0-9-]{8,}|"
            r"AIza[A-Za-z0-9_-]{20,}|glpat-[A-Za-z0-9_-]{10,}|npm_[A-Za-z0-9]{20,})"
        ),
        "[REDACTED]",
    ),
    # Slack webhook paths and XML credential elements.
    (re.compile(r"(https://hooks\.slack\.com/(?:services|workflows|triggers)/)[A-Za-z0-9_/+-]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(<(password|passwd|secret|token|api[_-]?key)>)[^<\r\n]+(?=</\2>)"), r"\1[REDACTED]"),
    # Passwords as program arguments, netrc lines, npm _auth and presigned URL fields.
    (
        re.compile(r"""(\b(?:(?:mysql|mysqldump|mysqladmin|mariadb|mariadb-dump)\b[^\r\n;|&]{0,300}?[ \t]-p|7z[az]?\b[^\r\n;|&]{0,300}?[ \t]-p|redis-cli\b[^\r\n;|&]{0,300}?[ \t](?:-a|--pass)[ \t]+|(?:un)?zip\b[^\r\n;|&]{0,300}?[ \t]-P[ \t]*|wget\b[^\r\n;|&]{0,300}?[ \t]--(?:http|ftp|proxy)-password(?:=|[ \t]+)|openssl\b[^\r\n;|&]{0,300}?[ \t]pass:|machine[ \t\r\n]+\S+[ \t\r\n]+login[ \t\r\n]+\S+[ \t\r\n]+password[ \t\r\n]+)|(?<![\w-])_auth=|\bX-Amz-(?:Signature|Security-Token)=)(?![\[$])(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s"'&;|<>]+)"""),
        r"\1[REDACTED]",
    ),
    # HTTP Cookie / Set-Cookie headers & JSON forms
    (
        re.compile(
            r"(?im)(\b(?:set-cookie|cookie)[\"']?[ \t]*:[ \t]*[\"']?)"
            r"(?!\[REDACTED)([^;\r\n\"']+)"
        ),
        r"\1[REDACTED]",
    ),
    # CLI password/token arguments: sshpass, curl basic auth / cookie / oauth2-bearer, docker/podman login, long secret flags
    (
        re.compile(r"(?i)(\bsshpass\b[^\r\n;&|]*?[ \t]-p[ \t]*)(?:([\"'])([^\"'\r\n]+)\2|([^\s\"'&;|]+))"),
        lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]{m.group(2)}" if m.group(2) else f"{m.group(1)}[REDACTED]",
    ),
    (
        re.compile(
            r"(?i)(\b(?:docker|podman)[ \t]+login\b[^\r\n;&|]*?[ \t](?:-p|--password)(?:[ \t]+|=))"
            r"(?:([\"'])([^\"'\r\n]+)\2|(?!--)([^\s\"'&;|]+))"
        ),
        lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]{m.group(2)}" if m.group(2) else f"{m.group(1)}[REDACTED]",
    ),
    (
        re.compile(
            r"(?i)(\bcurl\b[^\r\n;&|]*?[ \t](?:-u|--user|-U|--proxy-user|-b|--cookie|--oauth2-bearer)(?:[ \t]+|=))"
            r"(?:([\"'])([^\"'\r\n]+)\2|(?!--)([^\s\"'&;|]+))"
        ),
        lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]{m.group(2)}" if m.group(2) else f"{m.group(1)}[REDACTED]",
    ),
    (
        re.compile(
            r"(?i)(--(?:password|passwd|passphrase|api-key|token|secret|auth-token|access-token|client-secret)(?:[ \t]+|=))"
            r"(?:([\"'])([^\"'\r\n]+)\2|(?!--)([^\s\"'&;|]+))"
        ),
        lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]{m.group(2)}" if m.group(2) else f"{m.group(1)}[REDACTED]",
    ),
]
_SECRET_ASSIGN_RE = re.compile(
    r"(?<![A-Za-z0-9_-])([A-Za-z0-9_-]{0,64}?"
    r"(?:api[_-]?key|apikey|secret[_-]?access[_-]?key|secret[_-]?key|private[_-]?key|access[_-]?key|"
    r"encryption[_-]?key|encrypt[_-]?key|signing[_-]?key|sign[_-]?key|signing[_-]?secret|"
    r"client[_-]?secret|client[_-]?assertion|pass[_-]?phrase|session[_-]?cookie|auth[_-]?cookie|"
    r"session[_-]?id|csrf[_-]?token|api[_-]?token|private[_-]?token|sshpass|"
    r"secret|password|passwd|pwd|credentials?|"
    r"(?:access|refresh|auth|session|service|bearer)[_-]?token))"
    r"([\"']?[ \t]*[:=][ \t]*)"
    r"(?:([\"'])([^\"'\r\n]+)\3|([^\s\"'`,;(){}\[\]<>]+))",
    re.IGNORECASE,
)


def _is_protected_prompt_path(path: Path) -> bool:
    """Return True if path looks like a secret file that should never be used as --prompt-file."""
    norm = str(path).replace("\\", "/").casefold()
    norm = re.sub(r"^[a-z]:", "", norm)
    parts = [p.split(":", 1)[0].rstrip(" .") for p in norm.split("/") if p]
    if any(p.startswith((".env", ".git-credentials")) or p in (
        ".gnupg", "private-keys-v1.d", ".password-store"
    ) for p in parts):
        return True
    name = parts[-1] if parts else ""
    parent = parts[-2] if len(parts) >= 2 else ""
    if name in {
        ".pgpass", "pgpass.conf", ".vault-token", "secring.gpg", "_netrc", ".rclone.conf",
        ".s3cfg", ".boto", "api-profiles.json", "cloud-coder.env", "auth.json", "id.json",
        "login data", "cookies", "local state", "web data", "logins.json", "key4.db",
        "key3.db", "cookies.sqlite", "cert9.db",
        ".dockercfg", ".my.cnf", ".databrickscfg", "mcp-auth.json", "msal_token_cache.bin",
    } or name.startswith(("age-key", "terraform.tfstate")) or name.endswith(
        (".tfvars", ".tfvars.json", ".ppk", ".agekey")
    ):
        return True
    if (parent, name) in {
        (".cargo", "credentials.toml"), ("age", "keys.txt"), (".m2", "settings.xml"),
        (".nuget", "nuget.config"), (".azure", "accesstokens.json"), (".azure", "msal_token_cache.json"),
        ("huggingface", "token"), (".huggingface", "token"), (".config", "hub"),
        ("containers", "auth.json"), ("doctl", "config.yaml"), ("netlify", "config.json"),
    } or (parent == ".ssh" and name.startswith("id_")):
        return True
    if parent in (".aws", ".kube") and (name in ("credentials", "config") or "config" in name):
        return True
    if parent == ".docker" and name == "config.json":
        return True
    if parent == "gh" and re.fullmatch(r"hosts\.ya?ml", name):
        return True
    if name in (
        ".netrc", ".npmrc", ".pypirc", "credentials", "wallet.dat",
        "token.txt", "tokens.txt", "api_key.txt", "apikey.txt", "api-key.txt",
        "auth_token.txt", "access_token.txt", "password.txt", "passwords.txt", "credentials.txt",
        "secrets.yaml", "secrets.yml", "secrets.json", "secrets.toml", "secrets.txt",
        "secret.yaml", "secret.yml", "secret.json", "secret.txt",
    ):
        return True
    if re.search(
        r"(?:terraform\.tfstate|\.tfstate(?:\.|$)|credentials.*\.(?:json|ini|cfg|ya?ml|toml|txt)$|"
        r"(?:service|firebase)[-_](?:account|adminsdk).*\.json$|\.secrets\.(?:ya?ml|json|toml)$|"
        r"^id_(?:rsa|ed25519|ecdsa|dsa)(?:$|\.)|\.(?:pem|key|p12|pfx|jks|wallet|keystore|kdbx)$)",
        name,
    ) and not name.endswith(".pub"):
        return True
    return False


# ---------------------------------------------------------------------------
# File safety & locking
# ---------------------------------------------------------------------------

def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _has_control_chars(value: str, *, allow_multiline: bool = False) -> bool:
    pattern = _PROMPT_CTRL_RE if allow_multiline else _SINGLE_LINE_CTRL_RE
    return bool(pattern.search(value))


def _atomic_write(path: Path, content: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        if os.name != "nt":
            os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except Exception:
        with contextlib.suppress(OSError):
            tmp_path.unlink()
        raise


@contextlib.contextmanager
def _file_lock(path: Path, *, blocking: bool = True):
    """Thread-reentrant exclusive cross-process lock on <path>.lock (refuses symlinks)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    key = str(lock_path.resolve(strict=False))
    held = getattr(_HELD_LOCKS, "counts", None)
    if held is None:
        held = {}
        _HELD_LOCKS.counts = held
    if held.get(key, 0) > 0:
        if not blocking:
            yield False
            return
        held[key] += 1
        try:
            yield True
        finally:
            held[key] -= 1
        return
    if lock_path.is_symlink():
        raise OSError(f"Refusing to lock symlink: {lock_path}")
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(str(lock_path), flags, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError(f"Refusing unsafe or hard-linked lock file: {lock_path}")
        if os.name != "nt" and info.st_uid != os.getuid():
            raise OSError(f"Refusing lock file owned by another user: {lock_path}")
    except BaseException:
        os.close(fd)
        raise
    acquired = False
    try:
        if fcntl is not None:
            mode = fcntl.LOCK_EX if blocking else (fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                fcntl.flock(fd, mode)
                acquired = True
            except BlockingIOError:
                if blocking:
                    raise
                acquired = False
        elif msvcrt is not None:  # pragma: no cover - Windows
            mode = msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK
            try:
                msvcrt.locking(fd, mode, 1)
                acquired = True
            except OSError:
                if blocking:
                    raise
                acquired = False
        else:  # pragma: no cover
            acquired = True
        if acquired:
            held[key] = 1
        yield acquired
    finally:
        if acquired:
            held[key] = 0
            if fcntl is not None:
                with contextlib.suppress(OSError):
                    fcntl.flock(fd, fcntl.LOCK_UN)
            elif msvcrt is not None:  # pragma: no cover - Windows
                with contextlib.suppress(OSError):
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        os.close(fd)


@contextlib.contextmanager
def acquire_named_lock(name: str, *, blocking: bool = False):
    """Acquire a named cross-process lock under SCHEDULE_LOCKS_DIR."""
    safe = re.sub(r"[^a-zA-Z0-9_.-]+", "_", name).strip("_") or "default"
    SCHEDULE_LOCKS_DIR.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        with contextlib.suppress(OSError):
            os.chmod(SCHEDULE_LOCKS_DIR, 0o700)
    with _file_lock(SCHEDULE_LOCKS_DIR / safe, blocking=blocking) as acquired:
        yield acquired


def _active_sessions_dir() -> Path:
    if ACTIVE_SESSIONS_DIR != _DEFAULT_ACTIVE_SESSIONS_DIR:
        return ACTIVE_SESSIONS_DIR
    return Path.home() / ".config" / "opencode" / "active-sessions"


@contextlib.contextmanager
def register_active_session(project: Optional[Path] = None):
    """Publish only complete registrations. Windows cannot rename an open locked file."""
    root = _active_sessions_dir()
    token = secrets.token_hex(16)
    path = root / f"session-{os.getpid()}-{token}.lock"
    fd = None
    published = None
    temp = path if os.name == "nt" else root / f".registering-{token}"
    try:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with _file_lock(root / ".registration") if os.name == "nt" else contextlib.nullcontext():
            fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
            meta = json.dumps({
                "magic": "harness-session-v1", "token": token, "pid": os.getpid(),
                "uid": os.getuid() if os.name != "nt" else None,
                "project": str(project or ""), "started_at": _utc_now_iso(),
            }).encode()
            if os.write(fd, meta) != len(meta):
                raise OSError("Incomplete session registration")
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                os.replace(temp, path)
            else:  # Windows: lock beyond the metadata so the checker can read it.
                os.lseek(fd, 65536, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            published = path
    except OSError:
        if fd is not None:
            os.close(fd)
            fd = None
            with contextlib.suppress(OSError):
                temp.unlink()
    try:
        yield published
    finally:
        if fd is not None:
            os.close(fd)
            with contextlib.suppress(OSError):
                path.unlink()


def _live_pid(pid: int) -> bool:
    if os.name == "nt":  # os.kill(pid, 0) terminates processes on Windows.
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32")
        kernel.OpenProcess.restype = wintypes.HANDLE
        handle = kernel.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return False
        try:
            return kernel.WaitForSingleObject(wintypes.HANDLE(handle), 0) == 258  # WAIT_TIMEOUT
        finally:
            kernel.CloseHandle(wintypes.HANDLE(handle))
    try:
        os.kill(pid, 0)
        return True
    except (OSError, OverflowError):
        return False


def has_active_session() -> bool:
    """Require both an OS-held lock and a matching live Harness registration."""
    root = _active_sessions_dir()
    if not root.is_dir():
        return False
    with _file_lock(root / ".registration") if os.name == "nt" else contextlib.nullcontext():
        for path in root.glob("session-*.lock"):
            try:
                if path.is_symlink():
                    continue
                fd = os.open(path, os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
                try:
                    info = os.fstat(fd)
                    uid = os.getuid() if os.name != "nt" else None
                    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                            or (uid is not None and info.st_uid != uid)):
                        continue
                    if fcntl is None:
                        os.lseek(fd, 65536, os.SEEK_SET)
                    try:
                        if fcntl is not None:
                            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        else:
                            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    except (BlockingIOError, PermissionError):
                        os.lseek(fd, 0, os.SEEK_SET)
                        meta = json.loads(os.read(fd, 65536))
                        if not isinstance(meta, dict):
                            continue
                        pid, token = meta.get("pid"), meta.get("token")
                        if (meta.get("magic") == "harness-session-v1" and meta.get("uid") == uid
                                and type(pid) is int and pid > 0 and isinstance(token, str)
                                and re.fullmatch("[a-f0-9]{32}", token)
                                and path.name == f"session-{pid}-{token}.lock" and _live_pid(pid)):
                            return True
                        continue
                finally:
                    os.close(fd)
                if os.path.samestat(info, path.lstat()):
                    path.unlink()  # Stale, unlocked registration.
            except (OSError, ValueError):
                continue
    return False


# ---------------------------------------------------------------------------
# Redaction & logs
# ---------------------------------------------------------------------------

def _load_key_literals() -> list[str]:
    keys: set[str] = set()
    cfg_dir = SCHEDULES_FILE.parent
    profiles_path = cfg_dir / "api-profiles.json"
    if profiles_path.is_file() and not profiles_path.is_symlink():
        with contextlib.suppress(OSError, ValueError, TypeError):
            data = json.loads(profiles_path.read_text(encoding="utf-8"))
            for p in data.get("profiles") or []:
                val = p.get("api_key") if isinstance(p, dict) else None
                if isinstance(val, str) and val.strip():
                    keys.add(val.strip())
    env_path = cfg_dir / "cloud-coder.env"
    if env_path.is_file() and not env_path.is_symlink():
        with contextlib.suppress(OSError):
            raw = env_path.read_text(encoding="utf-8")
            for m in re.finditer(r"^(?:export\s+)?[A-Z0-9_]*API_KEY=['\"]?([^'\"\r\n]+)", raw, re.MULTILINE):
                keys.add(m.group(1).strip())
    return sorted((k for k in keys if len(k) >= 6 and k != "PASTE_YOUR_KEY_HERE"), key=len, reverse=True)


def _transformed_key_patterns(key: str) -> list[re.Pattern[str]]:
    """Build linear-time patterns matching spaced, percent-encoded, base64, hex, and reversed key forms."""
    pats: list[re.Pattern[str]] = []
    # Spaced and/or percent-encoded
    char_parts: list[str] = []
    for ch in key:
        enc_bytes = ch.encode("utf-8")
        if len(enc_bytes) == 1:
            hx = f"{enc_bytes[0]:02x}"
            pct = "%" + "".join(f"[{c.lower()}{c.upper()}]" if c.isalpha() else c for c in hx)
            char_parts.append(f"(?:{re.escape(ch)}|{pct})")
        else:
            pct = "".join(
                "%" + "".join(f"[{c.lower()}{c.upper()}]" if c.isalpha() else c for c in f"{b:02x}")
                for b in enc_bytes
            )
            char_parts.append(f"(?:{re.escape(ch)}|{pct})")
    pats.append(re.compile(r"[ \t\r\n]{0,4}".join(char_parts)))

    # Base64 / base64url (direct, newline-suffixed, and 3-offset unaligned substrings)
    key_bytes = key.encode("utf-8")
    b64_candidates: set[str] = set()
    for suffix in (b"", b"\n", b"\r\n"):
        raw = key_bytes + suffix
        b64 = base64.b64encode(raw).decode("ascii").rstrip("=")
        b64u = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
        if len(b64) >= 8:
            b64_candidates.add(b64)
            b64_candidates.add(b64u)
    if len(key_bytes) >= 6:
        for pad in (b"x", b"xx"):
            enc = base64.b64encode(pad + key_bytes).decode("ascii")
            # Interior slice skipping leading bytes touched by pad and trailing partial byte
            start = (len(pad) * 8 + 5) // 6
            end = ((len(pad) + len(key_bytes)) * 8) // 6
            mid = enc[start:end]
            if len(mid) >= 8:
                b64_candidates.add(mid)
                b64_candidates.add(mid.replace("+", "-").replace("/", "_"))
    for cand in sorted(b64_candidates, key=len, reverse=True):
        pats.append(re.compile(r"[ \t\r\n]{0,2}".join(re.escape(c) for c in cand) + r"={0,2}"))

    if len(key) >= 8:
        hx_str = key_bytes.hex()
        pats.append(re.compile(re.escape(hx_str), re.IGNORECASE))
        pats.append(re.compile(re.escape(key[::-1])))
    return pats


def redact_output(text: str, extra_keys: Optional[list[str]] = None) -> str:
    """Redact API keys, tokens, private keys, CLI secrets, cookies, and transformed keys."""
    if not text:
        return ""
    out = redact_credentials(text)
    keys = _load_key_literals()
    if extra_keys:
        keys = sorted(set(keys) | {k for k in extra_keys if k and len(k) >= 6}, key=len, reverse=True)
    for key in keys:
        if key in out:
            out = out.replace(key, "[REDACTED]")
        for kpat in _transformed_key_patterns(key):
            out = kpat.sub("[REDACTED]", out)
    for pattern, replacement in _REDACT_PATTERNS:
        out = pattern.sub(replacement, out)

    def _sub_assign(match: re.Match[str]) -> str:
        name, sep, quote, quoted, bare = match.groups()
        value = quoted if quoted is not None else bare
        if not value or value.startswith("$") or value.startswith("[REDACTED"):
            return match.group(0)
        if value.lower() in ("null", "none", "true", "false", "undefined"):
            return match.group(0)
        if re.search(r"pwd$", name, re.IGNORECASE) and value.startswith(("/", "~")):
            return match.group(0)
        return f"{name}{sep}{quote}[REDACTED]{quote}" if quote else f"{name}{sep}[REDACTED]"

    return _SECRET_ASSIGN_RE.sub(_sub_assign, out)


_LOG_NAME = re.compile(r"([a-z0-9][a-z0-9_-]{0,47})-\d{8}-\d{6}(?:-[0-9a-f]{8,32})?\.log")
_TRUNCATION = "\n[Harness log truncated at size limit]\n"


def write_log(fh, text: str) -> None:
    """Reserve room for one notice even when reopening the log."""
    fh.flush()
    remaining = MAX_LOG_BYTES - os.fstat(fh.fileno()).st_size
    budget = remaining - len(_TRUNCATION)
    if budget < 0:
        return
    data = text.encode("utf-8", errors="replace")
    if len(data) > budget:
        text = data[:budget].decode("utf-8", errors="ignore") + _TRUNCATION
    fh.write(text)
    fh.flush()


def _schedule_logs():
    for path in SCHEDULE_LOGS_DIR.glob("*.log"):
        match = _LOG_NAME.fullmatch(path.name)
        if not match and path.name != "cron.log":
            continue
        try:
            info = path.lstat()
        except OSError:
            continue
        if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            yield info.st_mtime_ns, path, info.st_size, match[1] if match else None


def prune_schedule_logs() -> None:
    counts = {}
    total = 0
    for _, path, size, sid in sorted(_schedule_logs(), reverse=True):
        counts[sid] = counts.get(sid, 0) + 1
        if counts[sid] > MAX_LOGS_PER_SCHEDULE or total + size > MAX_TOTAL_LOG_BYTES:
            with contextlib.suppress(OSError):
                path.unlink()
        else:
            total += size


def make_schedule_log_path(schedule_id: str) -> Path:
    if not VALID_ID_RE.fullmatch(schedule_id):
        raise ValueError(f"Invalid schedule id: {schedule_id!r}")
    SCHEDULE_LOGS_DIR.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        with contextlib.suppress(OSError):
            os.chmod(SCHEDULE_LOGS_DIR, 0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    while True:
        path = SCHEDULE_LOGS_DIR / f"{schedule_id}-{stamp}-{secrets.token_hex(8)}.log"
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            continue
        os.close(fd)
        prune_schedule_logs()
        return path


def latest_schedule_log(schedule_id: str) -> Optional[Path]:
    if not VALID_ID_RE.fullmatch(schedule_id):
        return None
    matches = ((mtime, path) for mtime, path, _, sid in _schedule_logs() if sid == schedule_id)
    return max(matches, default=(0, None))[1]


def read_schedule_log(schedule_id: str, lines: int = 120) -> tuple[Optional[Path], str]:
    path = latest_schedule_log(schedule_id)
    if path is None:
        return None, ""
    try:
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            return None, ""
        with path.open("rb") as fh:
            text = fh.read(MAX_LOG_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return path, ""
    return path, "\n".join(redact_output(text).splitlines()[-max(1, lines):])


# Work history is separate from the rotating execution logs and the live runner state.
HISTORY_LIMIT = 100
REPORT_CHARS = 3000


def _history_path(sid: str) -> Path:
    if not VALID_ID_RE.fullmatch(sid):
        raise ValueError("Invalid schedule ID.")
    if SCHEDULE_LOGS_DIR.is_symlink():
        raise ValueError("Refusing a symlinked schedule history directory.")
    return SCHEDULE_LOGS_DIR / f"{sid}.history.json"


def _report_text(text: str) -> str:
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", text)
    # Text-mode runs can include tool output before the final answer.
    report = text.rpartition("\n## Work report\n")[-1]
    # Some providers return a serialized tool call after the visible message.
    report = re.split(r"<\|start\|>assistant|<atem:function_calls>|<atem:invoke\b", report, maxsplit=1)[0]
    return redact_output(report).strip()[-REPORT_CHARS:]


def _legacy_reports(schedule: dict) -> list[dict]:
    """Recover completed cycles from pre-tracker logs, never the unfinished tail."""
    records = []
    for _, path, _, sid in sorted(_schedule_logs()):
        if sid != schedule["id"]:
            continue
        try:
            with path.open("rb") as fh:
                text = fh.read(MAX_LOG_BYTES).decode("utf-8", errors="replace")
        except OSError:
            continue
        header, _, body = text.replace("\r\n", "\n").partition("=============================\n")
        fields = dict(line.split(":", 1) for line in header.splitlines() if ":" in line)
        started = fields.get("Started", "").strip()
        if ("History" in fields or fields.get("ID", "").strip() != sid
                or fields.get("Project", "").strip() != schedule["project"]
                or started < schedule["created_at"]):
            continue
        chunks = re.split(r"^=== Infinite Mode \[Experimental\]: Starting Cycle #(\d{1,12}) ===\s*$", body, flags=re.M)
        for cycle, chunk in zip(chunks[1::2], chunks[2::2]):
            report, finished, _ = chunk.partition(f"=== Infinite Mode: Cycle #{cycle} finished (exit 0).")
            if finished and report.strip():
                records.append({"project": schedule["project"], "time": started, "cycle": int(cycle),
                                "stack": fields.get("Stack", "").strip(), "status": "completed (imported)",
                                "report": _report_text(report)})
    return records[-HISTORY_LIMIT:]


def _history_data(schedule: dict) -> dict:
    path = _history_path(schedule["id"])
    if path.is_symlink():
        raise ValueError("Refusing a symlinked work history.")
    if not path.exists():
        return {"created_at": schedule["created_at"], "records": _legacy_reports(schedule)}
    if not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("Invalid work history file.")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("records"), list):
        raise ValueError("Invalid schedule work history.")
    if data.get("created_at") != schedule["created_at"]:
        return {"created_at": schedule["created_at"], "records": []}
    data["records"] = [r for r in data["records"] if isinstance(r, dict)]
    return data


def tracker_filename(schedule_id: str) -> str:
    if not VALID_ID_RE.fullmatch(schedule_id):
        raise ValueError("Invalid schedule ID.")
    return f"HARNESS-{schedule_id}.md"


def tracker_draft(prompt: str) -> str:
    """Preview the saved scope without creating files or claiming work is complete."""
    tasks = []
    first_line = ""
    for line in redact_output(prompt).splitlines():
        line = line.strip()
        if not line:
            continue
        first_line = first_line or line
        item = re.match(r"^(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(.+)$", line)
        if item:
            tasks.append(item[1])
    return "\n".join(f"☐  {task}" for task in (tasks or [first_line]) if task)


def project_tracker(schedule: dict) -> tuple[str, int, int]:
    """Return the ordered Markdown checklist, checked count and task count."""
    path = Path(schedule["project"]) / tracker_filename(schedule["id"])
    if path.is_symlink():
        raise ValueError("The project checklist cannot be a symlink.")
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        return "", 0, 0
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("Invalid project checklist file.")
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError("The project checklist exceeds 64 KiB.")
    lines = []
    done = total = 0
    fenced = False
    for line in raw.decode("utf-8", errors="replace").splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        if fenced:
            continue
        match = re.match(r"^(\s*)(?:[-*+]|\d+[.)])\s+\[([ xX])\]\s+(.+)$", line)
        if match:
            checked = match[2].lower() == "x"
            total += 1
            done += int(checked)
            lines.append(f"{match[1]}- [{'x' if checked else ' '}] {match[3]}")
        elif re.match(r"^#{1,6}\s+\S", line):
            lines.append(line)
    return redact_output("\n".join(lines)), done, total


def record_schedule_work(schedule: dict, cycle: int, agents: tuple, code: int, report: str) -> None:
    status = {0: "completed", 130: "cancelled", 124: "timed out"}.get(code, "failed")
    record = {"project": schedule["project"], "time": _utc_now_iso(), "cycle": cycle,
              "stack": schedule["stack"], "agents": list(agents), "status": status,
              "report": _report_text(report)}
    with _file_lock(SCHEDULES_FILE):
        current = get_schedule(schedule["id"])
        if not current or current["created_at"] != schedule["created_at"]:
            return
        payload = _history_data(schedule)
        payload["records"] = (payload["records"] + [record])[-HISTORY_LIMIT:]
        _atomic_write(_history_path(schedule["id"]), json.dumps(payload, ensure_ascii=False) + "\n")


def schedule_history(schedule: dict, *, for_agent: bool = False) -> str:
    """Newest first. Keep failed attempts from burying the last useful handoff."""
    records = [r for r in reversed(_history_data(schedule)["records"]) if r.get("project") == schedule["project"]]
    if for_agent:
        records = [r for i, r in enumerate(records) if i == 0 or str(r.get("status")).startswith("completed")][:6]
    sections = []
    for item in records:
        cycle = f" · Cycle #{item['cycle']}" if item.get("cycle") else ""
        title = f"{item.get('time')} · {item.get('status')} · {item.get('stack')}{cycle}"
        if isinstance(item.get("agents"), list):
            title += "\nRoster: " + ", ".join(map(str, item["agents"]))
        report = _report_text(str(item.get("report", ""))) or "(No final report.)"
        if for_agent and not str(item.get("status")).startswith("completed"):
            report = "Incomplete attempt. Check the workspace for partial changes."
        sections.append(title + "\n" + report)
    text = redact_output("\n\n".join(sections))
    return text[:6000] if for_agent else text


# ---------------------------------------------------------------------------
# Validation, cron parsing & human descriptions
# ---------------------------------------------------------------------------

def slugify_schedule_id(name: str, existing_ids: tuple[str, ...] | set[str] | list[str] = ()) -> str:
    raw = re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")
    base = (raw[:44].rstrip("-")) or "task"
    if not base[0].isalnum():
        base = "t-" + base
    existing = set(existing_ids)
    if base not in existing and VALID_ID_RE.match(base):
        return base
    for idx in range(2, 1000):
        suffix = f"-{idx}"
        cand = base[: 48 - len(suffix)].rstrip("-") + suffix
        if cand not in existing and VALID_ID_RE.match(cand):
            return cand
    raise ValueError("Unable to generate a unique schedule id.")


def _parse_time_hhmm(value: str) -> str:
    text = (value or "").strip()
    m = _TIME_RE.match(text)
    if not m:
        raise ValueError(f"Invalid time '{value}'. Use 24-hour HH:MM (e.g. 08:30 or 17:45).")
    return text


def _parse_date_iso(value: str) -> str:
    text = (value or "").strip()
    m = _DATE_RE.match(text)
    if not m:
        raise ValueError(f"Invalid date '{value}'. Use YYYY-MM-DD (e.g. 2026-12-31).")
    year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        datetime(year, month, day)
    except ValueError as exc:
        raise ValueError(f"Invalid calendar date '{value}': {exc}") from exc
    return text


def parse_days_spec(value: str | list[str]) -> list[str]:
    if isinstance(value, str):
        raw_parts = [p.strip().lower() for p in value.split(",") if p.strip()]
    elif isinstance(value, list):
        raw_parts = [str(p).strip().lower() for p in value if str(p).strip()]
    else:
        raise ValueError("Days must be a list or comma-separated string (e.g. mon,wed,fri or mon-fri).")
    if not raw_parts:
        raise ValueError("At least one weekday is required for a weekly schedule.")
    picked: list[str] = []
    seen: set[str] = set()
    for part in raw_parts:
        if part in ("weekdays", "weekday"):
            tokens = list(VALID_DAYS[:5])
        elif part in ("weekends", "weekend"):
            tokens = list(VALID_DAYS[5:])
        elif part in ("daily", "everyday", "all"):
            tokens = list(VALID_DAYS)
        elif "-" in part:
            halves = part.split("-", 1)
            a, b = halves[0].strip()[:3], halves[1].strip()[:3]
            if a not in VALID_DAYS or b not in VALID_DAYS:
                raise ValueError(f"Invalid day range '{part}'. Use e.g. mon-fri.")
            ia, ib = VALID_DAYS.index(a), VALID_DAYS.index(b)
            if ia <= ib:
                tokens = list(VALID_DAYS[ia : ib + 1])
            else:
                tokens = list(VALID_DAYS[ia:]) + list(VALID_DAYS[: ib + 1])
        else:
            short = part[:3]
            if short not in VALID_DAYS:
                raise ValueError(f"Invalid weekday '{part}'. Use mon,tue,wed,thu,fri,sat,sun.")
            tokens = [short]
        for tok in tokens:
            if tok not in seen:
                seen.add(tok)
                picked.append(tok)
    picked.sort(key=VALID_DAYS.index)
    return picked


def _validate_cron_field(field: str, min_v: int, max_v: int, *, is_dow: bool = False) -> str:
    tok = field.strip()
    if not tok or not _CRON_TOKEN_RE.match(tok):
        raise ValueError(f"Invalid cron field '{field}'.")
    for part in tok.split(","):
        if not part:
            raise ValueError(f"Empty item in cron field '{field}'.")
        step_parts = part.split("/")
        if len(step_parts) > 2:
            raise ValueError(f"Invalid step syntax in cron field '{field}'.")
        rng = step_parts[0]
        if len(step_parts) == 2:
            step = step_parts[1]
            if not step.isdigit() or int(step) <= 0 or int(step) > (max_v - min_v + 1):
                raise ValueError(f"Invalid step '/{step}' in cron field '{field}'.")
        if rng == "*":
            continue
        bounds = rng.split("-")
        if len(step_parts) == 2 and len(bounds) != 2:
            raise ValueError("Cron steps require a wildcard or range.")
        if len(bounds) > 2:
            raise ValueError(f"Invalid range '{rng}' in cron field '{field}'.")
        for b in bounds:
            if is_dow and b.lower() in DOW_NAME_MAP:
                continue
            if not b.isdigit():
                raise ValueError(f"Invalid value '{b}' in cron field '{field}'.")
            num = int(b)
            if num < min_v or num > max_v:
                raise ValueError(f"Value {num} out of range ({min_v}-{max_v}) in cron field '{field}'.")
        if len(bounds) == 2:
            lo = DOW_NAME_MAP[bounds[0].lower()] if is_dow and bounds[0].lower() in DOW_NAME_MAP else int(bounds[0])
            hi = DOW_NAME_MAP[bounds[1].lower()] if is_dow and bounds[1].lower() in DOW_NAME_MAP else int(bounds[1])
            if lo > hi:
                raise ValueError(f"Range start exceeds end in cron field '{field}'.")
    return tok


def parse_cron5(expr: str) -> tuple[str, str, str, str, str]:
    """Validate a standard 5-field cron expression (minute hour dom month dow)."""
    if not isinstance(expr, str) or _has_control_chars(expr):
        raise ValueError("Cron expression must be a single line without control characters.")
    fields = expr.strip().split()
    if len(fields) != 5:
        raise ValueError(
            f"Cron expression must have exactly 5 fields (minute hour day month weekday); got {len(fields)}."
        )
    minute = _validate_cron_field(fields[0], 0, 59)
    hour = _validate_cron_field(fields[1], 0, 23)
    dom = _validate_cron_field(fields[2], 1, 31)
    month = _validate_cron_field(fields[3], 1, 12)
    dow = _validate_cron_field(fields[4], 0, 7, is_dow=True)
    return (minute, hour, dom, month, dow)


def _validate_schedule_spec(spec: dict) -> dict:
    if not isinstance(spec, dict):
        raise ValueError("Schedule timing must be an object.")
    kind = str(spec.get("kind", "")).strip().lower()
    if kind not in VALID_KINDS:
        raise ValueError(f"Unsupported schedule kind '{kind}'. Choose one of: {', '.join(VALID_KINDS)}.")
    out: dict = {"kind": kind}
    if kind == "daily":
        out["time"] = _parse_time_hhmm(str(spec.get("time", "")))
    elif kind == "weekly":
        out["time"] = _parse_time_hhmm(str(spec.get("time", "")))
        out["days"] = parse_days_spec(spec.get("days", []))
    elif kind == "interval":
        raw_min = spec.get("every_minutes")
        if isinstance(raw_min, bool) or not isinstance(raw_min, (int, str)):
            raise ValueError("every_minutes must be an integer between 1 and 1440.")
        try:
            mins = int(raw_min)
        except ValueError as exc:
            raise ValueError("every_minutes must be an integer between 1 and 1440.") from exc
        if mins < 1 or mins > 1440:
            raise ValueError("every_minutes must be between 1 and 1440.")
        out["every_minutes"] = mins
    elif kind == "once":
        out["date"] = _parse_date_iso(str(spec.get("date", "")))
        out["time"] = _parse_time_hhmm(str(spec.get("time", "")))
    elif kind == "cron":
        fields = parse_cron5(str(spec.get("cron", "")))
        out["cron"] = " ".join(fields)
    elif kind == "infinite":
        raw_pause = spec.get("cycle_pause_seconds", DEFAULT_CYCLE_PAUSE_SECONDS)
        if isinstance(raw_pause, bool) or not isinstance(raw_pause, (int, str)):
            raise ValueError(
                f"cycle_pause_seconds must be an integer between {MIN_CYCLE_PAUSE_SECONDS} and {MAX_CYCLE_PAUSE_SECONDS}."
            )
        try:
            pause = int(raw_pause)
        except ValueError as exc:
            raise ValueError(
                f"cycle_pause_seconds must be an integer between {MIN_CYCLE_PAUSE_SECONDS} and {MAX_CYCLE_PAUSE_SECONDS}."
            ) from exc
        if pause < MIN_CYCLE_PAUSE_SECONDS or pause > MAX_CYCLE_PAUSE_SECONDS:
            raise ValueError(
                f"cycle_pause_seconds must be between {MIN_CYCLE_PAUSE_SECONDS} and {MAX_CYCLE_PAUSE_SECONDS}."
            )
        out["cycle_pause_seconds"] = pause
        out["stop_when_done"] = _boolean(spec.get("stop_when_done", False), "stop_when_done")
    return out


def _boolean(value: bool, field: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{field} must be a boolean.")
    return value


def validate_schedule(entry: dict, *, allowed_stacks: Optional[set[str]] = None) -> dict:
    """Validate and normalize a schedule dictionary."""
    if not isinstance(entry, dict):
        raise ValueError("Schedule entry must be a dict.")
    sid = str(entry.get("id", "")).strip()
    if not VALID_ID_RE.match(sid):
        raise ValueError(
            f"Invalid schedule id '{sid}'. Use 1-48 lowercase letters, digits, hyphens, or underscores."
        )
    name = str(entry.get("name", "")).strip()
    if not name or len(name) > MAX_NAME_CHARS or _has_control_chars(name):
        raise ValueError(f"Schedule name must be 1-{MAX_NAME_CHARS} single-line characters.")

    enabled = _boolean(entry.get("enabled", True), "enabled")
    approved = _boolean(entry.get("approved", True), "approved")
    if "revision" in entry and (type(entry["revision"]) is not int or entry["revision"] < 0):
        raise ValueError("Invalid schedule revision.")
    created_by = "agent" if entry.get("created_by") == "agent" else "owner"
    sched = _validate_schedule_spec(entry.get("schedule") or {})

    raw_project = str(entry.get("project", "")).strip()
    if not raw_project or _has_control_chars(raw_project):
        raise ValueError("Schedule project path is required and must be a single line.")
    project = str(Path(raw_project).expanduser().resolve())

    raw_prompt = str(entry.get("prompt", "")).replace("\r\n", "\n").replace("\r", "\n")
    if _has_control_chars(raw_prompt, allow_multiline=True):
        raise ValueError("Task prompt contains invalid control characters.")
    prompt = raw_prompt.strip()
    if not prompt:
        raise ValueError("Task prompt cannot be empty.")
    if len(prompt) > MAX_PROMPT_CHARS:
        raise ValueError(f"Task prompt exceeds maximum length of {MAX_PROMPT_CHARS} characters.")

    stack = str(entry.get("stack", DEFAULT_STACK)).strip()
    if _has_control_chars(stack) or not stack:
        raise ValueError("Invalid stack id.")
    if allowed_stacks is not None and stack not in allowed_stacks:
        raise ValueError(f"Unknown stack '{stack}'. Available: {', '.join(sorted(allowed_stacks))}.")

    agents = entry.get("agents", {})
    if not isinstance(agents, dict):
        raise ValueError("Schedule agents must map names to role settings.")
    for agent, choice in agents.items():
        if not isinstance(agent, str) or not agent.strip() or _has_control_chars(agent):
            raise ValueError("Invalid schedule agent name.")
        if not isinstance(choice, dict) or set(choice) - {"route", "model"}:
            raise ValueError(f"Invalid settings for {agent}.")
        route, model = choice.get("route"), choice.get("model", "")
        if not isinstance(route, str) or _has_control_chars(route) or not re.fullmatch(r"inherit|local|api:.+", route):
            raise ValueError(f"Invalid route for {agent}.")
        if not isinstance(model, str) or _has_control_chars(model) or (model and not route.startswith("api:")):
            raise ValueError(f"Invalid API model for {agent}.")

    mode = str(entry.get("mode") or DEFAULT_MODE).strip().lower()
    if mode not in VALID_MODES:
        raise ValueError(f"Invalid mode '{mode}'. Choose one of: {', '.join(VALID_MODES)}.")

    exec_mode = str(entry.get("exec_mode") or DEFAULT_EXEC_MODE).strip().lower()
    if exec_mode not in VALID_EXEC_MODES:
        raise ValueError(f"Invalid exec_mode '{exec_mode}'. Choose one of: {', '.join(VALID_EXEC_MODES)}.")

    run_when = str(entry.get("run_when") or DEFAULT_RUN_WHEN).strip().lower()
    if run_when not in VALID_RUN_WHEN:
        raise ValueError(f"Invalid run_when '{run_when}'. Choose one of: {', '.join(VALID_RUN_WHEN)}.")

    window_mode = str(entry.get("window_mode") or DEFAULT_WINDOW_MODE).strip().lower()
    if window_mode not in VALID_WINDOW_MODES:
        raise ValueError(f"Invalid window_mode '{window_mode}'. Choose one of: {', '.join(VALID_WINDOW_MODES)}.")

    local_model = str(entry.get("local_model") or "").strip()
    if _has_control_chars(local_model):
        raise ValueError("Invalid local_model value.")
    api_profile = str(entry.get("api_profile") or "").strip()
    if _has_control_chars(api_profile):
        raise ValueError("Invalid api_profile value.")

    try:
        timeout_minutes = int(entry.get("timeout_minutes", DEFAULT_TIMEOUT_MINUTES))
    except (TypeError, ValueError) as exc:
        raise ValueError("timeout_minutes must be an integer.") from exc
    if timeout_minutes < MIN_TIMEOUT_MINUTES or timeout_minutes > MAX_TIMEOUT_MINUTES:
        raise ValueError(f"timeout_minutes must be between {MIN_TIMEOUT_MINUTES} and {MAX_TIMEOUT_MINUTES}.")

    try:
        max_steps = int(entry.get("max_steps", DEFAULT_MAX_STEPS))
    except (TypeError, ValueError) as exc:
        raise ValueError("max_steps must be an integer.") from exc
    if max_steps < MIN_MAX_STEPS or max_steps > MAX_MAX_STEPS:
        raise ValueError(f"max_steps must be between {MIN_MAX_STEPS} and {MAX_MAX_STEPS}.")

    now = _utc_now_iso()
    created_at = str(entry.get("created_at") or now).strip()
    updated_at = str(entry.get("updated_at") or now).strip()
    if _has_control_chars(created_at) or _has_control_chars(updated_at):
        created_at = now
        updated_at = now

    return {
        "id": sid,
        "name": name,
        "enabled": enabled,
        "approved": approved,
        "created_by": created_by,
        **({"revision": entry["revision"]} if "revision" in entry else {}),
        "schedule": sched,
        "project": project,
        "prompt": prompt,
        "stack": stack,
        **({"agents": agents} if agents else {}),
        "mode": mode,
        "exec_mode": exec_mode,
        "run_when": run_when,
        "window_mode": window_mode,
        "local_model": local_model,
        "api_profile": api_profile,
        "timeout_minutes": timeout_minutes,
        "max_steps": max_steps,
        "created_at": created_at,
        "updated_at": updated_at,
    }


def _format_days_human(days: list[str]) -> str:
    if days == list(VALID_DAYS):
        return "Every day"
    if days == list(VALID_DAYS[:5]):
        return "Mon-Fri"
    if days == list(VALID_DAYS[5:]):
        return "Sat-Sun"
    return ", ".join(DAY_LABEL[d] for d in days)


def describe_schedule(spec: dict) -> str:
    """Return a concise human-readable description of a schedule timing dict."""
    kind = spec.get("kind")
    if kind == "daily":
        return f"Daily at {spec.get('time', '??:??')}"
    if kind == "weekly":
        days = spec.get("days") or []
        return f"{_format_days_human(days)} at {spec.get('time', '??:??')}"
    if kind == "interval":
        mins = int(spec.get("every_minutes", 0))
        if mins == 60:
            return "Every hour"
        if mins > 60 and mins % 60 == 0:
            return f"Every {mins // 60} hours"
        return f"Every {mins} min"
    if kind == "once":
        return f"Once on {spec.get('date', '????-??-??')} at {spec.get('time', '??:??')}"
    if kind == "cron":
        return f"Cron: {spec.get('cron', '')}"
    if kind == "infinite":
        pause = int(spec.get("cycle_pause_seconds", DEFAULT_CYCLE_PAUSE_SECONDS))
        end = "until project completion" if spec.get("stop_when_done") else "until stopped"
        return f"Infinite Mode [Experimental] ({pause}s pause, {end})"
    return "Unknown"


# ---------------------------------------------------------------------------
# Storage CRUD
# ---------------------------------------------------------------------------

def _read_store_unlocked() -> tuple[bool, list[dict]]:
    if not SCHEDULES_FILE.exists() and not SCHEDULES_FILE.is_symlink():
        return True, []
    if SCHEDULES_FILE.is_symlink():
        raise CorruptSchedulesError(f"Refusing to read symlinked schedules file: {SCHEDULES_FILE}")
    if not SCHEDULES_FILE.is_file():
        raise CorruptSchedulesError(f"Schedules path is not a regular file: {SCHEDULES_FILE}")
    try:
        data = json.loads(SCHEDULES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CorruptSchedulesError(
            f"Cannot read schedules ({exc}). Leaving {SCHEDULES_FILE} untouched; fix or move it to recover."
        ) from exc
    if not isinstance(data, dict):
        raise CorruptSchedulesError(
            f"Invalid schedules format in {SCHEDULES_FILE} (expected JSON object). Leaving file untouched."
        )
    raw_enabled = data.get("scheduler_enabled", True)
    if not isinstance(raw_enabled, bool):
        raise CorruptSchedulesError(
            f"Invalid scheduler_enabled in {SCHEDULES_FILE} (expected boolean). Leaving file untouched."
        )
    raw_list = data.get("schedules")
    if not isinstance(raw_list, list):
        raise CorruptSchedulesError(
            f"Invalid schedules list in {SCHEDULES_FILE}. Leaving file untouched."
        )
    out: list[dict] = []
    seen: set[str] = set()
    for idx, item in enumerate(raw_list):
        try:
            clean = validate_schedule(item)
        except ValueError as exc:
            raise CorruptSchedulesError(
                f"Corrupt schedule entry #{idx} in {SCHEDULES_FILE}: {exc}. Leaving file untouched."
            ) from exc
        if clean["id"] in seen:
            raise CorruptSchedulesError(
                f"Duplicate schedule id '{clean['id']}' in {SCHEDULES_FILE}. Leaving file untouched."
            )
        seen.add(clean["id"])
        clean.setdefault("revision", 0)  # Legacy records gain a token on their first update.
        out.append(clean)
    return raw_enabled, out


def _write_store_unlocked(scheduler_enabled: bool, schedules: list[dict]) -> None:
    payload = json.dumps(
        {"version": 1, "scheduler_enabled": _boolean(scheduler_enabled, "scheduler_enabled"), "schedules": schedules},
        indent=2,
    ) + "\n"
    _atomic_write(SCHEDULES_FILE, payload, 0o600)


def _read_schedules_unlocked() -> list[dict]:
    _master_on, schedules = _read_store_unlocked()
    return schedules


def is_scheduler_enabled() -> bool:
    master_on, _schedules = _read_store_unlocked()
    return master_on


def set_scheduler_enabled(enabled: bool) -> bool:
    new_val = _boolean(enabled, "scheduler_enabled")
    with _file_lock(SCHEDULES_FILE):
        _old_val, existing = _read_store_unlocked()
        _write_store_unlocked(new_val, existing)
    return new_val


def load_schedules() -> list[dict]:
    return _read_schedules_unlocked()


def _validate_for_save(entry: dict, allowed_stacks: Optional[set[str]] = None) -> dict:
    from harness_cli import get_all_stacks, scheduled_stack, resolve_effective_routes

    stacks = get_all_stacks()
    available = set(stacks)
    if allowed_stacks is not None:
        available.intersection_update(allowed_stacks)
    clean = validate_schedule(entry, allowed_stacks=available)
    if clean.get("agents"):
        spec = scheduled_stack(stacks[clean["stack"]], clean)
        conflicts = resolve_effective_routes(spec, clean["mode"])["conflicts"]
        if conflicts:
            raise ValueError(" ".join(conflicts))
    if clean["schedule"]["kind"] != "infinite":
        backend = detect_scheduler_backend()
        if backend == "cron":
            compile_cron5(clean["schedule"])
        elif backend == "systemd":
            compile_systemd_timer_lines(clean["schedule"])
        elif backend == "windows":
            compile_windows_task_xml(clean, sys.executable, Path(__file__).with_name("harness_cli.py"))
    return clean


def _check_revision(item: dict, expected: Optional[int]) -> None:
    if item["revision"] != expected:
        raise ValueError(f"Schedule '{item['id']}' changed. Reload before saving.")


def _prepare_update(entry: dict, current: Optional[dict], allowed_stacks: Optional[set[str]]) -> dict:
    clean = _validate_for_save(entry, allowed_stacks)
    if current is None:
        if "revision" in clean:
            raise ValueError(f"Schedule '{clean['id']}' was deleted. Reload before saving.")
        # A recreated ID must not accept a stale revision from its previous incarnation.
        clean["revision"] = secrets.randbits(63) + 1
    else:
        _check_revision(current, clean.get("revision"))
        clean["revision"] = current["revision"] + 1
        clean["created_at"] = current["created_at"]
    clean["updated_at"] = _utc_now_iso()
    return clean


def save_schedules(schedules: list[dict], *, allowed_stacks: Optional[set[str]] = None) -> None:
    with _file_lock(SCHEDULES_FILE):
        master_on, existing = _read_store_unlocked()
        current = {s["id"]: s for s in existing}
        cleaned = {}
        for item in schedules:
            sid = str(item.get("id", "")).strip()
            if sid in cleaned:
                raise ValueError(f"Duplicate schedule id: '{sid}'.")
            cleaned[sid] = _prepare_update(item, current.get(sid), allowed_stacks)
        if current.keys() - cleaned.keys():
            raise ValueError("Schedules changed. Reload before saving or use delete_schedule.")
        _write_store_unlocked(master_on, list(cleaned.values()))


def get_schedule(schedule_id: str) -> Optional[dict]:
    for item in load_schedules():
        if item["id"] == schedule_id:
            return item
    return None


def upsert_schedule(entry: dict, *, allowed_stacks: Optional[set[str]] = None) -> dict:
    with _file_lock(SCHEDULES_FILE):
        master_on, existing = _read_store_unlocked()
        merged = dict(entry)
        sid = str(merged.get("id") or "").strip()
        if not sid:
            sid = slugify_schedule_id(str(merged.get("name") or "task"), [s["id"] for s in existing])
            merged["id"] = sid
        idx = next((i for i, s in enumerate(existing) if s["id"] == sid), None)
        clean = _prepare_update(merged, existing[idx] if idx is not None else None, allowed_stacks)
        if idx is None:
            existing.append(clean)
        else:
            existing[idx] = clean
        _write_store_unlocked(master_on, existing)
        return clean


def _needs_os_timer(schedule: dict) -> bool:
    return schedule["enabled"] and schedule.get("approved", True) and schedule["schedule"]["kind"] != "infinite"


def save_and_sync(entry: dict, *, harness_cli_path: Optional[Path] = None,
                  allowed_stacks: Optional[set[str]] = None) -> tuple[dict, dict]:
    """Serialize validation, save and sync. Roll back a failed creation before releasing the lock."""
    with _file_lock(SCHEDULES_FILE):
        saved = upsert_schedule(entry, allowed_stacks=allowed_stacks)
        try:
            result = sync_os_scheduler(harness_cli_path=harness_cli_path)
            # Sync may have expired a past one-shot and advanced its revision.
            if saved["schedule"]["kind"] == "once":
                saved = get_schedule(saved["id"])
            if (result["backend"] != "none" and result.get("scheduler_enabled", True)
                    and _needs_os_timer(saved) and saved["id"] not in result["synced"]):
                reason = "; ".join(result.get("warnings") or []) or f"No timer registered for '{saved['id']}'."
                raise RuntimeError(f"Schedule sync failed: {reason}")
        except Exception:
            if "revision" not in entry:
                delete_schedule(saved["id"])
            elif saved["enabled"]:
                set_schedule_enabled(saved["id"], False, revision=saved["revision"])
            raise
        return saved, result


def delete_schedule(schedule_id: str, *, revision: Optional[int] = None) -> bool:
    with _file_lock(SCHEDULES_FILE):
        master_on, existing = _read_store_unlocked()
        for item in existing:
            if item["id"] == schedule_id:
                if revision is not None:
                    _check_revision(item, revision)
                existing.remove(item)
                _write_store_unlocked(master_on, existing)
                if not SCHEDULE_LOGS_DIR.is_symlink():
                    _history_path(schedule_id).unlink(missing_ok=True)
                return True
        return False


def set_schedule_enabled(schedule_id: str, enabled: bool, *, revision: Optional[int] = None) -> dict:
    with _file_lock(SCHEDULES_FILE):
        master_on, existing = _read_store_unlocked()
        for item in existing:
            if item["id"] == schedule_id:
                if revision is not None:
                    _check_revision(item, revision)
                if _boolean(enabled, "enabled"):
                    if not item["approved"]:
                        raise ValueError("Schedule is pending owner approval.")
                    _validate_for_save(item)
                item.update(enabled=enabled, updated_at=_utc_now_iso(), revision=item["revision"] + 1)
                _write_store_unlocked(master_on, existing)
                return item
    raise ValueError(f"Schedule '{schedule_id}' not found.")


def approve_schedule(schedule_id: str, *, enable: bool = True, revision: Optional[int] = None) -> dict:
    """Approve only the version the owner reviewed."""
    with _file_lock(SCHEDULES_FILE):
        item = get_schedule(schedule_id)
        if item is None:
            raise ValueError(f"Schedule '{schedule_id}' not found.")
        if revision is not None:
            _check_revision(item, revision)
        item.update(approved=True, enabled=_boolean(enable, "enable"))
        return upsert_schedule(item)


def load_schedule_state() -> dict:
    if not SCHEDULE_STATE_FILE.is_file() or SCHEDULE_STATE_FILE.is_symlink():
        return {}
    try:
        data = json.loads(SCHEDULE_STATE_FILE.read_text(encoding="utf-8"))
        return data.get("runs", {}) if isinstance(data, dict) and isinstance(data.get("runs"), dict) else {}
    except (OSError, ValueError):
        return {}


def _update_schedule_state(schedule_id: str, fields: dict) -> None:
    with _file_lock(SCHEDULE_STATE_FILE):
        runs = load_schedule_state()
        entry = dict(runs.get(schedule_id) or {})
        entry.update(fields)
        runs[schedule_id] = entry
        payload = json.dumps({"version": 1, "runs": runs}, indent=2) + "\n"
        _atomic_write(SCHEDULE_STATE_FILE, payload, 0o600)


def record_run_start(schedule_id: str, pid: int, log_path: Optional[Path], *,
                     status: str = "running", launch_token: str = "", cycle: Optional[int] = None) -> None:
    payload: dict = {
        "status": status,
        "launch_token": launch_token,
        "chat_session": "",
        "last_started_at": _utc_now_iso(),
        "pid": int(pid),
        "last_log": str(log_path) if log_path is not None else "",
    }
    payload["cycle"] = cycle
    if cycle is None:
        payload["finish_requested"] = False
    _update_schedule_state(schedule_id, payload)


def claim_window_launch(schedule_id: str, token: str, *, cancel: bool = False) -> bool:
    """A late terminal must not run after its parent has timed out."""
    with _file_lock(SCHEDULE_STATE_FILE):
        state = load_schedule_state().get(schedule_id, {})
        if state.get("launch_token") != token or state.get("status") != "launching":
            return False
        if cancel:
            record_run_finish(schedule_id, 1, 0, None, "Terminal launch timed out")
        else:
            _update_schedule_state(schedule_id, {"status": "queued", "pid": os.getpid()})
        return True


def record_run_finish(
    schedule_id: str,
    exit_code: int,
    duration_s: float,
    log_path: Optional[Path],
    summary: str = "",
    *,
    status_override: Optional[str] = None,
    chat_session: str = "",
    chat_revision: Optional[int] = None,
    chat_in_terminal: bool = False,
) -> None:
    clean_summary = redact_output((summary or "").strip())[-1000:]
    if status_override:
        status = status_override
    elif exit_code == 0:
        status = "ok"
    elif exit_code == 124:
        status = "timeout"
    else:
        status = "error"
    _update_schedule_state(
        schedule_id,
        {
            "status": status,
            "last_finished_at": _utc_now_iso(),
            "last_exit_code": int(exit_code),
            "last_duration_s": round(float(duration_s), 2),
            "last_log": str(log_path) if log_path is not None else "",
            "last_summary": clean_summary,
            "finish_requested": False,
            "chat_session": chat_session,
            "chat_revision": chat_revision,
            "chat_in_terminal": chat_in_terminal,
            "pid": None,
        },
    )


def _pid_alive(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle:
                return False
            try:
                code = ctypes.c_ulong(0)
                if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return code.value == STILL_ACTIVE
                return False
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _is_named_lock_held(name: str) -> bool:
    """Return True if a schedule lock is currently held by another process."""
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "-", name).strip("-") or "lock"
    path = SCHEDULE_LOCKS_DIR / f"{safe}.lock"
    if not path.is_file() or path.is_symlink():
        return False
    try:
        with acquire_named_lock(name, blocking=False) as acquired:
            return not acquired
    except OSError:
        return False


def _pid_matches_schedule_runner(pid: int, schedule_id: str) -> bool:
    """Verify PID is alive and belongs to a Harness scheduled runner before signalling it."""
    if not _pid_alive(pid) or pid == os.getpid():
        return False
    if sys.platform.startswith("linux"):
        try:
            args = Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8", errors="replace").split("\0")
            # Exact argv elements of "harness_cli.py ... schedule run [flags] <id>"; substrings match strangers.
            return (any(Path(a).name == "harness_cli.py" for a in args)
                    and any(args[i] in ("schedule", "schedules") and args[i + 1] == "run"
                            and schedule_id in args[i + 2:] for i in range(len(args) - 1)))
        except OSError:
            pass
    return _is_named_lock_held(f"schedule-{schedule_id}") or _is_named_lock_held(f"dispatch-{schedule_id}")


def is_schedule_running(schedule_id: str) -> bool:
    """Return True if schedule_id has an active running/queued/launching runner process."""
    st = load_schedule_state().get(schedule_id)
    if not isinstance(st, dict):
        return False
    if st.get("status") not in ("launching", "queued", "running"):
        return False
    pid = st.get("pid")
    return isinstance(pid, int) and _pid_matches_schedule_runner(pid, schedule_id)


def request_cycle_finish(schedule_id: str) -> None:
    """Leave the active turn alone. The runner checks this flag before starting another."""
    with _file_lock(SCHEDULE_STATE_FILE):
        state = load_schedule_state().get(schedule_id, {})
        if not state.get("cycle") or not is_schedule_running(schedule_id):
            raise ValueError("No active Infinite Mode cycle.")
        _update_schedule_state(schedule_id, {"finish_requested": True})


def finish_requested(schedule_id: str) -> bool:
    state = load_schedule_state().get(schedule_id, {})
    return state.get("pid") == os.getpid() and bool(state.get("finish_requested"))


def advance_cycle(schedule_id: str, cycle: int) -> bool:
    """Serialize a new cycle boundary with the owner's finish request."""
    with _file_lock(SCHEDULE_STATE_FILE):
        if finish_requested(schedule_id):
            return False
        _update_schedule_state(schedule_id, {"cycle": cycle})
        return True


def stop_scheduled_task(schedule_id: str, *, wait_seconds: float = 3.0) -> tuple[bool, str]:
    """Cancel an active scheduled run cleanly by signalling its runner process."""
    st = load_schedule_state().get(schedule_id)
    if not isinstance(st, dict) or st.get("status") not in ("launching", "queued", "running"):
        return (False, f"Schedule '{schedule_id}' is not currently running.")

    pid = st.get("pid")
    log_raw = st.get("last_log") or ""
    log_path = Path(log_raw) if log_raw else None

    if not isinstance(pid, int) or not _pid_alive(pid):
        record_run_finish(
            schedule_id, 130, 0.0, log_path,
            "Cleared stale running state (process already exited).",
            status_override="cancelled",
        )
        return (True, f"Cleared stale running state for '{schedule_id}'.")

    if not _pid_matches_schedule_runner(pid, schedule_id):
        record_run_finish(
            schedule_id, 130, 0.0, log_path,
            "Cleared stale running state (PID no longer matches Harness runner).",
            status_override="cancelled",
        )
        return (True, f"Cleared stale running state for '{schedule_id}' (PID {pid} was reused).")

    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                text=True,
                timeout=10,
                env=_scheduler_child_env(),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return (False, f"Failed to stop schedule '{schedule_id}' (PID {pid}): {exc}")
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except OSError as exc:
            return (False, f"Failed to signal schedule '{schedule_id}' (PID {pid}): {exc}")

        deadline = time.monotonic() + max(0.2, float(wait_seconds))
        while time.monotonic() < deadline and _pid_alive(pid):
            time.sleep(0.1)
        if _pid_matches_schedule_runner(pid, schedule_id):
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGKILL)
            end_kill = time.monotonic() + 1.0
            while time.monotonic() < end_kill and _pid_alive(pid):
                time.sleep(0.05)

    after = load_schedule_state().get(schedule_id)
    if isinstance(after, dict) and after.get("status") in ("launching", "queued", "running"):
        record_run_finish(
            schedule_id, 130, 0.0, log_path,
            "Cancelled by user.",
            status_override="cancelled",
        )
    return (True, f"Stopped running schedule '{schedule_id}' (PID {pid}).")


# ---------------------------------------------------------------------------
# OS scheduler compilers & backends
# ---------------------------------------------------------------------------

def detect_scheduler_backend(override: str = "auto") -> str:
    pref = (override or "auto").strip().lower()
    if pref == "auto":
        pref = os.environ.get("HARNESS_SCHEDULER_BACKEND", "auto").strip().lower()
    if pref in ("systemd", "cron", "windows", "none"):
        return pref
    if os.name == "nt":
        return "windows" if shutil.which("schtasks") else "none"
    if shutil.which("systemctl"):
        try:
            res = subprocess.run(
                ["systemctl", "--user", "show-environment"],
                capture_output=True,
                text=True,
                timeout=5,
                env=_scheduler_child_env(),
            )
            if res.returncode == 0:
                return "systemd"
        except (OSError, subprocess.SubprocessError):
            pass
    if shutil.which("crontab"):
        return "cron"
    return "none"


def backend_label(backend: str) -> str:
    return {
        "systemd": "systemd --user timers",
        "cron": "crontab",
        "windows": "Windows Task Scheduler",
        "none": "None (manual / unavailable)",
    }.get(backend, backend)


def _systemd_unit_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else (Path.home() / ".config")
    return base / "systemd" / "user"


def _systemd_quote(arg: str) -> str:
    escaped = arg.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return f'"{escaped}"'


def _expand_cron_field(field: str, low: int, high: int) -> list[int]:
    """Expand validated ranges before mapping weekday 7 to Sunday."""
    values = set()
    for part in field.lower().split(","):
        base, _, step = part.partition("/")
        if base == "*":
            start, end = low, high
        else:
            bounds = [DOW_NAME_MAP[b] if b in DOW_NAME_MAP else int(b) for b in base.split("-")]
            start, end = bounds[0], bounds[-1]
        values.update(range(start, end + 1, int(step or 1)))
    return sorted(values)


def _cron_dow_to_systemd(field: str) -> str:
    days = sorted({d % 7 for d in _expand_cron_field(field, 0, 7)})
    if len(days) == 7:
        return ""
    labels = [CRON_DOW_TO_SYSTEMD[d] for d in days]
    if len(days) > 1 and days[0] > 0 and days[-1] - days[0] == len(days) - 1:
        return f"{labels[0]}..{labels[-1]}"
    return ",".join(labels)


def _cron_num_to_systemd(field: str, low: int, high: int) -> str:
    return "*" if field == "*" else ",".join(map(str, _expand_cron_field(field, low, high)))


def compile_systemd_timer_lines(spec: dict) -> list[str]:
    """Compile a validated schedule timing dict to systemd [Timer] directives."""
    spec = _validate_schedule_spec(spec)
    kind = spec["kind"]
    if kind == "daily":
        return [f"OnCalendar=*-*-* {spec['time']}:00"]
    if kind == "weekly":
        days = ",".join(DAY_TO_SYSTEMD[d] for d in spec["days"])
        return [f"OnCalendar={days} *-*-* {spec['time']}:00"]
    if kind == "once":
        return [f"OnCalendar={spec['date']} {spec['time']}:00"]
    if kind == "interval":
        mins = spec["every_minutes"]
        if mins == 60:
            return ["OnCalendar=hourly"]
        if mins < 60 and 60 % mins == 0:
            return [f"OnCalendar=*-*-* *:0/{mins}:00"]
        if mins == 1440:
            return ["OnCalendar=*-*-* 00:00:00"]
        if mins % 60 == 0 and 1440 % mins == 0:
            hours = mins // 60
            return [f"OnCalendar=*-*-* 0/{hours}:00:00"]
        return ["OnBootSec=1min", f"OnUnitActiveSec={mins}m"]
    if kind == "cron":
        minute, hour, dom, month, dow = parse_cron5(spec["cron"])
        sm = _cron_num_to_systemd(minute, 0, 59)
        sh = _cron_num_to_systemd(hour, 0, 23)
        sd = _cron_num_to_systemd(dom, 1, 31)
        smo = _cron_num_to_systemd(month, 1, 12)
        days = _cron_dow_to_systemd(dow)
        prefix = days + " " if days else ""
        if not dom.startswith("*") and not dow.startswith("*"):
            # Cron uses OR when neither day field starts with a wildcard.
            return [
                f"OnCalendar=*-{smo}-{sd} {sh}:{sm}:00",
                f"OnCalendar={prefix}*-{smo}-* {sh}:{sm}:00",
            ]
        return [f"OnCalendar={prefix}*-{smo}-{sd} {sh}:{sm}:00"]
    raise ValueError(f"Unsupported schedule kind: {kind}")


def compile_systemd_service(schedule: dict, python_exe: str, harness_cli_path: Path) -> str:
    clean = validate_schedule(schedule)
    desc = f"Harness scheduled task: {clean['name']} ({clean['id']})"
    exec_args = [python_exe, str(harness_cli_path), "schedule", "run", clean["id"]]
    exec_start = " ".join(_systemd_quote(a) for a in exec_args)
    return "\n".join([
        SYSTEMD_MARKER,
        "[Unit]",
        f"Description={desc}",
        "",
        "[Service]",
        "Type=oneshot",
        f"ExecStart={exec_start}",
        "Environment=PYTHONUNBUFFERED=1",
        "",
    ])


def compile_systemd_timer(schedule: dict) -> str:
    clean = validate_schedule(schedule)
    lines = [
        SYSTEMD_MARKER,
        "[Unit]",
        f"Description=Timer for Harness task: {clean['name']} ({clean['id']})",
        "",
        "[Timer]",
        *compile_systemd_timer_lines(clean["schedule"]),
        "Persistent=false",
        f"Unit=harness-schedule-{clean['id']}.service",
        "",
        "[Install]",
        "WantedBy=timers.target",
        "",
    ]
    return "\n".join(lines)


def _is_managed_unit(path: Path) -> bool:
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            return False
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        try:
            opened = os.fstat(fd)
            return (os.path.samestat(info, opened) and opened.st_nlink == 1
                    and SYSTEMD_MARKER.encode() in os.read(fd, 512).splitlines())
        finally:
            os.close(fd)
    except OSError:
        return False


def _check_unit_collision(path: Path) -> None:
    try:
        path.lstat()
    except FileNotFoundError:
        return
    if not _is_managed_unit(path):
        raise RuntimeError(f"Refusing to overwrite unmanaged or unsafe systemd unit: {path}")


def _sync_systemd(
    schedules: list[dict],
    python_exe: str,
    harness_cli_path: Path,
) -> dict:
    unit_dir = _systemd_unit_dir()
    unit_dir.mkdir(parents=True, exist_ok=True)
    child_env = _scheduler_child_env()
    enabled = [s for s in schedules if s["enabled"] and s.get("approved", True)]
    compiled: dict[str, tuple[str, str]] = {}
    synced: list[str] = []
    removed: list[str] = []
    warnings: list[str] = []

    for sched in enabled:
        sid = sched["id"]
        try:
            compiled[sid] = (
                compile_systemd_service(sched, python_exe, harness_cli_path),
                compile_systemd_timer(sched),
            )
        except ValueError as exc:
            warnings.append(f"compile {sid}: {exc}")

    target_ids = set(compiled)
    existing_managed: set[str] = set()
    for p in unit_dir.glob("harness-schedule-*.timer"):
        if _is_managed_unit(p):
            existing_managed.add(p.name[len("harness-schedule-") : -len(".timer")])
    for p in unit_dir.glob("harness-schedule-*.service"):
        if _is_managed_unit(p):
            existing_managed.add(p.name[len("harness-schedule-") : -len(".service")])

    # Preflight both halves of every pair before changing files or stopping timers.
    for sid in sorted(target_ids | existing_managed):
        for suffix in ("service", "timer"):
            _check_unit_collision(unit_dir / f"harness-schedule-{sid}.{suffix}")
    for sid, pair in compiled.items():
        for suffix, content in zip(("service", "timer"), pair):
            path = unit_dir / f"harness-schedule-{sid}.{suffix}"
            _check_unit_collision(path)
            _atomic_write(path, content, 0o644)

    stale_ids = sorted(existing_managed - target_ids)
    for sid in stale_ids:
        res = subprocess.run(
            ["systemctl", "--user", "disable", "--now", f"harness-schedule-{sid}.timer"],
            capture_output=True,
            text=True,
            timeout=15,
            env=child_env,
        )
        if res.returncode != 0 and res.stderr.strip():
            # Not loaded/enabled is harmless during removal
            if "not loaded" not in res.stderr.lower() and "no such file" not in res.stderr.lower():
                warnings.append(f"disable {sid}: {res.stderr.strip()}")
        subprocess.run(
            ["systemctl", "--user", "stop", f"harness-schedule-{sid}.timer", f"harness-schedule-{sid}.service"],
            capture_output=True,
            text=True,
            timeout=15,
            env=child_env,
        )
        for suffix in (".timer", ".service"):
            path = unit_dir / f"harness-schedule-{sid}{suffix}"
            if _is_managed_unit(path):
                with contextlib.suppress(OSError):
                    path.unlink()
        removed.append(sid)

    reload_res = subprocess.run(
        ["systemctl", "--user", "daemon-reload"],
        capture_output=True,
        text=True,
        timeout=15,
        env=child_env,
    )
    if reload_res.returncode != 0:
        raise RuntimeError(f"systemctl daemon-reload failed: {reload_res.stderr.strip()}")
    if stale_ids:
        subprocess.run(
            ["systemctl", "--user", "reset-failed"],
            capture_output=True,
            text=True,
            timeout=10,
            env=child_env,
        )

    rolled_back = False
    for sid in compiled:
        en_res = subprocess.run(
            ["systemctl", "--user", "enable", "--now", f"harness-schedule-{sid}.timer"],
            capture_output=True,
            text=True,
            timeout=15,
            env=child_env,
        )
        if en_res.returncode == 0:
            synced.append(sid)
        else:
            warnings.append(f"enable {sid}: {en_res.stderr.strip() or en_res.stdout.strip()}")
            # Roll back failed unit so no stale/partial timer remains on disk.
            subprocess.run(
                ["systemctl", "--user", "disable", "--now", f"harness-schedule-{sid}.timer"],
                capture_output=True,
                text=True,
                timeout=15,
                env=child_env,
            )
            for suffix in (".timer", ".service"):
                path = unit_dir / f"harness-schedule-{sid}{suffix}"
                if _is_managed_unit(path):
                    with contextlib.suppress(OSError):
                        path.unlink()
            rolled_back = True
    if rolled_back:
        subprocess.run(
            ["systemctl", "--user", "daemon-reload"],
            capture_output=True,
            text=True,
            timeout=15,
            env=child_env,
        )

    return {
        "backend": "systemd",
        "enabled": len(enabled),
        "synced": synced,
        "removed": removed,
        "warnings": warnings,
    }


def get_next_runs_systemd(ids: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    if not ids or not shutil.which("systemctl"):
        return out
    for sid in ids:
        if not VALID_ID_RE.match(sid):
            continue
        try:
            res = subprocess.run(
                [
                    "systemctl", "--user", "show",
                    f"harness-schedule-{sid}.timer",
                    "-p", "NextElapseUSecRealtime", "--value",
                ],
                capture_output=True,
                text=True,
                timeout=5,
                env=_scheduler_child_env(),
            )
            if res.returncode == 0 and res.stdout.strip():
                out[sid] = res.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            continue
    return out


def compile_cron5(spec: dict) -> str:
    """Compile a validated schedule timing dict to a 5-field crontab expression."""
    spec = _validate_schedule_spec(spec)
    kind = spec["kind"]
    if kind == "daily":
        hh, mm = spec["time"].split(":")
        return f"{int(mm)} {int(hh)} * * *"
    if kind == "weekly":
        hh, mm = spec["time"].split(":")
        dows = ",".join(DAY_TO_CRON[d] for d in spec["days"])
        return f"{int(mm)} {int(hh)} * * {dows}"
    if kind == "once":
        _year, month, day = spec["date"].split("-")
        hh, mm = spec["time"].split(":")
        return f"{int(mm)} {int(hh)} {int(day)} {int(month)} *"
    if kind == "interval":
        mins = spec["every_minutes"]
        if mins == 1:
            return "* * * * *"
        if mins < 60 and 60 % mins == 0:
            return f"*/{mins} * * * *"
        if mins == 60:
            return "0 * * * *"
        if mins == 1440:
            return "0 0 * * *"
        if mins % 60 == 0 and 1440 % mins == 0:
            return f"0 */{mins // 60} * * *"
        raise ValueError(
            f"Interval of {mins} minutes cannot be represented cleanly in crontab. "
            "Use a divisor of 60 (e.g. 5, 10, 15, 20, 30), a whole hour dividing 24, or systemd --user timers."
        )
    if kind == "cron":
        return " ".join(parse_cron5(spec["cron"]))
    raise ValueError(f"Unsupported schedule kind: {kind}")


def _update_crontab_block(existing: str, managed_lines: list[str]) -> str:
    lines = existing.splitlines()
    kept: list[str] = []
    inside = False
    markers = [line.strip() for line in lines if line.strip() in (CRON_BEGIN, CRON_END)]
    if markers and markers != [CRON_BEGIN, CRON_END]:
        raise RuntimeError("Unbalanced or duplicate Harness crontab markers. Leaving crontab unchanged.")
    for line in lines:
        stripped = line.strip()
        if stripped == CRON_BEGIN:
            inside = True
            continue
        if stripped == CRON_END:
            inside = False
            continue
        if not inside:
            kept.append(line)
    while kept and not kept[-1].strip():
        kept.pop()
    if managed_lines:
        if kept:
            kept.append("")
        kept.append(CRON_BEGIN)
        for line in managed_lines:
            if _has_control_chars(line):
                raise ValueError("Invalid control character in crontab command.")
            kept.append(line.replace("%", r"\%"))
        kept.append(CRON_END)
    return ("\n".join(kept) + "\n") if kept else ""


def _sync_crontab(
    schedules: list[dict],
    python_exe: str,
    harness_cli_path: Path,
) -> dict:
    child_env = _scheduler_child_env()
    enabled = [s for s in schedules if s["enabled"] and s.get("approved", True)]
    warnings: list[str] = []
    managed_lines: list[str] = []
    synced: list[str] = []
    for sched in enabled:
        sid = sched["id"]
        try:
            expr = compile_cron5(sched["schedule"])
        except ValueError as exc:
            warnings.append(f"compile {sid}: {exc}")
            continue
        # harness_cli.py writes its own safe private redacted log per run; avoid predictable cron.log appends.
        cmd = (
            f"{shlex.quote(python_exe)} {shlex.quote(str(harness_cli_path))} "
            f"schedule run {shlex.quote(sid)} "
            f">/dev/null 2>&1"
        )
        managed_lines.append(f"{expr} {cmd}")
        synced.append(sid)

    cur = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=10, env=child_env)
    if cur.returncode == 0:
        existing = cur.stdout
    elif "no crontab" in (cur.stderr or "").lower() or "no crontab" in (cur.stdout or "").lower():
        existing = ""
    else:
        raise RuntimeError(f"Failed to read crontab: {cur.stderr.strip() or cur.stdout.strip()}")

    updated = _update_crontab_block(existing, managed_lines)
    if not updated and not existing.strip():
        return {"backend": "cron", "enabled": len(enabled), "synced": [], "removed": [], "warnings": warnings}
    proc = subprocess.run(["crontab", "-"], input=updated, capture_output=True, text=True, timeout=10, env=child_env)
    if proc.returncode != 0:
        raise RuntimeError(f"Failed to update crontab: {proc.stderr.strip() or proc.stdout.strip()}")
    return {"backend": "cron", "enabled": len(enabled), "synced": synced, "removed": [], "warnings": warnings}


def _win_build_cron_trigger(expr: str) -> ET.Element:
    minute, hour, dom, month, dow = parse_cron5(expr)
    today = datetime.now().strftime("%Y-%m-%d")
    if minute.startswith("*/") and hour == dom == month == dow == "*":
        step = int(minute[2:])
        if 60 % step:
            raise ValueError("Cron minutes must divide the hour on Windows.")
        trig = ET.Element("TimeTrigger")
        ET.SubElement(trig, "StartBoundary").text = f"{today}T00:00:00"
        rep = ET.SubElement(trig, "Repetition")
        ET.SubElement(rep, "Interval").text = f"PT{step}M"
        ET.SubElement(rep, "StopAtDurationEnd").text = "false"
        ET.SubElement(trig, "Enabled").text = "true"
        return trig
    if minute.isdigit() and hour.startswith("*/") and dom == month == dow == "*":
        step = int(hour[2:])
        if 24 % step:
            raise ValueError("Cron hours must divide the day on Windows.")
        trig = ET.Element("TimeTrigger")
        ET.SubElement(trig, "StartBoundary").text = f"{today}T00:{int(minute):02d}:00"
        rep = ET.SubElement(trig, "Repetition")
        ET.SubElement(rep, "Interval").text = f"PT{step}H"
        ET.SubElement(rep, "StopAtDurationEnd").text = "false"
        ET.SubElement(trig, "Enabled").text = "true"
        return trig
    if minute.isdigit() and hour.isdigit() and dom == month == "*" and dow == "*":
        trig = ET.Element("CalendarTrigger")
        ET.SubElement(trig, "StartBoundary").text = f"{today}T{int(hour):02d}:{int(minute):02d}:00"
        ET.SubElement(trig, "Enabled").text = "true"
        by_day = ET.SubElement(trig, "ScheduleByDay")
        ET.SubElement(by_day, "DaysInterval").text = "1"
        return trig
    if minute.isdigit() and hour.isdigit() and dom == month == "*" and dow != "*":
        days = _expand_cron_dow_names(dow)
        trig = ET.Element("CalendarTrigger")
        ET.SubElement(trig, "StartBoundary").text = f"{today}T{int(hour):02d}:{int(minute):02d}:00"
        ET.SubElement(trig, "Enabled").text = "true"
        by_week = ET.SubElement(trig, "ScheduleByWeek")
        ET.SubElement(by_week, "WeeksInterval").text = "1"
        dow_el = ET.SubElement(by_week, "DaysOfWeek")
        for d in days:
            ET.SubElement(dow_el, DAY_TO_WIN_XML[d])
        return trig
    raise ValueError(
        f"Cron expression '{expr}' is too complex for Windows Task Scheduler. "
        "Use daily, weekly, interval, once, or simple cron (e.g. '30 8 * * *', '0 9 * * 1-5', '*/15 * * * *')."
    )


def _expand_cron_dow_names(field: str) -> list[str]:
    days = {CRON_DOW_TO_SYSTEMD[d].lower() for d in _expand_cron_field(field, 0, 7)}
    return [day for day in VALID_DAYS if day in days]


def _win_quote_arg(value: str) -> str:
    return '"' + value.replace('"', '\\"') + '"'


def compile_windows_task_xml(schedule: dict, python_exe: str, harness_cli_path: Path) -> str:
    """Compile a validated schedule into Windows Task Scheduler 1.2 XML (UTF-16 declared)."""
    clean = validate_schedule(schedule)
    spec = clean["schedule"]
    ns = "http://schemas.microsoft.com/windows/2004/02/mit/task"
    root = ET.Element("Task", {"version": "1.2", "xmlns": ns})

    reg = ET.SubElement(root, "RegistrationInfo")
    ET.SubElement(reg, "Description").text = f"Harness scheduled task: {clean['name']} ({clean['id']})"

    triggers = ET.SubElement(root, "Triggers")
    kind = spec["kind"]
    today = datetime.now().strftime("%Y-%m-%d")
    if kind == "daily":
        trig = ET.SubElement(triggers, "CalendarTrigger")
        ET.SubElement(trig, "StartBoundary").text = f"{today}T{spec['time']}:00"
        ET.SubElement(trig, "Enabled").text = "true"
        by_day = ET.SubElement(trig, "ScheduleByDay")
        ET.SubElement(by_day, "DaysInterval").text = "1"
    elif kind == "weekly":
        trig = ET.SubElement(triggers, "CalendarTrigger")
        ET.SubElement(trig, "StartBoundary").text = f"{today}T{spec['time']}:00"
        ET.SubElement(trig, "Enabled").text = "true"
        by_week = ET.SubElement(trig, "ScheduleByWeek")
        ET.SubElement(by_week, "WeeksInterval").text = "1"
        dow_el = ET.SubElement(by_week, "DaysOfWeek")
        for d in spec["days"]:
            ET.SubElement(dow_el, DAY_TO_WIN_XML[d])
    elif kind == "once":
        trig = ET.SubElement(triggers, "TimeTrigger")
        ET.SubElement(trig, "StartBoundary").text = f"{spec['date']}T{spec['time']}:00"
        ET.SubElement(trig, "Enabled").text = "true"
    elif kind == "interval":
        trig = ET.SubElement(triggers, "TimeTrigger")
        ET.SubElement(trig, "StartBoundary").text = f"{today}T00:00:00"
        rep = ET.SubElement(trig, "Repetition")
        ET.SubElement(rep, "Interval").text = f"PT{spec['every_minutes']}M"
        ET.SubElement(rep, "StopAtDurationEnd").text = "false"
        ET.SubElement(trig, "Enabled").text = "true"
    elif kind == "cron":
        triggers.append(_win_build_cron_trigger(spec["cron"]))

    settings = ET.SubElement(root, "Settings")
    ET.SubElement(settings, "MultipleInstancesPolicy").text = "IgnoreNew"
    ET.SubElement(settings, "DisallowStartIfOnBatteries").text = "false"
    ET.SubElement(settings, "StopIfGoingOnBatteries").text = "false"
    ET.SubElement(settings, "StartWhenAvailable").text = "false"
    show_window = clean.get("run_when") == "background" and clean.get("window_mode") in VISIBLE_WINDOW_MODES
    ET.SubElement(settings, "Hidden").text = "false" if show_window else "true"
    ET.SubElement(settings, "Enabled").text = "true"

    actions = ET.SubElement(root, "Actions", {"Context": "Author"})
    exec_el = ET.SubElement(actions, "Exec")
    ET.SubElement(exec_el, "Command").text = python_exe
    ET.SubElement(exec_el, "Arguments").text = (
        f"{_win_quote_arg(str(harness_cli_path))} schedule run {clean['id']}"
    )

    body = ET.tostring(root, encoding="unicode")
    return '<?xml version="1.0" encoding="UTF-16"?>\n' + body + "\n"


def _sync_windows(
    schedules: list[dict],
    python_exe: str,
    harness_cli_path: Path,
) -> dict:
    child_env = _scheduler_child_env()
    enabled = [s for s in schedules if s["enabled"] and s.get("approved", True)]
    synced: list[str] = []
    removed: list[str] = []
    warnings: list[str] = []

    existing_ids: set[str] = set()
    q_res = subprocess.run(
        ["schtasks", "/Query", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        timeout=15,
        env=child_env,
    )
    if q_res.returncode == 0:
        for row in csv.reader(io.StringIO(q_res.stdout)):
            if not row:
                continue
            task_name = row[0].strip()
            if task_name.startswith(WIN_TASK_FOLDER):
                sid = task_name[len(WIN_TASK_FOLDER):]
                if VALID_ID_RE.match(sid):
                    existing_ids.add(sid)

    def owned(sid: str) -> bool:
        """Only tasks that run this scheduler's own command may be overwritten or deleted."""
        res = subprocess.run(
            ["schtasks", "/Query", "/TN", f"{WIN_TASK_FOLDER}{sid}", "/XML"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=15,
            env=child_env,
        )
        return (res.returncode == 0 and "harness_cli.py" in res.stdout
                and re.search(rf"schedule run {re.escape(sid)}\s*</Arguments>", res.stdout) is not None)

    for sched in enabled:
        sid = sched["id"]
        if sid in existing_ids and not owned(sid):
            warnings.append(f"create {sid}: a task not created by Harness already uses this name; left unchanged")
            continue
        try:
            xml_text = compile_windows_task_xml(sched, python_exe, harness_cli_path)
        except ValueError as exc:
            warnings.append(f"compile {sid}: {exc}")
            continue
        fd, tmp_name = tempfile.mkstemp(prefix=f"harness-{sid}-", suffix=".xml")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-16") as fh:
                fh.write(xml_text)
            res = subprocess.run(
                ["schtasks", "/Create", "/TN", f"{WIN_TASK_FOLDER}{sid}", "/XML", str(tmp_path), "/F"],
                capture_output=True,
                text=True,
                timeout=15,
                env=child_env,
            )
            if res.returncode == 0:
                synced.append(sid)
            else:
                warnings.append(f"create {sid}: {res.stderr.strip() or res.stdout.strip()}")
        finally:
            with contextlib.suppress(OSError):
                tmp_path.unlink()

    synced_set = set(synced)
    for sid in sorted(existing_ids - synced_set):
        if not owned(sid):
            continue
        res = subprocess.run(
            ["schtasks", "/Delete", "/TN", f"{WIN_TASK_FOLDER}{sid}", "/F"],
            capture_output=True,
            text=True,
            timeout=15,
            env=child_env,
        )
        if res.returncode == 0:
            removed.append(sid)
        else:
            warnings.append(f"delete {sid}: {res.stderr.strip() or res.stdout.strip()}")

    return {
        "backend": "windows",
        "enabled": len(enabled),
        "synced": synced,
        "removed": removed,
        "warnings": warnings,
    }


def sync_os_scheduler(
    schedules: Optional[list[dict]] = None,
    *,
    harness_cli_path: Optional[Path] = None,
    python_exe: Optional[str] = None,
    backend: str = "auto",
    scheduler_enabled: Optional[bool] = None,
) -> dict:
    """Sync enabled, owner-approved Harness schedules to the detected OS scheduler."""
    with _file_lock(SCHEDULES_FILE):
        chosen = detect_scheduler_backend(backend)
        if schedules is None:
            master_from_store, all_scheds = _read_store_unlocked()
            expired = [s for s in all_scheds if s["enabled"] and is_once_expired(s["schedule"])]
            if expired:
                for item in expired:
                    item.update(enabled=False, updated_at=_utc_now_iso(), revision=item["revision"] + 1)
                _write_store_unlocked(master_from_store, all_scheds)
        else:
            master_from_store = None
            all_scheds = [validate_schedule(s) for s in schedules]
        if scheduler_enabled is None:
            master_on = is_scheduler_enabled() if master_from_store is None else master_from_store
        else:
            master_on = _boolean(scheduler_enabled, "scheduler_enabled")
        runnable = [s for s in all_scheds if _needs_os_timer(s)]
        saved_enabled = len(runnable)
        if chosen == "none":
            return {
                "backend": "none",
                "scheduler_enabled": master_on,
                "saved_enabled": saved_enabled,
                "enabled": saved_enabled if master_on else 0,
                "synced": [],
                "removed": [],
                "warnings": ["No OS scheduler backend detected; schedules are saved in schedules.json only."],
            }
        py_exe = python_exe or sys.executable
        cli_path = (harness_cli_path or (Path(__file__).resolve().parent / "harness_cli.py")).resolve()
        effective_scheds = runnable if master_on else []
        if chosen == "systemd":
            res = _sync_systemd(effective_scheds, py_exe, cli_path)
        elif chosen == "cron":
            res = _sync_crontab(effective_scheds, py_exe, cli_path)
        elif chosen == "windows":
            res = _sync_windows(effective_scheds, py_exe, cli_path)
        else:
            raise ValueError(f"Unsupported backend: {chosen}")
        res["scheduler_enabled"] = master_on
        res["saved_enabled"] = saved_enabled
        return res


def preview_os_trigger(spec: dict, backend: str = "auto") -> str:
    """Return a short preview of the OS trigger string for GUI/CLI display."""
    if spec.get("kind") == "infinite":
        if spec.get("stop_when_done"):
            return "Manual start (return to chat when complete — no OS timer)"
        return "Manual start (continuous until Stop Run — no OS timer)"
    chosen = detect_scheduler_backend(backend)
    try:
        if chosen == "systemd":
            return "; ".join(compile_systemd_timer_lines(spec))
        if chosen == "cron":
            return compile_cron5(spec)
        if chosen == "windows":
            clean_dummy = {
                "id": "preview",
                "name": "Preview",
                "enabled": True,
                "schedule": spec,
                "project": str(Path.cwd()),
                "prompt": "preview",
            }
            compile_windows_task_xml(clean_dummy, sys.executable, Path(__file__).resolve().parent / "harness_cli.py")
            return f"Task Scheduler: {describe_schedule(spec)}"
        return describe_schedule(spec)
    except ValueError as exc:
        return f"Warning: {exc}"


def is_once_expired(spec: dict, now: Optional[datetime] = None) -> bool:
    # Allow the whole trigger minute for scheduler dispatch.
    if spec.get("kind") != "once":
        return False
    return f"{spec['date']} {spec['time']}" < (now or datetime.now()).strftime("%Y-%m-%d %H:%M")


def is_once_due_today(spec: dict, now: Optional[datetime] = None) -> bool:
    """Return True if a 'once' schedule matches today's calendar year/month/day."""
    if spec.get("kind") != "once":
        return True
    cur = now or datetime.now()
    return spec.get("date") == cur.strftime("%Y-%m-%d")


# ---------------------------------------------------------------------------
# Shared CLI (used by both `harness schedule` and `harness-schedule`)
# ---------------------------------------------------------------------------

def _parse_timing_from_args(args: argparse.Namespace, existing: Optional[dict] = None) -> Optional[dict]:
    picks = [
        ("daily", args.daily),
        ("weekly", args.weekly),
        ("interval", args.every),
        ("once", args.once),
        ("cron", args.cron),
        ("infinite", True if getattr(args, "infinite", False) else None),
    ]
    chosen = [(k, v) for k, v in picks if v is not None]
    if len(chosen) > 1:
        raise ValueError("Specify only one of --daily, --weekly, --every, --once, --cron, or --infinite.")
    pause = getattr(args, "cycle_pause", None)
    stop = getattr(args, "stop_when_done", None)
    if not chosen and pause is None and stop is None:
        return None
    kind, raw = chosen[0] if chosen else ((existing or {}).get("kind"), None)
    if kind != "infinite" and (pause is not None or stop is not None):
        raise ValueError("--cycle-pause and --stop-when-done apply only to Infinite Mode.")
    if kind == "daily":
        return {"kind": "daily", "time": _parse_time_hhmm(raw)}
    if kind == "weekly":
        if "@" not in raw:
            raise ValueError("Use DAYS@HH:MM for --weekly (e.g. mon-fri@09:00 or mon,wed,fri@08:30).")
        days_part, time_part = raw.split("@", 1)
        return {"kind": "weekly", "days": parse_days_spec(days_part), "time": _parse_time_hhmm(time_part)}
    if kind == "interval":
        return {"kind": "interval", "every_minutes": int(raw)}
    if kind == "once":
        if "@" not in raw:
            raise ValueError("Use YYYY-MM-DD@HH:MM for --once (e.g. 2026-12-31@14:00).")
        date_part, time_part = raw.split("@", 1)
        return {"kind": "once", "date": _parse_date_iso(date_part), "time": _parse_time_hhmm(time_part)}
    if kind == "cron":
        return {"kind": "cron", "cron": " ".join(parse_cron5(raw))}
    if kind == "infinite":
        prior = existing or {}
        return {
            "kind": "infinite",
            "cycle_pause_seconds": prior.get("cycle_pause_seconds", DEFAULT_CYCLE_PAUSE_SECONDS) if pause is None else pause,
            "stop_when_done": prior.get("stop_when_done", False) if stop is None else stop,
        }
    return None


def _add_common_flags(p: argparse.ArgumentParser, *, is_edit: bool = False) -> None:
    if not is_edit:
        p.add_argument("--id", dest="schedule_id", default=None, help="Schedule id (auto-generated from name if omitted)")
    p.add_argument("--name", default=None, help="Human-readable schedule name")
    p.add_argument("--daily", default=None, metavar="HH:MM", help="Run daily at HH:MM (24h)")
    p.add_argument("--weekly", default=None, metavar="DAYS@HH:MM", help="Run weekly (e.g. mon-fri@09:00)")
    p.add_argument("--every", default=None, type=int, metavar="MINUTES", help="Run every N minutes (1-1440)")
    p.add_argument("--once", default=None, metavar="YYYY-MM-DD@HH:MM", help="Run once on date at HH:MM")
    p.add_argument("--cron", default=None, metavar="EXPR", help="5-field cron expression")
    p.add_argument(
        "--infinite",
        action="store_true",
        default=False,
        help="Experimental: run repeated cycles until stopped or complete (owner-only)",
    )
    p.add_argument(
        "--stop-when-done",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="End Infinite Mode and return to chat when the agent reports the project complete",
    )
    p.add_argument(
        "--cycle-pause",
        dest="cycle_pause",
        type=int,
        default=None,
        metavar="SECONDS",
        help=f"Seconds between Infinite Mode cycles ({MIN_CYCLE_PAUSE_SECONDS}-{MAX_CYCLE_PAUSE_SECONDS}, default {DEFAULT_CYCLE_PAUSE_SECONDS})",
    )
    p.add_argument("--prompt", default=None, help="Task prompt sent to the agent")
    p.add_argument("--prompt-file", default=None, help="Read task prompt from file")
    p.add_argument("--dir", "--project", dest="project", default=None, help="Target project directory")
    p.add_argument("--stack", default=None, help="Agent stack id (default: solo)")
    p.add_argument("--mode", choices=VALID_MODES, default=None, help="Run mode: local, api, or cloud")
    p.add_argument("--exec-mode", dest="exec_mode", choices=VALID_EXEC_MODES, default=None, help="focused or parallel")
    p.add_argument(
        "--run-when",
        dest="run_when",
        choices=VALID_RUN_WHEN,
        default=None,
        help="background (anytime) or session_only (only while a Harness session is open)",
    )
    p.add_argument(
        "--window",
        dest="window_mode",
        choices=VALID_WINDOW_MODES,
        default=None,
        help="Background window: open (OpenCode UI), terminal (text), minimized, or hidden (default)",
    )
    p.add_argument("--local-model", dest="local_model", default=None, help="Local model id override")
    p.add_argument("--api-profile", dest="api_profile", default=None, help="Saved API profile id/name override")
    p.add_argument("--timeout", type=int, default=None, metavar="MINUTES", help="Wall-clock timeout (1-240)")
    p.add_argument("--max-steps", dest="max_steps", type=int, default=None, metavar="N", help="Max agent steps (1-100)")
    if is_edit:
        p.add_argument("--enable", action="store_true", help="Enable this schedule")
        p.add_argument("--disable", action="store_true", help="Disable this schedule")
    else:
        p.add_argument("--disabled", action="store_true", help="Create schedule in disabled state")


def _read_prompt_arg(args: argparse.Namespace, *, scope: Optional[Path] = None) -> Optional[str]:
    if args.prompt is not None and args.prompt_file is not None:
        raise ValueError("Pass either --prompt or --prompt-file, not both.")
    if args.prompt_file is not None:
        p = Path(args.prompt_file).expanduser()
        if p.is_symlink():
            raise ValueError(f"Refusing symlinked prompt file: {p}")
        resolved = p.resolve()
        if _is_protected_prompt_path(p) or _is_protected_prompt_path(resolved):
            raise ValueError(f"Refusing to read prompt from protected secret file: {p}")
        if scope is not None and not resolved.is_relative_to(scope):
            raise ValueError("Agent prompt files must be inside the current project.")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(resolved, flags | getattr(os, "O_BINARY", 0))
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                raise ValueError(f"Prompt file must be regular and not hard-linked: {p}")
            if st.st_size > MAX_PROMPT_FILE_BYTES:
                raise ValueError(f"Prompt file exceeds maximum allowed size: {p}")
            if resolved.resolve() != resolved or not os.path.samestat(st, resolved.lstat()):
                raise ValueError("Prompt file changed while opening it.")
            data = bytearray()
            while len(data) <= MAX_PROMPT_FILE_BYTES:
                block = os.read(fd, MAX_PROMPT_FILE_BYTES + 1 - len(data))
                if not block:
                    break
                data.extend(block)
            if len(data) > MAX_PROMPT_FILE_BYTES:
                raise ValueError(f"Prompt file exceeds maximum allowed size: {p}")
            text = data.decode("utf-8")
        finally:
            os.close(fd)
        if redact_output(text) != text:
            raise ValueError(
                "Prompt file appears to contain secret/credential material; remove secrets before scheduling."
            )
        return text
    return args.prompt


def _print_sync_result(res: dict) -> None:
    label = backend_label(res["backend"])
    if not res.get("scheduler_enabled", True):
        saved = res.get("saved_enabled", 0)
        print(
            f"OS scheduler ({label}): PAUSED — saved schedules preserved ({saved} enabled when resumed), "
            f"{len(res['removed'])} removed from OS."
        )
    else:
        print(
            f"OS scheduler ({label}): {res['enabled']} enabled, "
            f"{len(res['synced'])} synced, {len(res['removed'])} removed."
        )
    for warn in res.get("warnings") or []:
        print(f"  [WARNING] {warn}", file=sys.stderr)


def _public_run_state(state: dict) -> dict:
    # Old summaries may predate the current redaction rules.
    public = {k: v for k, v in state.items() if k not in ("launch_token", "chat_session")}
    if public.get("last_summary"):
        public["last_summary"] = redact_output(str(public["last_summary"]))
    return public


def _format_schedule_table(schedules: list[dict], state: dict, next_runs: dict[str, str]) -> str:
    if not schedules:
        return "No scheduled tasks configured."
    lines = [
        f"{'ID':<22} {'ON':<4} {'WHEN':<28} {'MODE':<12} {'LAST RUN':<12} NAME",
        "-" * 92,
    ]
    for s in schedules:
        if not s.get("approved", True):
            on = "PEND"
        else:
            on = "yes" if s["enabled"] else "no"
        when = describe_schedule(s["schedule"])
        if s.get("run_when") == "session_only":
            when += " [session]"
        elif s.get("window_mode") == "open":
            when += " [OpenCode UI]"
        elif s.get("window_mode") == "terminal":
            when += " [terminal]"
        elif s.get("window_mode") == "minimized":
            when += " [min]"
        mode = f"{s['stack']}/{s['mode']}"
        last = (state.get(s["id"]) or {}).get("status", "-")
        lines.append(f"{s['id']:<22} {on:<4} {when:<28} {mode:<12} {last:<12} {s['name']}")
        if s["id"] in next_runs:
            lines.append(f"  next: {next_runs[s['id']]}")
    return "\n".join(lines)


def run_schedule_cli(
    argv: list[str],
    *,
    allow_run: bool = True,
    agent_mode: bool = False,
    run_handler: Optional[Callable[..., int]] = None,
    sync_cli_path: Optional[Path] = None,
    allowed_stacks: Optional[set[str]] = None,
    default_project: Optional[str] = None,
    trust_checker: Optional[Callable[[Path], bool]] = None,
) -> int:
    """Shared CLI entrypoint for `harness schedule` and `harness-schedule`."""
    parser = argparse.ArgumentParser(
        prog="harness schedule" if allow_run else "harness-schedule",
        description="Manage OS-scheduled Harness agent tasks.",
        allow_abbrev=False,
    )
    sub = parser.add_subparsers(dest="action")

    p_list = sub.add_parser("list", help="List scheduled tasks")
    p_list.add_argument("--json", action="store_true", help="Output JSON")

    p_show = sub.add_parser("show", help="Show a scheduled task")
    p_show.add_argument("id", help="Schedule id")
    p_show.add_argument("--json", action="store_true", help="Output JSON")

    p_add = sub.add_parser("add", help="Add a new scheduled task")
    _add_common_flags(p_add, is_edit=False)

    p_edit = sub.add_parser("edit", help="Edit an existing scheduled task")
    p_edit.add_argument("id", help="Schedule id")
    _add_common_flags(p_edit, is_edit=True)

    p_en = sub.add_parser("enable", help="Enable a scheduled task")
    p_en.add_argument("id", help="Schedule id")

    p_dis = sub.add_parser("disable", help="Disable a scheduled task")
    p_dis.add_argument("id", help="Schedule id")

    p_del = sub.add_parser("delete", help="Delete a scheduled task")
    p_del.add_argument("id", help="Schedule id")
    p_del.add_argument("-y", "--yes", action="store_true", help="Skip confirmation prompt")

    p_logs = sub.add_parser("logs", help="Show redacted log from the latest run")
    p_logs.add_argument("id", help="Schedule id")
    p_logs.add_argument("--lines", type=int, default=120, help="Number of tail lines (default 120)")

    sub.add_parser("sync", help="Re-sync all enabled schedules to the OS scheduler")
    sub.add_parser("pause", help="Turn off all OS timers without deleting saved schedules")
    sub.add_parser("resume", help="Re-enable OS timers for saved enabled schedules")

    if allow_run and not agent_mode:
        p_chat = sub.add_parser("chat", help="Open normal chat with a saved project or its final session")
        p_chat.add_argument("id", help="Schedule id")
        chat_mode = p_chat.add_mutually_exclusive_group()
        chat_mode.add_argument("--project", action="store_true", help="Open a fresh interactive chat with saved schedule context")
        chat_mode.add_argument("--report", action="store_true", help="Start chat with a project status report")
        p_history = sub.add_parser("history", help="Show the schedule's saved work history")
        p_history.add_argument("id", help="Schedule id")
        p_app = sub.add_parser("approve", help="Approve and enable a pending agent-created schedule")
        p_app.add_argument("id", help="Schedule id")
        p_app.add_argument("-y", "--yes", action="store_true", help="Skip confirmation prompt")
        p_app.add_argument("--no-enable", dest="no_enable", action="store_true", help="Approve without enabling yet")

    if allow_run and not agent_mode:
        p_run = sub.add_parser("run", help="Execute a scheduled task now")
        p_run.add_argument("id", help="Schedule id")
        p_run.add_argument("--dry-run", action="store_true", help="Print plan without executing")
        p_run.add_argument("--force", action="store_true", help="Run even if set to session_only with no active session")
        p_run.add_argument("--in-window", dest="in_window", action="store_true", help=argparse.SUPPRESS)
        p_run.add_argument("--launch-token", default="", help=argparse.SUPPRESS)

        p_stop = sub.add_parser("stop", aliases=["cancel"], help="Stop a currently running scheduled task")
        p_stop.add_argument("id", help="Schedule id")

    if not argv:
        argv = ["list"]

    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 1

    action = args.action
    if action in ("run", "stop", "cancel") and not allow_run:
        print(f"ERROR: '{action}' is not permitted via harness-schedule.", file=sys.stderr)
        return 1

    scope = Path(default_project or os.getcwd()).resolve() if agent_mode else None

    def check_project(project: str) -> None:
        target = Path(project).expanduser().resolve()
        if agent_mode:
            from harness_cli import is_project_trusted

            if target != scope or not target.is_dir():
                raise ValueError("Agents may schedule only the current project.")
            if not is_project_trusted(target) or (trust_checker and not trust_checker(target)):
                raise ValueError("Project is not trusted for scheduling.")
        elif trust_checker and target.is_dir() and not trust_checker(target):
            print("WARNING: Project is not yet trusted; unattended runs will fail until approved.", file=sys.stderr)

    try:
        if agent_mode:
            if action in ("enable", "disable", "pause", "resume", "sync", "stop", "cancel"):
                raise ValueError(f"'{action}' is owner-only. Agent proposals remain pending owner approval.")
            if allowed_stacks is None:
                allowed_stacks = {"team", "dual"}
        if action == "list":
            master_on, schedules = _read_store_unlocked()
            state = load_schedule_state()
            backend = detect_scheduler_backend()
            next_runs = (
                get_next_runs_systemd([s["id"] for s in schedules if s["enabled"] and s.get("approved", True)])
                if master_on and backend == "systemd"
                else {}
            )
            if args.json:
                safe_schedules = [{**s, "prompt": "[REDACTED]"} for s in schedules]
                print(
                    json.dumps(
                        {
                            "backend": backend,
                            "scheduler_enabled": master_on,
                            "schedules": safe_schedules,
                            "state": {sid: _public_run_state(st) for sid, st in state.items() if isinstance(st, dict)},
                            "next_runs": next_runs,
                        },
                        indent=2,
                    )
                )
            else:
                suffix = "" if master_on else " (PAUSED — saved schedules preserved)"
                print(f"OS scheduler backend: {backend_label(backend)}{suffix}")
                print(_format_schedule_table(schedules, state, next_runs))
            return 0

        if action == "show":
            sched = get_schedule(args.id)
            if sched is None:
                print(f"ERROR: Schedule '{args.id}' not found.", file=sys.stderr)
                return 1
            state = _public_run_state(load_schedule_state().get(args.id, {}))
            safe_sched = {**sched, "prompt": "[REDACTED]"}
            if args.json:
                print(json.dumps({"schedule": safe_sched, "state": state}, indent=2))
            else:
                print(f"ID:       {sched['id']}")
                print(f"Name:     {sched['name']}")
                print(f"Approved: {'yes' if sched.get('approved', True) else 'NO (pending owner approval)'}")
                print(f"Enabled:  {'yes' if sched['enabled'] else 'no'}")
                print(f"Created:  {sched.get('created_by', 'owner')}")
                print(f"When:     {describe_schedule(sched['schedule'])}")
                print(f"Project:  {sched['project']}")
                print(f"Stack:    {sched['stack']} ({sched['exec_mode']})")
                for name, choice in sched.get("agents", {}).items():
                    print(f"  {name}: {choice['route']} {choice.get('model', '')}".rstrip())
                print(f"Mode:     {sched['mode']}")
                run_when = sched.get("run_when", DEFAULT_RUN_WHEN)
                print(f"Run when: {run_when}")
                if run_when == "background":
                    print(f"Window:   {sched.get('window_mode', DEFAULT_WINDOW_MODE)}")
                if sched.get("local_model"):
                    print(f"Local:    {sched['local_model']}")
                if sched.get("api_profile"):
                    print(f"API:      {sched['api_profile']}")
                print(f"Limits:   timeout={sched['timeout_minutes']}m, max_steps={sched['max_steps']}")
                if state:
                    print(f"Last run: {state.get('status', '-')} ({state.get('last_finished_at') or state.get('last_started_at') or '-'})")
                print(f"\nPrompt:\n{safe_sched['prompt']}")
            return 0

        if action == "add":
            timing = _parse_timing_from_args(args)
            if timing is None:
                raise ValueError("Specify a schedule timing: --daily, --weekly, --every, --once, --cron, or --infinite.")
            if agent_mode and timing["kind"] == "infinite":
                raise ValueError("Infinite Mode is experimental and owner-only; agents cannot create infinite schedules.")
            project = str(Path(args.project or default_project or os.getcwd()).expanduser().resolve())
            check_project(project)
            prompt = _read_prompt_arg(args, scope=scope)
            if not prompt:
                raise ValueError("Specify a task prompt with --prompt or --prompt-file.")
            name = (args.name or "").strip()
            if not name:
                raise ValueError("Specify a schedule name with --name.")
            entry = {
                "id": args.schedule_id or "",
                "name": name,
                "enabled": False if agent_mode else (not args.disabled),
                "approved": not agent_mode,
                "created_by": "agent" if agent_mode else "owner",
                "schedule": timing,
                "project": project,
                "prompt": prompt,
                "stack": (
                    args.stack
                    if args.stack is not None
                    else (
                        "team"
                        if (agent_mode and allowed_stacks and DEFAULT_STACK not in allowed_stacks and "team" in allowed_stacks)
                        else (
                            sorted(allowed_stacks)[0]
                            if (agent_mode and allowed_stacks and DEFAULT_STACK not in allowed_stacks)
                            else DEFAULT_STACK
                        )
                    )
                ),
                "mode": args.mode or DEFAULT_MODE,
                "exec_mode": args.exec_mode or DEFAULT_EXEC_MODE,
                "run_when": args.run_when or DEFAULT_RUN_WHEN,
                "window_mode": args.window_mode or DEFAULT_WINDOW_MODE,
                "local_model": args.local_model or "",
                "api_profile": args.api_profile or "",
                "timeout_minutes": args.timeout if args.timeout is not None else DEFAULT_TIMEOUT_MINUTES,
                "max_steps": args.max_steps if args.max_steps is not None else DEFAULT_MAX_STEPS,
            }
            if agent_mode:
                saved = upsert_schedule(entry, allowed_stacks=allowed_stacks)
                print(
                    f"Created schedule '{saved['id']}' ({describe_schedule(saved['schedule'])}) "
                    "as PENDING OWNER APPROVAL (disabled; not synced to OS scheduler)."
                )
                print(f"Owner must run 'harness schedule approve {saved['id']}' or approve it in the Schedules tab.")
            else:
                saved, sync_res = save_and_sync(entry, harness_cli_path=sync_cli_path, allowed_stacks=allowed_stacks)
                print(f"Created schedule '{saved['id']}' ({describe_schedule(saved['schedule'])}).")
                _print_sync_result(sync_res)
            return 0

        if action == "edit":
            existing = get_schedule(args.id)
            if existing is None:
                print(f"ERROR: Schedule '{args.id}' not found.", file=sys.stderr)
                return 1
            if agent_mode:
                if existing["created_by"] != "agent" or existing["approved"]:
                    raise ValueError("Only the owner may edit an approved or owner-created schedule.")
                check_project(existing["project"])
                if args.enable:
                    raise ValueError("Only the owner may enable a schedule.")
            if args.enable and args.disable:
                raise ValueError("Cannot pass both --enable and --disable.")
            updated = dict(existing)
            timing = _parse_timing_from_args(args, existing["schedule"])
            if agent_mode and timing is not None and timing["kind"] == "infinite":
                raise ValueError("Infinite Mode is experimental and owner-only; agents cannot enable infinite schedules.")
            if timing is not None:
                updated["schedule"] = timing
            if args.name is not None:
                updated["name"] = args.name
            prompt = _read_prompt_arg(args, scope=scope)
            if prompt is not None:
                updated["prompt"] = prompt
            if args.project is not None:
                updated["project"] = str(Path(args.project).expanduser().resolve())
                check_project(updated["project"])
            if args.stack is not None and args.stack != existing["stack"]:
                updated.pop("agents", None)
                updated["stack"] = args.stack
            if args.mode is not None and args.mode != existing["mode"]:
                updated.update(mode=args.mode, local_model="", api_profile="")
            if args.exec_mode is not None:
                updated["exec_mode"] = args.exec_mode
            if args.run_when is not None and args.run_when != existing["run_when"]:
                updated.update(run_when=args.run_when, window_mode=DEFAULT_WINDOW_MODE)
            if args.window_mode is not None:
                updated["window_mode"] = args.window_mode
            if args.local_model is not None:
                updated["local_model"] = args.local_model
            if args.api_profile is not None:
                updated["api_profile"] = args.api_profile
            if updated["mode"] == "local":
                updated["api_profile"] = ""
            if updated["mode"] == "cloud":
                updated["local_model"] = ""
            if updated["run_when"] != "background":
                updated["window_mode"] = DEFAULT_WINDOW_MODE
            if args.timeout is not None:
                updated["timeout_minutes"] = args.timeout
            if args.max_steps is not None:
                updated["max_steps"] = args.max_steps
            if agent_mode:
                updated["approved"] = False
                updated["enabled"] = False
                updated["created_by"] = "agent"
            elif args.enable:
                if not updated.get("approved", True):
                    raise ValueError(
                        f"Schedule '{args.id}' is pending owner approval. Run 'harness schedule approve {args.id}' first."
                    )
                updated["enabled"] = True
            elif args.disable:
                updated["enabled"] = False
            if agent_mode:
                saved = upsert_schedule(updated, allowed_stacks=allowed_stacks)
                print(
                    f"Updated schedule '{saved['id']}' ({describe_schedule(saved['schedule'])}) "
                    "as PENDING OWNER APPROVAL (disabled until owner re-approves)."
                )
            else:
                saved, sync_res = save_and_sync(updated, harness_cli_path=sync_cli_path, allowed_stacks=allowed_stacks)
                print(f"Updated schedule '{saved['id']}' ({describe_schedule(saved['schedule'])}).")
                _print_sync_result(sync_res)
            return 0

        if action == "approve" and allow_run and not agent_mode:
            existing = get_schedule(args.id)
            if existing is None:
                print(f"ERROR: Schedule '{args.id}' not found.", file=sys.stderr)
                return 1
            if not args.yes:
                print(f"ID:       {existing['id']}")
                print(f"Name:     {existing['name']}")
                print(f"When:     {describe_schedule(existing['schedule'])}")
                print(f"Project:  {existing['project']}")
                print(f"Stack:    {existing['stack']}/{existing['mode']} ({existing['exec_mode']})")
                print(f"Limits:   timeout={existing['timeout_minutes']}m, max_steps={existing['max_steps']}")
                print(f"\nPrompt:\n{redact_output(existing['prompt'])}\n")
                if not sys.stdin.isatty():
                    print(
                        f"ERROR: Pass --yes to approve '{args.id}' non-interactively.",
                        file=sys.stderr,
                    )
                    return 1
                ans = input(f"Approve schedule '{args.id}'? [y/N]: ").strip().lower()
                if ans not in ("y", "yes"):
                    print("Cancelled.")
                    return 0
            saved = approve_schedule(args.id, enable=not args.no_enable, revision=existing["revision"])
            sync_res = sync_os_scheduler(harness_cli_path=sync_cli_path)
            state_lbl = "approved and enabled" if saved["enabled"] else "approved (still disabled)"
            print(f"Schedule '{saved['id']}' {state_lbl}.")
            _print_sync_result(sync_res)
            return 0

        if action == "enable":
            existing = get_schedule(args.id)
            if existing is None:
                print(f"ERROR: Schedule '{args.id}' not found.", file=sys.stderr)
                return 1
            if not existing.get("approved", True):
                print(
                    f"ERROR: Schedule '{args.id}' is pending owner approval and cannot be enabled yet. "
                    f"Owner must run 'harness schedule approve {args.id}'.",
                    file=sys.stderr,
                )
                return 1
            saved = set_schedule_enabled(args.id, True, revision=existing["revision"])
            sync_res = sync_os_scheduler(harness_cli_path=sync_cli_path)
            print(f"Enabled schedule '{saved['id']}'.")
            _print_sync_result(sync_res)
            return 0

        if action == "disable":
            saved = set_schedule_enabled(args.id, False)
            sync_res = sync_os_scheduler(harness_cli_path=sync_cli_path)
            print(f"Disabled schedule '{saved['id']}'.")
            _print_sync_result(sync_res)
            return 0

        if action == "delete":
            existing = get_schedule(args.id)
            if existing is None:
                print(f"ERROR: Schedule '{args.id}' not found.", file=sys.stderr)
                return 1
            if agent_mode:
                if existing["created_by"] != "agent" or existing["approved"]:
                    raise ValueError("Only the owner may delete an approved or owner-created schedule.")
                check_project(existing["project"])
            if not args.yes:
                if not sys.stdin.isatty():
                    print(
                        f"ERROR: Pass --yes to delete '{args.id}' non-interactively.",
                        file=sys.stderr,
                    )
                    return 1
                ans = input(f"Delete schedule '{args.id}' ({existing['name']})? [y/N]: ").strip().lower()
                if ans not in ("y", "yes"):
                    print("Cancelled.")
                    return 0
            delete_schedule(args.id, revision=existing["revision"])
            print(f"Deleted schedule '{args.id}'.")
            if not agent_mode:
                _print_sync_result(sync_os_scheduler(harness_cli_path=sync_cli_path))
            return 0

        if action == "history":
            schedule = get_schedule(args.id)
            if not schedule:
                raise ValueError(f"Schedule '{args.id}' not found.")
            print(schedule_history(schedule) or "No work history yet.")
            return 0

        if action == "logs":
            log_path, text = read_schedule_log(args.id, lines=args.lines)
            if log_path is None:
                print(f"No logs found for schedule '{args.id}'.")
                return 0
            print(f"Log: {log_path}")
            print("-" * 60)
            print(text)
            return 0

        if action == "sync":
            sync_res = sync_os_scheduler(harness_cli_path=sync_cli_path)
            _print_sync_result(sync_res)
            return 0

        if action == "pause":
            set_scheduler_enabled(False)
            sync_res = sync_os_scheduler(harness_cli_path=sync_cli_path)
            print("Schedule timer paused (saved schedules preserved).")
            _print_sync_result(sync_res)
            return 0

        if action == "resume":
            set_scheduler_enabled(True)
            sync_res = sync_os_scheduler(harness_cli_path=sync_cli_path)
            print("Schedule timer resumed.")
            _print_sync_result(sync_res)
            return 0

        if action in ("stop", "cancel") and allow_run:
            ok, msg = stop_scheduled_task(args.id)
            print(msg if ok else f"ERROR: {msg}", file=sys.stdout if ok else sys.stderr)
            return 0 if ok else 1

        if action == "chat" and allow_run and not agent_mode and run_handler is not None:
            return int(run_handler(args.id, chat=True, report=args.report, project_chat=args.project))

        if action == "run" and allow_run:
            if run_handler is None:
                print("ERROR: No run handler configured.", file=sys.stderr)
                return 1
            kwargs = {"launch_token": args.launch_token} if args.launch_token else {}
            return int(run_handler(args.id, args.dry_run, args.force, args.in_window, **kwargs))

        parser.print_help()
        return 1
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(run_schedule_cli(sys.argv[1:]))
