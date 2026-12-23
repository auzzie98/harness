#!/usr/bin/env python3
"""Cross-platform launcher, BYO-API configurator, and interactive menu for Harness.

Uses Python 3 standard library only. Works identically on Linux and Windows.
"""

from __future__ import annotations

import atexit
import getpass
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import harness_setup as hs  # noqa: E402

WORKSPACE = hs.get_workspace(__file__)
DEFAULT_PROJECTS_DIR = WORKSPACE.parent.parent
ENV_FILE = Path.home() / ".config" / "opencode" / "cloud-coder.env"
SERVER_MODELS_URL = "http://127.0.0.1:8080/v1/models"
SERVER_LOG = Path(tempfile.gettempdir()) / "harness-server.log"

PREFERRED_LOCAL_DEFAULTS = ("qwen4-35b", "gemma-4-12b", "qwen3.5-9b", "gemma-4-e4b")

_SERVER_PROC: Optional[subprocess.Popen] = None
_RUNTIME_CONFIG_DIR: Optional[Path] = None
_PAUSE_ON_ERROR = False


def usage() -> None:
    print(
        """Usage: harness [--dir <path>] [--local-model <id>] [--api-model <id>] [--pause-on-error] [command]

Commands:
  (no args)   Open interactive menu (auto-runs first-run setup if needed)
  local       Launch 100% local harness (parallel slots, API disabled)
  api         Launch hybrid harness (your configured API for Developer + local team)
  setup       Run/re-run environment installer and starter model setup
  models      Browse & download starter Qwen/Gemma models from Hugging Face
  doctor      Show environment, runtime, and installed model diagnostics
  settings    Configure your optional BYO API, default local model, and folders
  -h, --help  Show this help message

Options:
  --dir, --project <path>  Target project directory to open in OpenCode
  --local-model <id>       Override the active local model for this run
  --api-model <id>         Override the configured cloud API model for 'api' mode
  --pause-on-error         Wait for Enter before closing on non-zero exit (TTY only)"""
    )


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


def load_env_vars() -> dict[str, str]:
    cfg = {
        "CLOUD_CODER_API_KEY": "",
        "CLOUD_CODER_BASE_URL": "",
        "CLOUD_CODER_MODEL": "",
        "LOCAL_MODEL_ID": "",
        "PROJECTS_DIR": "",
        "MODELS_DIR": "",
    }
    if not ENV_FILE.is_file():
        return cfg
    try:
        for line in ENV_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if stripped.startswith("export "):
                stripped = stripped[len("export ") :].strip()
            if "=" not in stripped:
                continue
            key, raw_val = stripped.split("=", 1)
            key = key.strip()
            if key in cfg:
                cfg[key] = _unquote_env_value(raw_val)
    except OSError:
        pass
    return cfg


def save_env_vars(cfg: dict[str, str]) -> None:
    ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"export CLOUD_CODER_API_KEY={_shell_quote(cfg.get('CLOUD_CODER_API_KEY', ''))}",
        f"export CLOUD_CODER_BASE_URL={_shell_quote(cfg.get('CLOUD_CODER_BASE_URL', ''))}",
        f"export CLOUD_CODER_MODEL={_shell_quote(cfg.get('CLOUD_CODER_MODEL', ''))}",
        f"export LOCAL_MODEL_ID={_shell_quote(cfg.get('LOCAL_MODEL_ID', ''))}",
        f"export PROJECTS_DIR={_shell_quote(cfg.get('PROJECTS_DIR', str(DEFAULT_PROJECTS_DIR)))}",
        f"export MODELS_DIR={_shell_quote(cfg.get('MODELS_DIR', str(hs.default_models_dir())))}",
    ]
    content = "\n".join(lines) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".cloud-coder.env.", dir=str(ENV_FILE.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        if not hs.IS_WINDOWS:
            os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, ENV_FILE)
        if not hs.IS_WINDOWS:
            os.chmod(ENV_FILE, 0o600)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def get_models_dir(cfg: dict[str, str]) -> Path:
    raw = cfg.get("MODELS_DIR", "").strip()
    return Path(os.path.expanduser(raw)) if raw else hs.default_models_dir()


def get_projects_dir(cfg: dict[str, str]) -> Path:
    raw = cfg.get("PROJECTS_DIR", "").strip()
    return Path(os.path.expanduser(raw)) if raw else DEFAULT_PROJECTS_DIR


def is_valid_http_url(url: str) -> bool:
    return bool(re.match(r"^https?://[^\s\"'\\`]+$", url.strip()))


def api_key_is_set(cfg: dict[str, str]) -> bool:
    key = cfg.get("CLOUD_CODER_API_KEY", "").strip()
    return bool(key) and key != "PASTE_YOUR_KEY_HERE"


def api_is_configured(cfg: dict[str, str], override_model: str = "") -> bool:
    model = (override_model or cfg.get("CLOUD_CODER_MODEL", "")).strip()
    return api_key_is_set(cfg) and is_valid_http_url(cfg.get("CLOUD_CODER_BASE_URL", "")) and bool(model)


def _persist_default_local_model(model_id: str) -> None:
    cfg = load_env_vars()
    models_dir = get_models_dir(cfg)
    current = cfg.get("LOCAL_MODEL_ID", "").strip()
    current_obj = hs.get_model_by_id(current) if current else None
    if current_obj is None or not hs.is_model_installed(current_obj, models_dir):
        cfg["LOCAL_MODEL_ID"] = model_id
        save_env_vars(cfg)


def cleanup_server() -> None:
    global _SERVER_PROC
    proc = _SERVER_PROC
    _SERVER_PROC = None
    if proc is None:
        return
    if proc.poll() is None:
        print(f"\nStopping local model server (PID {proc.pid}) to free VRAM...")
        try:
            proc.terminate()
            for _ in range(15):
                if proc.poll() is not None:
                    break
                time.sleep(1)
            if proc.poll() is None:
                proc.kill()
        except OSError:
            pass


