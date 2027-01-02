#!/usr/bin/env python3
"""Harness plugin engine: install, verify and overlay plugins (stdlib only).

Shared by the CLI and the Qt GUI. Imports only harness_setup so harness_cli can import this
module without a cycle. Plugin manifests never write permissions: Harness generates every
agent's deny-by-default frontmatter from the declared capabilities.

Callbacks: ``progress(fraction, message)``, ``log(message)``, ``cancel`` (Event or callable).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import platform
import queue
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Callable, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import harness_setup as hs  # noqa: E402

WORKSPACE = hs.get_workspace(__file__)
CONFIG_HOME = Path.home() / ".config" / "opencode"
REGISTRY_FILE = CONFIG_HOME / "harness-plugins.json"
STORE_DIR = CONFIG_HOME / "harness-plugins"
SECRETS_FILE = CONFIG_HOME / "harness-plugin-secrets.json"
SETTINGS_FILE = CONFIG_HOME / "harness-plugin-settings.json"
BACKUP_DIR = CONFIG_HOME / "harness-plugin-backups"
CATALOG_FILE = WORKSPACE / "assets" / "plugin-catalog.json"

MANIFEST_NAME = "harness-plugin.json"
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
AGENT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,47}$")
ENV_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
TOOL_RE = re.compile(r"^[A-Za-z0-9_.-]{1,96}$")
BINARY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
NPM_RE = re.compile(r"^(@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*(@[A-Za-z0-9][A-Za-z0-9._+-]*)?$")
UVX_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9,._-]+\])?((==|@)[A-Za-z0-9._+-]+)?$")
REPO_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9_][A-Za-z0-9._-]{0,99})(?:@([A-Za-z0-9][A-Za-z0-9._/-]{0,99}))?$")
RESERVED_NAMES = ("build", "plan", "general", "explore", "compaction", "chief", "dual chief", "solo")
STOCK_AGENT_SLUGS = ("chief-of-staff", "developer", "reviewer", "researcher", "writer",
                     "prompter", "solo", "dual-chief", "worker", "session-trace")
STOCK_SUBAGENT_SLUGS = ("developer", "reviewer", "researcher", "writer", "worker")
STOCK_STACK_IDS = ("solo", "single", "dual", "pair", "team", "full", "full-team")
BLOCKED_ENV = ("PATH", "HOME", "SHELL", "USERPROFILE", "APPDATA", "NODE_OPTIONS", "PYTHONPATH", "BASH_ENV")
BLOCKED_ENV_PREFIXES = ("LD_", "DYLD_", "OPENCODE_", "HARNESS_", "CLOUD_CODER_", "NPM_CONFIG_")
PLATFORMS = ("linux", "windows", "darwin")

SOURCE_HOSTS = ("github.com", "codeload.github.com", "api.github.com")
ASSET_HOSTS = ("github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com")
BLENDER_ASSET_HOSTS = ("ftp.nluug.nl", "mirrors.ocf.berkeley.edu", "download.blender.org")
MAX_ARCHIVE_BYTES = 100 * 1024**2
MAX_TREE_BYTES = 200 * 1024**2
MAX_FILES = 5000
MAX_GODOT_BYTES = 400 * 1024**2
MAX_BLENDER_BYTES = 700 * 1024**2
MAX_BLENDER_EXTRACTED_BYTES = 1800 * 1024**2
MCP_TIMEOUT = 15.0
NPM_TIMEOUT = 600.0


class PluginError(ValueError):
    """A plugin operation cannot be completed."""


class PluginFetchError(PluginError):
    """A plugin source is unreachable or missing (eligible for local fallback)."""


# --- small file helpers (mirrors harness_cli; kept local to avoid an import cycle) ---------

def _atomic_write(path: Path, content: str, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(content)
        if not hs.IS_WINDOWS:
            os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


_HELD_LOCKS = threading.local()


@contextlib.contextmanager
def _file_lock(path: Path):
    lock_path = path.with_suffix(path.suffix + ".lock")
    held = _HELD_LOCKS.__dict__.setdefault("paths", set())
    if lock_path in held:
        yield
        return
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    if lock_path.is_symlink():
        raise OSError(f"Refusing to use symlinked lock file: {lock_path}")
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        if hs.IS_WINDOWS:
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
        held.add(lock_path)
        try:
            yield
        finally:
            held.discard(lock_path)
            if hs.IS_WINDOWS:
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(fd)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _file_sha(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _workspace(workspace: Optional[Path]) -> Path:
    return Path(workspace).resolve() if workspace else WORKSPACE


def _say(log: Optional[Callable], message: str) -> None:
    if log:
        log(message)


def _step(progress: Optional[Callable], fraction: float, message: str) -> None:
    if progress:
        progress(fraction, message)


def _check_cancel(cancel) -> None:
    if cancel is None:
        return
    is_set = getattr(cancel, "is_set", None)
    if (is_set() if is_set else cancel()):
        raise PluginError("Cancelled.")


def _inside(base: Path, rel: str) -> Path:
    """Resolve a manifest-relative path, refusing escapes and symlinks out of the plugin."""
    pure = PurePosixPath(str(rel))
    if not str(rel) or pure.is_absolute() or ".." in pure.parts or "\\" in str(rel) or ":" in str(rel):
        raise PluginError(f"Unsafe relative path in plugin: {rel!r}")
    path = base / pure
    if not path.resolve().is_relative_to(base.resolve()):
        raise PluginError(f"Path escapes the plugin directory: {rel}")
    return path


# --- manifest ------------------------------------------------------------------------------

def _text(value: object, label: str, *, required: bool = False, limit: int = 500) -> str:
    cleaned = " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]", " ", str(value or "")).split())
    if required and not cleaned:
        raise PluginError(f"{label} is required.")
    return cleaned[:limit]


def _slug(value: object, label: str) -> str:
    if not isinstance(value, str) or not SLUG_RE.match(value):
        raise PluginError(f"{label} must use lowercase letters, digits, and hyphens: {value!r}")
    return value


def _items(value: object, label: str) -> list:
    if value is None:
        return []
    if not isinstance(value, list):
        raise PluginError(f"{label} must be a list.")
    return value


def _objects(value: object, label: str) -> list[dict]:
    items = _items(value, label)
    if not all(isinstance(i, dict) for i in items):
        raise PluginError(f"{label} entries must be objects.")
    return items


def _unique_ids(items: list[dict], label: str) -> set[str]:
    ids = [_slug(i.get("id"), f"{label} id") for i in items]
    if len(ids) != len(set(ids)):
        raise PluginError(f"Duplicate {label} id.")
    return set(ids)


def _env_key(value: object, label: str) -> str:
    key = str(value or "")
    if not ENV_KEY_RE.match(key) or key in BLOCKED_ENV or key.startswith(BLOCKED_ENV_PREFIXES):
        raise PluginError(f"{label}: environment variable '{key}' is not allowed.")
    return key


def _strings(value: object, label: str) -> list[str]:
    items = _items(value, label)
    if not all(isinstance(i, str) and i.strip() and not re.search(r"[\x00-\x1f\x7f]", i) for i in items):
        raise PluginError(f"{label} must be a list of single-line strings.")
    return [i.strip() for i in items]


def _is_broad_wildcard(resource: str) -> bool:
    val = resource.strip()
    if not val or ("*" not in val and "?" not in val):
        return False
    if re.fullmatch(r"[\s/*?.]+", val):
        return True
    first = val.split()[0]
    return bool(re.fullmatch(r"[*?./]+", first) and ("*" in first or "?" in first))


def _check_shell_command(command: str) -> str:
    words = command.split()
    head = words[0].replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")
    family = re.sub(r"[-.\d]+$", "", head)  # python3.11 -> python
    unsafe = (
        _is_broad_wildcard(command)
        or "*" in words[0] or "?" in words[0]
        or re.search(r"[;&|`<>]|\$\(", command)
        or head in ("sh", "bash", "zsh", "fish", "cmd", "cmd.exe", "powershell", "pwsh", "sudo", "env",
                    "eval", "exec", "xargs", "nohup")
        or (family in ("python", "pythonw", "pypy", "node", "nodejs", "perl", "ruby", "php", "lua", "deno", "bun", "py")
            and len(words) > 1
            and (words[1].startswith("-") or set(words[1]) <= {"*", "?"}))
    )
    if unsafe:
        raise PluginError(f"Shell command is too broad or unsafe: {command!r}")
    return command


def _boolean(obj: dict, key: str) -> bool:
    value = obj.get(key, False)
    if not isinstance(value, bool):
        raise PluginError(f"{key} must be a boolean.")
    return value


def _valid_setting(spec: dict, value: object) -> bool:
    if spec["type"] == "bool":
        return isinstance(value, bool)
    return (isinstance(value, str) and "\x00" not in value
            and (spec["type"] == "string" or value in spec["options"]))


def _setting_specs(raw: dict) -> list[dict]:
    specs = {}
    for s in _objects(raw.get("settings"), "settings"):
        key = _env_key(s.get("key"), "settings")
        kind = s.get("type")
        if key in specs or kind not in ("bool", "select", "string"):
            raise PluginError(f"Duplicate setting or invalid type for {key}.")
        options = _items(s.get("options"), "options") if kind == "select" else []
        if kind == "select" and (not options or not all(isinstance(v, str) for v in options)):
            raise PluginError(f"{key} needs a non-empty list of string options.")
        spec = {"key": key, "type": kind, "default": s.get("default"), "options": options,
                "label": _text(s.get("label"), "setting label", required=True, limit=120)}
        for field in ("description", "warning_on_false", "warning_on_true_local"):
            spec[field] = _text(s.get(field), f"setting {field}")
        if not _valid_setting(spec, spec["default"]):
            raise PluginError(f"Invalid default for {key}.")
        specs[key] = spec
    return list(specs.values())


def _model_specs(raw: dict) -> list[dict]:
    models = _objects(raw.get("models"), "models")
    # Model versions may contain dots (e.g. stable-audio-open-1.0).
    # Keep model IDs single safe path components; other plugin IDs remain slugs.
    model_ids = [m.get("id") for m in models]
    if any(not isinstance(mid, str) or not re.fullmatch(
            r"[a-z0-9][a-z0-9-]*(?:\.[a-z0-9][a-z0-9-]*)*", mid) or len(mid) > 64
           for mid in model_ids):
        raise PluginError("Model ids must use lowercase letters, digits, hyphens, and version dots.")
    if len(set(model_ids)) != len(model_ids):
        raise PluginError("Duplicate model id.")
    specs = []
    for m in models:
        repo, rev = m.get("hf_repo"), m.get("hf_revision", "main")
        files = _items(m.get("hf_files"), "hf_files")
        if not hs._valid_repo(repo) or not hs._valid_revision(rev):
            raise PluginError(f"Invalid Hugging Face source for {m['id']}.")
        if not files or not all(hs._relative_safe_path(f) for f in files) or len(set(files)) != len(files):
            raise PluginError(f"Invalid hf_files for {m['id']}.")
        spec = {
            "id": m["id"], "label": _text(m.get("label"), "model label", required=True, limit=120),
            "pool": _slug(m.get("pool"), "model pool"),
            "pool_label": _text(m.get("pool_label"), "model pool_label", required=True, limit=80),
            "task": _text(m.get("task"), "model task", required=True, limit=60),
            "backend": _slug(m["backend"], "model backend") if "backend" in m else "",
            "hf_repo": repo, "hf_revision": rev, "hf_files": files,
            "vram_hint": _text(m.get("vram_hint"), "model vram_hint", limit=80),
            "role": _text(m.get("role"), "model role"),
            "license": _text(m.get("license"), "model license", limit=120),
            "gated": _boolean(m, "gated"), "starter": _boolean(m, "starter"),
        }
        for field in ("size_gib", "min_vram_gib"):
            value = m.get(field, 0)
            if type(value) not in (int, float) or not 0 <= value <= sys.float_info.max:
                raise PluginError(f"Invalid {field} for {m['id']}.")
            spec[field] = float(value)
        specs.append(spec)
    return specs


def _runtime_installer_spec(raw: dict, settings: list[dict]) -> Optional[dict]:
    inst = raw.get("runtime_installer")
    if inst is None:
        return None
    if not isinstance(inst, dict):
        raise PluginError("runtime_installer must be an object.")
    script = str(inst.get("script") or "").strip()
    if not script or not script.endswith(".py"):
        raise PluginError("runtime_installer.script must be a relative .py path.")
    _inside(Path("/plugin"), script)
    profiles = []
    for prof in _objects(inst.get("profiles"), "runtime_installer.profiles"):
        profiles.append({
            "id": _slug(prof.get("id"), "runtime_installer profile id"),
            "label": _text(prof.get("label"), "runtime_installer profile label", required=True, limit=140),
        })
    if len({p["id"] for p in profiles}) != len(profiles):
        raise PluginError("Duplicate runtime_installer profile id.")
    setting_key = ""
    if inst.get("setting_key"):
        setting_key = _env_key(inst.get("setting_key"), "runtime_installer.setting_key")
        if setting_key not in {s["key"] for s in settings}:
            raise PluginError(f"runtime_installer.setting_key '{setting_key}' is not declared in settings.")
    return {
        "script": script,
        "label": _text(inst.get("label"), "runtime_installer label", required=True, limit=120),
        "description": _text(inst.get("description"), "runtime_installer description"),
        "profiles": profiles,
        "setting_key": setting_key,
    }


def validate_manifest(raw: object) -> dict:
    """Validate and normalize a schema-1 manifest; raise PluginError if unusable."""
    if not isinstance(raw, dict) or raw.get("schema") != 1:
        raise PluginError(f"{MANIFEST_NAME} must be an object with \"schema\": 1.")
    pid = _slug(raw.get("id"), "Plugin id")
    settings = _setting_specs(raw)
    out = {
        "schema": 1, "id": pid,
        "name": _text(raw.get("name"), "name", required=True, limit=80),
        "version": _text(raw.get("version"), "version", required=True, limit=40),
        "description": _text(raw.get("description"), "description", required=True),
        "author": _text(raw.get("author"), "author"),
        "license": _text(raw.get("license"), "license"),
        "platforms": _strings(raw.get("platforms"), "platforms") or list(PLATFORMS),
        "assets_dir": str(raw.get("assets_dir") or ""),
        "gpu_handoff": _boolean(raw, "gpu_handoff"),
        "settings": settings, "models": _model_specs(raw),
        "runtime_installer": _runtime_installer_spec(raw, settings),
    }
    if out["assets_dir"]:
        _inside(Path("/plugin"), out["assets_dir"])
    if not set(out["platforms"]) <= set(PLATFORMS):
        raise PluginError(f"platforms must be drawn from {', '.join(PLATFORMS)}.")

    out["requires"] = []
    for req in _objects(raw.get("requires"), "requires"):
        if req.get("kind") == "binary":
            name = str(req.get("name") or "")
            minimum = str(req.get("min_version") or "")
            if not BINARY_RE.match(name) or (minimum and not re.fullmatch(r"\d+(\.\d+)*", minimum)):
                raise PluginError(f"Invalid binary requirement: {name!r} {minimum!r}")
            out["requires"].append({"kind": "binary", "name": name, "min_version": minimum})
        elif req.get("kind") == "godot4":
            version = str(req.get("fallback_version") or "4.5.1")
            if not re.fullmatch(r"4\.\d+(\.\d+)?", version):
                raise PluginError(f"Invalid Godot fallback_version: {version!r}")
            out["requires"].append({"kind": "godot4", "fallback_version": version,
                                    "env_var": _env_key(req.get("env_var") or "GODOT_PATH", "requires")})
        elif req.get("kind") == "blender":
            version = str(req.get("fallback_version") or "4.5.0")
            if not re.fullmatch(r"[45]\.\d+(\.\d+)?", version):
                raise PluginError(f"Invalid Blender fallback_version: {version!r}")
            out["requires"].append({"kind": "blender", "fallback_version": version,
                                    "env_var": _env_key(req.get("env_var") or "BLENDER_PATH", "requires")})
        else:
            raise PluginError(f"Unknown requirement kind: {req.get('kind')!r}")

    out["secrets"] = [{"key": _env_key(s.get("key"), "secrets"),
                       "prompt": _text(s.get("prompt"), "secret prompt") or str(s.get("key")),
                       "required": bool(s.get("required"))}
                      for s in _objects(raw.get("secrets"), "secrets")]

    mcp = _objects(raw.get("mcp"), "mcp")
    mcp_ids = _unique_ids(mcp, "mcp")
    out["mcp"] = []
    for server in mcp:
        runner = server.get("runner")
        package = str(server.get("package") or "")
        entry = {"id": server["id"], "runner": runner, "package": package,
                 "args": _strings(server.get("args"), "mcp args"),
                 "tools": _strings(server.get("tools"), "mcp tools"), "env": {}, "headers": {}}
        if not all(TOOL_RE.match(t) for t in entry["tools"]):
            raise PluginError(f"MCP '{server['id']}' has an invalid tool name.")
        # Permission actions turn '.' into '_', so such names would share one rule.
        if len({t.replace(".", "_") for t in entry["tools"]}) != len(set(entry["tools"])):
            raise PluginError(f"MCP '{server['id']}' has tool names that differ only by '.' and '_'.")
        env = server.get("env") or {}
        headers = server.get("headers") or {}
        if not isinstance(env, dict) or not isinstance(headers, dict):
            raise PluginError("mcp env and headers must be objects.")
        entry["env"] = {_env_key(k, "mcp env"): str(v) for k, v in env.items()}
        entry["headers"] = {str(k): str(v) for k, v in headers.items()}
        if runner == "remote":
            url = str(server.get("url") or "")
            parsed = urllib.parse.urlsplit(url)
            loopback = parsed.hostname in ("127.0.0.1", "localhost", "::1")
            if not (parsed.hostname and (parsed.scheme == "https" or (parsed.scheme == "http" and loopback))):
                raise PluginError(f"Remote MCP '{server['id']}' needs an https URL.")
            entry["url"] = url
        elif runner == "npx":
            if not NPM_RE.match(package):
                raise PluginError(f"Invalid npm package: {package!r}")
        elif runner == "uvx":
            if not UVX_RE.match(package):
                raise PluginError(f"Invalid uvx package: {package!r}")
        elif runner == "node":
            _inside(Path("/plugin"), package)
        else:
            raise PluginError(f"Unknown MCP runner: {runner!r}")
        out["mcp"].append(entry)

    skills = _objects(raw.get("skills"), "skills")
    skill_ids = _unique_ids(skills, "skill")
    out["skills"] = []
    for skill in skills:
        _inside(Path("/plugin"), str(skill.get("path") or ""))
        out["skills"].append({"id": skill["id"], "path": str(skill["path"]),
                              "description": _text(skill.get("description"), "skill description", required=True)})

    agents = _objects(raw.get("agents"), "agents")
    agent_ids = _unique_ids(agents, "agent")
    out["agents"] = []
    for agent in agents:
        label = f"Agent '{agent['id']}'"
        name = _text(agent.get("name"), "agent name", limit=48)
        if name and (not AGENT_NAME_RE.match(name) or name.lower() in RESERVED_NAMES):
            raise PluginError(f"{label} has an invalid or reserved name: {name!r}")
        if agent.get("mode") not in ("primary", "subagent"):
            raise PluginError(f"{label} mode must be 'primary' or 'subagent'.")
        caps = _strings(agent.get("capabilities"), f"{label} capabilities")
        if not set(caps) <= {"read", "edit", "web", "shell"}:
            raise PluginError(f"{label} has an unknown capability.")
        globs = _strings(agent.get("edit_globs"), f"{label} edit_globs")
        if any(_is_broad_wildcard(g) for g in globs):
            raise PluginError(f"{label} edit_globs may not be a bare wildcard.")
        if any(g.startswith(("/", "~", "$")) or "\\" in g or ":" in g or ".." in g.split("/") for g in globs):
            raise PluginError(f"{label} edit_globs must be relative paths inside the workspace.")
        commands = [_check_shell_command(c) for c in _strings(agent.get("shell_commands"), "shell_commands")]
        uses_mcp = _strings(agent.get("mcp"), f"{label} mcp")
        uses_skills = _strings(agent.get("skills"), f"{label} skills")
        denied_tools = _strings(agent.get("denied_tools"), f"{label} denied_tools")
        subagents = _strings(agent.get("subagents"), f"{label} subagents")
        optional = [_slug(t, "optional subagent") for t in _items(agent.get("optional_subagents"), "optional_subagents")]
        if (subagents or optional) and agent.get("mode") != "primary":
            raise PluginError(f"{label} cannot delegate to subagents unless mode is 'primary'.")
        allowed_targets = (agent_ids - {agent["id"]}) | set(STOCK_SUBAGENT_SLUGS)
        for target in subagents:
            if target == agent["id"] or target not in allowed_targets:
                raise PluginError(f"{label} references an invalid or disallowed subagent: {target!r}")
        if not set(uses_mcp) <= mcp_ids or not set(uses_skills) <= skill_ids:
            raise PluginError(f"{label} references an unknown MCP server or skill.")
        prompt = str(agent.get("prompt") or "").strip()
        if not prompt:
            raise PluginError(f"{label} needs a prompt.")
        try:
            temperature = min(2.0, max(0.0, float(agent.get("temperature", 0.4))))
            max_tokens = min(32768, max(256, int(agent.get("max_tokens", 4096))))
        except (TypeError, ValueError, OverflowError):
            raise PluginError(f"{label} temperature/max_tokens must be numbers.") from None
        out["agents"].append({
            "id": agent["id"], "name": name, "mode": agent["mode"], "prompt": prompt,
            "description": _text(agent.get("description"), "agent description", required=True),
            "temperature": temperature, "max_tokens": max_tokens, "capabilities": caps,
            "edit_globs": globs, "shell_commands": commands, "mcp": uses_mcp, "skills": uses_skills,
            "denied_tools": denied_tools,
            "subagents": subagents, "optional_subagents": optional,
        })

    coordinator_ids = {a["id"] for a in out["agents"] if a["subagents"] or a["optional_subagents"]}
    for agent in out["agents"]:
        nested = set(agent["subagents"]) & coordinator_ids
        if nested:
            raise PluginError(
                f"Agent '{agent['id']}' cannot delegate to coordinator agent(s): {', '.join(sorted(nested))}"
            )

    stacks = _objects(raw.get("stacks"), "stacks")
    _unique_ids(stacks, "stack")
    out["stacks"] = []
    for stack in stacks:
        active = _strings(stack.get("active_agents"), "stack active_agents")
        default = str(stack.get("default_agent") or "")
        if not set(active) <= agent_ids | set(STOCK_AGENT_SLUGS) or default not in active:
            raise PluginError(f"Stack '{stack['id']}' has unknown agents or an inactive default.")
        try:
            slots = min(8, max(1, int(stack.get("local_slots", 1))))
        except (TypeError, ValueError, OverflowError):
            raise PluginError("local_slots must be a number.") from None
        out["stacks"].append({"id": stack["id"], "label": _text(stack.get("label"), "stack label", required=True),
                              "short_desc": _text(stack.get("short_desc"), "stack short_desc"),
                              "default_agent": default, "active_agents": active, "local_slots": slots})

    for slug in [*(_agent_slug(pid, a["id"]) for a in out["agents"]),
                 *(_skill_slug(pid, s["id"]) for s in out["skills"])]:
        _slug(slug, "Generated plugin slug")
    return out


def _read_manifest(root: Path) -> dict:
    path = root / MANIFEST_NAME
    if path.is_symlink() or not path.is_file():
        raise PluginError(f"No {MANIFEST_NAME} at the plugin root.")
    try:
        return validate_manifest(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise PluginError(f"Cannot read {MANIFEST_NAME}: {exc}") from None


def _server_key(pid: str, mcp_id: str) -> str:
    return f"plg-{pid}" if mcp_id == pid else f"plg-{pid}-{mcp_id}"


def _agent_slug(pid: str, agent_id: str) -> str:
    return f"plg-{pid}-{agent_id}"


def _skill_slug(pid: str, skill_id: str) -> str:
    return f"plg-{pid}-{skill_id}"


def _mcp_action(server_key: str, tool: str) -> str:
    return f"{server_key}_{re.sub(r'[^A-Za-z0-9_-]', '_', tool)}"


# --- catalog, registry, secrets ------------------------------------------------------------

def load_catalog(workspace: Optional[Path] = None, include_disabled: bool = False) -> list[dict]:
    """Curated plugins. An entry with a "disabled" reason is not offered for install."""
    path = _workspace(workspace) / "assets" / "plugin-catalog.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        entries = raw["plugins"]
        return [e for e in entries if isinstance(e, dict) and SLUG_RE.match(str(e.get("id") or ""))
                and (include_disabled or not e.get("disabled"))]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def _read_registry() -> dict:
    """Read the registry; quarantine corrupt JSON. OSError propagates so it is never overwritten."""
    empty = {"version": 1, "plugins": {}}
    if not REGISTRY_FILE.is_file():
        return empty
    try:
        raw = json.loads(REGISTRY_FILE.read_text(encoding="utf-8"))
        plugins = raw["plugins"]
        if not isinstance(plugins, dict):
            raise ValueError("'plugins' is not an object")
    except (ValueError, KeyError, TypeError) as exc:
        backup = REGISTRY_FILE.with_name(f"{REGISTRY_FILE.name}.corrupt-{int(time.time())}")
        os.replace(REGISTRY_FILE, backup)
        hs.notice(f"WARNING: Plugin registry was corrupt ({exc}); moved to {backup}", file=sys.stderr)
        return empty
    empty["plugins"] = {
        pid: e for pid, e in plugins.items()
        if SLUG_RE.match(pid) and isinstance(e, dict) and isinstance(e.get("manifest"), dict)
    }
    return empty


def load_registry() -> dict:
    try:
        return _read_registry()
    except OSError as exc:
        hs.notice(f"WARNING: Cannot read plugin registry: {exc}", file=sys.stderr)
        return {"version": 1, "plugins": {}}


def _save_registry(registry: dict) -> None:
    _atomic_write(REGISTRY_FILE, json.dumps(registry, indent=2) + "\n", 0o600)


def _read_store(path: Path) -> dict:
    """Read a settings or secrets store; quarantine corrupt JSON. OSError propagates so it is never overwritten."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not a JSON object")
    except FileNotFoundError:
        return {}
    except ValueError as exc:
        backup = path.with_name(f"{path.name}.corrupt-{time.time_ns()}")
        os.replace(path, backup)
        hs.notice(f"WARNING: {path.name} was corrupt ({exc}); moved to {backup}", file=sys.stderr)
        return {}
    return data


