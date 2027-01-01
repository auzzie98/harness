"""Integration coverage for the audio plugin, model pools and plugin GUI routing."""
from __future__ import annotations

import array
import base64
import contextlib
import io
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
import wave

HARNESS_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HARNESS_ROOT / "bin"))
import harness_cli as hc
import harness_plugins as hp
import harness_setup as hs

GENAUDIO_DIR = HARNESS_ROOT / "plugins" / "genaudio"
GENAUDIO_MANIFEST = GENAUDIO_DIR / "harness-plugin.json"
GENAUDIO_MCP = GENAUDIO_DIR / "mcp" / "server.mjs"


def manifest() -> dict:
    return json.loads(GENAUDIO_MANIFEST.read_text(encoding="utf-8"))


@contextlib.contextmanager
def plugin_workspace():
    """Keep installs, credentials, custom stacks and agent discovery in a temp workspace."""
    with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as patches:
        root = Path(tmp)
        ws, cfg = root / "ws", root / "config"
        agents = ws / ".opencode" / "agents"
        agents.mkdir(parents=True)
        (ws / ".opencode" / "skills").mkdir()
        cfg.mkdir()
        for source in (HARNESS_ROOT / "assets" / "defaults" / "agents").glob("*.md"):
            shutil.copy2(source, agents / source.name)
        for key, value in {
            "CONFIG_HOME": cfg, "REGISTRY_FILE": cfg / "registry.json", "STORE_DIR": cfg / "plugins",
            "SECRETS_FILE": cfg / "secrets.json", "SETTINGS_FILE": cfg / "settings.json",
            "BACKUP_DIR": cfg / "backups", "WORKSPACE": ws,
            "CATALOG_FILE": HARNESS_ROOT / "assets" / "plugin-catalog.json",
        }.items():
            patches.enter_context(mock.patch.object(hp, key, value))
        patches.enter_context(mock.patch.object(hc, "WORKSPACE", ws))
        patches.enter_context(mock.patch.object(hc, "CUSTOM_STACKS_FILE", cfg / "stacks.json"))
        yield root, ws