def cleanup_runtime() -> None:
    global _RUNTIME_CONFIG_DIR
    rdir = _RUNTIME_CONFIG_DIR
    _RUNTIME_CONFIG_DIR = None
    if rdir is not None and rdir.is_dir():
        shutil.rmtree(rdir, ignore_errors=True)


def _signal_handler(signum, _frame) -> None:
    cleanup_runtime()
    cleanup_server()
    sys.exit(128 + signum)


atexit.register(cleanup_runtime)
atexit.register(cleanup_server)
for _sig_name in ("SIGINT", "SIGTERM", "SIGHUP"):
    _sig = getattr(signal, _sig_name, None)
    if _sig is not None:
        try:
            signal.signal(_sig, _signal_handler)
        except (ValueError, OSError):
            pass


def get_running_model_ids() -> Optional[list[str]]:
    """Return list of model IDs served on 127.0.0.1:8080, or None if unreachable."""
    try:
        with urllib.request.urlopen(SERVER_MODELS_URL, timeout=2) as resp:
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


def _tail_log(path: Path, lines: int = 20) -> str:
    try:
        data = path.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(data[-lines:])
    except OSError:
        return "(no log output)"


def ensure_local_server(model: dict, models_dir: Path, slots: int) -> None:
    global _SERVER_PROC
    model_id = model["id"]
    running_ids = get_running_model_ids()
    if running_ids is not None:
        if model_id in running_ids:
            print(f"Reusing already-running local model server ({model_id}) on http://127.0.0.1:8080")
            return
        served = ", ".join(running_ids) if running_ids else "unknown"
        print(
            f"ERROR: Port 8080 is already serving a different model ({served}); "
            f"cannot launch '{model_id}'.\nStop the running llama-server first, then retry.",
            file=sys.stderr,
        )
        sys.exit(1)

    if model["kind"] == "launcher":
        key = "single_launcher" if slots == 1 else "parallel_launcher"
        lpath = hs.launcher_path(model.get(key))
        if lpath is None or not lpath.is_file():
            print(f"ERROR: Launcher script is missing: {lpath}", file=sys.stderr)
            sys.exit(1)
        cmd = [str(lpath)]
        env = hs.augmented_env()
        print(f"Starting local model server ({model['label']}) via {lpath} ...")
    else:
        mpath = hs.model_file_path(model, models_dir)
        if mpath is None or not mpath.is_file() or mpath.stat().st_size == 0:
            print(f"ERROR: Model file is missing or empty: {mpath}", file=sys.stderr)
            sys.exit(1)
        runtime = hs.find_llama_runtime()
        if runtime is None:
            print("ERROR: llama.cpp server binary not found. Run 'harness setup' to install it.", file=sys.stderr)
            sys.exit(1)
        cmd_prefix, extra_env, rt_label = runtime
        ctx_total = int(model["single_ctx"]) if slots == 1 else int(model["parallel_ctx"]) * slots
        threads = hs.detect_threads()
        cmd = list(cmd_prefix) + [
            "--model",
            str(mpath),
            "--alias",
            model_id,
            "--host",
            "127.0.0.1",
            "--port",
            "8080",
            "--ctx-size",
            str(ctx_total),
            "--threads",
            str(threads),
            "--threads-batch",
            str(threads),
            "--batch-size",
            "512",
            "--ubatch-size",
            "256",
            "--parallel",
            str(slots),
            "--kv-unified",
            "--slot-prompt-similarity",
            "0.5",
            "--flash-attn",
            "on",
            "--cache-type-k",
            "q8_0",
            "--cache-type-v",
            "q8_0",
            "--fit",
            "on",
            "--fit-target",
            "1024",
            "--jinja",
        ]
        mcp_cfg_raw = os.environ.get("HARNESS_LLAMA_MCP_CONFIG", "").strip()
        mcp_cfg = Path(os.path.expanduser(mcp_cfg_raw)) if mcp_cfg_raw else (Path.home() / "AI" / "mcp" / "servers.json")
        if mcp_cfg.is_file():
            cmd.extend(["--mcp-servers-config", str(mcp_cfg)])
        cmd.extend(model.get("extra_flags") or [])
        env = hs.augmented_env()
        env.update(extra_env)
        print(f"Starting local model server ({model['label']}, ctx {ctx_total}, slots {slots}) via {rt_label} ...")

    SERVER_LOG.parent.mkdir(parents=True, exist_ok=True)
    log_fh = open(SERVER_LOG, "w", encoding="utf-8", errors="replace")
    try:
        _SERVER_PROC = subprocess.Popen(cmd, stdout=log_fh, stderr=subprocess.STDOUT, env=env)
    except OSError as exc:
        log_fh.close()
        print(f"ERROR: Failed to launch llama.cpp server: {exc}", file=sys.stderr)
        sys.exit(1)
    log_fh.close()
    print(f"Server log: {SERVER_LOG} (PID {_SERVER_PROC.pid})")

    max_wait = 120
    for waited in range(max_wait):
        if get_running_model_ids() is not None:
            print(f"Local model server is ready on http://127.0.0.1:8080 ({waited}s).")
            return
        if _SERVER_PROC.poll() is not None:
            print(
                f"ERROR: Local model server exited before becoming ready. Last 20 lines of {SERVER_LOG}:\n"
                + _tail_log(SERVER_LOG, 20),
                file=sys.stderr,
            )
            _SERVER_PROC = None
            sys.exit(1)
        if waited == 0 or waited % 10 == 0:
            print(f"Waiting for local model server... ({waited}s/{max_wait}s)")
        time.sleep(1)

    print(
        f"ERROR: Timed out after {max_wait}s waiting for http://127.0.0.1:8080.\n"
        f"Last 20 lines of {SERVER_LOG}:\n" + _tail_log(SERVER_LOG, 20),
        file=sys.stderr,
    )
    sys.exit(1)