def _load_secrets() -> dict:
    try:
        return _read_store(SECRETS_FILE)
    except OSError:
        return {}


def _store_secrets(pid: str, values: Optional[dict]) -> None:
    with _file_lock(SECRETS_FILE):
        data = _read_store(SECRETS_FILE)
        if values:
            data[pid] = values
        elif data.pop(pid, None) is None:
            return
        _atomic_write(SECRETS_FILE, json.dumps(data, indent=2) + "\n", 0o600)


def _fallback_manifest(cat: dict, ws: Path) -> dict:
    if cat.get("local_fallback"):
        try:
            manifest = _read_manifest(_inside(ws, cat["local_fallback"]))
            if manifest["id"] == cat["id"]:
                return manifest
        except (OSError, ValueError, TypeError, RuntimeError):
            pass
    return {}


def _plugin_manifest(pid: str) -> dict:
    entry = load_registry()["plugins"].get(pid)
    if entry:
        return entry["manifest"]
    for cat in load_catalog():
        if cat["id"] == pid:
            manifest = _fallback_manifest(cat, _workspace(None))
            if manifest:
                return manifest
    raise PluginError(f"No manifest available for plugin '{pid}'.")


def _load_settings_store() -> dict:
    with _file_lock(SETTINGS_FILE):
        return _read_store(SETTINGS_FILE)


def _save_settings_store(data: dict) -> None:
    with _file_lock(SETTINGS_FILE):
        _atomic_write(SETTINGS_FILE, json.dumps(data, indent=2) + "\n", 0o600)


def get_plugin_settings(pid: str, manifest: Optional[dict] = None) -> dict[str, object]:
    if manifest is None:
        manifest = _plugin_manifest(pid)
    manifest = _with_custom(pid, manifest)
    if not manifest.get("settings"):
        return {}
    stored = _load_settings_store().get(pid)
    resolved = {}
    for spec in manifest["settings"]:
        key = spec["key"]
        value = stored.get(key) if isinstance(stored, dict) else None
        resolved[key] = value if _valid_setting(spec, value) else spec["default"]
    return resolved


def set_plugin_settings(pid: str, values: dict[str, object]) -> dict[str, object]:
    manifest = _with_custom(pid, _plugin_manifest(pid))
    specs = {s["key"]: s for s in manifest.get("settings", [])}
    if not isinstance(values, dict):
        raise PluginError("Settings must be an object.")
    for key, value in values.items():
        if key not in specs or not _valid_setting(specs[key], value):
            raise PluginError(f"Unknown setting or invalid value for {key}.")
    with _file_lock(SETTINGS_FILE):
        data = _load_settings_store()
        stored = data.get(pid)
        data[pid] = {**(stored if isinstance(stored, dict) else {}), **values}
        _save_settings_store(data)
        return get_plugin_settings(pid, manifest)