class TestGenaudioManifestAndCatalog(unittest.TestCase):
    def test_manifest_surface(self):
        m = hp.validate_manifest(manifest())
        self.assertEqual(m["id"], "genaudio")
        self.assertTrue(m["gpu_handoff"])
        self.assertEqual(len(m["models"]), 8)
        self.assertEqual({x["pool"] for x in m["models"]}, {"audio-gen"})
        stable = next(x for x in m["models"] if x["id"] == "stable-audio-open-1.0")
        self.assertIs(stable["starter"], True)
        self.assertIs(stable["gated"], True)
        self.assertEqual(set(m["mcp"][0]["tools"]), {
            "get_audio_capabilities", "list_audio_models", "start_text_to_sfx", "start_text_to_music",
            "start_text_to_speech", "get_job_status", "cancel_job", "inspect_audio_asset",
            "postprocess_game_audio", "synthesize_ui_sfx",
        })
        self.assertEqual(len(m["secrets"]), 5)
        self.assertTrue(all(not x["required"] for x in m["secrets"]))
        self.assertEqual(len(m["settings"]), 9)
        self.assertEqual({x["id"] for x in m["agents"]}, {"lead", "gamedev", "generator", "finisher", "prompter"})
        self.assertEqual({x["id"] for x in m["stacks"]}, {"genaudio", "genaudio-game-team"})
        self.assertEqual([x["id"] for x in m["runtime_installer"]["profiles"]], ["core", "stable-audio", "kokoro", "all"])

    def test_dotted_model_paths_and_traversal_guards(self):
        m = manifest()
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp) / "models"
            stable = next(x for x in m["models"] if x["id"] == "stable-audio-open-1.0")
            target = hs.plugin_model_dir(stable, models)
            self.assertEqual(target, models.resolve() / "plugins" / "audio-gen" / stable["id"])
            self.assertFalse(hs.is_plugin_model_installed(stable, models))
            paths = hs.plugin_model_file_paths(stable, models)
            self.assertEqual(len(paths), len(stable["hf_files"]))
            for path in paths:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"model-data")
            self.assertTrue(hs.is_plugin_model_installed(stable, models))
            for bad in ("..", "../escape", "foo/bar", "foo\\bar", ".hidden", "a..b", "a.", "a" * 65):
                with self.subTest(model_id=bad):
                    raw = manifest()
                    raw["models"][0]["id"] = bad
                    with self.assertRaises(hp.PluginError):
                        hp.validate_manifest(raw)
                    unsafe = {**stable, "id": bad}
                    self.assertIsNone(hs.plugin_model_dir(unsafe, models))
                    self.assertFalse(hs.is_plugin_model_installed(unsafe, models))
            for pool in ("../escape", "audio/gen", "audio\\gen", ".hidden", "a..b"):
                self.assertIsNone(hs.plugin_model_dir({**stable, "pool": pool}, models))
            self.assertEqual(hs.plugin_model_file_paths({**stable, "hf_files": ["../escape"]}, models), [])
            if os.name != "nt":
                link = models / "plugins" / "audio-gen" / "linked-1.0"
                link.symlink_to(target, target_is_directory=True)
                self.assertIsNone(hs.plugin_model_dir({**stable, "id": "linked-1.0"}, models))

    def test_dotted_model_download_uses_safe_destination(self):
        # Exercise the real downloader with a tiny verified local response, never HF/network.
        import hashlib
        payload = b"tiny-model-weights"
        model = {**manifest()["models"][0], "hf_files": ["model.bin"]}
        info = {"repo": model["hf_repo"], "gated": True, "all_verified": True, "size_bytes": len(payload),
                "files": [{"filename": "model.bin", "size_bytes": len(payload),
                           "sha256": hashlib.sha256(payload).hexdigest(), "url": "https://example.invalid/model.bin"}]}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(hs, "inspect_hf_plugin_model", return_value=info), mock.patch.object(hs, "_hf_token", return_value=""):
            response = io.BytesIO(payload)
            response.status = 200
            response.headers = {"Content-Length": str(len(payload))}
            with mock.patch.object(hs, "_hf_open", return_value=response):
                self.assertTrue(hs.download_plugin_model(model, Path(tmp), confirmed=True, status_cb=lambda _: None))
            self.assertTrue(hs.is_plugin_model_installed(model, Path(tmp)))

    def test_pool_isolation(self):
        before = list(hs.BUILTIN_LOCAL_MODELS)
        with plugin_workspace() as (_, ws):
            hp.install(str(GENAUDIO_DIR), ws, local=True)
            audio = hp.get_plugin_models("audio-gen", ws)
            three_d = hp.get_plugin_models("3d-gen", HARNESS_ROOT, include_catalog_fallback=True)
            self.assertEqual(len(audio), 8)
            self.assertEqual(len(three_d), 9)
            self.assertFalse({m["id"] for m in audio} & {m["id"] for m in three_d})
            self.assertFalse({m["id"] for m in audio} & {m["id"] for m in hs.BUILTIN_LOCAL_MODELS})
            self.assertEqual(hs.BUILTIN_LOCAL_MODELS, before)