def _discover_agent_names() -> list[str]:
    agents_dir = WORKSPACE / ".opencode" / "agents"
    names = sorted(p.stem for p in agents_dir.glob("*.md"))
    return names if names else ["chief-of-staff", "developer", "reviewer", "researcher"]


def _patch_prompter_copy(prompter_path: Path, workspace: Path) -> None:
    """Resolve brain/ paths and external_directory allowlist in runtime prompter.md copy."""
    try:
        text = prompter_path.read_text(encoding="utf-8")
    except OSError:
        return

    brain_dir = (workspace / "brain").resolve()
    brain_str = str(brain_dir)
    if not hs.IS_WINDOWS:
        brain_str = brain_dir.as_posix()

    # Ensure external_directory permits the actual workspace brain path even if folder is renamed.
    perm_entry = (
        f'  - action: external_directory\n    resource: "{brain_str}"\n    effect: allow\n'
        f'  - action: external_directory\n    resource: "{brain_str}/*"\n    effect: allow\n'
    )
    if brain_str not in text and "  - action: external_directory" in text:
        idx = text.find("  - action: external_directory")
        text = text[:idx] + perm_entry + text[idx:]

    # Rewrite relative prose references to brain/{index,models,gotchas}.md (not permission globs).
    for name in ("index.md", "models.md", "gotchas.md"):
        abs_file = f"{brain_str}/{name}"
        text = re.sub(rf"(?<![\w/\\])brain/{re.escape(name)}", lambda _m, r=abs_file: r, text)

    try:
        prompter_path.write_text(text, encoding="utf-8")
    except OSError:
        pass


def prepare_runtime_config_dir(workspace: Path) -> Path:
    """Copy agents & user OpenCode preferences into a temp config dir (no symlinks for Windows)."""
    global _RUNTIME_CONFIG_DIR
    cleanup_runtime()
    rdir = Path(tempfile.mkdtemp(prefix="harness-config."))
    _RUNTIME_CONFIG_DIR = rdir

    src_agents = workspace / ".opencode" / "agents"
    dst_agents = rdir / "agents"
    if src_agents.is_dir():
        shutil.copytree(src_agents, dst_agents)
        prompter_copy = dst_agents / "prompter.md"
        if prompter_copy.is_file():
            _patch_prompter_copy(prompter_copy, workspace)

    pref_dirs = [Path.home() / ".config" / "opencode"]
    if hs.IS_WINDOWS and os.environ.get("APPDATA"):
        pref_dirs.append(Path(os.environ["APPDATA"]) / "opencode")

    for fname in ("opencode.json", "opencode.jsonc", "cli.json", "service.json"):
        for pdir in pref_dirs:
            src = pdir / fname
            if src.is_file() and not (rdir / fname).exists():
                try:
                    shutil.copy2(src, rdir / fname)
                except OSError:
                    pass
    return rdir


def build_local_config(target_dir: Path, model: dict) -> str:
    model_id = model["id"]
    local_ref = f"local/{model_id}"
    agent_names = _discover_agent_names()
    cfg: dict = {
        "model": {"providerID": "local", "model": model_id},
        "providers": {
            "local": {
                "models": {
                    model_id: {
                        "modelID": model_id,
                        "name": model["label"],
                        "capabilities": {"tools": True, "input": ["text"], "output": ["text"]},
                        "limit": {"context": int(model["parallel_ctx"]), "output": 8192},
                    }
                }
            }
        },
        "agents": {name: {"model": local_ref} for name in agent_names},
    }
    if target_dir.resolve() != WORKSPACE.resolve():
        cfg["instructions"] = [str(WORKSPACE / "AGENTS.md")]
    return json.dumps(cfg)


def build_api_config(target_dir: Path, local_model: dict, api_model: str, base_url: str) -> str:
    local_id = local_model["id"]
    local_ref = f"local/{local_id}"
    agent_names = _discover_agent_names()
    agents = {
        name: {"model": f"cloud/{api_model}" if name == "developer" else local_ref}
        for name in agent_names
    }
    cfg: dict = {
        "model": {"providerID": "local", "model": local_id},
        "providers": {
            "local": {
                "models": {
                    local_id: {
                        "modelID": local_id,
                        "name": local_model["label"],
                        "capabilities": {"tools": True, "input": ["text"], "output": ["text"]},
                        "limit": {"context": int(local_model["single_ctx"]), "output": 8192},
                    }
                }
            },
            "cloud": {
                "name": "Custom OpenAI-Compatible API",
                "package": "@opencode/ai/providers/openai-compatible",
                "env": ["CLOUD_CODER_API_KEY"],
                "settings": {
                    "baseURL": base_url,
                    "headerTimeout": 300000,
                    "chunkTimeout": 600000,
                },
                "models": {
                    api_model: {
                        "modelID": api_model,
                        "name": api_model,
                        "capabilities": {"tools": True, "input": ["text"], "output": ["text"]},
                        "limit": {"context": 131072, "output": 8192},
                    }
                },
            },
        },
        "agents": agents,
    }
    if target_dir.resolve() != WORKSPACE.resolve():
        cfg["instructions"] = [str(WORKSPACE / "AGENTS.md")]
    return json.dumps(cfg)