def reset_plugin_settings(pid: str) -> dict[str, object]:
    manifest = _plugin_manifest(pid)
    with _file_lock(SETTINGS_FILE):
        data = _load_settings_store()
        if pid in data:
            del data[pid]
            _save_settings_store(data)
    return {s["key"]: s["default"] for s in manifest.get("settings", [])}


def set_plugin_secrets(pid: str, values: dict[str, str]) -> None:
    declared = {s["key"] for s in _plugin_manifest(pid).get("secrets", [])}
    if not isinstance(values, dict) or not all(k in declared and isinstance(v, str) and "\x00" not in v
                                               for k, v in values.items()):
        raise PluginError("Undeclared plugin secret or invalid secret value.")
    with _file_lock(SECRETS_FILE):
        stored = _load_secrets().get(pid) or {}
        _store_secrets(pid, {k: v for k, v in {**stored, **values}.items() if v})


# Private user-added 3D/audio models. The bundled workers only load these model families.
CUSTOM_MEDIA_FILE = Path.home() / ".config" / "opencode" / "custom-media-models.json"
MEDIA_BACKENDS = {
    # plugin: {backend: (tasks, files the worker requires; a trailing * is a prefix)}
    "gen3d": {
        "hunyuan3d": (("image-to-3d",), ("hunyuan3d-dit*", "hunyuan3d-vae*")),
        "trellis": (("image-to-3d", "text-to-3d"), ("pipeline.json",)),
        "triposr": (("image-to-3d",), ("model.ckpt", "config.yaml")),
        "triposg": (("image-to-3d",), ("model_index.json",)),
        "sf3d": (("image-to-3d",), ("model.safetensors", "config.yaml")),
        "spar3d": (("image-to-3d",), ("model.safetensors", "config.yaml")),
    },
    "genaudio": {
        "stable-audio": (("text-to-audio", "text-to-sfx", "text-to-music"), ("model_index.json",)),
        "stable-audio-3": (("text-to-sfx", "text-to-music"), ("model_config.json", "model.safetensors", "t5gemma-b-b-ul2/*")),
        "audioldm2": (("text-to-sfx", "text-to-music"), ("model_index.json",)),
        "musicgen": (("text-to-music",), ("config.json",)),
        "bark": (("text-to-speech",), ("config.json",)),
        "kokoro": (("text-to-speech",), ("config.json", "kokoro-v1_0.pth")),
    },
}
MEDIA_POOLS = {"gen3d": ("3d-gen", "3D Generation"), "genaudio": ("audio-gen", "Audio Generation")}


def _read_custom_media() -> list:
    try:
        data = json.loads(CUSTOM_MEDIA_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        raise PluginError(f"Cannot read {CUSTOM_MEDIA_FILE}: {exc}") from exc
    if not isinstance(data, list):
        raise PluginError(f"Expected a model list in {CUSTOM_MEDIA_FILE}.")
    return data


def _custom_media_spec(entry: object) -> dict:
    """Validate one custom model; a blank hf_repo means the files were imported from disk."""
    if not isinstance(entry, dict) or entry.get("plugin") not in MEDIA_BACKENDS:
        raise PluginError("Custom media models need plugin 'gen3d' or 'genaudio'.")
    pid, backend, task = entry["plugin"], entry.get("backend"), entry.get("task")
    backends = MEDIA_BACKENDS[pid]
    if backend not in backends:
        raise PluginError(f"Backend for {pid} must be one of {', '.join(backends)}.")
    tasks, required = backends[backend]
    if task not in tasks:
        raise PluginError(f"Task for {backend} must be one of {', '.join(tasks)}.")
    pool, pool_label = MEDIA_POOLS[pid]
    repo = entry.get("hf_repo") or ""
    spec = _model_specs({"models": [{
        "role": "Custom user model", **entry, "label": entry.get("label") or entry.get("id"),
        "pool": pool, "pool_label": pool_label, "hf_repo": repo or "local/import",
    }]})[0]
    for need in required:
        prefix = need.rstrip("*")
        if not any(f == need or (need != prefix and f.startswith(prefix)) for f in spec["hf_files"]):
            raise PluginError(f"The {backend} backend needs '{need}' among the model files.")
    return {**spec, "hf_repo": repo, "custom": True, "plugin": pid}


def load_custom_media_models(pid: Optional[str] = None) -> list[dict]:
    out: dict[tuple[str, str], dict] = {}
    try:
        entries = _read_custom_media()
    except PluginError as exc:
        print(f"WARNING: {exc}", file=sys.stderr)
        return []
    for entry in entries:
        try:
            spec = _custom_media_spec(entry)
        except PluginError as exc:
            print(f"WARNING: Skipping custom media model: {exc}", file=sys.stderr)
            continue
        if pid is None or spec["plugin"] == pid:
            out.setdefault((spec["plugin"], spec["id"]), spec)
    return list(out.values())


def _with_custom(pid: str, manifest: dict) -> dict:
    """Manifest plus the user's models, also offered as choices for *_DEFAULT_MODEL."""
    known = {m["id"] for m in manifest.get("models") or []}
    extra = [m for m in load_custom_media_models(pid) if m["id"] not in known] if pid in MEDIA_BACKENDS else []
    if not extra:
        return manifest
    settings = [{**s, "options": [*s["options"], *(m["id"] for m in extra)]}
                if s["key"].endswith("_DEFAULT_MODEL") and s.get("options") else s
                for s in manifest.get("settings") or []]
    return {**manifest, "models": [*(manifest.get("models") or []), *extra], "settings": settings}


def _repo_files(repo: str, revision: str) -> list[str]:
    url = f"https://huggingface.co/api/models/{urllib.parse.quote(repo)}/revision/{revision}"
    try:
        with hs._hf_open(url, hs._hf_token(), {"Accept": "application/json"}, 30) as resp:
            names = [f["rfilename"] for f in json.loads(resp.read(32 * 1024**2))["siblings"]]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise PluginError(f"Could not list files in {repo}: {exc}") from exc
    skip = (".md", ".gitattributes", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp4", ".wav")
    return [n for n in names if not n.lower().endswith(skip)]


def add_custom_media_model(entry: dict, *, source_dir: str = "", models_dir: Optional[Path] = None,
                           workspace: Optional[Path] = None) -> dict:
    """Register a model from a Hugging Face repo, or copy one in from a local folder."""
    entry = {k: v for k, v in entry.items() if v}
    pid, mid = entry.get("plugin"), entry.get("id")
    if any(m["id"] == mid for p in get_plugin_model_pools(workspace)
           if p["plugin_id"] == pid for m in p["models"]):
        raise PluginError(f"Model ID already exists: {mid}")
    source = None
    if source_dir:
        entry.pop("hf_repo", None)
        source = Path(source_dir).expanduser()
        if not source.is_dir() or models_dir is None:
            raise PluginError(f"Model folder not found: {source_dir}")
        entry["hf_files"] = sorted(
            rel.as_posix() for rel in (p.relative_to(source) for p in source.rglob("*") if p.is_file())
            if not any(part.startswith(".") for part in rel.parts))
    elif not entry.get("hf_repo"):
        raise PluginError("Give a Hugging Face repo or a local model folder.")
    elif not entry.get("hf_files"):
        revision = entry.get("hf_revision", "main")
        if not hs._valid_repo(entry["hf_repo"]) or not hs._valid_revision(revision):
            raise PluginError("Invalid Hugging Face repo or revision.")
        entry["hf_files"] = _repo_files(entry["hf_repo"], revision)
    spec = _custom_media_spec(entry)
    if source is not None:
        paths = hs.plugin_model_file_paths(spec, models_dir)
        if not paths:
            raise PluginError("The folder has file names that cannot be stored safely.")
        target = hs.plugin_model_dir(spec, models_dir)
        if target.exists() and any(target.iterdir()):
            raise PluginError(f"{target} already has files; pick another model ID.")
        sizes = 0
        for name, dest in zip(spec["hf_files"], paths):
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / name, dest)
            sizes += dest.stat().st_size
        entry["size_gib"] = round(sizes / 1024**3, 2)
    CUSTOM_MEDIA_FILE.parent.mkdir(parents=True, exist_ok=True)
    with _file_lock(CUSTOM_MEDIA_FILE):
        items = _read_custom_media()
        _atomic_write(CUSTOM_MEDIA_FILE, json.dumps([*items, entry], indent=2) + "\n", 0o600)
    return spec


def delete_custom_media_model(pid: str, model_id: str) -> bool:
    """Forget a custom entry. Model files stay on disk."""
    with _file_lock(CUSTOM_MEDIA_FILE):
        items = _read_custom_media()
        kept = [m for m in items if not (isinstance(m, dict) and m.get("plugin") == pid and m.get("id") == model_id)]
        if len(kept) == len(items):
            return False
        _atomic_write(CUSTOM_MEDIA_FILE, json.dumps(kept, indent=2) + "\n", 0o600)
    return True


def get_plugin_model_pools(workspace: Optional[Path] = None, *, include_catalog_fallback: bool = True) -> list[dict]:
    ws = _workspace(workspace)
    installed = load_registry()["plugins"]
    manifests = {pid: entry["manifest"] for pid, entry in installed.items()}
    if include_catalog_fallback:
        for cat in load_catalog(ws):
            if cat["id"] not in manifests:
                manifests[cat["id"]] = _fallback_manifest(cat, ws)
    pools = {}
    for pid, manifest in manifests.items():
        manifest = _with_custom(pid, manifest)
        flags = {"plugin_id": pid, "plugin_installed": pid in installed,
                 "plugin_enabled": bool(installed.get(pid, {}).get("enabled"))}
        for model in manifest.get("models") or []:
            pool = pools.setdefault((pid, model["pool"]), {
                **flags, "pool": model["pool"], "label": model["pool_label"],
                "plugin_name": manifest["name"], "models": [],
            })
            pool["models"].append({**model, **flags})
    return list(pools.values())


def get_plugin_models(pool: Optional[str] = None, workspace: Optional[Path] = None, *,
                      include_catalog_fallback: bool = True) -> list[dict]:
    pools = get_plugin_model_pools(workspace, include_catalog_fallback=include_catalog_fallback)
    return [m for p in pools if pool is None or p["pool"] == pool for m in p["models"]]


def _require_entry(registry: dict, plugin_id: str) -> dict:
    entry = registry["plugins"].get(plugin_id)
    if not entry:
        raise PluginError(f"Plugin '{plugin_id}' is not installed.")
    return entry


# --- generated agent and skill files -------------------------------------------------------

def _secret_rules() -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """(read rules, shell denies) taken from the bundled developer agent; fails closed."""
    path = SCRIPT_DIR.parent / "assets" / "defaults" / "agents" / "developer.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PluginError(f"Cannot load secret-file deny rules: {exc}") from None
    triples = re.findall(
        r'^  - action: "?([^"\n]+?)"?\n    resource: "([^"\n]*)"\n    effect: (allow|deny)$', text, re.M)
    read = [(res, eff) for act, res, eff in triples if act == "read" and res != "*"]
    shell = [(res, eff) for act, res, eff in triples if act == "shell" and eff == "deny"]
    if not {("*.env", "deny"), ("*.env.*", "deny"), ("*.pem", "deny")} <= set(read):
        raise PluginError("Secret-file deny rules are incomplete; refusing to generate agents.")
    return read, shell


def _rule_lines(action: str, resource: str, effect: str) -> list[str]:
    q_action = action if re.match(r"^[a-z_-]+$", action) else json.dumps(action)
    q_res = resource.replace("\\", "\\\\").replace('"', '\\"')
    return [f"  - action: {q_action}", f'    resource: "{q_res}"', f"    effect: {effect}"]


def _tools_for(entry_servers: dict, key: str, server: dict) -> list[str]:
    """Tools to grant: the manifest list is the ceiling; discovery can only narrow it."""
    discovered = (entry_servers.get(key) or {}).get("discovered_tools") or []
    return [t for t in server["tools"] if TOOL_RE.match(t) and (not discovered or t in discovered)]


def _agent_rules(pid: str, manifest: dict, agent: dict, servers: dict) -> list[tuple[str, str, str]]:
    read_rules, shell_denies = _secret_rules()
    rules = [("*", "*", "deny")]
    caps = agent["capabilities"]
    if "read" in caps:
        for tool in ("read", "grep", "glob"):
            rules.append((tool, "*", "allow"))
            rules.extend((tool, res, eff) for res, eff in read_rules)
        if manifest.get("assets_dir"):
            # Re-checked against the installed tree: a symlink must not widen the grant.
            assets_root = str(_inside(STORE_DIR / pid, manifest["assets_dir"]).resolve())
            rules.append(("external_directory", assets_root, "allow"))
            rules.append(("external_directory", f"{assets_root}/*", "allow"))
    if "edit" in caps and agent["edit_globs"]:
        rules.extend(("edit", g, "allow") for g in agent["edit_globs"])
        rules.extend(("edit", res, "deny") for res, eff in read_rules if eff == "deny")
    if "web" in caps:
        rules.extend([("webfetch", "*", "allow"), ("websearch", "*", "allow")])
    if "shell" in caps and agent["shell_commands"]:
        rules.extend(("shell", c, "allow") for c in agent["shell_commands"])
        rules.extend(("shell", res, "deny") for res, _ in shell_denies)
    by_id = {s["id"]: s for s in manifest["mcp"]}
    for mcp_id in agent["mcp"]:
        key = _server_key(pid, mcp_id)
        rules.extend((_mcp_action(key, t), "*", "allow") for t in _tools_for(servers, key, by_id[mcp_id])
                     if t not in (agent.get("denied_tools") or []))
    agents_by_id = {a["id"]: a for a in manifest["agents"]}
    for target in agent.get("subagents") or []:
        if target in agents_by_id:
            t_slug = _agent_slug(pid, target)
            t_name = agents_by_id[target]["name"] or t_slug
            for res in dict.fromkeys((t_name, t_slug)):
                rules.append(("subagent", res, "allow"))
        else:
            rules.append(("subagent", target, "allow"))
    rules.extend(("skill", _skill_slug(pid, s), "allow") for s in agent["skills"])
    return rules


def _placeholders(value: str, entry: dict) -> str:
    """Expand ${PLUGIN_DIR}, ${ASSETS_DIR}, ${RUNTIME_DIR} and ${[runtime:]REQUIREMENT_VAR}."""
    root = STORE_DIR / entry["id"]
    values = {"PLUGIN_DIR": str(root), "RUNTIME_DIR": str(root / ".runtime"),
              "ASSETS_DIR": str(root / (entry["manifest"].get("assets_dir") or "")),
              **(entry.get("runtime_env") or {})}
    return re.sub(r"\$\{(?:runtime:)?([A-Z][A-Z0-9_]*)\}", lambda m: values.get(m.group(1), m.group(0)), value)


def _stamp(content: str) -> str:
    """Add a self-verifying marker so orphaned, unedited plg-* files can be recognised."""
    return content.replace("---\n", f"---\n# harness-generated: {_sha(content)}\n", 1)


def _is_unmodified_generated(path: Path) -> bool:
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeError):
        return False
    match = re.match(r"---\n# harness-generated: ([0-9a-f]{64})\n", text)
    return bool(match) and _sha("---\n" + text[match.end():]) == match.group(1)