class TestGenaudioLifecycle(unittest.TestCase):
    def test_settings_secrets_reset_and_uninstall(self):
        with plugin_workspace() as (_, ws):
            entry = hp.install(str(GENAUDIO_DIR), ws, local=True)
            self.assertTrue(entry["enabled"])
            defaults = hp.get_plugin_settings("genaudio")
            self.assertIs(defaults["GENAUDIO_GPU_HANDOFF"], True)
            self.assertIs(defaults["GENAUDIO_AUTO_PLAY"], False)
            for values in ({"GENAUDIO_BACKEND": "bogus"}, {"GENAUDIO_GPU_HANDOFF": "bogus"}, {"UNKNOWN": "x"}):
                with self.assertRaises(hp.PluginError):
                    hp.set_plugin_settings("genaudio", values)
            values = hp.set_plugin_settings("genaudio", {"GENAUDIO_GPU_HANDOFF": False, "GENAUDIO_DEFAULT_MODEL": "stable-audio-open-1.0"})
            self.assertFalse(values["GENAUDIO_GPU_HANDOFF"])
            self.assertEqual(hp.get_plugin_settings("genaudio")["GENAUDIO_DEFAULT_MODEL"], "stable-audio-open-1.0")
            with self.assertRaises(hp.PluginError):
                hp.set_plugin_secrets("genaudio", {"UNKNOWN": "bad"})
            hp.set_plugin_secrets("genaudio", {"ELEVENLABS_API_KEY": "secret-lifecycle"})
            plugin = next(p for p in hp.list_plugins(ws) if p["id"] == "genaudio")
            self.assertEqual(plugin["secrets_configured"], ["ELEVENLABS_API_KEY"])
            self.assertNotIn("secret-lifecycle", json.dumps(plugin))
            hp.set_plugin_secrets("genaudio", {"ELEVENLABS_API_KEY": ""})
            self.assertEqual(next(p for p in hp.list_plugins(ws) if p["id"] == "genaudio")["secrets_configured"], [])
            self.assertEqual(hp.reset_plugin_settings("genaudio"), defaults)
            hp.disable("genaudio", ws)
            self.assertFalse(hp.load_registry()["plugins"]["genaudio"]["enabled"])
            hp.enable("genaudio", ws)
            self.assertTrue(hp.load_registry()["plugins"]["genaudio"]["enabled"])
            hp.uninstall("genaudio", ws, force=True)
            self.assertNotIn("genaudio", hp.load_registry()["plugins"])
            self.assertFalse((ws / ".opencode" / "agents" / "plg-genaudio-generator.md").exists())

    def test_apply_runtime_chief_team_and_custom_stack(self):
        with plugin_workspace() as (root, ws):
            hp.install(str(GENAUDIO_DIR), ws, local=True)
            hp.set_plugin_secrets("genaudio", {"ELEVENLABS_API_KEY": "runtime-secret"})
            custom = hc.save_custom_stack({"id": "audio-chief", "label": "Audio Chief", "default_agent": "chief-of-staff",
                                           "active_agents": ["chief-of-staff", "plg-genaudio-generator"], "local_slots": 1})
            model = {"id": "local-test", "label": "Local Test", "single_ctx": 4096, "parallel_ctx": 4096, "tools": True}
            for spec in (hc.get_all_stacks()["team"], custom):
                with self.subTest(stack=spec["id"]):
                    text, _ = hc._build_config(root, spec, model, 4096, True)
                    config, env = json.loads(text), {}
                    self.assertEqual(config["default_agent"], "Chief")
                    result = hp.apply_runtime(config, env, ws, gpu_control={"url": "http://127.0.0.1:41234", "token": "private-gpu-token"},
                                              models_dir=root / "models", run_mode="local")
                    public = config["mcp"]["servers"]["plg-genaudio"]["environment"]
                    private = result["secret_config"]["mcp"]["servers"]["plg-genaudio"]["environment"]
                    self.assertEqual(public["HARNESS_GPU_CONTROL_URL"], "http://127.0.0.1:41234")
                    self.assertEqual(public["HARNESS_MODELS_DIR"], str(root / "models"))
                    self.assertEqual(public["HARNESS_RUN_MODE"], "local")
                    self.assertEqual(public["GENAUDIO_GPU_HANDOFF"], "true")
                    self.assertNotIn("HARNESS_GPU_CONTROL_TOKEN", public)
                    self.assertEqual(private["HARNESS_GPU_CONTROL_TOKEN"], "private-gpu-token")
                    self.assertEqual(private["ELEVENLABS_API_KEY"], "runtime-secret")
                    for secret in ("private-gpu-token", "runtime-secret"):
                        self.assertNotIn(secret, json.dumps(config))
                        self.assertNotIn(secret, json.dumps(env))
                    grants = {p["resource"] for p in config["agents"]["Chief"]["permissions"] if p["action"] == "subagent" and p["effect"] == "allow"}
                    self.assertTrue({"Audio Generator", "plg-genaudio-generator"} <= grants)
                    self.assertNotIn("*", grants)
                    self.assertEqual(config["agents"]["Audio Generator"]["mode"], "subagent")
                    self.assertIn("Audio Generator", "\n".join(result["roster"]))

    def test_runtime_installer_profiles_dry_run_and_setting_save(self):
        with plugin_workspace() as (root, ws):
            hp.install(str(GENAUDIO_DIR), ws, local=True)
            for profile in ("core", "stable-audio", "kokoro", "all"):
                logs = []
                result = hp.run_plugin_runtime_installer("genaudio", profile=profile, workspace=ws, log=logs.append, dry_run=True)
                self.assertTrue(result["ok"], result)
                self.assertTrue(result["dry_run"])
                self.assertEqual(result["profile"], profile)
                self.assertTrue(any("[dry-run]" in line for line in logs))
                if profile == "stable-audio":
                    self.assertTrue(any("torchsde" in line for line in logs))
                self.assertEqual(hp.get_plugin_settings("genaudio")["GENAUDIO_LOCAL_PYTHON"], "")
            fake_python = str(root / "venv" / "bin" / "python")
            script = hp.STORE_DIR / "genaudio" / "scripts" / "setup_local_runtime.py"
            script.write_text("import json\nprint('<<<HARNESS_RUNTIME_JSON>>>' + json.dumps(" + repr({"ok": True, "python_path": fake_python}) + ") + '<<<END_HARNESS_RUNTIME_JSON>>>')\n")
            result = hp.run_plugin_runtime_installer("genaudio", profile="stable-audio", workspace=ws)
            self.assertTrue(result["ok"])
            self.assertEqual(result["saved_setting"], "GENAUDIO_LOCAL_PYTHON")
            self.assertEqual(hp.get_plugin_settings("genaudio")["GENAUDIO_LOCAL_PYTHON"], fake_python)