def _run_opencode(target_dir: Path, cfg_json: str, api_key: str) -> int:
    opencode_bin = hs.find_opencode()
    if opencode_bin is None:
        print("ERROR: OpenCode binary not found. Run 'harness setup' to install it.", file=sys.stderr)
        return 1

    env = hs.augmented_env(extra_paths=[WORKSPACE / "bin"])
    env["CLOUD_CODER_API_KEY"] = api_key
    env["OPENCODE_CONFIG_CONTENT"] = cfg_json

    if hs.IS_WINDOWS and opencode_bin.suffix.lower() in (".cmd", ".bat"):
        cmd = ["cmd.exe", "/c", str(opencode_bin), "--standalone"]
    else:
        cmd = [str(opencode_bin), "--standalone"]

    if target_dir.resolve() == WORKSPACE.resolve():
        return subprocess.call(cmd, cwd=str(WORKSPACE), env=env)

    rdir = prepare_runtime_config_dir(WORKSPACE)
    env["OPENCODE_CONFIG_DIR"] = str(rdir)
    env["OPENCODE_CONFIG"] = str(WORKSPACE / "opencode.jsonc")
    try:
        return subprocess.call(cmd, cwd=str(target_dir), env=env)
    finally:
        cleanup_runtime()


def ensure_ready_for_launch(allow_interactive: bool = True) -> bool:
    cfg = load_env_vars()
    models_dir = get_models_dir(cfg)
    ready = hs.env_is_ready()
    has_models = len(hs.get_installed_models(models_dir)) > 0
    if ready and has_models:
        return True
    if not allow_interactive or not sys.stdin.isatty():
        if not ready:
            print("ERROR: OpenCode and/or llama.cpp are not installed yet. Run 'harness setup'.", file=sys.stderr)
        elif not has_models:
            print("ERROR: No local models installed yet. Run 'harness models' or 'harness setup'.", file=sys.stderr)
        return False

    hs.run_setup_wizard(WORKSPACE, models_dir, on_model_installed=_persist_default_local_model, force=False)
    cfg = load_env_vars()
    models_dir = get_models_dir(cfg)
    return hs.env_is_ready() and len(hs.get_installed_models(models_dir)) > 0


def resolve_active_local_model(cli_model_id: str, cfg: dict[str, str], allow_download_prompt: bool) -> dict:
    models_dir = get_models_dir(cfg)
    if cli_model_id:
        model = hs.get_model_by_id(cli_model_id)
        if model is None:
            print(f"ERROR: Unknown local model id: {cli_model_id}", file=sys.stderr)
            print("Available local models:", file=sys.stderr)
            for m in hs.LOCAL_MODELS:
                tag = " [starter]" if m.get("starter") else ""
                print(f"  - {m['id']} ({m['label']}){tag}", file=sys.stderr)
            sys.exit(1)
        if not hs.is_model_installed(model, models_dir):
            if model.get("starter") and allow_download_prompt and sys.stdin.isatty():
                print(f"\n'{model['label']}' is not downloaded yet (~{model['size_gib']:.2f} GiB).")
                ans = input("Download it from Hugging Face now? [Y/n]: ").strip().lower()
                if ans in ("", "y", "yes"):
                    if hs.download_model(model, models_dir):
                        _persist_default_local_model(model["id"])
                        return model
                    sys.exit(1)
            msg = f"ERROR: Model '{model['id']}' is not installed in {models_dir}."
            if model.get("starter"):
                msg += " Run 'harness models' to download it."
            print(msg, file=sys.stderr)
            sys.exit(1)
        return model

    saved_id = cfg.get("LOCAL_MODEL_ID", "").strip()
    if saved_id:
        saved = hs.get_model_by_id(saved_id)
        if saved and hs.is_model_installed(saved, models_dir):
            return saved

    for pref in PREFERRED_LOCAL_DEFAULTS:
        m = hs.get_model_by_id(pref)
        if m and hs.is_model_installed(m, models_dir):
            return m

    installed = hs.get_installed_models(models_dir)
    if installed:
        return installed[0]

    print("ERROR: No local models installed. Run 'harness models' or 'harness setup'.", file=sys.stderr)
    sys.exit(1)


def resolve_target_dir(raw: str) -> Optional[Path]:
    expanded = os.path.expanduser(raw.strip())
    if not expanded:
        return None
    p = Path(expanded)
    if not p.is_dir():
        print(f"ERROR: Project directory does not exist: {raw}", file=sys.stderr)
        return None
    return p.resolve()


def init_target_dir_for_cli(cli_target_dir: str) -> Path:
    if cli_target_dir:
        resolved = resolve_target_dir(cli_target_dir)
        if resolved is None:
            sys.exit(1)
        return resolved
    cwd = Path.cwd().resolve()
    if cwd == Path.home().resolve():
        if sys.stdin.isatty():
            chosen = project_menu_select_only()
            if chosen is None:
                sys.exit(0)
            return chosen
        return WORKSPACE.resolve()
    return cwd