def _render(entry: dict) -> dict[str, str]:
    """Return {workspace-relative path: content} for every generated file of one plugin."""
    pid, manifest = entry["id"], entry["manifest"]
    root = STORE_DIR / pid
    servers = entry.get("servers") or {}
    out: dict[str, str] = {}
    for skill in manifest["skills"]:
        source = _inside(root, skill["path"])
        if source.is_dir():
            source = _inside(root, skill["path"].rstrip("/") + "/SKILL.md")
        try:
            body = source.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise PluginError(f"Cannot read skill '{skill['id']}': {exc}") from None
        body = re.sub(r"\A---\r?\n[\s\S]*?\r?\n---[ \t]*(\r?\n|\Z)", "", body).strip()
        slug = _skill_slug(pid, skill["id"])
        out[f".opencode/skills/{slug}/SKILL.md"] = _stamp(
            f"---\nname: {slug}\ndescription: {json.dumps(skill['description'], ensure_ascii=False)}\n---\n\n"
            f"{_placeholders(body, entry)}\n")
    for agent in manifest["agents"]:
        prompt = agent["prompt"]
        if "\n" not in prompt and prompt.endswith(".md") and _inside(root, prompt).is_file():
            prompt = _inside(root, prompt).read_text(encoding="utf-8").strip()
        lines = ["---"]
        if agent["name"]:
            lines.append(f"name: {json.dumps(agent['name'])}")
        lines += [f"description: {json.dumps(agent['description'], ensure_ascii=False)}",
                  f"mode: {agent['mode']}", "request:", "  body:",
                  f"    temperature: {agent['temperature']}", f"    max_tokens: {agent['max_tokens']}",
                  "permissions:"]
        for rule in _agent_rules(pid, manifest, agent, servers):
            lines += _rule_lines(*rule)
        skills = "".join(f"\n- Load the `{_skill_slug(pid, s)}` skill when relevant." for s in agent["skills"])
        lines += ["---", "", _placeholders(prompt, entry) + (f"\n{skills}" if skills else ""), ""]
        out[f".opencode/agents/{_agent_slug(pid, agent['id'])}.md"] = _stamp("\n".join(lines))
    return out


def _generated_path(workspace: Path, rel: str) -> Path:
    """Validate a registry-recorded path and refuse symlinked .opencode components."""
    if not re.fullmatch(r"\.opencode/(agents/plg-[a-z0-9-]+\.md|skills/plg-[a-z0-9-]+/SKILL\.md)", rel):
        raise PluginError(f"Unexpected plugin file path: {rel}")
    path = workspace / rel
    for part in (path, *path.parents):
        if part == workspace:
            break
        if part.is_symlink():
            raise OSError(f"Refusing symlinked path: {part}")
    return path


def _remove_generated(workspace: Path, rel: str) -> None:
    path = _generated_path(workspace, rel)
    path.unlink(missing_ok=True)
    if path.name == "SKILL.md":
        with contextlib.suppress(OSError):
            path.parent.rmdir()


def _backup(pid: str, rel: str, source: Path, stamp: str, log: Optional[Callable] = None) -> None:
    dest = BACKUP_DIR / f"{pid}-{stamp}" / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, dest)
    _say(log, f"Backed up modified file to {dest}")


def _stamp_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def _agent_display_name(path: Path) -> str:
    try:
        head = path.read_text(encoding="utf-8", errors="replace").split("\n---", 1)[0]
    except OSError:
        return path.stem
    match = re.search(r"^name:\s*(.+?)\s*$", head, re.M)
    return match.group(1).strip("\"'") if match else path.stem


def _check_collisions(workspace: Path, registry: dict, pid: str, manifest: dict,
                      rendered: dict[str, str]) -> None:
    owned = set((registry["plugins"].get(pid) or {}).get("files") or {})
    for other_id, other in registry["plugins"].items():
        if other_id != pid and set(other.get("files") or {}) & set(rendered):
            raise PluginError(f"Plugin '{pid}' would overwrite files owned by '{other_id}'.")
    keys = [_server_key(pid, s["id"]) for s in manifest.get("mcp") or []]
    used = {_server_key(other_id, s["id"]) for other_id, other in registry["plugins"].items() if other_id != pid
            for s in (other.get("manifest") or {}).get("mcp") or []}
    if len(set(keys)) != len(keys) or used & set(keys):
        raise PluginError(f"Plugin '{pid}' has an MCP server key that collides with another server.")
    for rel in rendered:
        path = _generated_path(workspace, rel)
        if path.exists() and rel not in owned and not _is_unmodified_generated(path):
            raise PluginError(f"Refusing to overwrite an existing file: {path}")
    mine = {_agent_slug(pid, a["id"]) for a in manifest["agents"]}
    taken = {_agent_display_name(p).lower() for p in (workspace / ".opencode" / "agents").glob("*.md")
             if p.stem not in mine and f".opencode/agents/{p.name}" not in owned}
    for agent in manifest["agents"]:
        name = (agent["name"] or _agent_slug(pid, agent["id"])).lower()
        if name in taken:
            raise PluginError(f"Agent name '{name}' is already used by another agent.")
        taken.add(name)


def _materialize(workspace: Path, entry: dict, log: Optional[Callable] = None) -> None:
    """Write an enabled plugin's files, restoring edits saved by disable(); record hashes."""
    stamp = _stamp_now()
    recorded = entry.get("files") or {}
    rendered = _render(entry)
    files = {}
    for rel, content in rendered.items():
        path = _generated_path(workspace, rel)
        saved = STORE_DIR / entry["id"] / ".disabled" / rel
        files[rel] = _sha(content)
        if saved.is_file():
            content = saved.read_text(encoding="utf-8")
        elif path.is_file() and _file_sha(path) != _sha(content):
            if _file_sha(path) != recorded.get(rel) and not _is_unmodified_generated(path):
                _backup(entry["id"], rel, path, stamp, log)
        _atomic_write(path, content, 0o644)
        saved.unlink(missing_ok=True)
    for rel in set(recorded) - set(rendered):
        path = _generated_path(workspace, rel)
        if path.is_file():
            if _file_sha(path) != recorded[rel]:
                _backup(entry["id"], rel, path, stamp, log)
            _remove_generated(workspace, rel)
    entry["files"] = files


# --- downloads and source resolution -------------------------------------------------------

class _HostRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, hosts: tuple[str, ...]) -> None:
        super().__init__()
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_url(newurl, self.hosts)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _check_url(url: str, hosts: tuple[str, ...]) -> None:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname not in hosts or parsed.username is not None:
        raise PluginError(f"Refusing download from an untrusted host: {parsed.scheme}://{parsed.hostname}")


def _download(url: str, dest: Path, hosts: tuple[str, ...], cap: int, cancel=None,
              progress: Optional[Callable] = None, message: str = "Downloading") -> None:
    _check_url(url, hosts)
    opener = urllib.request.build_opener(_HostRedirectHandler(hosts))
    request = urllib.request.Request(url, headers={"User-Agent": hs.USER_AGENT})
    try:
        with opener.open(request, timeout=30) as response, open(dest, "wb") as fh:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            while chunk := response.read(256 * 1024):
                _check_cancel(cancel)
                done += len(chunk)
                if done > cap:
                    raise PluginError("Download exceeds the size limit.")
                fh.write(chunk)
                if total:
                    _step(progress, min(1.0, done / total), message)
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        raise PluginFetchError(f"Download failed: {getattr(exc, 'reason', exc)}") from None