class McpSession:
    """Interactive stdio client: job polling must keep stdin open until completion."""
    def __init__(self, env=None):
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("GENAUDIO_", "HARNESS_GPU_CONTROL_"))}
        self.proc = subprocess.Popen([shutil.which("node"), str(GENAUDIO_MCP)], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                     env={**clean, "GENAUDIO_AUTO_PLAY": "false", **(env or {})})
        self.replies = queue.Queue()
        self.transcript = []
        self.next_id = 0
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        for line in self.proc.stdout:
            self.transcript.append(line)
            self.replies.put(json.loads(line))

    def send(self, method, params=None):
        self.next_id += 1
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}}) + "\n")
        self.proc.stdin.flush()
        return self.next_id

    def receive(self):
        return self.replies.get(timeout=20)

    def call(self, name, args=None):
        req_id = self.send("tools/call", {"name": name, "arguments": args or {}})
        reply = self.receive()
        assert reply["id"] == req_id, reply
        assert not reply["result"].get("isError"), reply
        return json.loads(reply["result"]["content"][0]["text"])

    def close(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)
        self.reader.join(timeout=5)
        self.transcript.append(self.proc.stderr.read())
        self.proc.stdout.close()
        self.proc.stderr.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


@unittest.skipUnless(shutil.which("node"), "Node.js unavailable")
class TestGenaudioMcpServer(unittest.TestCase):
    def test_initialize_capabilities_models_and_filters(self):
        with tempfile.TemporaryDirectory() as tmp:
            stable = manifest()["models"][0]
            target = hs.plugin_model_dir(stable, Path(tmp))
            for name in stable["hf_files"]:
                p = target / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"weights")
            secrets = {s["key"]: "never-leak-" + s["key"] for s in manifest()["secrets"]}
            with McpSession({"HARNESS_MODELS_DIR": tmp, "HARNESS_RUN_MODE": "local", "GENAUDIO_GPU_HANDOFF": "false",
                             "HARNESS_GPU_CONTROL_TOKEN": "never-leak-gpu", **secrets}) as client:
                client.send("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}})
                self.assertEqual(client.receive()["result"]["serverInfo"]["name"], "genaudio")
                client.send("tools/list")
                tools = client.receive()["result"]["tools"]
                self.assertEqual({t["name"] for t in tools}, set(manifest()["mcp"][0]["tools"]))
                schema = next(t for t in tools if t["name"] == "get_job_status")["inputSchema"]
                self.assertEqual(schema["properties"]["wait_sec"]["maximum"], 30)
                caps = client.call("get_audio_capabilities")
                self.assertTrue(caps["byo"]["providers"]["elevenlabs"])
                self.assertTrue(any("OOM" in w for w in caps["warnings"]))
                models = client.call("list_audio_models")["models"]
                self.assertEqual(len(models), 8)
                self.assertTrue(next(m for m in models if m["id"] == stable["id"])["installed"])
                self.assertEqual([m["id"] for m in client.call("list_audio_models", {"installed_only": True})["models"]], [stable["id"]])
                for task in ("text-to-sfx", "text-to-music", "text-to-speech", "text-to-audio"):
                    expected = {m["id"] for m in manifest()["models"] if m["task"] == task or (m["task"] == "text-to-audio" and task in ("text-to-sfx", "text-to-music"))}
                    selected = client.call("list_audio_models", {"task": task})["models"]
                    self.assertEqual({m["id"] for m in selected}, expected)
                    installed = client.call("list_audio_models", {"task": task, "installed_only": True})["models"]
                    self.assertEqual({m["id"] for m in installed}, expected & {stable["id"]})
                for secret in [*secrets.values(), "never-leak-gpu"]:
                    self.assertNotIn(secret, "".join(client.transcript))

    def test_start_uses_installed_stable_audio_instead_of_uninstalled_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            stable = next(m for m in manifest()["models"] if m["id"] == "stable-audio-open-1.0")
            target = hs.plugin_model_dir(stable, Path(tmp))
            for name in stable["hf_files"]:
                file = target / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(b"weights")
            # A configured Python permits routing; cancellation avoids loading dummy weights.
            with McpSession({"HARNESS_MODELS_DIR": tmp, "GENAUDIO_DEFAULT_MODEL": "audioldm2",
                             "GENAUDIO_LOCAL_PYTHON": sys.executable, "GENAUDIO_GPU_HANDOFF": "false"}) as client:
                for task in ("sfx", "music"):
                    job = client.call("start_text_to_" + task, {"prompt": "mock", "backend": "local",
                                      "output_path": str(Path(tmp) / (task + ".wav"))})
                    self.assertEqual(job["model_id"], stable["id"])
                    client.call("cancel_job", {"job_id": job["job_id"]})

    def test_ui_sfx_inspection_and_postprocessing_with_and_without_ffmpeg(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Node remains directly executable, while an empty PATH forces the WAV fallback.
            for fallback in (False, True):
                with self.subTest(fallback=fallback), McpSession({"PATH": tmp} if fallback else {}) as client:
                    source, output = root / f"click-{fallback}.wav", root / f"finished-{fallback}.wav"
                    result = client.call("synthesize_ui_sfx", {"preset": "click", "duration_sec": .8, "sample_rate": 24000, "seed": 42, "gain_db": -24, "output_path": str(source)})
                    self.assertTrue(result["ok"])
                    self.assertEqual(source.read_bytes()[:4], b"RIFF")
                    with wave.open(str(source)) as wav:
                        self.assertEqual(wav.getnchannels(), 1)
                        self.assertEqual(wav.getframerate(), 24000)
                        pcm = wav.readframes(wav.getnframes())
                    metrics = client.call("inspect_audio_asset", {"input_path": str(source)})
                    self.assertEqual(metrics["sample_rate"], 24000)
                    self.assertEqual(metrics["channels"], 1)
                    self.assertAlmostEqual(metrics["duration_sec"], .8, places=3)
                    self.assertTrue(-60 < metrics["peak_dbfs"] < 0)
                    # Add real silence to make trim behavior observable.
                    with wave.open(str(source), "wb") as wav:
                        wav.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                        wav.writeframes(b"\0\0" * 4800 + pcm + b"\0\0" * 4800)
                    processed = client.call("postprocess_game_audio", {"input_path": str(source), "output_path": str(output), "format": "wav",
                        "trim_silence": True, "max_duration_sec": .6, "loop": True, "loop_crossfade_sec": .04,
                        "fade_in_sec": .02, "fade_out_sec": .02, "loudness_lufs": -18, "sample_rate": 22050, "channels": 1})
                    self.assertTrue(processed["ok"])
                    self.assertIn(processed["processor"], ("ffmpeg", "node-wav"))
                    if fallback:
                        self.assertEqual(processed["processor"], "node-wav")
                        self.assertTrue(any("RMS" in w for w in processed["warnings"]))
                    after = processed["after"]
                    self.assertEqual(after["sample_rate"], 22050)
                    self.assertEqual(after["channels"], 1)
                    self.assertTrue(.45 < after["duration_sec"] < .6)
                    self.assertLessEqual(after["peak_dbfs"], 0)
                    self.assertGreater(after["rms_dbfs"], metrics["rms_dbfs"])
                    with wave.open(str(output)) as wav:
                        samples = array.array("h", wav.readframes(wav.getnframes()))
                    self.assertLess(abs(samples[0]), 100)
                    self.assertLess(abs(samples[-1]), 100)

    def test_async_local_and_custom_byo_routing_handoff_cancel_and_redaction(self):
        events, requests = [], []
        entered, release = threading.Event(), threading.Event()
        token, secret = "private-gpu-async", "private-api-async"
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            wav.writeframes(b"\0\0" * 1600)
        audio = base64.b64encode(buf.getvalue()).decode()

        class Worker(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path != "/gpu/status":
                    self.send_error(404)
                    return
                payload = b'{"ok":true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path in ("/gpu/acquire", "/gpu/release"):
                    events.append((self.path, body, self.headers.get("Authorization")))
                    response = {"ok": True, "token": token, "secret": secret}
                elif self.path != "/generate":
                    self.send_error(404)
                    return
                else:
                    requests.append((body, self.headers.get("Authorization")))
                    if body["prompt"] == "hold":
                        entered.set()
                        release.wait(15)
                    if body["prompt"] == "fail":
                        response = {"error": secret + token, "status": "failed"}
                    elif "model_dir" in body:
                        Path(body["output_path"]).write_bytes(buf.getvalue())
                        response = {"output_path": body["output_path"]}
                    else:
                        response = {"b64_wav": audio, "secret": secret}
                payload = json.dumps(response).encode()
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def log_message(self, *_):
                pass

        worker = ThreadingHTTPServer(("127.0.0.1", 0), Worker)
        worker.daemon_threads = True
        thread = threading.Thread(target=worker.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{worker.server_address[1]}"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                env = {"HARNESS_MODELS_DIR": tmp, "HARNESS_RUN_MODE": "local", "GENAUDIO_LOCAL_WORKER_URL": base,
                       "GENAUDIO_BYO_BASE_URL": base, "GENAUDIO_CUSTOM_API_KEY": secret,
                       "HARNESS_GPU_CONTROL_URL": base, "HARNESS_GPU_CONTROL_TOKEN": token, "GENAUDIO_GPU_HANDOFF": "true",
                       "GENAUDIO_DEFAULT_MODEL": "stable-audio-open-1.0"}
                with McpSession(env) as client:
                    self.assertTrue(client.call("get_audio_capabilities")["gpu_handoff"]["remote_status"]["reachable"])
                    for backend in ("local", "byo"):
                        for task in ("sfx", "music", "speech"):
                            with self.subTest(backend=backend, task=task):
                                output = Path(tmp) / f"{backend}-{task}.wav"
                                args = {"prompt": "mock audio", "backend": backend, "provider": "custom", "output_path": str(output)}
                                if task != "speech":
                                    args["model_id"] = "stable-audio-open-1.0"
                                started = client.call("start_text_to_" + task, args)
                                done = client.call("get_job_status", {"job_id": started["job_id"], "wait_sec": 15})
                                self.assertEqual(done["status"], "succeeded", done)
                                self.assertTrue(output.is_file())
                                self.assertEqual(done["backend"], backend)
                                model = next(m for m in manifest()["models"] if m["id"] == done["model_id"])
                                self.assertIn(model["task"], ("text-to-" + task, "text-to-audio") if task != "speech" else ("text-to-speech",))
                    # Local jobs acquire/release; BYO never touches the GPU control endpoint.
                    self.assertEqual([e[0] for e in events], ["/gpu/acquire", "/gpu/release"] * 3)
                    for acquire, relinquish in zip(events[::2], events[1::2]):
                        self.assertEqual(acquire[1]["owner"], relinquish[1]["owner"])
                        self.assertEqual(acquire[2], "Bearer " + token)
                        self.assertEqual(acquire[1]["timeout_sec"], 660)
                    self.assertEqual([b["task"] for b, _ in requests], ["text-to-sfx", "text-to-music", "text-to-speech"] * 2)
                    self.assertTrue(all(auth == "Bearer " + secret for _, auth in requests[3:]))
                    # Long-poll and cancel can execute concurrently on the stdio pipe.
                    for backend in ("local", "byo"):
                        entered.clear()
                        release.clear()
                        job = client.call("start_text_to_sfx", {"prompt": "hold", "backend": backend, "provider": "custom", "output_path": str(Path(tmp) / f"cancel-{backend}.wav")})
                        self.assertTrue(entered.wait(5))
                        poll_id = client.send("tools/call", {"name": "get_job_status", "arguments": {"job_id": job["job_id"], "wait_sec": 15}})
                        cancel_id = client.send("tools/call", {"name": "cancel_job", "arguments": {"job_id": job["job_id"]}})
                        replies = {r["id"]: r for r in (client.receive(), client.receive())}
                        self.assertIn(cancel_id, replies)
                        done = json.loads(replies[poll_id]["result"]["content"][0]["text"])
                        self.assertEqual(done["status"], "cancelled", done)
                        release.set()
                    self.assertEqual([e[0] for e in events], ["/gpu/acquire", "/gpu/release"] * 4)
                    for backend in ("local", "byo"):
                        job = client.call("start_text_to_sfx", {"prompt": "fail", "backend": backend, "provider": "custom", "output_path": str(Path(tmp) / f"fail-{backend}.wav")})
                        self.assertEqual(client.call("get_job_status", {"job_id": job["job_id"], "wait_sec": 15})["status"], "failed")
                dump = "".join(client.transcript)
                self.assertNotIn(secret, dump)
                self.assertNotIn(token, dump)
                self.assertEqual([e[0] for e in events], ["/gpu/acquire", "/gpu/release"] * 5)
        finally:
            release.set()
            worker.shutdown()
            worker.server_close()
            thread.join(timeout=5)

    def test_local_worker_missing_dependencies_is_structured(self):
        # -S excludes installed site packages, making this deterministic even on ML hosts.
        proc = subprocess.run([sys.executable, "-S", str(GENAUDIO_DIR / "mcp" / "local_worker.py")],
                              input=json.dumps({"backend": "stable-audio", "prompt": "mock", "output_path": "unused.wav"}),
                              capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 1)
        errors = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["type"], "error")
        self.assertIn("torch", errors[0]["missing_packages"])
        self.assertIn("--profile stable-audio", errors[0]["install_hint"])
        self.assertNotIn("Traceback", proc.stderr)


class TestGuiSmoke(unittest.TestCase):
    def test_dynamic_helpers_and_multi_pool_rows(self):
        try:
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
            from PySide6.QtWidgets import QApplication
            import harness_gui as hg
        except ImportError as exc:
            self.skipTest(f"PySide6 unavailable: {exc}")
        app = QApplication.instance() or QApplication([])
        with plugin_workspace() as (root, ws), contextlib.ExitStack() as patches:
            patches.enter_context(mock.patch.object(hg, "AGENTS_DIR", ws / ".opencode" / "agents"))
            patches.enter_context(mock.patch.object(hc, "get_saved_api_profiles", return_value=[]))
            patches.enter_context(mock.patch.object(hc, "get_active_api_profile", return_value=None))
            patches.enter_context(mock.patch.object(hc, "get_models_dir", return_value=root / "models"))
            def no_modal(*args, **kwargs):
                raise AssertionError(f"Unexpected modal: {args[1:]}")
            for method in ("warning", "critical", "question"):
                patches.enter_context(mock.patch.object(hg.QMessageBox, method, side_effect=no_modal))
            for pid in ("gen3d", "genaudio"):
                hp.install(str(HARNESS_ROOT / "plugins" / pid), ws, local=True)
            plugin = next(p for p in hp.list_plugins(ws) if p["id"] == "genaudio")
            self.assertEqual(hg._plugin_setting_key(plugin, "_DEFAULT_MODEL"), "GENAUDIO_DEFAULT_MODEL")
            self.assertEqual(hg._plugin_model_owner_hint(plugin, "genaudio"), "Audio Generator")
            self.assertEqual(hg._plugin_model_owner_hint({}, "unknown"), "plg-unknown-*")
            for provider, key in (("tripo", "TRIPO_API_KEY"), ("meshy", "MESHY_API_KEY"), ("elevenlabs", "ELEVENLABS_API_KEY"),
                                  ("fal", "FAL_KEY"), ("replicate", "REPLICATE_API_TOKEN"), ("openai", "OPENAI_API_KEY")):
                meta = {**plugin, "secrets": [{"key": key}], "secrets_configured": [key]}
                self.assertTrue(hg._plugin_byo_ready(meta, {"GENAUDIO_BYO_PROVIDER": provider}))
                self.assertFalse(hg._plugin_byo_ready({**meta, "secrets_configured": []}, {"GENAUDIO_BYO_PROVIDER": provider}))
            custom_meta = {**plugin, "secrets_configured": ["GENAUDIO_CUSTOM_API_KEY"]}
            self.assertFalse(hg._plugin_byo_ready(custom_meta, {"GENAUDIO_BYO_PROVIDER": "custom"}))
            for url, ready in (("http://127.0.0.1:1234", True), ("https://audio.example/api", True),
                               ("http://example.com", False), ("https://user:pass@example.com", False),
                               ("garbage", False), ("https://example.com:bad", False)):
                self.assertEqual(hg._plugin_byo_ready(plugin, {"GENAUDIO_BYO_PROVIDER": "custom", "GENAUDIO_BYO_BASE_URL": url}), ready)
            parent = hg.QWidget()
            dlg = hg.ModelCatalogDialog(parent, initial_pool="audio-gen")
            self.assertEqual(dlg.pool_combo.currentData(), "audio-gen")
            self.assertEqual(dlg.table.rowCount(), 8)
            self.assertTrue(any("stable-audio-open-1.0" in dlg.table.item(i, 0).text() for i in range(8)))
            dlg._set_plugin_default({"plugin_id": "genaudio", "id": "stable-audio-open-1.0"})
            self.assertEqual(hp.get_plugin_settings("genaudio")["GENAUDIO_DEFAULT_MODEL"], "stable-audio-open-1.0")
            dlg.deleteLater()
            settings = hg.PluginSettingsDialog(parent, plugin)
            self.assertEqual(settings.runtime_profile_combo.count(), 4)
            self.assertTrue(settings.warning_label.isHidden())
            settings.widgets["GENAUDIO_GPU_HANDOFF"].setChecked(False)
            self.assertFalse(settings.warning_label.isHidden())
            self.assertIn("OOM", settings.warning_label.text())
            settings.deleteLater()
            custom = hc.save_custom_stack({"id": "both-pools", "label": "Both Pools", "default_agent": "chief-of-staff",
                                          "active_agents": ["chief-of-staff", "plg-gen3d-generator", "plg-genaudio-generator"], "local_slots": 1})
            win = hg.HarnessMainWindow()
            try:
                def select(sid):
                    idx = win.launch_stack.findData(sid)
                    self.assertGreaterEqual(idx, 0, sid)
                    win.launch_stack.setCurrentIndex(idx)
                    app.processEvents()
                for sid in ("team", "solo", "dual", custom["id"]):
                    select(sid)
                    pools = win._active_stack_model_pools()
                    self.assertEqual({p["pool"] for p in pools}, {"3d-gen", "audio-gen"})
                    self.assertEqual(win._active_launch_pool, pools[0])
                    self.assertFalse(win.launch_plugin_model_row.isHidden())
                    self.assertFalse(win.launch_extra_plugin_models_box.isHidden())
                    self.assertEqual(win.launch_extra_plugin_models_layout.rowCount(), 1)
                    self.assertEqual(len(win._launch_extra_plugin_model_rows), 1)
                    self.assertEqual(len(win.cs_plugin_model_note.text().splitlines()), 2)
                    self.assertIn("Audio Generator", win.cs_plugin_model_note.text())
                    self.assertIn("3D Generator", win.cs_plugin_model_note.text())
                    extra = win._launch_extra_plugin_model_rows[0]
                    self.assertFalse(extra["row"].isHidden())
                    self.assertGreater(extra["combo"].count(), 1)
                    with mock.patch.object(win, "_open_model_catalog") as catalog:
                        extra["download"].click()
                        catalog.assert_called_once_with(initial_pool=extra["pool"]["pool"])
                    with mock.patch.object(win, "_configure_plugin_model_plugin") as configure:
                        extra["configure"].click()
                        configure.assert_called_once_with(extra["pool"])
                # Test extra-row selection saving only its own settings/backend.
                select("solo")
                hp.set_plugin_secrets("genaudio", {"ELEVENLABS_API_KEY": "gui-key"})
                win._refresh_launch_plugin_models()
                extra = next(r for r in win._launch_extra_plugin_model_rows if r["pool"]["plugin_id"] == "genaudio")
                combo = extra["combo"]
                byo_index = next(i for i in range(combo.count()) if combo.itemData(i)[0] == "byo")
                combo.activated.emit(byo_index)
                self.assertIs(win._launch_extra_plugin_model_rows[0]["combo"], combo)
                app.processEvents()
                self.assertEqual(hp.get_plugin_settings("genaudio")["GENAUDIO_BACKEND"], "byo")
                self.assertEqual(hp.get_plugin_settings("gen3d")["GEN3D_BACKEND"], "auto")
                stable = hp.get_plugin_models("audio-gen", ws)[0]
                for path in hs.plugin_model_file_paths(stable, root / "models"):
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b"weights")
                win._refresh_launch_plugin_models()
                extra = win._launch_extra_plugin_model_rows[0]
                idx = next(i for i in range(extra["combo"].count()) if extra["combo"].itemData(i)[0] == "model")
                extra["combo"].activated.emit(idx)
                app.processEvents()
                self.assertEqual(hp.get_plugin_settings("genaudio")["GENAUDIO_BACKEND"], "auto")
                self.assertEqual(hp.get_plugin_settings("genaudio")["GENAUDIO_DEFAULT_MODEL"], stable["id"])
                for sid, pool in (("genaudio", "audio-gen"), ("genaudio-game-team", "audio-gen"), ("gen3d", "3d-gen")):
                    select(sid)
                    self.assertEqual(win._active_launch_pool["pool"], pool)
                    self.assertFalse(win.launch_plugin_model_row.isHidden())
                    self.assertTrue(win.launch_extra_plugin_models_box.isHidden())
                    self.assertEqual(win.launch_extra_plugin_models_layout.rowCount(), 0)
                    self.assertEqual(len(win.cs_plugin_model_note.text().splitlines()), 1)
                hp.disable("genaudio", ws)
                win._on_plugins_changed()
                select(custom["id"])
                self.assertEqual({p["pool"] for p in win._active_stack_model_pools()}, {"3d-gen"})
                self.assertTrue(win.launch_extra_plugin_models_box.isHidden())
                select("solo")
                self.assertEqual(win._active_launch_pool["pool"], "3d-gen")
                self.assertTrue(win.launch_extra_plugin_models_box.isHidden())
                hp.disable("gen3d", ws)
                win._on_plugins_changed()
                select("solo")
                self.assertIsNone(win._active_launch_pool)
                self.assertTrue(win.launch_plugin_model_row.isHidden())
                self.assertTrue(win.launch_extra_plugin_models_box.isHidden())
                self.assertTrue(win.cs_plugin_model_note.isHidden())
            finally:
                win.close()
                win.deleteLater()
                parent.deleteLater()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
