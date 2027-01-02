"""Offline regression coverage for catalog downloads and explicit stack routes."""

import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import struct
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import harness_cli as hc
import harness_setup as hs

HAS_QT = importlib.util.find_spec("PySide6") is not None
if HAS_QT:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import harness_gui as gui

MIB = 1024**2
TINY = {"qwen3.5-122b-a10b": 10_943_552, "minimax-m2.5": 8_238_112}
PROFILE = {"id": "demo", "name": "Demo", "model": "test", "base_url": "http://127.0.0.1:1234/v1"}
AGENTS = ("chief-of-staff", "developer", "reviewer")
STACK = {"id": "coding-team", "label": "Coding Team", "short_desc": "Demo",
         "active_agents": AGENTS, "default_agent": AGENTS[0], "api_agents": AGENTS,
         "local_slots": 1, "supports_hybrid": False, "agent_models": dict.fromkeys(AGENTS, "api:demo")}


def entry(name, size, digest="a" * 64):
    return {"type": "file", "path": name, "size": size, "lfs": {"size": size, "oid": digest}}


class FixtureResponse(io.RawIOBase):
    """Stream a GGUF v3 header and padding without allocating the entire model."""
    status = 200
    headers = {"Content-Type": "application/octet-stream"}
    header = struct.pack("<4sIQQ", b"GGUF", 3, 0, 0)

    def __init__(self, size):
        self.remaining = size
        self.first = True

    def read(self, n):
        count = min(n, self.remaining)
        self.remaining -= count
        prefix = self.header if self.first else b""
        self.first = False
        return prefix + bytes(count - len(prefix))

    @classmethod
    def digest(cls, size):
        sha = hashlib.sha256()
        with cls(size) as src:
            while chunk := src.read(MIB):
                sha.update(chunk)
        return sha.hexdigest()


class ModelTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        # Keep fixture checksums out of the user's saved ones.
        patch = mock.patch.object(hs, "DIGEST_CACHE_FILE", self.root / "verified-files.json")
        patch.start()
        self.addCleanup(patch.stop)

    def test_builtin_catalog(self):
        self.assertEqual(len(hs.BUILTIN_LOCAL_MODELS), 53)
        split = 0
        for model in hs.BUILTIN_LOCAL_MODELS:
            with self.subTest(model=model["id"]):
                names = model.get("hf_files", [model["hf_file"]])
                split += len(names) > 1
                self.assertEqual(names[0], model["hf_file"])
                self.assertEqual(hs.model_shard_paths(model, self.root)[0], hs.model_file_path(model, self.root))
                if len(names) > 1:
                    for i, name in enumerate(names, 1):
                        self.assertTrue(name.endswith(f"-{i:05}-of-{len(names):05}.gguf"))
                tree = [entry(name, TINY.get(model["id"], 512 * MIB) if i == 0 else 512 * MIB)
                        for i, name in enumerate(names)]
                with mock.patch.object(hs, "_hf_tree", return_value=tree) as fetch:
                    info = hs.inspect_hf_model(model, "fixture")
                fetch.assert_called_once_with(model["hf_repo"], model.get("hf_revision", "main"),
                                              names[0].rpartition("/")[0], "fixture")
                self.assertEqual(info["shard_count"], len(names))
                self.assertEqual(info["size_bytes"], sum(e["size"] for e in tree))
                self.assertEqual(info["sha256"], "" if len(names) > 1 else "a" * 64)
                self.assertTrue(info["all_verified"])
        self.assertEqual(split, 7)

    def test_size_limits_and_pins(self):
        for size in (MIB - 1, 128 * 1024**3 + 1):
            with self.assertRaises(ValueError):
                hs._hf_file_info(entry("test.gguf", size), allow_shard=True)
        with self.assertRaises(ValueError):
            hs._hf_file_info(entry("test.gguf", 8 * MIB))
        model = next(m for m in hs.BUILTIN_LOCAL_MODELS if m["id"] == "gpt-oss-120b")
        a, b = model["hf_files"]
        with mock.patch.object(hs, "_hf_tree", return_value=[entry(a, MIB), entry(b, MIB)]):
            with self.assertRaisesRegex(ValueError, "total"):
                hs.inspect_hf_model(model)
        with mock.patch.object(hs, "_hf_tree", return_value=[entry(a, MIB), entry(b, 256 * MIB)]):
            with self.assertRaisesRegex(ValueError, "SHA256 mismatch"):
                hs.inspect_hf_model({**model, "shard_meta": {b: {"sha256": "b" * 64}}})
        with self.assertRaisesRegex(ValueError, "pinned"):
            hs.inspect_hf_model({"hf_repo": "org/repo", "hf_file": "one.gguf", "sha256": "sha256:bad"})

    def test_install_and_repair(self):
        model = next(m for m in hs.BUILTIN_LOCAL_MODELS if m["id"] == "gpt-oss-120b")
        sizes = [TINY["minimax-m2.5"], 256 * MIB]
        tree = [entry(name, size, FixtureResponse.digest(size)) for name, size in zip(model["hf_files"], sizes)]
        first, second = hs.model_shard_paths(model, self.root)
        urls = [hs.get_hf_url(model, filename=name, allow_shard=True) for name in model["hf_files"]]
        requests = []

        def response(url, *args):
            requests.append(url)
            return FixtureResponse(sizes[urls.index(url)])

        def install(expected):
            requests.clear()
            self.assertTrue(hs.download_model(model, self.root, confirmed=True, status_cb=lambda msg: None))
            self.assertEqual(requests, expected)
            self.assertTrue(hs.is_model_installed(model, self.root))

        with mock.patch.object(hs, "_hf_tree", return_value=tree), mock.patch.object(hs, "_hf_open", response):
            install(urls)
            self.assertEqual(hs.resolve_model_gguf_for_bench(model, self.root), first)
            manifest = hs._shard_manifest_path(model, self.root)
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(manifest.stat().st_mode), 0o600)
            records = json.loads(manifest.read_text())["shards"]
            self.assertEqual([s["size_bytes"] for s in records], sizes)
            self.assertEqual([s["sha256"] for s in records], [e["lfs"]["oid"] for e in tree])
            before = second.stat()
            with second.open("r+b") as f:
                f.seek(-1, 2)
                f.write(b"!")
            os.utime(second, ns=(before.st_atime_ns, before.st_mtime_ns))
            self.assertFalse(hs.is_model_installed(model, self.root))
            install([urls[1]])
            with second.open("r+b") as f:
                f.truncate(12 * MIB)
            self.assertFalse(hs.is_model_installed(model, self.root))
            install([urls[1]])
            manifest.unlink()
            self.assertFalse(hs.is_model_installed(model, self.root))
            self.assertTrue(hs.is_model_installed({**model, "shard_meta": records}, self.root))
            install([])
            first.unlink()
            self.assertFalse(hs.is_model_installed(model, self.root))
            if HAS_QT:
                requests.clear()
                results = []
                worker = gui._ModelDownloadThread(model, self.root)
                worker.finished_result.connect(lambda ok, msg: results.append(ok))
                worker.run()
                self.assertEqual(results, [True])
                self.assertEqual(requests, urls[:1])
                self.assertTrue(hs.is_model_installed(model, self.root))

    def test_legacy_single_and_verified_single(self):
        model = {"rel_path": "model.gguf", "hf_file": "one.gguf"}
        path = self.root / model["rel_path"]
        size = 11 * MIB
        path.write_bytes(FixtureResponse(size).read(size))
        digest = FixtureResponse.digest(size)
        pinned = {**model, "sha256": digest}
        self.assertTrue(hs.is_model_installed(model, self.root))
        self.assertTrue(hs.is_model_installed(pinned, self.root))
        hs._write_shard_manifest(model, self.root, [{"filename": "one.gguf", "size_bytes": size, "sha256": digest}])
        with path.open("r+b") as f:
            f.seek(-1, 2)
            f.write(b"!")
        self.assertFalse(hs.is_model_installed(model, self.root))
        self.assertFalse(hs.is_model_installed(pinned, self.root))
        manifest = hs._shard_manifest_path(model, self.root)
        manifest.write_text("{}")
        self.assertFalse(hs.is_model_installed(model, self.root))
        if os.name != "nt":
            manifest.unlink()
            manifest.symlink_to(path)
            self.assertFalse(hs.is_model_installed(model, self.root))

    def test_env_key_and_value_controls(self):
        with mock.patch.object(hs, "HARNESS_ENV_FILE", self.root / "settings"):
            for ch in "\r\n\0\t\x1b\x7f\x85":
                for args in (("A" + ch, "ok"), ("A", "v" + ch)):
                    with self.assertRaises(ValueError):
                        hs._save_harness_env_key(*args)
            self.assertEqual(list(self.root.iterdir()), [])

    @unittest.skipUnless(HAS_QT, "PySide6 unavailable")
    def test_catalog_inspection_thread(self):
        model = next(m for m in hs.BUILTIN_LOCAL_MODELS if m["id"] == "minimax-m2.5")
        tree = [entry(name, 256 * MIB if i else TINY[model["id"]]) for i, name in enumerate(model["hf_files"])]
        results = []
        thread = gui._HfInspectThread("model", model=model)
        thread.file_ready.connect(results.append)
        with mock.patch.object(hs, "_hf_tree", return_value=tree):
            thread.run()
        self.assertEqual(results[0]["shard_count"], 4)
        self.assertEqual(results[0]["size_bytes"], sum(e["size"] for e in tree))
        self.assertTrue(results[0]["all_verified"])
        app = gui.QApplication.instance() or gui.QApplication([])
        with (mock.patch.object(hc, "load_env_vars", return_value={}),
              mock.patch.object(hs, "reload_local_models"),
              mock.patch.object(hs.hhw, "load_hardware_profile", return_value=None)):
            dialog = gui._ModelDialog(None)
        dialog.models_dir = self.root
        with mock.patch.object(gui, "QMessageBox") as box:
            box.return_value.exec.return_value = box.Yes
            self.assertTrue(dialog._confirm_download(model, results[0]))
            text = box.return_value.setText.call_args.args[0]
            self.assertIn("4 shards", text)
            self.assertIn("Total size:", text)
            self.assertNotIn("WARNING", text)
            self.assertFalse(dialog._confirm_download(model, {**results[0], "all_verified": False}))
            box.warning.assert_called_once()
        dialog.deleteLater()
        app.processEvents()


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.stacks = {**hc.AGENT_STACKS, STACK["id"]: STACK}
        for name, value in (("load_env_vars", {}), ("get_all_stacks", self.stacks),
                            ("get_saved_api_profiles", [PROFILE])):
            patch = mock.patch.object(hc, name, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_resolution(self):
        for mode in ("api", "hybrid", "cloud", "local"):
            result = hc.resolve_effective_routes("coding-team", mode)
            self.assertEqual(result["routes"], STACK["agent_models"])
            self.assertEqual(bool(result["conflicts"]), mode == "local")
            self.assertTrue(result["uses_cloud"])
            self.assertFalse(result["uses_local"])
        missing = hc.resolve_effective_routes(STACK, "api", profiles=[])
        self.assertEqual(missing["missing_profiles"], ["demo"])
        self.assertEqual(len(missing["conflicts"]), 3)
        team = hc.AGENT_STACKS["team"]
        for mode in ("local", "api", "cloud"):
            result = hc.resolve_effective_routes("team", mode, api_profile_id="demo")
            for a in team["active_agents"]:
                remote = mode == "cloud" or (mode == "api" and a in team["api_agents"])
                self.assertEqual(result["routes"][a], "api:demo" if remote else "local")

    def test_cli_dispatch_and_conflicts(self):
        with (mock.patch.object(hc, "init_target_dir_for_cli", return_value=Path.cwd()),
              mock.patch.object(hc, "_run_opencode", return_value=0) as run,
              mock.patch.object(hc, "_build_config", return_value=("{}", {})) as build,
              mock.patch.object(hc, "ensure_local_server") as server,
              mock.patch("sys.stderr", new_callable=io.StringIO) as err):
            args = ["--stack", "coding-team", "--exec-mode", "focused"]
            self.assertEqual(hc.main(args + ["local"]), 1)
            self.assertIn("conflicts with Local mode", err.getvalue())
            run.assert_not_called()
            build.assert_not_called()
            for mode in ("cloud", "api"):
                self.assertEqual(hc.main(args + [mode]), 0)
                self.assertEqual(build.call_args.kwargs["profiles"], dict.fromkeys(AGENTS, PROFILE))
            self.assertEqual(run.call_count, 2)
            self.stacks["coding-team"] = {**STACK, "agent_models": {"developer": "api:demo"}}
            self.assertEqual(hc.launch_cloud_only(Path.cwd(), stack_override="coding-team"), 1)
            with mock.patch.object(hc, "get_saved_api_profiles", return_value=[]):
                self.assertEqual(hc.launch_api(Path.cwd(), None, stack_override="coding-team"), 1)
            self.assertEqual(run.call_count, 2)
            server.assert_not_called()
            server.return_value = (4096, 1)
            with (mock.patch.object(hc, "ensure_hardware_profile"), mock.patch.object(hs, "model_supports_tools", return_value=True)):
                self.assertEqual(hc.launch_api(Path.cwd(), {"id": "test"}, stack_override="coding-team"), 0)
            self.assertEqual(build.call_args.kwargs["profiles"], {"developer": PROFILE})
            server.assert_called_once()

    @unittest.skipUnless(HAS_QT, "PySide6 unavailable")
    def test_desktop_saved_routes(self):
        app = gui.QApplication.instance() or gui.QApplication([])
        with (mock.patch.object(gui.HarnessMainWindow, "reload_all"),
              mock.patch.object(gui.HarnessMainWindow, "_start_update_check"),
              mock.patch.object(hs, "is_model_installed", return_value=False),
              mock.patch.object(gui, "spawn_in_terminal") as spawn,
              mock.patch.object(gui.QMessageBox, "warning") as warn):
            window = gui.HarnessMainWindow()
            window.dismiss_splash()
            window._populate_stack_combos("coding-team", "team")
            for mode in ("local", "cloud", "api", "local"):
                window.launch_mode.setCurrentIndex(window.launch_mode.findData(mode))
                displayed = {r["agent"]: r["model_combo"].currentData() for r in window._cs_rows}
                self.assertEqual(displayed, STACK["agent_models"])
                self.assertEqual(window.btn_launch.isEnabled(), mode != "local")
                self.assertIn("resolve route conflict" if mode == "local" else mode,
                              window.launch_cmd_preview.toPlainText())
            self.assertIn("conflicts", window.cs_routing_note.text())
            self.assertIn("conflicts", window.launch_readiness_label.text())
            window._launch_session()
            warn.assert_called_once()
            spawn.assert_not_called()
            combo = window._cs_rows[0]["model_combo"]
            combo.setCurrentIndex(combo.findData("local"))
            window.launch_mode.setCurrentIndex(window.launch_mode.findData("cloud"))
            self.assertEqual(combo.currentData(), "local")
            self.assertIn("conflicts with Cloud API", combo.currentText())
            self.assertFalse(window.btn_launch.isEnabled())
            window.deleteLater()
            app.processEvents()


class TestEnvKeyNames(unittest.TestCase):  # #35
    def test_invalid_names_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / "cloud-coder.env"
            with mock.patch.object(hs, "HARNESS_ENV_FILE", env_file):
                for key in ("FOO=BAR", "FOO;id", "FOO BAR", "", "1FOO", "FOO\n", None):
                    with self.subTest(key=key), self.assertRaises(ValueError):
                        hs._save_harness_env_key(key, "val")
                self.assertFalse(env_file.exists())
                hs._save_harness_env_key("FOO_1", "val")
                self.assertIn("FOO_1=", env_file.read_text())