def _extract_tarball(archive: Path, dest: Path, cancel=None) -> None:
    """Extract regular files only, stripping GitHub's single top-level directory."""
    total = count = 0
    try:
        with tarfile.open(archive, "r:gz") as tar:
            for member in tar:
                _check_cancel(cancel)
                name = PurePosixPath(member.name)
                if name.is_absolute() or ".." in name.parts or "\\" in member.name or ":" in member.name:
                    raise PluginError(f"Unsafe path in archive: {member.name!r}")
                parts = name.parts[1:]
                if not member.isreg() or not parts or parts[0] in (".git", ".runtime", ".disabled"):
                    continue
                count += 1
                total += member.size
                if count > MAX_FILES or total > MAX_TREE_BYTES:
                    raise PluginError("Plugin archive exceeds the size or file-count limit.")
                target = dest.joinpath(*parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                source = tar.extractfile(member)
                with source, open(target, "wb") as fh:
                    shutil.copyfileobj(source, fh)
    except (tarfile.TarError, EOFError, OSError) as exc:
        raise PluginError(f"Cannot extract plugin archive: {exc}") from None


def _copy_tree(source: Path, dest: Path, cancel=None) -> None:
    total = count = 0
    for directory, dirs, files in os.walk(source):
        base = Path(directory)
        dirs[:] = [d for d in dirs if d not in (".git", ".runtime", ".disabled", "__pycache__", "node_modules")
                   and not (base / d).is_symlink()]
        for name in files:
            _check_cancel(cancel)
            item = base / name
            if item.is_symlink() or not item.is_file():
                continue
            count += 1
            total += item.stat().st_size
            if count > MAX_FILES or total > MAX_TREE_BYTES:
                raise PluginError("Plugin directory exceeds the size or file-count limit.")
            target = dest / item.relative_to(source)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(item, target)


def _parse_source(source: str, workspace: Path, local: bool) -> dict:
    """Classify a source as a catalog entry, GitHub repository, or local directory."""
    raw = (source or "").strip()
    if not raw:
        raise PluginError("A plugin source is required.")
    catalog = next((e for e in load_catalog(workspace, include_disabled=True) if e["id"] == raw), None)
    if catalog and catalog.get("disabled"):
        raise PluginError(f"Plugin '{raw}' is currently disabled: {catalog['disabled']}")
    if catalog:
        return {"type": "catalog", "id": raw, "repo": str(catalog.get("repo") or ""),
                "ref": str(catalog.get("ref") or "HEAD"),
                "local_fallback": str(catalog.get("local_fallback") or ""), "local": local}
    if raw.startswith("https://"):
        parsed = urllib.parse.urlsplit(raw)
        parts = [p for p in parsed.path.split("/") if p]
        if parsed.hostname != "github.com" or len(parts) < 2:
            raise PluginError("Only https://github.com/owner/repo URLs are supported.")
        ref = "/".join(parts[3:]) if len(parts) > 3 and parts[2] == "tree" else "HEAD"
        raw = f"{parts[0]}/{parts[1].removesuffix('.git')}@{ref}"
    path = Path(raw).expanduser()
    if local or raw.startswith((".", "/", "~")) or path.is_dir():
        if not path.is_dir():
            raise PluginError(f"Plugin directory not found: {path}")
        return {"type": "local", "path": str(path.resolve())}
    match = REPO_RE.match(raw)
    if not match or ".." in raw:
        raise PluginError(f"Unknown plugin source: {source!r}")
    return {"type": "github", "repo": f"{match[1]}/{match[2]}", "ref": match[3] or "HEAD"}


def _fetch_github(repo: str, ref: str, dest: Path, cancel=None, progress: Optional[Callable] = None) -> None:
    if not REPO_RE.match(f"{repo}@{ref}") or ".." in f"{repo}{ref}":
        raise PluginError(f"Invalid GitHub source: {repo}@{ref}")
    with tempfile.TemporaryDirectory(prefix="harness-plugin-dl.") as tmp:
        archive = Path(tmp) / "plugin.tar.gz"
        _download(f"https://codeload.github.com/{repo}/tar.gz/{urllib.parse.quote(ref)}", archive,
                  SOURCE_HOSTS, MAX_ARCHIVE_BYTES, cancel, progress, "Downloading plugin")
        dest.mkdir(parents=True, exist_ok=True)
        _extract_tarball(archive, dest, cancel)


def _fetch(spec: dict, workspace: Path, dest: Path, cancel=None, progress: Optional[Callable] = None,
           log: Optional[Callable] = None) -> str:
    """Populate dest with plugin files; return where they came from ('github' or 'local')."""
    dest.mkdir(parents=True, exist_ok=True)
    if spec["type"] == "local":
        _copy_tree(Path(spec["path"]), dest, cancel)
        return "local"
    if spec["type"] == "github":
        _fetch_github(spec["repo"], spec["ref"], dest, cancel, progress)
        return "github"
    fallback = None
    if spec.get("local_fallback"):
        fallback = _inside(workspace, spec["local_fallback"])
    if not spec.get("local"):
        try:
            _fetch_github(spec["repo"], spec["ref"], dest, cancel, progress)
            return "github"
        except PluginFetchError as exc:
            if not (fallback and fallback.is_dir()):
                raise
            _say(log, f"GitHub unavailable ({exc}); using bundled copy at {spec['local_fallback']}.")
    if not (fallback and fallback.is_dir()):
        raise PluginError(f"No local copy of plugin '{spec['id']}' is available.")
    _copy_tree(fallback, dest, cancel)
    return "local"


# --- requirements and MCP ------------------------------------------------------------------

def _tool_env() -> dict[str, str]:
    return hs.augmented_env()


def _which(name: str) -> Optional[str]:
    if name == "uvx" and (found := hs.find_uvx()):
        return str(found)
    return shutil.which(name, path=_tool_env()["PATH"])


def _argv(command: list[str]) -> list[str]:
    if hs.IS_WINDOWS and command[0].lower().endswith((".cmd", ".bat")):
        # cmd.exe re-parses the line; list2cmdline quoting does not neutralise these.
        if any(re.search(r'[&|<>^%!"\r\n]', str(a)) for a in command[1:]):
            raise PluginError("Refusing shell metacharacters in arguments to a Windows batch launcher.")
        return ["cmd.exe", "/c", *command]
    return command


def _binary_version(path: str) -> str:
    try:
        result = subprocess.run(_argv([path, "--version"]), capture_output=True, text=True,
                                timeout=20, env=_tool_env(), stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return ""
    match = re.search(r"\d+(\.\d+)*", result.stdout or result.stderr or "")
    return match.group(0) if match else ""


def _version_tuple(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in version.split(".") if p)


def _check_binary(req: dict) -> str:
    path = _which(req["name"])
    if not path:
        raise PluginError(f"Missing required program: {req['name']}")
    if req["min_version"]:
        found = _binary_version(path)
        if not found or _version_tuple(found) < _version_tuple(req["min_version"]):
            raise PluginError(f"{req['name']} {req['min_version']}+ is required (found {found or 'unknown'}).")
    return path


def _find_godot(env_var: str) -> Optional[str]:
    for candidate in (os.environ.get(env_var), _which("godot4"), _which("godot")):
        if candidate and Path(candidate).is_file() and _binary_version(candidate).split(".")[0] == "4":
            return str(Path(candidate).absolute())
    return None


def _download_godot(version: str, root: Path, cancel=None, progress: Optional[Callable] = None,
                    log: Optional[Callable] = None) -> str:
    machine = platform.machine().lower()
    arch = {"x86_64": "x86_64", "amd64": "x86_64", "aarch64": "arm64", "arm64": "arm64"}.get(machine)
    if not (hs.IS_LINUX and arch):
        raise PluginError("Godot 4 was not found. Install it and set GODOT_PATH.")
    name = f"Godot_v{version}-stable_linux.{arch}"
    base = f"https://github.com/godotengine/godot/releases/download/{version}-stable"
    target = root / ".runtime" / "godot" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="harness-godot.") as tmp:
        archive = Path(tmp) / "godot.zip"
        _say(log, f"Downloading Godot {version} from github.com/godotengine/godot")
        _download(f"{base}/{name}.zip", archive, ASSET_HOSTS, MAX_GODOT_BYTES, cancel, progress,
                  "Downloading Godot")
        sums = Path(tmp) / "sums.txt"
        try:
            _download(f"{base}/SHA512-SUMS.txt", sums, ASSET_HOSTS, 1024**2, cancel)
        except PluginFetchError as exc:
            raise PluginError(f"Cannot verify the Godot download; try again or set GODOT_PATH. {exc}") from None
        else:
            digest = hashlib.sha512()
            with open(archive, "rb") as fh:
                while chunk := fh.read(1024**2):
                    digest.update(chunk)
            if f"{digest.hexdigest()}  {name}.zip" not in sums.read_text(encoding="utf-8", errors="replace"):
                raise PluginError("Godot download failed checksum verification.")
        try:
            with zipfile.ZipFile(archive) as zf:
                if zf.getinfo(name).file_size > MAX_GODOT_BYTES:
                    raise PluginError("Godot binary exceeds the size limit.")
                with zf.open(name) as source, open(target, "wb") as fh:
                    shutil.copyfileobj(source, fh)
        except (zipfile.BadZipFile, KeyError) as exc:
            raise PluginError(f"Invalid Godot archive: {exc}") from None
    os.chmod(target, 0o755)
    return str(target)


def _blender_major(path: str) -> int:
    return int(_binary_version(path).split(".")[0] or 0)


def _find_blender(env_var: str) -> Optional[str]:
    candidates = [os.environ.get(env_var), _which("blender")]
    if hs.IS_LINUX:
        candidates.extend(["/snap/bin/blender", "/usr/bin/blender", "/usr/local/bin/blender"])
    elif hs.IS_MACOS:
        candidates.append("/Applications/Blender.app/Contents/MacOS/Blender")
    elif hs.IS_WINDOWS:
        base = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Blender Foundation"
        if base.is_dir():
            candidates.extend(str(p) for p in sorted(base.glob("Blender */blender.exe"), reverse=True))
    for candidate in dict.fromkeys(candidates):
        if candidate and Path(candidate).is_file() and _blender_major(candidate) >= 4:
            return str(Path(candidate).absolute())
    return None


def _extract_blender_archive(archive: Path, dest: Path, is_zip: bool, cancel=None) -> None:
    total = 0
    prefix = None
    links = []
    try:
        with zipfile.ZipFile(archive) if is_zip else tarfile.open(archive, "r|xz") as bundle:
            for count, member in enumerate(bundle.infolist() if is_zip else bundle, 1):
                _check_cancel(cancel)
                name = member.orig_filename if is_zip else member.name
                parts = PurePosixPath(name).parts
                if not parts or name.startswith("/") or ".." in parts or "\\" in name or ":" in name:
                    raise PluginError(f"Unsafe Blender archive path: {name!r}")
                prefix = prefix or parts[0]
                directory = member.is_dir() if is_zip else member.isdir()
                if prefix != parts[0] or (len(parts) == 1 and not directory):
                    raise PluginError("Expected a single Blender archive directory.")
                total += member.file_size if is_zip else member.size
                if count > 25000 or total > MAX_BLENDER_EXTRACTED_BYTES:
                    raise PluginError("Blender archive exceeds the size or file-count limit.")
                if len(parts) == 1:
                    continue
                target = _inside(dest, "/".join(parts[1:]))
                if directory:
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                mode = member.external_attr >> 16 if is_zip else member.mode
                if not is_zip and member.issym():
                    links.append((target, member.linkname))
                    continue
                if (is_zip and mode & 0o170000 == 0o120000) or (not is_zip and not member.isreg()):
                    raise PluginError(f"Unsupported Blender archive entry: {name!r}")
                source = bundle.open(member) if is_zip else bundle.extractfile(member)
                with source, open(target, "xb") as output:
                    shutil.copyfileobj(source, output)
                if not hs.IS_WINDOWS and (not is_zip or mode & 0o777):
                    target.chmod(mode & 0o777)
        # Install library links last so archive writes never traverse them.
        for target, link in links:
            resolved = (target.parent / link).resolve()
            if Path(link).is_absolute() or "\\" in link or ":" in link or not resolved.is_relative_to(dest.resolve()):
                raise PluginError(f"Unsafe Blender archive link: {link!r}")
            target.symlink_to(os.path.relpath(resolved, target.parent))
    except (tarfile.TarError, zipfile.BadZipFile, EOFError, OSError) as exc:
        raise PluginError(f"Cannot extract Blender archive: {exc}") from None


def _download_blender(version: str, root: Path, cancel=None, progress=None, log=None) -> str:
    if not (hs.IS_LINUX or hs.IS_WINDOWS) or platform.machine().lower() not in ("x86_64", "amd64"):
        raise PluginError("Blender 4+ was not found. Install it and set BLENDER_PATH.")
    suffix = "windows-x64.zip" if hs.IS_WINDOWS else "linux-x64.tar.xz"
    filename = f"blender-{version}-{suffix}"
    major_minor = ".".join(version.split(".")[:2])
    mirrors = (f"https://ftp.nluug.nl/pub/graphics/blender/release/Blender{major_minor}",
               f"https://mirrors.ocf.berkeley.edu/blender/release/Blender{major_minor}")
    dest = root / ".runtime" / "blender"
    with tempfile.TemporaryDirectory(prefix="harness-blender.") as tmp:
        archive = Path(tmp) / filename
        for base in mirrors:
            _say(log, f"Downloading Blender {version} from {base}")
            try:
                _download(f"{base}/{filename}", archive, BLENDER_ASSET_HOSTS, MAX_BLENDER_BYTES,
                          cancel, progress, "Downloading Blender")
                break
            except PluginFetchError:
                if base == mirrors[-1]:
                    raise
        sums = Path(tmp) / "sums.txt"
        try:
            _download(f"{base}/blender-{version}.sha256", sums, BLENDER_ASSET_HOSTS, 1024**2, cancel)
        except PluginFetchError:
            _say(log, "WARNING: Blender checksum list unavailable; relying on HTTPS only.")
        else:
            digest = hashlib.sha256()
            with archive.open("rb") as fh:
                while chunk := fh.read(1024**2):
                    _check_cancel(cancel)
                    digest.update(chunk)
            if f"{digest.hexdigest()}  {filename}" not in sums.read_text(encoding="utf-8").splitlines():
                raise PluginError("Blender download failed checksum verification.")
        _extract_blender_archive(archive, dest, hs.IS_WINDOWS, cancel)
    binary = dest / ("blender.exe" if hs.IS_WINDOWS else "blender")
    if not binary.is_file():
        raise PluginError("Blender binary missing from archive.")
    if not hs.IS_WINDOWS:
        os.chmod(binary, 0o755)
    return str(binary)


def _write_wrapper(root: Path, name: str, target: str) -> None:
    bin_dir = root / ".runtime" / "bin"
    if hs.IS_WINDOWS:
        _atomic_write(bin_dir / f"{name}.cmd", f'@echo off\r\n"{target}" %*\r\n', 0o755)
    else:
        _atomic_write(bin_dir / name, f'#!/bin/sh\nexec {shlex.quote(target)} "$@"\n', 0o755)


def _runtime_artifacts(runtime: Path) -> list[str]:
    """Managed entries of a plugin's .runtime folder that survive updates."""
    fixed = ["repos", "mcp", "ready", "legacy-venv-profile"]
    found = [p.name for pattern in ("venv*", "runtime-info*.json") for p in runtime.glob(pattern)]
    return fixed + sorted(found)


def _provision(entry: dict, previous_root: Optional[Path], cancel=None, progress: Optional[Callable] = None,
               log: Optional[Callable] = None) -> None:
    root = STORE_DIR / entry["id"]
    # Move only managed top-level artifacts; internal venv links must survive.
    if previous_root and (previous_root / ".runtime").is_dir() and not (previous_root / ".runtime").is_symlink():
        for name in _runtime_artifacts(previous_root / ".runtime"):
            old = previous_root / ".runtime" / name
            if not old.exists() and not old.is_symlink():
                continue
            if old.is_symlink() and not old.resolve().is_relative_to(previous_root.resolve()):
                raise PluginError(f"Runtime artifact escapes plugin: {old}")
            dest = root / ".runtime" / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists() or dest.is_symlink():
                if dest.is_dir() and not dest.is_symlink():
                    shutil.rmtree(dest)
                else:
                    dest.unlink()
            # npm may modify its prefix during a build. Keep the working copy intact
            # in previous_root until the whole deployment has passed verification.
            if name == "mcp":
                shutil.copytree(old, dest, symlinks=True)
            else:
                shutil.move(str(old), str(dest))
    entry["runtime_env"] = {}
    for req in entry["manifest"]["requires"]:
        _check_cancel(cancel)
        if req["kind"] == "binary":
            _check_binary(req)
            continue
        if req["kind"] == "blender":
            found = _find_blender(req["env_var"])
            if not found and previous_root:
                old = previous_root / ".runtime" / "blender"
                binary = old / ("blender.exe" if hs.IS_WINDOWS else "blender")
                if binary.is_file() and _blender_major(str(binary)) >= 4:
                    dest = root / ".runtime" / "blender"
                    shutil.copytree(old, dest, symlinks=True)
                    found = str(dest / binary.name)
            found = found or _download_blender(req["fallback_version"], root, cancel, progress, log)
            _write_wrapper(root, "blender", found)
            entry["runtime_env"][req["env_var"]] = found
            _say(log, f"Using Blender: {found}")
            continue
        found = _find_godot(req["env_var"])
        if not found:
            old = previous_root / ".runtime" / "godot" if previous_root else None
            if old and old.is_dir():
                shutil.copytree(old, root / ".runtime" / "godot", dirs_exist_ok=True)
                found = next((str(p) for p in (root / ".runtime" / "godot").iterdir()
                              if _binary_version(str(p)).startswith(req["fallback_version"])), None)
            found = found or _download_godot(req["fallback_version"], root, cancel, progress, log)
        _write_wrapper(root, "godot4", found)
        entry["runtime_env"][req["env_var"]] = found
        _say(log, f"Using Godot: {found}")


def _run_cancellable(command: list[str], cwd: Path, timeout: float, cancel=None) -> tuple[int, str]:
    with tempfile.TemporaryFile() as out:
        try:
            proc = subprocess.Popen(_argv(command), cwd=str(cwd), env=_tool_env(), stdin=subprocess.DEVNULL,
                                    stdout=out, stderr=subprocess.STDOUT, start_new_session=not hs.IS_WINDOWS)
        except OSError as exc:
            return 127, str(exc)
        deadline = time.monotonic() + timeout
        try:
            while proc.poll() is None:
                _check_cancel(cancel)
                if time.monotonic() > deadline:
                    return 124, "timed out"
                time.sleep(0.2)
        finally:
            if proc.poll() is None:
                _kill(proc)
        out.seek(0)
        return proc.returncode, out.read()[-2000:].decode("utf-8", "replace")


def _npm_command(server: dict, root: Path, cancel=None, log: Optional[Callable] = None) -> list[str]:
    """Pre-install an npm MCP package so launches are offline; fall back to npx."""
    package = server["package"]
    name = package[:package.rfind("@")] if package.rfind("@") > 0 else package
    prefix = root / ".runtime" / "mcp" / server["id"]
    npm, node, npx = _which("npm"), _which("node"), _which("npx")
    if not (npm and node):
        raise PluginError("Node.js and npm are required for this plugin.")
    prefix.mkdir(parents=True, exist_ok=True)
    _say(log, f"Installing {package}")
    code, output = _run_cancellable(
        [npm, "install", "--no-audit", "--no-fund", "--ignore-scripts", "--prefix", str(prefix), package],
        prefix, NPM_TIMEOUT, cancel)
    if code == 0:
        package_dir = prefix / "node_modules" / name
        try:
            bins = json.loads((package_dir / "package.json").read_text(encoding="utf-8")).get("bin")
            short = name.rsplit("/", 1)[-1]
            if isinstance(bins, str):
                bins = {short: bins}
            bin_name = short if short in bins else next(iter(bins))
            link = prefix / "node_modules" / ".bin" / bin_name
            if hs.IS_WINDOWS:
                return [node, str(_inside(package_dir, bins[bin_name].removeprefix("./")))]
            if link.is_file():
                return [str(link)]
        except (OSError, ValueError, AttributeError, TypeError, StopIteration, KeyError):
            pass
    _say(log, f"WARNING: Could not pre-install {package}; it will be fetched by npx at launch. {output[-300:]}")
    if not npx:
        raise PluginError(f"Cannot install {package} and npx is unavailable.")
    return [npx, "--yes", package]


def _build_servers(entry: dict, cancel=None, log: Optional[Callable] = None) -> None:
    pid = entry["id"]
    root = STORE_DIR / pid
    entry["servers"] = {}
    for server in entry["manifest"]["mcp"]:
        _check_cancel(cancel)
        info = {"mcp_id": server["id"], "status": "Unchecked", "error": "", "discovered_tools": []}
        runner = server["runner"]
        args = [_placeholders(a, entry) for a in server["args"]]
        if runner == "remote":
            info["url"] = server["url"]
        elif runner == "npx":
            info["command"] = [*_npm_command(server, root, cancel, log), *args]
        else:
            tool = _which("uvx" if runner == "uvx" else "node")
            if not tool:
                raise PluginError(f"'{runner}' is required for this plugin.")
            target = server["package"] if runner == "uvx" else str(_inside(root, server["package"]))
            info["command"] = [tool, target, *args]
        entry["servers"][_server_key(pid, server["id"])] = info


def _server_values(entry: dict, server: dict, secrets: dict, *, settings=None,
                   runtime_overrides=None, secret_overrides=None) -> tuple[dict, dict, dict, dict]:
    """Split one server's env and headers into public and secret-bearing values.

    A secret goes where ``${KEY}`` references it; if no server references it, it is
    exposed to every local server of that plugin under its own name.
    """
    manifest = entry["manifest"]
    keys = {s["key"] for s in manifest["secrets"]}
    public_env, secret_env, public_headers, secret_headers = {}, {}, {}, {}

    if settings is None:
        settings = get_plugin_settings(entry["id"], manifest)
    formatted = {k: str(v).lower() if isinstance(v, bool) else str(v) for k, v in settings.items()}

    def place(source: dict, public: dict, private: dict) -> None:
        for name, value in source.items():
            used = [k for k in keys if "${" + k + "}" in value]
            value = _placeholders(value, entry)
            value = re.sub(r"\$\{setting:([A-Z][A-Z0-9_]*)\}", lambda m: formatted.get(m[1], ""), value)
            for key in used:
                value = value.replace("${" + key + "}", secrets.get(key, ""))
            (private if used else public)[name] = value

    place(server["env"], public_env, secret_env)
    place(server["headers"], public_headers, secret_headers)
    referenced = {k for k in keys for s in manifest["mcp"]
                  for v in (*s["env"].values(), *s["headers"].values()) if "${" + k + "}" in v}
    if server["runner"] != "remote":
        public_env.update(entry.get("runtime_env") or {})
        public_env.update(formatted)
        public_env.update(runtime_overrides or {})
        secret_env.update(secret_overrides or {})
        for key in keys - referenced:
            if secrets.get(key):
                secret_env[key] = secrets[key]
    return public_env, secret_env, public_headers, secret_headers


def _kill(proc: subprocess.Popen) -> None:
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        if hs.IS_WINDOWS:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=10)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        proc.kill()
        proc.wait(timeout=5)


