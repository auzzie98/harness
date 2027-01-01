"""Unit and integration tests for the gen3d plugin, separate model pools, and GPU handoff."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

HARNESS_ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = HARNESS_ROOT / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import harness_cli as hc  # noqa: E402
import harness_plugins as hp  # noqa: E402
import harness_setup as hs  # noqa: E402


GEN3D_DIR = HARNESS_ROOT / "plugins" / "gen3d"
GEN3D_MANIFEST = GEN3D_DIR / "harness-plugin.json"
GEN3D_MCP = GEN3D_DIR / "mcp" / "server.mjs"


class TestGen3dManifestAndCatalog(unittest.TestCase):
    def test_gen3d_manifest_validates_and_declares_expected_surface(self) -> None:
        raw = json.loads(GEN3D_MANIFEST.read_text(encoding="utf-8"))
        manifest = hp.validate_manifest(raw)
        self.assertEqual(manifest["id"], "gen3d")
        self.assertTrue(manifest["gpu_handoff"])
        self.assertEqual(len(manifest["secrets"]), 5)
        self.assertTrue(all(not s["required"] for s in manifest["secrets"]))
        self.assertEqual(len(manifest["models"]), 9)
        self.assertTrue(all(m["pool"] == "3d-gen" for m in manifest["models"]))
        self.assertEqual(
            manifest["mcp"][0]["tools"],
            [
                "get_3d_capabilities",
                "list_3d_models",
                "start_image_to_3d",
                "start_text_to_3d",
                "get_job_status",
                "cancel_job",
                "postprocess_game_asset",
                "open_blender_live_view",
                "open_in_blender",
                "create_textured_prop_in_blender",
            ],
        )
        setting_by_key = {s["key"]: s for s in manifest["settings"]}
        self.assertIs(setting_by_key["GEN3D_GPU_HANDOFF"]["default"], True)
        self.assertTrue(setting_by_key["GEN3D_GPU_HANDOFF"]["warning_on_false"])
        self.assertIs(setting_by_key["GEN3D_BLENDER_LIVE_VIEW"]["default"], False)
        self.assertTrue(setting_by_key["GEN3D_BLENDER_LIVE_VIEW"]["warning_on_true_local"])
        self.assertIs(setting_by_key["GEN3D_OPEN_ON_COMPLETE"]["default"], True)

        agent_by_id = {a["id"]: a for a in manifest["agents"]}
        self.assertEqual(set(agent_by_id), {"lead", "gamedev", "generator", "finisher", "prompter"})
        self.assertEqual(
            agent_by_id["lead"]["optional_subagents"],
            ["plg-godot4-dev", "plg-blender-artist", "plg-blender-lookdev"],
        )
        self.assertEqual({s["id"] for s in manifest["stacks"]}, {"gen3d", "gen3d-game-team"})
        inst = manifest["runtime_installer"]
        self.assertIsNotNone(inst)
        self.assertEqual(inst["script"], "scripts/setup_local_runtime.py")
        self.assertEqual(inst["setting_key"], "GEN3D_LOCAL_PYTHON")
        self.assertEqual([p["id"] for p in inst["profiles"]], ["hunyuan3d", "triposr", "trellis", "stable-fast"])
        by_id = {m["id"]: m for m in manifest["models"]}
        for mid in ("sf3d", "spar3d"):
            self.assertTrue(by_id[mid]["gated"])
            self.assertEqual(by_id[mid]["hf_files"], ["model.safetensors", "config.yaml"])

    def test_runtime_installer_manifest_rejects_bad_paths_and_keys(self) -> None:
        base = json.loads(GEN3D_MANIFEST.read_text(encoding="utf-8"))
        bad_path = json.loads(json.dumps(base))
        bad_path["runtime_installer"]["script"] = "../evil.py"
        with self.assertRaises(hp.PluginError):
            hp.validate_manifest(bad_path)

        bad_key = json.loads(json.dumps(base))
        bad_key["runtime_installer"]["setting_key"] = "NONEXISTENT_KEY"
        with self.assertRaises(hp.PluginError):
            hp.validate_manifest(bad_key)

    def test_sibling_manifests_remain_compatible(self) -> None:
        for name in ("blender", "godot4"):
            raw = json.loads((HARNESS_ROOT / "plugins" / name / "harness-plugin.json").read_text(encoding="utf-8"))
            manifest = hp.validate_manifest(raw)
            self.assertFalse(manifest["gpu_handoff"])
            self.assertEqual(manifest["models"], [])
            self.assertEqual(manifest["settings"], [])

    def test_separate_model_pool_does_not_pollute_llm_models(self) -> None:
        self.assertEqual(len(hs.BUILTIN_LOCAL_MODELS), 53)
        llm_ids = {m["id"] for m in hs.LOCAL_MODELS}
        # Ignore the developer's own plugin registry, which may hold an older installed gen3d.
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(hp, "REGISTRY_FILE", Path(tmp) / "none.json"):
            plugin_models = hp.get_plugin_models("3d-gen", HARNESS_ROOT, include_catalog_fallback=True)
            pools = hp.get_plugin_model_pools(HARNESS_ROOT, include_catalog_fallback=True)
        self.assertEqual(len(plugin_models), 9)
        self.assertFalse(llm_ids & {m["id"] for m in plugin_models})
        gen3d_pool = next((p for p in pools if p["pool"] == "3d-gen"), None)
        self.assertIsNotNone(gen3d_pool)
        self.assertEqual(gen3d_pool["plugin_id"], "gen3d")
        self.assertEqual(len(gen3d_pool["models"]), 9)

    def test_plugin_model_dir_and_non_gguf_install_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            models_dir = Path(tmp) / "models"
            model = {
                "id": "triposr",
                "pool": "3d-gen",
                "hf_files": ["model.ckpt", "config.yaml"],
            }
            target = hs.plugin_model_dir(model, models_dir)
            self.assertEqual(target, models_dir.resolve() / "plugins" / "3d-gen" / "triposr")
            self.assertFalse(hs.is_plugin_model_installed(model, models_dir))

            # Reject path traversal and bad IDs
            self.assertIsNone(hs.plugin_model_dir({"id": "../escape", "pool": "3d-gen"}, models_dir))
            self.assertIsNone(hs.plugin_model_dir({"id": "triposr", "pool": "bad/pool"}, models_dir))
            self.assertEqual(
                hs.plugin_model_file_paths(
                    {"id": "triposr", "pool": "3d-gen", "hf_files": ["../evil.bin"]}, models_dir
                ),
                [],
            )

            # Populate valid non-GGUF files (no GGUF magic required)
            target.mkdir(parents=True)
            ckpt = target / "model.ckpt"
            cfg = target / "config.yaml"
            ckpt.write_bytes(b"safetensors-or-torch-bytes")
            cfg.write_text("model: triposr\n", encoding="utf-8")
            self.assertTrue(hs.is_plugin_model_installed(model, models_dir))

            # Write .verified.json manifest with SHA-256 and confirm mismatch fails detection
            ckpt_sha = hashlib.sha256(ckpt.read_bytes()).hexdigest()
            manifest_file = target / ".verified.json"
            manifest_file.write_text(
                json.dumps(
                    {
                        "files": [
                            {"filename": "model.ckpt", "size_bytes": ckpt.stat().st_size, "sha256": ckpt_sha},
                            {"filename": "config.yaml", "size_bytes": cfg.stat().st_size, "sha256": ""},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            self.assertTrue(hs.is_plugin_model_installed(model, models_dir))
            ckpt.write_bytes(b"tampered-bytes-diff-length!")
            self.assertFalse(hs.is_plugin_model_installed(model, models_dir))

    def test_gated_model_http_401_403_gives_actionable_message(self) -> None:
        model = {
            "id": "spar3d",
            "pool": "3d-gen",
            "hf_repo": "stabilityai/stable-point-aware-3d",
            "hf_revision": "main",
            "hf_files": ["model.safetensors", "config.yaml"],
            "gated": True,
        }
        for code in (401, 403):
            err = urllib.error.HTTPError(
                "https://huggingface.co/api/models/stabilityai/stable-point-aware-3d",
                code,
                "Unauthorized" if code == 401 else "Forbidden",
                {},
                None,
            )
            with mock.patch.object(hs, "_hf_open", side_effect=err):
                with self.assertRaises(ValueError) as ctx:
                    hs.inspect_hf_plugin_model(model, token="")
            msg = str(ctx.exception)
            self.assertIn(f"HTTP {code}", msg)
            self.assertIn("stabilityai/stable-point-aware-3d", msg)
            self.assertIn("HF_TOKEN", msg)

            messages: list[str] = []
            with tempfile.TemporaryDirectory() as tmp:
                err2 = urllib.error.HTTPError(
                    "https://huggingface.co/api/models/stabilityai/stable-point-aware-3d",
                    code,
                    "Unauthorized" if code == 401 else "Forbidden",
                    {},
                    None,
                )
                with mock.patch.object(hs, "_hf_open", side_effect=err2):
                    ok = hs.download_plugin_model(model, Path(tmp), confirmed=True, status_cb=messages.append)
            self.assertFalse(ok)
            self.assertTrue(any("HF_TOKEN" in m and "stabilityai/stable-point-aware-3d" in m for m in messages))

    def test_hf_token_reads_env_then_token_file_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tok_file = Path(tmp) / "token"
            tok_file.write_text("hf_cached_file_token\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"HF_TOKEN": "hf_env_token", "HF_TOKEN_PATH": str(tok_file)}, clear=False):
                self.assertEqual(hs._hf_token(), "hf_env_token")
            clean_env = {k: v for k, v in os.environ.items() if k not in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN")}
            clean_env["HF_TOKEN_PATH"] = str(tok_file)
            with mock.patch.dict(os.environ, clean_env, clear=True):
                self.assertEqual(hs._hf_token(), "hf_cached_file_token")


class TestPluginSettingsSecretsAndLifecycle(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        (self.ws / ".opencode" / "agents").mkdir(parents=True)
        (self.ws / ".opencode" / "skills").mkdir(parents=True)
        self.cfg = self.root / "config"
        self.cfg.mkdir()
        self._patches = [
            mock.patch.object(hp, "CONFIG_HOME", self.cfg),
            mock.patch.object(hp, "REGISTRY_FILE", self.cfg / "harness-plugins.json"),
            mock.patch.object(hp, "STORE_DIR", self.cfg / "harness-plugins"),
            mock.patch.object(hp, "SECRETS_FILE", self.cfg / "harness-plugin-secrets.json"),
            mock.patch.object(hp, "SETTINGS_FILE", self.cfg / "harness-plugin-settings.json"),
            mock.patch.object(hp, "BACKUP_DIR", self.cfg / "harness-plugin-backups"),
            mock.patch.object(hp, "WORKSPACE", self.ws),
            mock.patch.object(hp, "CATALOG_FILE", HARNESS_ROOT / "assets" / "plugin-catalog.json"),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    def test_settings_secrets_and_env_injection(self) -> None:
        manifest = hp.validate_manifest(json.loads(GEN3D_MANIFEST.read_text(encoding="utf-8")))
        defaults = hp.get_plugin_settings("gen3d", manifest)
        self.assertIs(defaults["GEN3D_GPU_HANDOFF"], True)
        self.assertIs(defaults["GEN3D_BLENDER_LIVE_VIEW"], False)
        self.assertIs(defaults["GEN3D_OPEN_ON_COMPLETE"], True)

        # Install gen3d from local dir into temp workspace
        entry = hp.install(str(GEN3D_DIR), self.ws, local=True)
        self.assertEqual(entry["id"], "gen3d")
        self.assertTrue(entry["enabled"])

        # Settings validation and persistence
        with self.assertRaises(hp.PluginError):
            hp.set_plugin_settings("gen3d", {"GEN3D_GPU_HANDOFF": "not-a-bool"})
        with self.assertRaises(hp.PluginError):
            hp.set_plugin_settings("gen3d", {"GEN3D_BACKEND": "bogus"})
        updated = hp.set_plugin_settings("gen3d", {"GEN3D_GPU_HANDOFF": False, "GEN3D_BLENDER_LIVE_VIEW": True})
        self.assertIs(updated["GEN3D_GPU_HANDOFF"], False)
        self.assertIs(updated["GEN3D_BLENDER_LIVE_VIEW"], True)

        # Secrets storage (never returned in list_plugins values)
        with self.assertRaises(hp.PluginError):
            hp.set_plugin_secrets("gen3d", {"UNDECLARED_KEY": "nope"})
        hp.set_plugin_secrets("gen3d", {"TRIPO_API_KEY": "sk-secret-123"})
        listed = next(p for p in hp.list_plugins(self.ws) if p["id"] == "gen3d")
        self.assertEqual(listed["secrets_configured"], ["TRIPO_API_KEY"])
        self.assertNotIn("sk-secret-123", json.dumps(listed))
        hp.set_plugin_secrets("gen3d", {"TRIPO_API_KEY": ""})
        listed2 = next(p for p in hp.list_plugins(self.ws) if p["id"] == "gen3d")
        self.assertEqual(listed2["secrets_configured"], [])

        # _server_values formats bools as lowercase strings
        reg_entry = hp.load_registry()["plugins"]["gen3d"]
        pub_env, sec_env, _, _ = hp._server_values(
            reg_entry, manifest["mcp"][0], {"TRIPO_API_KEY": "sk-test"}, settings=updated
        )
        self.assertEqual(pub_env["GEN3D_GPU_HANDOFF"], "false")
        self.assertEqual(pub_env["GEN3D_BLENDER_LIVE_VIEW"], "true")
        self.assertEqual(sec_env["TRIPO_API_KEY"], "sk-test")

        # Reset defaults
        reset = hp.reset_plugin_settings("gen3d")
        self.assertIs(reset["GEN3D_GPU_HANDOFF"], True)
        self.assertIs(reset["GEN3D_BLENDER_LIVE_VIEW"], False)

        # Uninstall cleans up cleanly
        hp.uninstall("gen3d", self.ws, force=True)
        self.assertNotIn("gen3d", hp.load_registry()["plugins"])

    def test_apply_runtime_isolates_gpu_token_and_handles_optional_subagents(self) -> None:
        hp.install(str(GEN3D_DIR), self.ws, local=True)
        hp.install(str(HARNESS_ROOT / "plugins" / "blender"), self.ws, local=True)
        # Create dummy active agent matching optional_subagent target
        (self.ws / ".opencode" / "agents" / "plg-godot4-dev.md").write_text(
            "---\nname: plg-godot4-dev\n---\n", encoding="utf-8"
        )
        config = {
            "default_agent": "3D Pipeline Lead",
            "agents": {
                "3D Pipeline Lead": {"mode": "primary", "permissions": []},
                "plg-godot4-dev": {"mode": "subagent", "permissions": []},
                "plg-blender-artist": {"mode": "subagent", "permissions": []},
            },
        }
        env: dict[str, str] = {}
        token = "tok-" + "a" * 32
        result = hp.apply_runtime(
            config,
            env,
            self.ws,
            gpu_control={"url": "http://127.0.0.1:41234", "token": token},
            run_mode="local",
            models_dir=self.root / "models",
        )
        # Public config and env NEVER contain the GPU control token
        self.assertNotIn(token, json.dumps(config))
        self.assertNotIn(token, json.dumps(env))
        # gen3d receives URL publicly and token only in secret_config
        gen3d_pub = config["mcp"]["servers"]["plg-gen3d"]["environment"]
        gen3d_sec = result["secret_config"]["mcp"]["servers"]["plg-gen3d"]["environment"]
        self.assertEqual(gen3d_pub["HARNESS_GPU_CONTROL_URL"], "http://127.0.0.1:41234")
        self.assertEqual(gen3d_pub["HARNESS_RUN_MODE"], "local")
        self.assertNotIn("HARNESS_GPU_CONTROL_TOKEN", gen3d_pub)
        self.assertEqual(gen3d_sec["HARNESS_GPU_CONTROL_TOKEN"], token)
        # Non-gpu_handoff plugin (blender) receives NEITHER URL NOR token
        blender_pub = config["mcp"]["servers"]["plg-blender"].get("environment", {})
        self.assertNotIn("HARNESS_GPU_CONTROL_URL", blender_pub)
        self.assertNotIn("HARNESS_GPU_CONTROL_TOKEN", blender_pub)
        self.assertNotIn("plg-blender", result["secret_config"].get("mcp", {}).get("servers", {}))
        # optional_subagents granted only for active targets
        granted_sub = {
            r["resource"]
            for r in config["agents"]["3D Pipeline Lead"]["permissions"]
            if r["action"] == "subagent" and r["effect"] == "allow"
        }
        self.assertIn("plg-godot4-dev", granted_sub)
        self.assertIn("plg-blender-artist", granted_sub)
        self.assertNotIn("plg-blender-lookdev", granted_sub)

    def test_run_plugin_runtime_installer_dry_run_and_setting_save(self) -> None:
        hp.install(str(GEN3D_DIR), self.ws, local=True)
        logs: list[str] = []
        res = hp.run_plugin_runtime_installer(
            "gen3d",
            profile="hunyuan3d",
            workspace=self.ws,
            log=logs.append,
            dry_run=True,
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["dry_run"])
        self.assertEqual(res["profile"], "hunyuan3d")
        self.assertTrue(any("[dry-run]" in line for line in logs))

        sf_logs: list[str] = []
        sf_res = hp.run_plugin_runtime_installer(
            "gen3d",
            profile="stable-fast",
            workspace=self.ws,
            log=sf_logs.append,
            dry_run=True,
        )
        self.assertTrue(sf_res["ok"])
        self.assertEqual(sf_res["profile"], "stable-fast")
        self.assertTrue(any("stable-fast-3d" in line for line in sf_logs))
        self.assertTrue(any("stable-point-aware-3d" in line for line in sf_logs))
        self.assertTrue(any("--no-build-isolation" in line for line in sf_logs))
        # Dry run must NOT persist GEN3D_LOCAL_PYTHON
        self.assertEqual(hp.get_plugin_settings("gen3d")["GEN3D_LOCAL_PYTHON"], "")

        # Non-dry-run mock script automatically persists GEN3D_LOCAL_PYTHON
        fake_script = hp.STORE_DIR / "gen3d" / "scripts" / "setup_local_runtime.py"
        fake_py = str(self.root / "fake-venv" / "bin" / "python")
        fake_script.write_text(
            "import json\n"
            f"print('<<<HARNESS_RUNTIME_JSON>>>' + json.dumps({{'ok': True, 'python_path': {fake_py!r}, 'cuda_available': True}}) + '<<<END_HARNESS_RUNTIME_JSON>>>')\n",
            encoding="utf-8",
        )
        res2 = hp.run_plugin_runtime_installer("gen3d", profile="triposr", workspace=self.ws)
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["saved_setting"], "GEN3D_LOCAL_PYTHON")
        self.assertEqual(hp.get_plugin_settings("gen3d")["GEN3D_LOCAL_PYTHON"], fake_py)


class TestGpuHandoffController(unittest.TestCase):
    def _req(self, url: str, method: str, token: str | None = None, body: dict | None = None) -> tuple[int, dict]:
        headers = {}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_auth_acquire_conflict_release_and_watchdog(self) -> None:
        state = {"running": True, "stops": 0, "restarts": 0}

        def stop_fn() -> bool:
            state["stops"] += 1
            state["running"] = False
            return True

        def restart_fn() -> bool:
            state["restarts"] += 1
            state["running"] = True
            return True

        ctrl = hc.GpuHandoffController(
            stop_fn=stop_fn,
            restart_fn=restart_fn,
            status_fn=lambda: state["running"],
            run_mode="local",
            settle_sec=0.0,
            watchdog_interval_sec=0.05,
        ).start()
        try:
            # Missing / wrong bearer token -> 401
            code, _ = self._req(f"{ctrl.url}/gpu/status", "GET")
            self.assertEqual(code, 401)
            code, _ = self._req(f"{ctrl.url}/gpu/status", "GET", token="wrong")
            self.assertEqual(code, 401)

            # Status OK
            code, data = self._req(f"{ctrl.url}/gpu/status", "GET", token=ctrl.token)
            self.assertEqual(code, 200)
            self.assertTrue(data["llama_running"])
            self.assertFalse(data["handoff_active"])

            # Acquire stops server
            code, data = self._req(
                f"{ctrl.url}/gpu/acquire", "POST", token=ctrl.token, body={"owner": "gen3d-job-1", "timeout_sec": 30}
            )
            self.assertEqual(code, 200)
            self.assertTrue(data["released"])
            self.assertEqual(state["stops"], 1)
            self.assertFalse(state["running"])

            # Second different owner gets 409
            code, _ = self._req(
                f"{ctrl.url}/gpu/acquire", "POST", token=ctrl.token, body={"owner": "other-job", "timeout_sec": 30}
            )
            self.assertEqual(code, 409)

            # Release restarts server
            code, data = self._req(
                f"{ctrl.url}/gpu/release", "POST", token=ctrl.token, body={"owner": "gen3d-job-1"}
            )
            self.assertEqual(code, 200)
            self.assertTrue(data["restored"])
            self.assertEqual(state["restarts"], 1)
            self.assertTrue(state["running"])

            # Watchdog auto-restores after lease expiry
            code, _ = self._req(
                f"{ctrl.url}/gpu/acquire", "POST", token=ctrl.token, body={"owner": "gen3d-job-2", "timeout_sec": 0.15}
            )
            self.assertEqual(code, 200)
            self.assertFalse(state["running"])
            deadline = time.monotonic() + 2.0
            while not state["running"] and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(state["running"])
            self.assertEqual(state["restarts"], 2)
        finally:
            ctrl.stop()


class TestGen3dMcpServer(unittest.TestCase):
    def _mcp_session(self, requests: list[dict], extra_env: dict[str, str], timeout: float = 15) -> list[dict]:
        env = {**os.environ, **extra_env}
        proc = subprocess.Popen(
            ["node", str(GEN3D_MCP)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            text=True,
        )
        try:
            payload = "\n".join(json.dumps(r) for r in requests) + "\n"
            out, err = proc.communicate(payload, timeout=timeout)
            if proc.returncode not in (0, None):
                self.fail(f"MCP server exited {proc.returncode}: {err}")
            return [json.loads(line) for line in out.splitlines() if line.strip()]
        finally:
            if proc.poll() is None:
                proc.kill()

    def test_mcp_handshake_capabilities_models_and_blender_gating(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            models_dir = Path(tmp) / "models"
            triposr_dir = models_dir / "plugins" / "3d-gen" / "triposr"
            triposr_dir.mkdir(parents=True)
            (triposr_dir / "model.ckpt").write_bytes(b"weights")
            (triposr_dir / "config.yaml").write_text("k: v\n", encoding="utf-8")

            secret_val = "sk-never-leak-this-value"
            gpu_tok = "tok-never-leak-this-value"
            reqs = [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1.0"},
                    },
                },
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "get_3d_capabilities", "arguments": {}}},
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {"name": "list_3d_models", "arguments": {"task": "image-to-3d"}},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {"name": "open_blender_live_view", "arguments": {}},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {"name": "open_in_blender", "arguments": {"asset_path": str(Path(tmp) / "missing.glb")}},
                },
            ]
            replies = {
                r["id"]: r
                for r in self._mcp_session(
                    reqs,
                    {
                        "GEN3D_EXTRA_PATH_ROOTS": tmp,
                        "HARNESS_MODELS_DIR": str(models_dir),
                        "HARNESS_RUN_MODE": "local",
                        "HARNESS_GPU_CONTROL_URL": "http://127.0.0.1:41234",
                        "HARNESS_GPU_CONTROL_TOKEN": gpu_tok,
                        "TRIPO_API_KEY": secret_val,
                        "GEN3D_GPU_HANDOFF": "false",
                        "GEN3D_BLENDER_LIVE_VIEW": "false",
                        "GEN3D_OPEN_ON_COMPLETE": "true",
                    },
                )
                if "id" in r
            }
            raw_dump = json.dumps(replies)
            self.assertNotIn(secret_val, raw_dump)
            self.assertNotIn(gpu_tok, raw_dump)

            tool_names = [t["name"] for t in replies[2]["result"]["tools"]]
            self.assertEqual(len(tool_names), 10)
            self.assertIn("create_textured_prop_in_blender", tool_names)
            self.assertIn("open_in_blender", tool_names)

            caps = json.loads(replies[3]["result"]["content"][0]["text"])
            self.assertTrue(caps["ok"])
            self.assertTrue(caps["blender"]["auto_open_in_blender"])
            self.assertTrue(caps["byo"]["providers"]["tripo"]["available"])
            self.assertTrue(any("handoff" in w.lower() for w in caps["warnings"]))

            models = json.loads(replies[4]["result"]["content"][0]["text"])
            self.assertEqual(models["count"], 7)
            triposr = next(m for m in models["models"] if m["id"] == "triposr")
            self.assertTrue(triposr["installed"])
            self.assertEqual(triposr["label"], "TripoSR (Fast Image-to-3D)")

            live = json.loads(replies[5]["result"]["content"][0]["text"])
            self.assertFalse(live["ok"])
            self.assertTrue(live["disabled"])

            open_res = json.loads(replies[6]["result"]["content"][0]["text"])
            self.assertFalse(open_res["ok"])
            self.assertEqual(open_res["reason"], "file_not_found")

    def test_live_view_warns_in_local_mode_when_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1.0"}}},
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "open_blender_live_view", "arguments": {"asset_path": str(Path(tmp) / "nope.glb")}},
                },
            ]
            replies = {
                r["id"]: r
                for r in self._mcp_session(
                    reqs,
                    {
                        "GEN3D_EXTRA_PATH_ROOTS": tmp,
                        "HARNESS_RUN_MODE": "local",
                        "GEN3D_BLENDER_LIVE_VIEW": "true",
                    },
                )
                if "id" in r
            }
            live = json.loads(replies[2]["result"]["content"][0]["text"])
            self.assertFalse(live["ok"])
            self.assertTrue(any("VRAM" in w for w in live.get("warnings", [])))

    def test_mcp_auto_discovers_managed_venv_python(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_dir = Path(tmp) / "runtime"
            rel = Path("venv/Scripts/python.exe") if os.name == "nt" else Path("venv/bin/python")
            fake_py = runtime_dir / rel
            fake_py.parent.mkdir(parents=True)
            fake_py.write_text("#!/usr/bin/env python3\n", encoding="utf-8")
            reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1.0"}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_3d_capabilities", "arguments": {}}},
            ]
            replies = {
                r["id"]: r
                for r in self._mcp_session(
                    reqs,
                    {
                        "GEN3D_RUNTIME_DIR": str(runtime_dir),
                        "GEN3D_LOCAL_PYTHON": "",
                    },
                )
                if "id" in r
            }
            caps = json.loads(replies[2]["result"]["content"][0]["text"])
            self.assertTrue(caps["local"]["managed_venv_installed"])
            self.assertTrue(caps["local"]["python_managed"])
            self.assertEqual(caps["local"]["python_command"], str(fake_py))

    @staticmethod
    def _call(req_id: int, name: str, arguments: dict) -> dict:
        return {"jsonrpc": "2.0", "id": req_id, "method": "tools/call", "params": {"name": name, "arguments": arguments}}

    @staticmethod
    def _payload(reply: dict) -> dict:
        return json.loads(reply["result"]["content"][0]["text"])

    def test_get_job_status_accepts_wait_sec(self) -> None:
        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            self._call(2, "get_job_status", {"job_id": "gen3d-nope", "wait_sec": 15}),
            self._call(3, "get_job_status", {"job_id": "gen3d-nope", "wait_sec": 31}),
        ]
        replies = {r["id"]: r for r in self._mcp_session(reqs, {})}
        schema = next(t for t in replies[1]["result"]["tools"] if t["name"] == "get_job_status")["inputSchema"]
        self.assertEqual(schema["properties"]["wait_sec"]["maximum"], 30)
        self.assertIn("Unknown job_id", self._payload(replies[2])["error"])
        self.assertIn("wait_sec", self._payload(replies[3])["error"])

    def test_long_poll_wakes_on_cancel_without_blocking_the_pipe(self) -> None:
        release = threading.Event()

        class SlowWorker(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                release.wait(20)

            def log_message(self, *args: object) -> None:
                pass

        worker = ThreadingHTTPServer(("127.0.0.1", 0), SlowWorker)
        worker.daemon_threads = True
        threading.Thread(target=worker.serve_forever, daemon=True).start()
        env = {
            **os.environ,
            "GEN3D_EXTRA_PATH_ROOTS": tempfile.gettempdir(),
            "GEN3D_LOCAL_WORKER_URL": f"http://127.0.0.1:{worker.server_address[1]}",
            "GEN3D_BACKEND": "local",
            "GEN3D_GPU_HANDOFF": "false",
            "GEN3D_OPEN_ON_COMPLETE": "false",
        }
        proc = subprocess.Popen(
            ["node", str(GEN3D_MCP)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env, text=True
        )
        watchdog = threading.Timer(20, proc.kill)
        watchdog.start()

        def send(req: dict) -> None:
            proc.stdin.write(json.dumps(req) + "\n")
            proc.stdin.flush()

        try:
            with tempfile.TemporaryDirectory() as tmp:
                image = Path(tmp) / "ref.png"
                image.write_bytes(b"\x89PNG")
                send(self._call(1, "start_image_to_3d", {"image_path": str(image), "output_path": str(Path(tmp) / "o.glb")}))
                job_id = self._payload(json.loads(proc.stdout.readline()))["job_id"]
                started = time.monotonic()
                send(self._call(2, "get_job_status", {"job_id": job_id, "wait_sec": 30}))
                send(self._call(3, "cancel_job", {"job_id": job_id}))
                replies = {}
                for _ in range(2):
                    reply = json.loads(proc.stdout.readline())
                    replies[reply["id"]] = self._payload(reply)
                self.assertLess(time.monotonic() - started, 10)
                self.assertEqual(replies[2]["status"], "cancelled")
                self.assertEqual(replies[3]["status"], "cancelled")
        finally:
            watchdog.cancel()
            release.set()
            proc.stdin.close()
            proc.wait(timeout=10)
            proc.stdout.close()
            worker.shutdown()
            worker.server_close()

    @unittest.skipIf(os.name == "nt", "uses a POSIX shell stand-in for Blender")
    def test_open_in_blender_deduplicates_and_reports_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            launches = Path(tmp) / "launches.log"
            pid_file = Path(tmp) / "pid"
            fake = Path(tmp) / "blender"
            fake.write_text(
                "#!/bin/sh\n"
                'if [ "$1" = "--version" ]; then echo "Blender 9.9.9"; exit 0; fi\n'
                f'echo launch >> "{launches}"\n'
                f'echo $$ > "{pid_file}"\n'
                "exec sleep 20\n",
                encoding="utf-8",
            )
            fake.chmod(0o755)
            asset = Path(tmp) / "a.blend"
            asset.write_bytes(b"blend")
            reqs = [
                self._call(1, "open_in_blender", {"asset_path": str(asset)}),
                self._call(2, "open_in_blender", {"asset_path": str(asset)}),
                self._call(3, "open_in_blender", {"asset_path": str(Path(tmp) / "missing.glb")}),
            ]
            try:
                replies = {
                    r["id"]: self._payload(r)
                    for r in self._mcp_session(
                        reqs, {"BLENDER_PATH": str(fake), "DISPLAY": ":99", "GEN3D_EXTRA_PATH_ROOTS": tmp})
                }
                self.assertTrue(replies[1]["ok"])
                self.assertNotIn("already_open", replies[1])
                self.assertTrue(replies[2]["already_open"])
                self.assertEqual(replies[2]["pid"], replies[1]["pid"])
                self.assertEqual(replies[3]["reason"], "file_not_found")
                deadline = time.monotonic() + 5
                while not pid_file.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertEqual(launches.read_text(encoding="utf-8").splitlines(), ["launch"])
            finally:
                if pid_file.exists():
                    try:
                        os.kill(int(pid_file.read_text()), 9)
                    except (OSError, ValueError):
                        pass

    @unittest.skipUnless(shutil.which("blender"), "Blender not installed")
    def test_create_textured_prop_builds_fringles_can_glb(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "fringles.glb"
            reqs = [
                self._call(
                    1,
                    "create_textured_prop_in_blender",
                    {
                        "shape": "cylinder_can",
                        "output_path": str(out),
                        "brand_text": "FRINGLES",
                        "subtitle_text": "ORIGINAL",
                        "open_in_blender": False,
                    },
                )
            ]
            result = self._payload(self._mcp_session(reqs, {"GEN3D_EXTRA_PATH_ROOTS": tmp}, timeout=240)[0])
            self.assertTrue(result["ok"], result)
            self.assertTrue(out.is_file())
            self.assertGreater(out.stat().st_size, 10 * 1024)
            self.assertAlmostEqual(result["dimensions_m"][2], 0.23, places=3)


class TestGuiSmoke(unittest.TestCase):
    def test_gui_dialogs_pool_switching_and_warnings(self) -> None:
        try:
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
            from PySide6.QtWidgets import QApplication
            import harness_gui as hg
        except Exception as exc:
            self.skipTest(f"PySide6 unavailable: {exc}")

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config"
            cfg.mkdir()
            ws = Path(tmp) / "ws"
            (ws / ".opencode" / "agents").mkdir(parents=True)
            (ws / ".opencode" / "skills").mkdir(parents=True)
            with (
                mock.patch.object(hp, "CONFIG_HOME", cfg),
                mock.patch.object(hp, "REGISTRY_FILE", cfg / "harness-plugins.json"),
                mock.patch.object(hp, "STORE_DIR", cfg / "harness-plugins"),
                mock.patch.object(hp, "SECRETS_FILE", cfg / "harness-plugin-secrets.json"),
                mock.patch.object(hp, "SETTINGS_FILE", cfg / "harness-plugin-settings.json"),
                mock.patch.object(hp, "BACKUP_DIR", cfg / "harness-plugin-backups"),
                mock.patch.object(hp, "WORKSPACE", ws),
                mock.patch.object(hp, "CATALOG_FILE", HARNESS_ROOT / "assets" / "plugin-catalog.json"),
            ):
                hp.install(str(GEN3D_DIR), ws, local=True)
                parent = hg.QWidget()
                dlg = hg.ModelCatalogDialog(parent, initial_pool="3d-gen")
                self.assertEqual(dlg.pool_combo.currentData(), "3d-gen")
                self.assertEqual(dlg.table.rowCount(), 9)
                dlg.deleteLater()

                plugin = next(p for p in hp.list_plugins(ws) if p["id"] == "gen3d")
                sdlg = hg.PluginSettingsDialog(parent, plugin)
                self.assertTrue(sdlg.warning_label.isHidden())
                self.assertIsNotNone(sdlg.runtime_profile_combo)
                self.assertEqual(sdlg.runtime_profile_combo.count(), 4)
                self.assertIsNotNone(sdlg.btn_runtime_install)
                # Uncheck GPU handoff -> amber warning visible
                sdlg.widgets["GEN3D_GPU_HANDOFF"].setChecked(False)
                self.assertFalse(sdlg.warning_label.isHidden())
                self.assertIn("OOM", sdlg.warning_label.text())
                sdlg.deleteLater()

                # Smoke-test HarnessMainWindow startup and stack switching
                win = hg.HarnessMainWindow()
                try:
                    for sid, expected_hidden in (
                        ("gen3d", False),
                        ("gen3d-game-team", False),
                        ("team", False),  # Chief includes enabled plugin specialists
                        ("solo", False),  # Solo gets enabled plugin MCP tools
                    ):
                        idx = win.launch_stack.findData(sid)
                        self.assertGreaterEqual(idx, 0, f"stack {sid!r} missing")
                        win.launch_stack.setCurrentIndex(idx)
                        app.processEvents()
                        self.assertEqual(win.launch_plugin_model_row.isHidden(), expected_hidden, sid)
                        self.assertEqual(win.cs_plugin_model_note.isHidden(), expected_hidden, sid)
                    # Disabling gen3d hides the 3D model row even on Solo
                    hp.disable("gen3d", ws)
                    win._on_plugins_changed()
                    win.launch_stack.setCurrentIndex(win.launch_stack.findData("solo"))
                    app.processEvents()
                    self.assertTrue(win.launch_plugin_model_row.isHidden())
                    self.assertTrue(win.cs_plugin_model_note.isHidden())
                finally:
                    win.close()
                    win.deleteLater()
                parent.deleteLater()
                app.processEvents()


class TestLocalWorkerStabilityBackends(unittest.TestCase):
    def test_sf3d_and_spar3d_backends_in_local_worker(self) -> None:
        import importlib.util
        import types

        worker_path = GEN3D_DIR / "mcp" / "local_worker.py"
        spec = importlib.util.spec_from_file_location("gen3d_local_worker_test", worker_path)
        assert spec and spec.loader
        lw = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(lw)

        class FakeMesh:
            bounds = [[0.0, -1.0, 0.0], [2.0, 1.0, 2.0]]

            def __init__(self) -> None:
                self.translated = None

            def apply_translation(self, vec: list[float]) -> None:
                self.translated = vec

            def export(self, out_path: str, file_type: str = "glb") -> None:
                Path(out_path).write_bytes(b"glTF-fake-pbr-" + file_type.encode("utf-8"))

        fake_torch = types.ModuleType("torch")
        fake_torch.cuda = types.SimpleNamespace(
            is_available=lambda: True,
            manual_seed_all=lambda _s: None,
            get_device_properties=lambda _idx: types.SimpleNamespace(total_memory=12 * 1024**3),
        )
        fake_torch.manual_seed = lambda _s: None

        class _NoGrad:
            def __enter__(self) -> None:
                return None

            def __exit__(self, *args: object) -> None:
                return None

        fake_torch.no_grad = lambda: _NoGrad()

        fake_pil = types.ModuleType("PIL")
        fake_pil_img = types.ModuleType("PIL.Image")

        class _FakeImg:
            mode = "RGBA"

            def convert(self, _mode: str) -> "_FakeImg":
                return self

            def getextrema(self) -> tuple[tuple[int, int], ...]:
                return ((0, 255), (0, 255), (0, 255), (0, 255))

        fake_pil_img.open = lambda _p: _FakeImg()
        fake_pil.Image = fake_pil_img

        recorded: dict[str, dict] = {}

        class FakeSF3D:
            @classmethod
            def from_pretrained(cls, model_dir: str, config_name: str, weight_name: str) -> "FakeSF3D":
                recorded["sf3d_load"] = {"dir": model_dir, "cfg": config_name, "wt": weight_name}
                return cls()

            def eval(self) -> "FakeSF3D":
                return self

            def to(self, _dev: str) -> "FakeSF3D":
                return self

            def run_image(self, _img: object, bake_resolution: int = 1024, remesh: str = "none", vertex_count: int = -1):
                recorded["sf3d_run"] = {
                    "is_list": isinstance(_img, list),
                    "bake": bake_resolution,
                    "remesh": remesh,
                    "verts": vertex_count,
                }
                return FakeMesh(), {}

        class FakeSPAR3D:
            @classmethod
            def from_pretrained(
                cls, model_dir: str, config_name: str, weight_name: str, low_vram_mode: bool = False
            ) -> "FakeSPAR3D":
                recorded["spar3d_load"] = {
                    "dir": model_dir,
                    "cfg": config_name,
                    "wt": weight_name,
                    "low_vram": low_vram_mode,
                }
                return cls()

            def eval(self) -> "FakeSPAR3D":
                return self

            def to(self, _dev: str) -> "FakeSPAR3D":
                return self

            def run_image(self, _img: object, bake_resolution: int = 1024, remesh: str = "none", vertex_count: int = -1):
                recorded["spar3d_run"] = {
                    "is_list": isinstance(_img, list),
                    "bake": bake_resolution,
                    "remesh": remesh,
                    "verts": vertex_count,
                }
                return FakeMesh(), {}

        sf3d_pkg = types.ModuleType("sf3d")
        sf3d_sys = types.ModuleType("sf3d.system")
        sf3d_sys.SF3D = FakeSF3D
        sf3d_ut = types.ModuleType("sf3d.utils")
        sf3d_ut.resize_foreground = lambda img, _r: img
        sf3d_pkg.system = sf3d_sys
        sf3d_pkg.utils = sf3d_ut

        spar3d_pkg = types.ModuleType("spar3d")
        spar3d_sys = types.ModuleType("spar3d.system")
        spar3d_sys.SPAR3D = FakeSPAR3D
        spar3d_ut = types.ModuleType("spar3d.utils")
        spar3d_ut.foreground_crop = lambda img, _r: img
        spar3d_pkg.system = spar3d_sys
        spar3d_pkg.utils = spar3d_ut

        fake_mods = {
            "torch": fake_torch,
            "PIL": fake_pil,
            "PIL.Image": fake_pil_img,
            "sf3d": sf3d_pkg,
            "sf3d.system": sf3d_sys,
            "sf3d.utils": sf3d_ut,
            "spar3d": spar3d_pkg,
            "spar3d.system": spar3d_sys,
            "spar3d.utils": spar3d_ut,
        }

        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(sys.modules, fake_mods), mock.patch.dict(
            os.environ, {k: v for k, v in os.environ.items() if k != "SPAR3D_LOW_VRAM"}, clear=True
        ):
            root = Path(tmp)
            ref_img = root / "in.png"
            ref_img.write_bytes(b"png")

            for mid, backend in (("sf3d", "sf3d"), ("spar3d", "spar3d")):
                mdir = root / mid
                mdir.mkdir()
                (mdir / "model.safetensors").write_bytes(b"weights")
                (mdir / "config.yaml").write_text("system: {}\n", encoding="utf-8")
                out_glb = root / f"{mid}.glb"
                args = types.SimpleNamespace(
                    model_id=mid,
                    backend=backend,
                    model_dir=str(mdir),
                    concept_model_dir="",
                    concept_output="",
                    task="image-to-3d",
                    input=str(ref_img),
                    output=str(out_glb),
                    seed=42,
                    format="glb",
                    negative_prompt="",
                    target_triangles=4000,
                    texture_size=2048,
                )
                out_path, meta = lw.run_backend(args)
                self.assertEqual(out_path, str(out_glb))
                self.assertTrue(out_glb.is_file())
                self.assertTrue(meta["textured"])
                self.assertEqual(meta["texture_size"], 2048)

            self.assertEqual(recorded["sf3d_load"]["cfg"], "config.yaml")
            self.assertEqual(recorded["sf3d_run"], {"is_list": True, "bake": 2048, "remesh": "triangle", "verts": 2000})
            # 12 GiB GPU must auto-enable low_vram_mode=True on SPAR3D
            self.assertTrue(recorded["spar3d_load"]["low_vram"])
            self.assertEqual(recorded["spar3d_run"], {"is_list": True, "bake": 2048, "remesh": "triangle", "verts": 2000})


if __name__ == "__main__":
    unittest.main()