def probe_api_models(base_url: str, api_key: str) -> tuple[bool, list[str], str]:
    """Test an OpenAI-compatible API endpoint via GET /models."""
    endpoint = base_url.rstrip("/") + "/models"
    req = urllib.request.Request(
        endpoint,
        headers={
            "Authorization": f"Bearer {api_key}",
            "User-Agent": hs.USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        return (False, [], f"HTTP {exc.code}: {exc.reason}")
    except Exception as exc:
        return (False, [], str(exc))

    models: list[str] = []
    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and item.get("id"):
                    mid = str(item["id"])
                    if mid not in models:
                        models.append(mid)
    models.sort()
    return (True, models[:25], f"Connected ({len(models)} model(s) listed)")


def configure_api_wizard() -> bool:
    """Guided 3-step end-user BYO-API setup."""
    cfg = load_env_vars()
    print("\n=== Configure Your Own OpenAI-Compatible API (BYO-API) ===")
    print("Stored locally in:")
    print(f"  {ENV_FILE} (private file, never inside the repo)")
    print("Examples: https://api.openai.com/v1, https://openrouter.ai/api/v1, etc.\n")

    current_url = cfg.get("CLOUD_CODER_BASE_URL", "")
    url_prompt = f"1) API Base URL [{current_url}]: " if current_url else "1) API Base URL: "
    new_url = input(url_prompt).strip() or current_url
    if not is_valid_http_url(new_url):
        print("Invalid URL. Must start with http:// or https:// and contain no spaces or quotes.")
        return False

    key_hint = " (leave blank to keep current)" if api_key_is_set(cfg) else ""
    new_key = getpass.getpass(f"2) API Key{key_hint} (input hidden): ").strip()
    if not new_key:
        if api_key_is_set(cfg):
            new_key = cfg["CLOUD_CODER_API_KEY"]
        else:
            print("API key cannot be empty. Cancelled.")
            return False

    available_models: list[str] = []
    test_ans = input("Test connection and list available models? [Y/n]: ").strip().lower()
    if test_ans in ("", "y", "yes"):
        print(f"Checking {new_url.rstrip('/')}/models ...")
        ok, found, msg = probe_api_models(new_url, new_key)
        print(f"  {msg}")
        if ok and found:
            available_models = found
            print("")
            for idx, mid in enumerate(available_models, start=1):
                print(f"  {idx:2d}) {mid}")
            print("")
        elif not ok:
            cont = input("Connection check failed. Save manually anyway? [y/N]: ").strip().lower()
            if cont not in ("y", "yes"):
                return False

    current_model = cfg.get("CLOUD_CODER_MODEL", "")
    if available_models:
        model_prompt = (
            f"3) Developer Model ID or number [1-{len(available_models)}] [{current_model}]: "
            if current_model
            else f"3) Developer Model ID or number [1-{len(available_models)}]: "
        )
    else:
        model_prompt = f"3) Developer Model ID [{current_model}]: " if current_model else "3) Developer Model ID: "

    chosen = input(model_prompt).strip()
    if chosen.isdigit() and available_models:
        idx = int(chosen)
        if 1 <= idx <= len(available_models):
            new_model = available_models[idx - 1]
        else:
            print("Invalid model number. Cancelled.")
            return False
    else:
        new_model = chosen or current_model

    if not new_model:
        print("Model ID cannot be empty. Cancelled.")
        return False

    cfg["CLOUD_CODER_BASE_URL"] = new_url.rstrip("/")
    cfg["CLOUD_CODER_API_KEY"] = new_key
    cfg["CLOUD_CODER_MODEL"] = new_model
    save_env_vars(cfg)
    print(f"\nSaved BYO-API configuration to {ENV_FILE}:")
    print(f"  Base URL: {cfg['CLOUD_CODER_BASE_URL']}")
    print(f"  Model:    {cfg['CLOUD_CODER_MODEL']}")
    print("  API Key:  SET (hidden)")
    return True


def launch_local(target_dir: Path, model: dict) -> int:
    cfg = load_env_vars()
    models_dir = get_models_dir(cfg)
    ensure_local_server(model, models_dir, slots=2)
    cfg_json = build_local_config(target_dir, model)
    print(f"Project: {target_dir.name} ({target_dir})")
    print(f"Launching OpenCode in 100% LOCAL mode ({model['id']}, ctx {model['parallel_ctx']}/slot)...")
    return _run_opencode(target_dir, cfg_json, api_key="")


def launch_api(target_dir: Path, local_model: dict, override_api_model: str = "") -> int:
    cfg = load_env_vars()
    if not api_is_configured(cfg, override_api_model):
        if sys.stdin.isatty():
            print("\nOptional cloud API is not configured yet.")
            ans = input("Set up your own OpenAI-compatible API now? [Y/n]: ").strip().lower()
            if ans in ("", "y", "yes"):
                if not configure_api_wizard():
                    return 1
                cfg = load_env_vars()
            else:
                return 1
        else:
            print(
                f"ERROR: BYO-API is not configured in {ENV_FILE}.\n"
                "Run 'harness settings' to set API Base URL, API Key, and Developer Model ID.",
                file=sys.stderr,
            )
            return 1

    api_model = (override_api_model or cfg["CLOUD_CODER_MODEL"]).strip()
    base_url = cfg["CLOUD_CODER_BASE_URL"].strip()
    models_dir = get_models_dir(cfg)

    ensure_local_server(local_model, models_dir, slots=1)
    cfg_json = build_api_config(target_dir, local_model, api_model, base_url)
    print(f"Project: {target_dir.name} ({target_dir})")
    print(f"Launching OpenCode in API mode (developer: cloud/{api_model}, local team: {local_model['id']})...")
    return _run_opencode(target_dir, cfg_json, api_key=cfg["CLOUD_CODER_API_KEY"])


def _change_api_key() -> None:
    new_key = getpass.getpass("Enter new API key (input hidden): ").strip()
    if not new_key:
        print("API key cannot be empty. No change made.")
        return
    cfg = load_env_vars()
    cfg["CLOUD_CODER_API_KEY"] = new_key
    save_env_vars(cfg)
    print(f"API key updated in {ENV_FILE}.")


def _change_api_url() -> None:
    new_url = input("Enter API Base URL (e.g. https://api.openai.com/v1): ").strip()
    if not is_valid_http_url(new_url):
        print("Invalid URL. Must start with http:// or https:// and contain no spaces or quotes.")
        return
    cfg = load_env_vars()
    cfg["CLOUD_CODER_BASE_URL"] = new_url.rstrip("/")
    save_env_vars(cfg)
    print(f"API Base URL updated to: {cfg['CLOUD_CODER_BASE_URL']}")


def _change_api_model() -> None:
    new_model = input("Enter Developer API Model ID: ").strip()
    if not new_model:
        print("Model ID cannot be empty. No change made.")
        return
    cfg = load_env_vars()
    cfg["CLOUD_CODER_MODEL"] = new_model
    save_env_vars(cfg)
    print(f"API Developer Model ID updated to: {cfg['CLOUD_CODER_MODEL']}")


def _test_saved_api() -> None:
    cfg = load_env_vars()
    if not api_key_is_set(cfg) or not is_valid_http_url(cfg.get("CLOUD_CODER_BASE_URL", "")):
        print("Set both API Base URL and API Key first.")
        return
    print(f"Checking {cfg['CLOUD_CODER_BASE_URL'].rstrip('/')}/models ...")
    ok, found, msg = probe_api_models(cfg["CLOUD_CODER_BASE_URL"], cfg["CLOUD_CODER_API_KEY"])
    print(f"Result: {msg}")
    if ok and found:
        print("Sample models:")
        for mid in found[:10]:
            print(f"  - {mid}")


def _clear_api_settings() -> None:
    ans = input("Clear saved API Key, Base URL, and Model ID? [y/N]: ").strip().lower()
    if ans not in ("y", "yes"):
        return
    cfg = load_env_vars()
    cfg["CLOUD_CODER_API_KEY"] = ""
    cfg["CLOUD_CODER_BASE_URL"] = ""
    cfg["CLOUD_CODER_MODEL"] = ""
    save_env_vars(cfg)
    print("Saved API settings cleared.")


def _change_default_local_model() -> None:
    cfg = load_env_vars()
    models_dir = get_models_dir(cfg)
    installed = hs.get_installed_models(models_dir)
    if not installed:
        print("No local models installed yet. Use 'harness models' to download a starter model.")
        return
    print("\nInstalled local models:")
    for idx, m in enumerate(installed, start=1):
        print(f"  {idx}) {m['id']} — {m['label']}")
    choice = input(f"Select default local model [1-{len(installed)}]: ").strip()
    if not choice.isdigit() or not (1 <= int(choice) <= len(installed)):
        print("Invalid selection. No change made.")
        return
    selected = installed[int(choice) - 1]
    cfg["LOCAL_MODEL_ID"] = selected["id"]
    save_env_vars(cfg)
    print(f"Default local model updated to: {selected['id']} ({selected['label']})")


def _change_projects_dir() -> None:
    raw = input(f"Enter default projects directory (current: {get_projects_dir(load_env_vars())}): ").strip()
    if not raw:
        print("No change made.")
        return
    resolved = resolve_target_dir(raw)
    if resolved is None:
        return
    cfg = load_env_vars()
    cfg["PROJECTS_DIR"] = str(resolved)
    save_env_vars(cfg)
    print(f"Default projects directory updated to: {resolved}")


def _change_models_dir() -> None:
    raw = input(f"Enter models storage directory (current: {get_models_dir(load_env_vars())}): ").strip()
    if not raw:
        print("No change made.")
        return
    target = Path(os.path.expanduser(raw))
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"ERROR: Could not create/access {target}: {exc}")
        return
    cfg = load_env_vars()
    cfg["MODELS_DIR"] = str(target.resolve())
    save_env_vars(cfg)
    print(f"Models storage directory updated to: {cfg['MODELS_DIR']}")


def settings_menu() -> None:
    while True:
        cfg = load_env_vars()
        key_status = "SET" if api_key_is_set(cfg) else "NOT SET"
        url_status = cfg.get("CLOUD_CODER_BASE_URL") or "NOT SET"
        model_status = cfg.get("CLOUD_CODER_MODEL") or "NOT SET"
        local_status = cfg.get("LOCAL_MODEL_ID") or "(auto)"
        proj_dir = get_projects_dir(cfg)
        models_dir = get_models_dir(cfg)

        print("\n=== Harness Settings ===")
        print(f"API Key:        {key_status}")
        print(f"API Base URL:   {url_status}")
        print(f"API Model ID:   {model_status}")
        print(f"Local Model:    {local_status}")
        print(f"Projects Dir:   {proj_dir}")
        print(f"Models Dir:     {models_dir}")
        print(f"Config File:    {ENV_FILE}")
        print("")
        print("  1) Guided BYO-API setup (Base URL + Key + Model + test)")
        print("  2) Change API key")
        print("  3) Change API Base URL")
        print("  4) Change API Developer model ID")
        print("  5) Test API connection")
        print("  6) Clear saved API settings")
        print("  7) Change default local model")
        print("  8) Change projects directory")
        print("  9) Change models storage directory")
        print(" 10) Back")
        choice = input("Choose [1-10]: ").strip()
        if choice == "1":
            configure_api_wizard()
        elif choice == "2":
            _change_api_key()
        elif choice == "3":
            _change_api_url()
        elif choice == "4":
            _change_api_model()
        elif choice == "5":
            _test_saved_api()
        elif choice == "6":
            _clear_api_settings()
        elif choice == "7":
            _change_default_local_model()
        elif choice == "8":
            _change_projects_dir()
        elif choice == "9":
            _change_models_dir()
        elif choice == "10":
            return
        else:
            print("Invalid option.")


def print_banner() -> None:
    print(
        """
 _  _   _   ___ _  _ ___ ___ ___
| || | /_\\ | _ \\ \\| | __/ __/ __|
| __ |/ _ \\|   / .` | _|\\__ \\__ \\
|_||_/_/ \\_\\_|_\\_|\\_|___|___/___/

     agentic terminal platform (beta)"""
    )


def format_ctx(ctx: int) -> str:
    return f"{ctx // 1024}K" if ctx % 1024 == 0 else str(ctx)


def discover_projects() -> tuple[list[str], list[Path], Path]:
    cfg = load_env_vars()
    projects_root = get_projects_dir(cfg)
    ws_real = WORKSPACE.resolve()
    ws_parent_real = ws_real.parent

    labels: list[str] = []
    paths: list[Path] = []
    if projects_root.is_dir():
        try:
            entries = sorted(
                (p for p in projects_root.iterdir() if p.is_dir() and not p.name.startswith(".")),
                key=lambda p: p.name,
            )
            for p in entries:
                rp = p.resolve()
                if rp == ws_parent_real or rp == ws_real:
                    continue
                labels.append(rp.name)
                paths.append(rp)
        except OSError:
            pass
    else:
        print(f"NOTE: Projects directory does not exist: {projects_root} (change it in Settings).", file=sys.stderr)

    labels.append(f"Agent Harness ({ws_real.name})  [harness repo]")
    paths.append(ws_real)
    return labels, paths, projects_root


def prompt_custom_project() -> Optional[Path]:
    raw = input("Enter project directory path (blank to cancel): ").strip()
    if not raw:
        return None
    return resolve_target_dir(raw)


def project_menu_select_only() -> Optional[Path]:
    while True:
        labels, paths, root = discover_projects()
        count = len(paths)
        custom_opt = count + 1
        quit_opt = count + 2
        print(f"\nSelect a project to work on ({root}):\n")
        for idx, (lbl, pth) in enumerate(zip(labels, paths), start=1):
            print(f"  {idx:2d}) {lbl:<42s} {pth}")
        print(f"\n  {custom_opt:2d}) Custom directory path...")
        print(f"  {quit_opt:2d}) Quit")
        choice = input(f"Choose [1-{quit_opt}]: ").strip()
        if not choice.isdigit():
            print("Invalid option.")
            continue
        n = int(choice)
        if 1 <= n <= count:
            return paths[n - 1]
        if n == custom_opt:
            chosen = prompt_custom_project()
            if chosen is not None:
                return chosen
        elif n == quit_opt:
            return None
        else:
            print("Invalid option.")


def harness_menu(target_dir: Path, local_model: dict) -> tuple[str, int]:
    """Return (action, exit_code) where action is 'exit', 'back_model', or 'back_project'."""
    while True:
        cfg = load_env_vars()
        if api_is_configured(cfg):
            api_status = f"[{cfg['CLOUD_CODER_MODEL']}]"
        else:
            api_status = "[not configured — setup now]"

        print(f"\n=== Harness — {local_model['label']} ({local_model['id']}) ===")
        print(f"Project: {target_dir.name} ({target_dir})\n")
        print(f"  1) Local harness (all agents on local/{local_model['id']}, API disabled)")
        print(f"  2) API coder harness (custom API for Developer + local/{local_model['id']} team) {api_status}")
        print("  3) Back (pick another local model)")
        print("  4) Back (pick another project)")
        print("  5) Settings")
        print("  6) Quit")
        choice = input("Choose [1-6]: ").strip()
        if choice == "1":
            return ("exit", launch_local(target_dir, local_model))
        if choice == "2":
            return ("exit", launch_api(target_dir, local_model))
        if choice == "3":
            return ("back_model", 0)
        if choice == "4":
            return ("back_project", 0)
        if choice == "5":
            settings_menu()
        elif choice == "6":
            return ("exit", 0)
        else:
            print("Invalid option.")


def _visible_models_for_menu(models_dir: Path) -> list[tuple[dict, bool]]:
    """Show all installed models plus any not-yet-installed starter models."""
    items: list[tuple[dict, bool]] = []
    for m in hs.LOCAL_MODELS:
        installed = hs.is_model_installed(m, models_dir)
        if installed or m.get("starter"):
            items.append((m, installed))
    return items


def model_menu(target_dir: Path) -> tuple[str, int]:
    """Return (action, exit_code) where action is 'exit' or 'back_project'."""
    while True:
        cfg = load_env_vars()
        models_dir = get_models_dir(cfg)
        items = _visible_models_for_menu(models_dir)
        count = len(items)
        download_opt = count + 1
        setup_opt = count + 2
        back_opt = count + 3
        settings_opt = count + 4
        quit_opt = count + 5

        print_banner()
        print(f"\nProject: {target_dir.name} ({target_dir})\n")
        print("Select a local model:\n")
        print(f"  {'#':<3s} {'Model':<25s} {'Status':<20s} {'Speed':<10s} {'Reasoning':<10s} {'Orch':<10s} {'Review':<10s} Ctx")
        print("  " + "-" * 102)
        for idx, (m, installed) in enumerate(items, start=1):
            status = "[Ready]" if installed else f"[Download · {m['size_gib']:.2f}G]"
            print(
                f"  {idx:2d}) {m['label']:<25s} {status:<20s} {m['speed']:<10s} "
                f"{m['reasoning']:<10s} {m['orch']:<10s} {m['review']:<10s} {format_ctx(int(m['single_ctx']))}"
            )
        print("")
        print(f"  {download_opt:2d}) Install / Download starter models (Hugging Face)")
        print(f"  {setup_opt:2d}) Environment setup (OpenCode / llama.cpp / uvx)")
        print(f"  {back_opt:2d}) Back (pick another project)")
        print(f"  {settings_opt:2d}) Settings (BYO API, default model, folders)")
        print(f"  {quit_opt:2d}) Quit")
        choice = input(f"Choose [1-{quit_opt}]: ").strip()
        if not choice.isdigit():
            print("Invalid option.")
            continue
        n = int(choice)
        if 1 <= n <= count:
            selected, installed = items[n - 1]
            if not installed:
                ans = input(
                    f"\nDownload {selected['label']} (~{selected['size_gib']:.2f} GiB) from Hugging Face now? [Y/n]: "
                ).strip().lower()
                if ans not in ("", "y", "yes"):
                    continue
                if not hs.download_model(selected, models_dir):
                    continue
                _persist_default_local_model(selected["id"])
            action, rc = harness_menu(target_dir, selected)
            if action == "back_model":
                continue
            if action == "back_project":
                return ("back_project", 0)
            return ("exit", rc)
        if n == download_opt:
            hs.run_model_installer_menu(models_dir, on_model_installed=_persist_default_local_model)
        elif n == setup_opt:
            hs.run_setup_wizard(WORKSPACE, models_dir, on_model_installed=_persist_default_local_model, force=True)
        elif n == back_opt:
            return ("back_project", 0)
        elif n == settings_opt:
            settings_menu()
        elif n == quit_opt:
            return ("exit", 0)
        else:
            print("Invalid option.")


def project_menu(cli_local_model: str = "") -> int:
    while True:
        labels, paths, root = discover_projects()
        count = len(paths)
        custom_opt = count + 1
        settings_opt = count + 2
        quit_opt = count + 3

        print_banner()
        print(f"\nSelect a project to work on ({root}):\n")
        for idx, (lbl, pth) in enumerate(zip(labels, paths), start=1):
            print(f"  {idx:2d}) {lbl:<42s} {pth}")
        print(f"\n  {custom_opt:2d}) Custom directory path...")
        print(f"  {settings_opt:2d}) Settings (BYO API, default model, folders)")
        print(f"  {quit_opt:2d}) Quit")
        choice = input(f"Choose [1-{quit_opt}]: ").strip()
        if not choice.isdigit():
            print("Invalid option.")
            continue
        n = int(choice)
        if 1 <= n <= count:
            target_dir = paths[n - 1]
        elif n == custom_opt:
            chosen = prompt_custom_project()
            if chosen is None:
                continue
            target_dir = chosen
        elif n == settings_opt:
            settings_menu()
            continue
        elif n == quit_opt:
            return 0
        else:
            print("Invalid option.")
            continue

        if cli_local_model:
            cfg = load_env_vars()
            local_model = resolve_active_local_model(cli_local_model, cfg, allow_download_prompt=True)
            action, rc = harness_menu(target_dir, local_model)
            if action == "back_model":
                cli_local_model = ""
                action, rc = model_menu(target_dir)
                if action == "back_project":
                    continue
                return rc
            if action == "back_project":
                continue
            return rc

        action, rc = model_menu(target_dir)
        if action == "back_project":
            continue
        return rc


def main(argv: list[str]) -> int:
    global _PAUSE_ON_ERROR
    cmd = ""
    cli_target_dir = ""
    cli_local_model = ""
    cli_api_model = ""

    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("--dir", "--project"):
            if i + 1 >= len(argv):
                print(f"ERROR: {arg} requires a directory path.", file=sys.stderr)
                return 1
            cli_target_dir = argv[i + 1]
            i += 2
        elif arg == "--local-model":
            if i + 1 >= len(argv):
                print("ERROR: --local-model requires a model id.", file=sys.stderr)
                return 1
            cli_local_model = argv[i + 1]
            i += 2
        elif arg == "--api-model":
            if i + 1 >= len(argv):
                print("ERROR: --api-model requires a model id.", file=sys.stderr)
                return 1
            cli_api_model = argv[i + 1]
            i += 2
        elif arg == "--pause-on-error":
            _PAUSE_ON_ERROR = True
            i += 1
        elif arg in ("local", "api", "setup", "models", "doctor", "settings"):
            if cmd:
                print(f"ERROR: Unexpected extra command: {arg}", file=sys.stderr)
                return 1
            cmd = arg
            i += 1
        elif arg in ("-h", "--help"):
            usage()
            return 0
        else:
            print(f"ERROR: Unknown option or command: {arg}", file=sys.stderr)
            usage()
            return 1

    # Ensure non-empty help/doctor/setup/models/settings never trigger recursive auto-setup.
    if cmd == "doctor":
        cfg = load_env_vars()
        hs.print_doctor(WORKSPACE, get_models_dir(cfg))
        return 0
    if cmd == "setup":
        cfg = load_env_vars()
        hs.run_setup_wizard(WORKSPACE, get_models_dir(cfg), on_model_installed=_persist_default_local_model, force=True)
        return 0
    if cmd == "models":
        cfg = load_env_vars()
        hs.run_model_installer_menu(get_models_dir(cfg), on_model_installed=_persist_default_local_model)
        return 0
    if cmd == "settings":
        settings_menu()
        return 0

    if cmd == "":
        if not ensure_ready_for_launch(allow_interactive=True):
            return 1
        if cli_target_dir:
            target_dir = resolve_target_dir(cli_target_dir)
            if target_dir is None:
                return 1
            if cli_local_model:
                cfg = load_env_vars()
                local_model = resolve_active_local_model(cli_local_model, cfg, allow_download_prompt=True)
                action, rc = harness_menu(target_dir, local_model)
                if action == "back_model":
                    action, rc = model_menu(target_dir)
                    if action == "back_project":
                        return project_menu("")
                    return rc
                if action == "back_project":
                    return project_menu("")
                return rc
            action, rc = model_menu(target_dir)
            if action == "back_project":
                return project_menu("")
            return rc
        return project_menu(cli_local_model)

    # Validate explicit --local-model before triggering first-run setup wizard.
    if cli_local_model and hs.get_model_by_id(cli_local_model) is None:
        resolve_active_local_model(cli_local_model, load_env_vars(), allow_download_prompt=False)

    if not ensure_ready_for_launch(allow_interactive=True):
        return 1

    target_dir = init_target_dir_for_cli(cli_target_dir)
    cfg = load_env_vars()
    local_model = resolve_active_local_model(cli_local_model, cfg, allow_download_prompt=True)

    if cmd == "local":
        return launch_local(target_dir, local_model)
    if cmd == "api":
        return launch_api(target_dir, local_model, override_api_model=cli_api_model)
    return 1


if __name__ == "__main__":
    exit_code = 0
    try:
        exit_code = main(sys.argv[1:])
    except KeyboardInterrupt:
        exit_code = 130
    finally:
        cleanup_runtime()
        cleanup_server()
        if _PAUSE_ON_ERROR and exit_code not in (0, 129, 130, 143) and sys.stdin.isatty():
            try:
                input(f"\nExited with error (code {exit_code}). Press Enter to close...")
            except EOFError:
                pass
    sys.exit(exit_code)