def _mcp_handshake(command: list[str], env: dict[str, str], cwd: Path, cancel=None) -> list[str]:
    """Run initialize + tools/list over stdio and return tool names."""
    proc = subprocess.Popen(_argv(command), cwd=str(cwd), env=env, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            start_new_session=not hs.IS_WINDOWS)
    lines: queue.Queue = queue.Queue()

    def reader() -> None:
        with contextlib.suppress(OSError, ValueError):
            for line in proc.stdout:
                lines.put(line)
        lines.put(None)

    threading.Thread(target=reader, daemon=True).start()
    deadline = time.monotonic() + MCP_TIMEOUT

    def send(message: dict) -> None:
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
        proc.stdin.flush()

    def request(number: int, method: str, params: dict) -> dict:
        send({"id": number, "method": method, "params": params})
        while True:
            _check_cancel(cancel)
            if time.monotonic() > deadline:
                raise PluginError(f"MCP server did not answer within {MCP_TIMEOUT:.0f}s.")
            try:
                line = lines.get(timeout=0.2)
            except queue.Empty:
                continue
            if line is None:
                raise PluginError("MCP server exited during the handshake.")
            try:
                reply = json.loads(line)
            except ValueError:
                continue
            if isinstance(reply, dict) and reply.get("id") == number and "method" not in reply:
                if not isinstance(reply.get("result"), dict):
                    raise PluginError(f"MCP {method} failed.")
                return reply["result"]

    try:
        request(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                  "clientInfo": {"name": "harness", "version": hs.HARNESS_VERSION}})
        send({"method": "notifications/initialized"})
        tools: list[str] = []
        params: dict = {}
        for number in range(2, 22):
            result = request(number, "tools/list", params)
            tools += [str(t["name"]) for t in result.get("tools") or [] if isinstance(t, dict) and t.get("name")]
            if not result.get("nextCursor"):
                break
            params = {"cursor": result["nextCursor"]}
        return [t for t in dict.fromkeys(tools) if TOOL_RE.match(t)]
    finally:
        _kill(proc)
        for stream in (proc.stdin, proc.stdout):
            with contextlib.suppress(OSError):
                stream.close()


def _verify_servers(entry: dict, secrets: dict, cancel=None, log: Optional[Callable] = None) -> None:
    by_key = {_server_key(entry["id"], s["id"]): s for s in entry["manifest"]["mcp"]}
    for key, info in entry["servers"].items():
        _check_cancel(cancel)
        if "command" not in info:
            info.update(status="Unchecked", error="")
            continue
        public, private, _, _ = _server_values(entry, by_key[key], secrets)
        env = _tool_env()
        env.update(public)
        env.update(private)
        bin_dir = STORE_DIR / entry["id"] / ".runtime" / "bin"
        env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"
        try:
            if not Path(info["command"][0]).is_file():
                info.update(status="Missing dependency", error=f"Missing: {info['command'][0]}")
                continue
            tools = _mcp_handshake(info["command"], env, STORE_DIR / entry["id"], cancel)
        except (OSError, PluginError) as exc:
            _check_cancel(cancel)
            info.update(status="Failed", error=str(exc))
            _say(log, f"WARNING: MCP '{key}' check failed: {exc}")
        else:
            info.update(status="Ready", error="", discovered_tools=tools)
            _say(log, f"MCP '{key}' ready with {len(tools)} tool(s).")


def _aggregate_status(entry: dict) -> str:
    if not entry.get("enabled"):
        return "Disabled"
    states = {s.get("status") for s in (entry.get("servers") or {}).values()}
    for state in ("Missing dependency", "Failed", "Unchecked"):
        if state in states:
            return state
    return "Ready"


# --- public operations ---------------------------------------------------------------------

def _summary(manifest: dict) -> dict:
    pid = manifest["id"]
    return {
        "id": pid,
        **{k: manifest[k] for k in ("name", "version", "description", "author", "license", "platforms",
                                    "requires", "secrets", "stacks")},
        "agents": [{**{k: a[k] for k in ("id", "name", "description", "mode", "capabilities",
                                          "edit_globs", "shell_commands", "mcp", "skills")},
                    "subagents": list(a.get("subagents") or []),
                    "slug": _agent_slug(pid, a["id"])} for a in manifest["agents"]],
        "skills": [{"id": s["id"], "description": s["description"], "slug": _skill_slug(pid, s["id"])}
                   for s in manifest["skills"]],
        "mcp": [{"id": s["id"], "runner": s["runner"], "package": s.get("url") or s["package"],
                 "args": s["args"], "tools": s["tools"], "server_key": _server_key(pid, s["id"])}
                for s in manifest["mcp"]],
    }


def list_plugins(workspace: Optional[Path] = None) -> list[dict]:
    """Catalog and installed plugins with one unified status."""
    ws = _workspace(workspace)
    installed = load_registry()["plugins"]
    out = []
    catalog = {e["id"]: e for e in load_catalog(ws)}
    for pid in dict.fromkeys([*catalog, *installed]):
        cat, entry = catalog.get(pid), installed.get(pid)
        manifest = _with_custom(pid, entry["manifest"] if entry else _fallback_manifest(cat, ws))
        secrets = _load_secrets().get(pid) or {}
        inst = manifest.get("runtime_installer")
        inst_info = None
        if isinstance(inst, dict):
            inst_info = dict(inst)
            if entry:
                try:
                    inst_info["script_path"] = str(_inside(STORE_DIR / pid, inst["script"]))
                except PluginError:
                    inst_info["script_path"] = ""
        details = {
            "settings": manifest.get("settings") or [], "setting_values": get_plugin_settings(pid, manifest),
            "secrets_configured": sorted(s["key"] for s in manifest.get("secrets", []) if secrets.get(s["key"])),
            "models_count": len(manifest.get("models") or []), "gpu_handoff": bool(manifest.get("gpu_handoff")),
            "runtime_installer": inst_info,
        }
        if not entry:
            out.append({
                **details, "id": pid, "name": cat.get("name") or pid, "version": cat.get("version") or "",
                "description": cat.get("description") or "", "author": cat.get("author") or "",
                "license": cat.get("license") or "", "platforms": cat.get("platforms") or list(PLATFORMS),
                "status": "Available", "mcp_status": "Unchecked", "installed": False, "enabled": False,
                "curated": True, "source": {"type": "catalog", "repo": cat.get("repo", "")},
                "agents": [], "skills": [], "stacks": [], "mcp": [], "secrets": manifest.get("secrets", []), "requires": [], "error": "",
            })
            continue
        item = {**_summary(manifest), **details}
        error = str(entry.get("error") or "")
        if entry.get("enabled"):
            missing = [rel for rel in entry.get("files") or {} if not (ws / rel).is_file()]
            if missing:
                error = f"Missing generated files: {', '.join(missing)} (run sync)."
        mcp_status = _aggregate_status(entry)
        absent = [s["key"] for s in item["secrets"] if s["required"] and not secrets.get(s["key"])]
        gone = [s["command"][0] for s in (entry.get("servers") or {}).values()
                if s.get("command") and not Path(s["command"][0]).is_file()]
        if entry.get("enabled") and (absent or gone):
            mcp_status = "Missing dependency"
            error = error or "Missing: " + ", ".join(absent + gone)
        for server in item["mcp"]:
            info = (entry.get("servers") or {}).get(server["server_key"]) or {}
            server.update(status=info.get("status", "Unchecked"), error=info.get("error", ""),
                          discovered_tools=info.get("discovered_tools") or [])
        item.update(
            status="Error" if error else "Enabled" if entry.get("enabled") else "Disabled",
            mcp_status=mcp_status, installed=True, enabled=bool(entry.get("enabled")),
            curated=cat is not None, source=entry.get("source") or {}, error=error,
            installed_at=entry.get("installed_at", ""), updated_at=entry.get("updated_at", ""),
        )
        out.append(item)
    return out


def get_plugin(plugin_id: str, workspace: Optional[Path] = None) -> Optional[dict]:
    return next((p for p in list_plugins(workspace) if p["id"] == plugin_id), None)


_RUNTIME_BEGIN = "<<<HARNESS_RUNTIME_JSON>>>"
_RUNTIME_END = "<<<END_HARNESS_RUNTIME_JSON>>>"


def run_plugin_runtime_installer(
    pid: str,
    profile: str = "",
    *,
    workspace: Optional[Path] = None,
    log: Optional[Callable[[str], None]] = None,
    cancel=None,
    dry_run: bool = False,
) -> dict:
    """Run an installed plugin's declared runtime_installer script and save its setting_key."""
    _ = _workspace(workspace)
    entry = _require_entry(load_registry(), pid)
    manifest = entry["manifest"]
    inst = manifest.get("runtime_installer")
    if not isinstance(inst, dict):
        raise PluginError(f"Plugin '{pid}' does not declare a runtime_installer.")
    root = STORE_DIR / pid
    script_path = _inside(root, inst["script"])
    if not script_path.is_file():
        raise PluginError(f"Runtime installer script not found: {script_path}")

    profiles = inst.get("profiles") or []
    selected = (profile or "").strip()
    if profiles:
        valid_ids = {p["id"] for p in profiles}
        if not selected:
            selected = profiles[0]["id"]
        elif selected not in valid_ids:
            raise PluginError(
                f"Unknown runtime profile '{selected}' for '{pid}'. "
                f"Valid profiles: {', '.join(sorted(valid_ids))}."
            )

    runtime_dir = root / ".runtime"
    cmd = [sys.executable, str(script_path), "--runtime-dir", str(runtime_dir)]
    if selected:
        cmd.extend(["--profile", selected])
    if dry_run:
        cmd.append("--dry-run")

    env = _tool_env()
    env["PYTHONUNBUFFERED"] = "1"
    proc = subprocess.Popen(
        _argv(cmd),
        cwd=str(root),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        start_new_session=not hs.IS_WINDOWS,
    )
    lines: list[str] = []
    q: queue.Queue = queue.Queue()

    def _reader() -> None:
        try:
            for line in proc.stdout:
                q.put(line)
        finally:
            q.put(None)

    threading.Thread(target=_reader, daemon=True).start()
    try:
        eof = False
        while not eof:
            _check_cancel(cancel)
            try:
                line = q.get(timeout=0.2)
            except queue.Empty:
                continue
            if line is None:
                eof = True
                break
            text = line.rstrip("\r\n")
            lines.append(text)
            if _RUNTIME_BEGIN not in text:
                _say(log, text)
        code = proc.wait(timeout=10)
    except Exception:
        _kill(proc)
        raise
    finally:
        if proc.poll() is None:
            _kill(proc)
        if proc.stdout is not None:
            with contextlib.suppress(OSError):
                proc.stdout.close()

    joined = "\n".join(lines)
    start = joined.rfind(_RUNTIME_BEGIN)
    end = joined.find(_RUNTIME_END, start) if start >= 0 else -1
    result: Optional[dict] = None
    if start >= 0 and end > start:
        try:
            parsed = json.loads(joined[start + len(_RUNTIME_BEGIN):end])
            if isinstance(parsed, dict):
                result = parsed
        except ValueError:
            result = None
    if result is None:
        if code != 0:
            raise PluginError(f"Runtime installer exited with code {code}.")
        raise PluginError("Runtime installer did not return structured result JSON.")
    if not result.get("ok") or code != 0:
        raise PluginError(str(result.get("error") or f"Runtime installer failed (exit {code})."))

    setting_key = inst.get("setting_key") or ""
    python_path = result.get("python_path")
    if not dry_run and setting_key and isinstance(python_path, str) and python_path.strip():
        set_plugin_settings(pid, {setting_key: python_path.strip()})
        result["saved_setting"] = setting_key
    if not dry_run and selected:
        marker = runtime_dir / "ready" / selected
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()
    return result


# Which runtime profile each bundled 3D/audio model family needs.
MODEL_RUNTIME_PROFILES = {
    "gen3d": {"hunyuan3d": "hunyuan3d", "triposr": "triposr", "trellis": "trellis", "triposg": "triposg",
              "sf3d": "stable-fast", "spar3d": "stable-fast", "sdxl-turbo": "hunyuan3d"},
    "genaudio": {"stable-audio": "stable-audio", "stable-audio-3": "stable-audio-3", "audioldm2": "core",
                 "musicgen": "core", "bark": "core", "kokoro": "kokoro"},
}


def model_runtime_profile(model: dict) -> tuple[str, str]:
    """(plugin id, profile) a model needs, or ("", "") when it needs none."""
    pid = model.get("plugin_id") or model.get("plugin") or ""
    profile = MODEL_RUNTIME_PROFILES.get(pid, {}).get(model.get("backend"), "")
    return (pid, profile) if profile else ("", "")


def ensure_model_runtime(model: dict, *, log: Optional[Callable[[str], None]] = None, cancel=None) -> str:
    """Install the dependencies a model needs if they are missing; return the profile installed."""
    pid, profile = model_runtime_profile(model)
    if not pid or pid not in load_registry()["plugins"]:
        return ""
    ready = STORE_DIR / pid / ".runtime" / "ready"
    # SDXL Turbo runs inside whichever 3D runtime exists.
    if (ready / profile).exists() or (model.get("backend") == "sdxl-turbo" and ready.is_dir() and any(ready.iterdir())):
        return ""
    run_plugin_runtime_installer(pid, profile, log=log, cancel=cancel)
    return profile


def resolve_source_preview(source: str, workspace: Optional[Path] = None) -> dict:
    """Fetch into a temporary directory and describe what installing would grant."""
    ws = _workspace(workspace)
    spec = _parse_source(source, ws, False)
    with tempfile.TemporaryDirectory(prefix="harness-plugin-preview.") as tmp:
        origin = _fetch(spec, ws, Path(tmp))
        manifest = _read_manifest(Path(tmp))
    return {**_summary(manifest), "source": {**spec, "origin": origin},
            "curated": spec["type"] == "catalog",
            "installed": manifest["id"] in load_registry()["plugins"]}


def _current_platform() -> str:
    return "windows" if hs.IS_WINDOWS else "darwin" if hs.IS_MACOS else "linux"


def _deploy(spec: dict, ws: Path, registry: dict, previous: Optional[dict], progress, log, cancel,
            secrets: Optional[dict], *, local_refresh: bool = False) -> dict:
    """Build STORE_DIR/<id> and generated files; roll everything back on any failure."""
    STORE_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".staging-", dir=STORE_DIR) as staging:
        staged = Path(staging) / "plugin"
        _step(progress, 0.05, "Fetching plugin")
        origin = _fetch(spec, ws, staged, cancel, progress, log)
        manifest = _read_manifest(staged)
        pid = manifest["id"]
        if previous and pid != previous["id"]:
            raise PluginError(f"Update changes the plugin id from '{previous['id']}' to '{pid}'.")
        if spec["type"] == "catalog" and pid != spec["id"]:
            raise PluginError(f"Catalog entry '{spec['id']}' contains plugin '{pid}'.")
        if not previous and pid in registry["plugins"]:
            raise PluginError(f"Plugin '{pid}' is already installed; use update.")
        if _current_platform() not in manifest["platforms"]:
            raise PluginError(f"Plugin '{pid}' does not support {_current_platform()}.")
        stored = _load_secrets().get(pid) or {}
        declared = {s["key"] for s in manifest["secrets"]}
        values = {k: str(v) for k, v in {**stored, **(secrets or {})}.items() if k in declared and v}
        absent = [s["key"] for s in manifest["secrets"] if s["required"] and s["key"] not in values]
        if absent:
            raise PluginError(f"Required secrets not provided: {', '.join(absent)}")

        root = STORE_DIR / pid
        # Outside the auto-cleaned staging tree: a failed rollback must not delete the only copy.
        old_root = STORE_DIR / f".previous-{pid}-{time.time_ns()}"
        if root.is_symlink():
            raise OSError(f"Refusing symlinked plugin store: {root}")
        entry = {
            "id": pid, "manifest": manifest, "source": {**spec, "origin": origin},
            "enabled": previous.get("enabled", True) if previous else True,
            "installed_at": previous.get("installed_at") if previous else _now(),
            "updated_at": _now(), "error": "", "files": dict(previous.get("files") or {}) if previous else {},
        }
        if local_refresh and previous["source"].get("type") == "local":
            entry["source"] = dict(previous["source"])
        snapshot: dict[str, Optional[bytes]] = {}
        wrote_secrets = False
        # Move the old install aside before the try: rollback deletes whatever is at root.
        if root.exists():
            os.replace(root, old_root)
        try:
            os.replace(staged, root)
            _step(progress, 0.3, "Preparing requirements")
            _provision(entry, old_root if old_root.is_dir() else None, cancel, progress, log)
            _step(progress, 0.55, "Installing MCP servers")
            _build_servers(entry, cancel, log)
            _step(progress, 0.75, "Checking MCP servers")
            _verify_servers(entry, values, cancel, log)
            if local_refresh:
                for sid, old in (previous.get("servers") or {}).items():
                    status = str(old.get("status", "")).lower()
                    if (status and status not in ("failed", "unchecked", "disabled", "unknown")
                            and entry.get("servers", {}).get(sid, {}).get("status") == "Failed"):
                        raise PluginError(f"Previously healthy MCP server '{sid}' failed after refresh.")
            _check_cancel(cancel)
            rendered = _render(entry)
            _check_collisions(ws, registry, pid, manifest, rendered)
            for rel in {*rendered, *entry["files"]}:
                path = _generated_path(ws, rel)
                snapshot[rel] = path.read_bytes() if path.is_file() else None
            _step(progress, 0.9, "Writing agents and skills")
            if entry["enabled"]:
                _materialize(ws, entry, log)
            else:
                saved = old_root / ".disabled"
                for rel, digest in (previous.get("files") or {}).items():
                    if (saved / rel).is_file():
                        _backup(pid, rel, saved / rel, _stamp_now(), log)
                entry["files"] = {rel: _sha(text) for rel, text in rendered.items()}
            # Provisioning takes minutes; keep any secret changed in the meantime.
            with _file_lock(SECRETS_FILE):
                latest = _read_store(SECRETS_FILE).get(pid) or {}
                merged = {k: str(v) for k, v in {**latest, **(secrets or {})}.items() if k in declared and v}
                _store_secrets(pid, merged)
            stored, wrote_secrets = latest, True
            registry["plugins"][pid] = entry
            _save_registry(registry)
        except BaseException:
            # Each step is independent so one failure cannot skip restoring the install.
            for rel, data in snapshot.items():
                path = ws / rel
                try:
                    if data is None:
                        _remove_generated(ws, rel)
                    else:
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(data)
                except (OSError, PluginError) as exc:
                    _say(log or print, f"WARNING: Rollback could not restore {rel}: {exc}")
            try:
                if wrote_secrets:
                    _store_secrets(pid, stored or None)
            except OSError as exc:
                _say(log or print, f"WARNING: Rollback could not restore plugin secrets: {exc}")
            try:
                # Put moved runtimes back before rolling the install back.
                for name in _runtime_artifacts(root / ".runtime"):
                    artifact = root / ".runtime" / name
                    saved = old_root / ".runtime" / name
                    if (artifact.exists() or artifact.is_symlink()) and old_root.is_dir() \
                            and not saved.exists() and not saved.is_symlink():
                        saved.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(artifact), str(saved))
                shutil.rmtree(root, ignore_errors=True)
                if old_root.exists():
                    os.replace(old_root, root)
            except OSError as exc:
                _say(log or print, f"WARNING: Rollback incomplete ({exc}). Previous install preserved at {old_root}")
            raise
        shutil.rmtree(old_root, ignore_errors=True)
    _step(progress, 1.0, "Done")
    return entry


def install(source: str, workspace: Optional[Path] = None, progress: Optional[Callable] = None,
            log: Optional[Callable] = None, cancel=None, local: bool = False,
            secrets: Optional[dict] = None) -> dict:
    ws = _workspace(workspace)
    with _file_lock(REGISTRY_FILE):
        entry = _deploy(_parse_source(source, ws, local), ws, _read_registry(), None,
                        progress, log, cancel, secrets)
    return get_plugin(entry["id"], ws)


def update(plugin_id: str, workspace: Optional[Path] = None, progress: Optional[Callable] = None,
           log: Optional[Callable] = None, cancel=None) -> dict:
    ws = _workspace(workspace)
    with _file_lock(REGISTRY_FILE):
        registry = _read_registry()
        previous = _require_entry(registry, plugin_id)
        spec = {k: v for k, v in (previous.get("source") or {}).items() if k != "origin"}
        if spec.get("type") == "catalog":
            spec = _parse_source(plugin_id, ws, bool(spec.get("local")))
            if (previous.get("source", {}).get("origin") == "local"
                    and spec.get("local_fallback") and _inside(ws, spec["local_fallback"]).is_dir()):
                spec["local"] = True
        if not spec.get("type"):
            raise PluginError(f"Plugin '{plugin_id}' has no recorded source.")
        _deploy(spec, ws, registry, previous, progress, log, cancel, None)
    return get_plugin(plugin_id, ws)


def _content_digest(root: Path) -> str:
    """Hash deployable source files in a stable order, excluding generated state."""
    digest = hashlib.sha256()
    for directory, dirs, files in os.walk(root):
        base = Path(directory)
        dirs[:] = sorted(d for d in dirs
                         if d not in (".runtime", "__pycache__", ".git", ".disabled", "node_modules")
                         and not (base / d).is_symlink())
        for name in sorted(files):
            path = base / name
            if name in (".runtime", "__pycache__", ".git", ".disabled") or name.endswith(".pyc") or path.is_symlink() or not path.is_file():
                continue
            rel = path.relative_to(root).as_posix().encode()
            data = path.read_bytes()
            digest.update(len(rel).to_bytes(8, "big") + rel)
            digest.update(len(data).to_bytes(8, "big") + data)
    return digest.hexdigest()


def refresh_local_plugins(workspace: Optional[Path] = None, log: Optional[Callable] = None) -> list[str]:
    """Refresh installed local sources without attempting a network fetch."""
    ws = _workspace(workspace)
    refreshed = []
    with _file_lock(REGISTRY_FILE):
        registry = _read_registry()
        for pid, previous in list(registry["plugins"].items()):
            spec = dict(previous.get("source") or {})
            if spec.pop("origin", None) != "local":
                continue
            if spec.get("type") == "catalog":
                rel = spec.get("local_fallback")
                if not rel or not _inside(ws, rel).is_dir():
                    continue
                spec["local"] = True
                path = _inside(ws, rel)
            elif spec.get("type") == "local":
                bundled = _inside(ws, f"plugins/{pid}")
                path = bundled if bundled.is_dir() else Path(spec.get("path", "")).expanduser()
                if not spec.get("path") or not path.is_dir():
                    continue
                spec["path"] = str(path.resolve())
            else:
                continue
            try:
                installed = STORE_DIR / pid
                if installed.is_dir() and _content_digest(path) == _content_digest(installed):
                    continue
                _deploy(spec, ws, registry, previous, None, log, None, None, local_refresh=True)
            except (PluginError, OSError) as exc:
                _say(log or print, f"WARNING: Could not refresh local plugin '{pid}': {exc}")
                continue
            refreshed.append(pid)
    return refreshed


def enable(plugin_id: str, workspace: Optional[Path] = None) -> dict:
    ws = _workspace(workspace)
    with _file_lock(REGISTRY_FILE):
        registry = _read_registry()
        entry = _require_entry(registry, plugin_id)
        _check_collisions(ws, registry, plugin_id, entry["manifest"], _render(entry))
        _materialize(ws, entry)
        entry["enabled"] = True
        _save_registry(registry)
    return get_plugin(plugin_id, ws)


def disable(plugin_id: str, workspace: Optional[Path] = None) -> dict:
    """Remove generated files, keeping the owner's edits for the next enable."""
    ws = _workspace(workspace)
    with _file_lock(REGISTRY_FILE):
        registry = _read_registry()
        entry = _require_entry(registry, plugin_id)
        for rel, digest in (entry.get("files") or {}).items():
            path = _generated_path(ws, rel)
            if path.is_file() and _file_sha(path) != digest and not _is_unmodified_generated(path):
                saved = STORE_DIR / plugin_id / ".disabled" / rel
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, saved)
            _remove_generated(ws, rel)
        entry["enabled"] = False
        _save_registry(registry)
    return get_plugin(plugin_id, ws)


def uninstall(plugin_id: str, workspace: Optional[Path] = None, force: bool = False) -> dict:
    """Remove a plugin. Modified files are always backed up; force skips per-file errors."""
    ws = _workspace(workspace)
    _slug(plugin_id, "Plugin id")
    removed, backed_up = [], []
    with _file_lock(REGISTRY_FILE):
        registry = _read_registry()
        entry = registry["plugins"].get(plugin_id)
        if not entry and not force:
            raise PluginError(f"Plugin '{plugin_id}' is not installed.")
        stamp = _stamp_now()
        for rel, digest in ((entry or {}).get("files") or {}).items():
            try:
                path = _generated_path(ws, rel)
                saved = STORE_DIR / plugin_id / ".disabled" / rel
                if saved.is_file():
                    _backup(plugin_id, rel, saved, stamp)
                    backed_up.append(rel)
                if not path.is_file():
                    continue
                if _file_sha(path) != digest and not _is_unmodified_generated(path):
                    _backup(plugin_id, rel, path, stamp)
                    backed_up.append(rel)
                _remove_generated(ws, rel)
                removed.append(rel)
            except (OSError, PluginError):
                if not force:
                    raise
        root = STORE_DIR / plugin_id
        if root.is_symlink():
            root.unlink()
        elif root.exists():
            shutil.rmtree(root, ignore_errors=force)
        _store_secrets(plugin_id, None)
        registry["plugins"].pop(plugin_id, None)
        _save_registry(registry)
    return {"id": plugin_id, "removed": removed, "backed_up": backed_up,
            "backup_dir": str(BACKUP_DIR / f"{plugin_id}-{stamp}") if backed_up else ""}


def doctor(plugin_id: str, workspace: Optional[Path] = None, log: Optional[Callable] = None) -> dict:
    ws = _workspace(workspace)
    problems: list[str] = []
    with _file_lock(REGISTRY_FILE):
        registry = _read_registry()
        entry = _require_entry(registry, plugin_id)
        for req in entry["manifest"]["requires"]:
            try:
                if req["kind"] == "binary":
                    _check_binary(req)
                elif req["kind"] == "godot4":
                    path = (entry.get("runtime_env") or {}).get(req["env_var"], "")
                    if not path or _binary_version(path).split(".")[0] != "4":
                        raise PluginError("Godot 4 is missing; run update to provision it.")
                elif req["kind"] == "blender":
                    path = (entry.get("runtime_env") or {}).get(req["env_var"], "")
                    if not path or not Path(path).is_file() or _blender_major(path) < 4:
                        raise PluginError("Blender 4+ is missing; run update to provision it.")
            except PluginError as exc:
                problems.append(str(exc))
        secrets = _load_secrets().get(plugin_id) or {}
        problems += [f"Missing secret: {s['key']}" for s in entry["manifest"]["secrets"]
                     if s["required"] and not secrets.get(s["key"])]
        _verify_servers(entry, secrets, log=log)
        problems += [f"MCP {k}: {s['error']}" for k, s in entry["servers"].items() if s.get("error")]
        if entry.get("enabled"):
            recorded = entry.get("files") or {}
            for rel, content in _render(entry).items():
                path = _generated_path(ws, rel)
                if not path.is_file():
                    problems.append(f"Missing file: {rel}")
                elif _file_sha(path) == recorded.get(rel) and recorded.get(rel) != _sha(content):
                    # Unedited file with stale permissions (new tool list): refresh it.
                    _atomic_write(path, content, 0o644)
                    recorded[rel] = _sha(content)
                elif _file_sha(path) != recorded.get(rel):
                    _say(log, f"Note: {rel} was modified locally.")
        entry["error"] = ""
        _save_registry(registry)
    for problem in problems:
        _say(log, problem)
    return {**get_plugin(plugin_id, ws), "problems": problems, "ok": not problems}


def sync(workspace: Optional[Path] = None) -> list[str]:
    """Restore missing or stale unedited files and drop orphaned unedited plg-* files."""
    ws = _workspace(workspace)
    actions: list[str] = []
    if not REGISTRY_FILE.is_file() and not any((ws / ".opencode").glob("*/plg-*")):
        return actions
    with _file_lock(REGISTRY_FILE):
        registry = _read_registry()
        keep: set[str] = set()
        changed = False
        for pid, entry in registry["plugins"].items():
            if not entry.get("enabled"):
                continue
            keep.update(entry.get("files") or {})
            try:
                for rel, content in _render(entry).items():
                    path = _generated_path(ws, rel)
                    keep.add(rel)
                    recorded = entry.setdefault("files", {}).get(rel)
                    if path.is_file() and (_file_sha(path) == _sha(content) or not (
                            _file_sha(path) == recorded or _is_unmodified_generated(path))):
                        continue
                    _atomic_write(path, content, 0o644)
                    entry["files"][rel] = _sha(content)
                    changed = True
                    actions.append(f"Restored {rel}")
            except (OSError, PluginError) as exc:
                entry["error"] = str(exc)
                changed = True
                actions.append(f"Plugin '{pid}': {exc}")
        candidates = [*(ws / ".opencode" / "agents").glob("plg-*.md"),
                      *(ws / ".opencode" / "skills").glob("plg-*/SKILL.md")]
        for path in candidates:
            rel = path.relative_to(ws).as_posix()
            if rel not in keep and _is_unmodified_generated(path):
                with contextlib.suppress(OSError, PluginError):
                    _remove_generated(ws, rel)
                    actions.append(f"Removed orphaned {rel}")
        if changed:
            _save_registry(registry)
    return actions


# --- launch integration --------------------------------------------------------------------

def _enabled_entries() -> list[dict]:
    return [e for e in load_registry()["plugins"].values() if e.get("enabled")]


def get_plugin_stacks() -> dict[str, dict]:
    stacks: dict[str, dict] = {}
    for entry in _enabled_entries():
        pid = entry["id"]
        own = {a["id"] for a in entry["manifest"]["agents"]}
        for stack in entry["manifest"]["stacks"]:
            sid = stack["id"]
            if sid in STOCK_STACK_IDS or sid in stacks:
                sid = f"plg-{pid}-{sid}"
            active = tuple(_agent_slug(pid, a) if a in own else a for a in stack["active_agents"])
            default = stack["default_agent"]
            default = _agent_slug(pid, default) if default in own else default
            stacks[sid] = {
                "id": sid, "label": stack["label"],
                "short_desc": stack["short_desc"] or f"{len(active)} agent(s), default {default}",
                "default_agent": default, "active_agents": active, "api_agents": (),
                "local_slots": stack["local_slots"], "supports_hybrid": False, "plugin_id": pid,
            }
    return stacks


def get_enabled_plugin_agents() -> list[dict]:
    return [{"plugin_id": e["id"], "id": a["id"], "slug": _agent_slug(e["id"], a["id"]),
             "name": a["name"] or _agent_slug(e["id"], a["id"]), "mode": a["mode"],
             "description": a["description"]}
            for e in _enabled_entries() for a in e["manifest"]["agents"]]


def _permission_block(text: str) -> str:
    head = text.split("\n---", 1)[0]
    return head.partition("\npermissions:\n")[2].strip()


def allowed_mcp_actions_for_agent(agent_path: Path) -> set[str]:
    """Actions Harness itself granted to an enabled plugin agent.

    Empty unless the file's permissions block is exactly what Harness generates (the prompt
    may be edited). Includes webfetch/websearch for 'web' agents, whose '*' resource the
    custom-agent wildcard check would otherwise reject.
    """
    path = Path(agent_path)
    for entry in _enabled_entries():
        rel = f".opencode/agents/{path.name}"
        if rel not in (entry.get("files") or {}):
            continue
        try:
            expected = _render(entry)[rel]
            actual = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        except (OSError, UnicodeError, KeyError, PluginError):
            return set()
        if _permission_block(actual) != _permission_block(expected):
            return set()
        for agent in entry["manifest"]["agents"]:
            if _agent_slug(entry["id"], agent["id"]) == path.stem:
                granted = {act for act, _, eff in
                           _agent_rules(entry["id"], entry["manifest"], agent, entry.get("servers") or {})
                           if eff == "allow" and act.startswith("plg-")}
                return granted | ({"webfetch", "websearch"} if "web" in agent["capabilities"] else set())
    return set()


def apply_runtime(config: dict, env: dict, workspace: Optional[Path] = None, *,
                  gpu_control=None, run_mode="local", models_dir=None, media_models=None,
                  clone_bases: Optional[dict[str, str]] = None) -> dict:
    """Overlay enabled plugins onto a launch config and child environment.

    Mutates ``config`` and ``env``. Secrets are never placed in either: merge the returned
    ``secret_config`` into the private 0600 OPENCODE_CONFIG file. ``roster`` holds lines for
    execution.md.
    """
    ws = _workspace(workspace)
    result: dict = {"secret_config": {}, "roster": []}
    entries = _enabled_entries()
    if not entries:
        return result
    all_secrets = _load_secrets()
    agents = config.get("agents") or {}
    agents_dir = ws / ".opencode" / "agents"
    clones = clone_bases or {}

    def active(name: str) -> Optional[dict]:
        item = agents.get(name)
        return item if isinstance(item, dict) and not item.get("disabled") else None

    def active_for_slug(slug: str, display_name: str = "") -> list[tuple[str, dict]]:
        found: list[tuple[str, dict]] = []
        seen: set[str] = set()
        if display_name:
            item = active(display_name)
            if item is not None:
                found.append((display_name, item))
                seen.add(display_name)
        for clone_name, base_slug in clones.items():
            if base_slug == slug and clone_name not in seen:
                item = active(clone_name)
                if item is not None:
                    found.append((clone_name, item))
                    seen.add(clone_name)
        return found

    coordinators: list[dict] = []
    for c_slug in ("chief-of-staff", "dual-chief"):
        for _cname, c_obj in active_for_slug(c_slug, _agent_display_name(agents_dir / f"{c_slug}.md")):
            coordinators.append(c_obj)
    solos = [s_obj for _sname, s_obj in active_for_slug("solo", _agent_display_name(agents_dir / "solo.md"))]
    path_dirs: list[str] = []

    def grant(agent: dict, action: str, resource: str) -> None:
        agent.setdefault("permissions", []).append({"action": action, "resource": resource, "effect": "allow"})

    for entry in entries:
        pid, manifest = entry["id"], entry["manifest"]
        restricted = media_models is not None and pid in ("gen3d", "genaudio")
        secrets = all_secrets.get(pid) or {}
        settings = get_plugin_settings(pid, manifest)
        runtime_overrides, secret_overrides = {}, {}
        if manifest.get("models") or manifest.get("gpu_handoff"):
            runtime_overrides["HARNESS_RUN_MODE"] = str(run_mode or "local")
            if models_dir:
                runtime_overrides["HARNESS_MODELS_DIR"] = str(models_dir)
        if (manifest.get("gpu_handoff") and isinstance(gpu_control, dict)
                and gpu_control.get("url") and gpu_control.get("token")):
            runtime_overrides["HARNESS_GPU_CONTROL_URL"] = str(gpu_control["url"])
            secret_overrides["HARNESS_GPU_CONTROL_TOKEN"] = str(gpu_control["token"])
        bin_dir = STORE_DIR / pid / ".runtime" / "bin"
        if bin_dir.is_dir():
            path_dirs.append(str(bin_dir))
        env.update(entry.get("runtime_env") or {})
        by_key = {_server_key(pid, s["id"]): s for s in manifest["mcp"]}
        for key, info in (entry.get("servers") or {}).items():
            server = by_key.get(key)
            if not server:
                continue
            public_env, secret_env, headers, secret_headers = _server_values(
                entry, server, secrets, settings=settings, runtime_overrides=runtime_overrides,
                secret_overrides=secret_overrides)
            custom = load_custom_media_models(pid) if pid in MEDIA_BACKENDS and "url" not in info else []
            if custom:
                public_env["HARNESS_CUSTOM_MODELS"] = json.dumps(custom)
            if restricted:
                selected = media_models.get(pid, [])
                local_ids = [mid for mid in selected if not mid.startswith("byo-")]
                public_env["HARNESS_STACK_MODELS"] = ",".join(local_ids) or "none"
                public_env[pid.upper() + "_DEFAULT_MODEL"] = next(iter(local_ids), "")
                provider = str(settings.get(pid.upper() + "_BYO_PROVIDER", ""))
                if settings.get(pid.upper() + "_BACKEND") == "byo" and f"byo-{provider}" in selected:
                    public_env["HARNESS_STACK_PROVIDER"] = provider
            if "url" in info:
                definition = {"type": "remote", "url": info["url"]}
                field, public, private = "headers", headers, secret_headers
            else:
                command = info.get("command") or []
                if not command or not Path(command[0]).is_file():
                    hs.notice(f"WARNING: Plugin MCP '{key}' is unavailable; run plugin doctor.", file=sys.stderr)
                    continue
                try:
                    definition = {"type": "local", "command": _argv(command)}
                except PluginError as exc:
                    hs.notice(f"WARNING: Plugin MCP '{key}' is unavailable: {exc}", file=sys.stderr)
                    continue
                field, public, private = "environment", public_env, secret_env
            if public:
                definition[field] = public
            config.setdefault("mcp", {}).setdefault("servers", {})[key] = definition
            if private:
                fragment = result["secret_config"].setdefault("mcp", {}).setdefault("servers", {})
                fragment[key] = {**definition, field: {**public, **private}}
            for solo in solos:
                for tool in _tools_for(entry.get("servers") or {}, key, server):
                    grant(solo, _mcp_action(key, tool), "*")
        for solo in solos:
            for skill in manifest["skills"]:
                grant(solo, "skill", _skill_slug(pid, skill["id"]))
        agents_by_id = {a["id"]: a for a in manifest["agents"]}
        for agent in manifest["agents"]:
            a_slug = _agent_slug(pid, agent["id"])
            a_name = agent["name"] or a_slug
            active_instances = active_for_slug(a_slug, a_name)
            if not active_instances:
                continue
            for _inst_name, inst_obj in active_instances:
                for target in agent.get("optional_subagents", []):
                    display = _agent_display_name(agents_dir / f"{target}.md")
                    target_matches = active_for_slug(target, display)
                    if active(target) is not None or target_matches:
                        resources: list[str] = [target, display]
                        for t_name, _t_obj in target_matches:
                            resources.append(t_name)
                        for resource in dict.fromkeys(resources):
                            if AGENT_NAME_RE.fullmatch(resource) or SLUG_RE.fullmatch(resource):
                                grant(inst_obj, "subagent", resource)
                for target in agent.get("subagents", []):
                    target_agent = agents_by_id.get(target)
                    if not target_agent:
                        continue
                    t_slug = _agent_slug(pid, target)
                    t_base_name = target_agent["name"] or t_slug
                    for t_name, t_obj in active_for_slug(t_slug, t_base_name):
                        if t_name != config.get("default_agent") and target_agent["mode"] != "subagent":
                            t_obj["mode"] = "subagent"
        rt_env = entry.get("runtime_env") or {}
        rt_pairs = ", ".join(f"{k}=`{v}`" for k, v in rt_env.items() if v)
        rt_note = f" (installed runtime: {rt_pairs})" if rt_pairs else ""
        for agent in manifest["agents"]:
            slug = _agent_slug(pid, agent["id"])
            name = agent["name"] or slug
            if not (agents_dir / f"{slug}.md").is_file():
                continue
            is_prompter = agent["id"] == "prompter" or agent["id"].endswith("-prompter")
            if is_prompter and agent["mode"] == "primary":
                continue
            for inst_name, inst_obj in active_for_slug(slug, name):
                if inst_name == config.get("default_agent"):
                    continue
                is_clone = inst_name != name
                label_note = f" (instance of `{name}`)" if is_clone else ""
                result["roster"].append(
                    f"- Plugin agent `{inst_name}` ({manifest['name']}){label_note}: {agent['description']}{rt_note}"
                )
                if coordinators and inst_name != config.get("default_agent"):
                    if agent["mode"] != "subagent" and not agent.get("subagents") and not agent.get("optional_subagents"):
                        inst_obj["mode"] = "subagent"
                    for coordinator in coordinators:
                        for resource in dict.fromkeys((inst_name, slug)):
                            grant(coordinator, "subagent", resource)
    if path_dirs:
        env["PATH"] = os.pathsep.join([*path_dirs, *([env["PATH"]] if env.get("PATH") else [])])
    return result


def factory_reset_plugins(workspace: Optional[Path] = None) -> None:
    """Remove all plugin state and generated files. Backups of edited files are kept."""
    ws = _workspace(workspace)
    with _file_lock(REGISTRY_FILE):
        for pid in list(load_registry()["plugins"]):
            uninstall(pid, ws, force=True)
        sync(ws)
        if STORE_DIR.is_symlink():
            STORE_DIR.unlink()
        else:
            shutil.rmtree(STORE_DIR, ignore_errors=True)
        # Lock files stay: removing one lets a waiting writer and a new one both "hold" it.
        with _file_lock(SETTINGS_FILE), _file_lock(SECRETS_FILE):
            for path in (REGISTRY_FILE, SECRETS_FILE, SETTINGS_FILE):
                path.unlink(missing_ok=True)
