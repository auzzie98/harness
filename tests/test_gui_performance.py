#!/usr/bin/env python3
"""Keep slow work off the desktop app's UI thread and out of repeat launches.

These tests count expensive operations instead of timing them, so they do not
depend on how fast the machine is.
"""
import hashlib
import json
import os
import struct
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import harness_cli as hc  # noqa: E402
import harness_hw as hw  # noqa: E402
import harness_setup as hs  # noqa: E402

try:
    import harness_gui as gui
    HAS_QT = not gui._QT_ERROR
except ImportError:
    HAS_QT = False

SIZE = 11 * 1024**2


class ModelFixture(unittest.TestCase):
    """One verified model that counts as a large file, and a private digest cache."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cache = self.root / "config" / "verified-files.json"
        self.models = self.root / "models"
        self.models.mkdir()
        self.path = self.models / "model.gguf"
        data = b"GGUF" + struct.pack("<IQQ", 3, 0, 0) + bytes(SIZE - 24)
        self.path.write_bytes(data)
        self.sha = hashlib.sha256(data).hexdigest()
        self.model = {"id": "m", "label": "Model", "rel_path": "model.gguf", "hf_file": "model.gguf",
                      "size_gib": 0.01, "sha256": self.sha}
        for name, value in (("DIGEST_CACHE_FILE", self.cache), ("DIGEST_CACHE_MIN_BYTES", 1024**2), ("_DIGESTS", {})):
            self.patch(hs, name, value)
        self.hash_threads = []
        real = hs._hash_file

        def counted(path, cancel_event=None):
            self.hash_threads.append(threading.get_ident())
            return real(path, cancel_event)

        self.patch(hs, "_hash_file", counted)

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def restart(self):
        """Forget everything a new process would not know."""
        hs._DIGESTS.clear()
        self.hash_threads.clear()

    def installed(self):
        return hs.is_model_installed(self.model, self.models)

    def damage(self):
        before = self.path.stat()
        with self.path.open("r+b") as f:
            f.seek(-1, 2)
            f.write(b"!")
        os.utime(self.path, ns=(before.st_atime_ns, before.st_mtime_ns))


class DigestCacheTests(ModelFixture):
    @unittest.skipIf(os.name == "nt", "digests are not reused on Windows")
    def test_next_launch_reuses_digest_until_file_changes(self):
        self.assertTrue(self.installed())
        self.assertEqual(len(self.hash_threads), 1)
        self.assertEqual(self.cache.stat().st_mode & 0o777, 0o600)
        self.restart()
        self.assertTrue(self.installed())
        self.assertEqual(self.hash_threads, [])
        # Same size and restored mtime: only ctime shows the change.
        self.damage()
        self.restart()
        self.assertFalse(self.installed())
        self.assertEqual(len(self.hash_threads), 1)

    @unittest.skipIf(os.name == "nt", "digests are not reused on Windows")
    def test_cached_digest_is_still_compared_with_the_pin(self):
        self.assertTrue(self.installed())
        self.assertFalse(hs.is_model_installed({**self.model, "sha256": "a" * 64}, self.models))

    def test_unusable_cache_only_costs_a_hash(self):
        for content in ("", "[]", '{"files": []}', json.dumps({"files": {str(self.path): {"identity": "x"}}})):
            with self.subTest(content=content):
                self.cache.parent.mkdir(exist_ok=True)
                self.cache.write_text(content)
                self.restart()
                self.assertTrue(self.installed())
                self.assertEqual(len(self.hash_threads), 1)

    def test_windows_never_reuses_digests_for_real_checks(self):
        self.patch(hs, "IS_WINDOWS", True)
        for _ in range(2):
            self.assertTrue(self.installed())
        self.assertEqual(len(self.hash_threads), 2)
        self.assertFalse(self.cache.exists())
        with hs.cached_digests_only({}):  # Display may reuse this session's result.
            self.assertTrue(self.installed())
        self.assertEqual(len(self.hash_threads), 2)

    def test_display_mode_defers_hashing(self):
        pending = {}
        with hs.cached_digests_only(pending):
            self.assertTrue(self.installed())
        self.assertEqual(self.hash_threads, [])
        self.assertEqual(pending, {str(self.path): self.sha})
        # Outside the block, the real check hashes as usual.
        self.damage()
        self.assertFalse(self.installed())
        pending.clear()
        with hs.cached_digests_only(pending):
            self.assertFalse(self.installed())
        self.assertEqual(pending, {})

    def test_verify_ignores_saved_digests(self):
        missing = {**self.model, "id": "x", "label": "Missing", "rel_path": "missing.gguf"}
        self.assertEqual(hs.verify_model_files([self.model, missing], self.models),
                         {"checked": ["Model"], "failed": []})
        # Silent disk damage: contents differ while the saved identity still matches.
        self.damage()
        hs._remember_digest(self.path, self.path.stat(), self.sha)
        if os.name != "nt":
            self.assertTrue(self.installed())
        self.assertEqual(hs.verify_model_files([self.model], self.models), {"checked": [], "failed": ["Model"]})
        self.assertFalse(self.installed())
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(InterruptedError):
            hs.verify_model_files([self.model], self.models, cancel_event=cancel)


class GgufHeaderTests(unittest.TestCase):
    @staticmethod
    def text(value):
        return struct.pack("<Q", len(value)) + value

    def header(self, tokens):
        kv = [self.text(b"general.architecture") + struct.pack("<I", 8) + self.text(b"llama"),
              self.text(b"tokenizer.ggml.tokens") + struct.pack("<IIQ", 9, 8, len(tokens))
              + b"".join(map(self.text, tokens)),
              # Needed values may follow the token list, so skipping must land exactly here.
              self.text(b"llama.block_count") + struct.pack("<II", 4, 32)]
        return b"GGUF" + struct.pack("<IQQ", 3, 0, len(kv)) + b"".join(kv)

    def test_token_lists_are_skipped_exactly_and_headers_read_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.gguf"
            # Ends on, before and beyond the 1 MiB read buffer.
            for tokens in ([b"tok"] * 120_000, [b"x" * 3_000_000, b"", b"y"], [b"z" * (1024**2 - 8)], []):
                with self.subTest(count=len(tokens)):
                    path.write_bytes(self.header(tokens) + bytes(64))
                    meta = hw.read_gguf_metadata(path)
                    self.assertEqual((meta["arch"], meta["n_layers"]), ("llama", 32))
            with mock.patch.object(hw, "_parse_gguf_metadata", side_effect=AssertionError("parsed again")):
                meta["arch"] = "changed by caller"
                self.assertEqual(hw.read_gguf_metadata(path)["arch"], "llama")
            whole = self.header([b"tok"] * 1000)
            path.write_bytes(whole[:len(whole) // 2])
            self.assertIsNone(hw.read_gguf_metadata(path))


@unittest.skipUnless(HAS_QT, "PySide6 is not available")
class WindowTests(ModelFixture):
    def setUp(self):
        super().setUp()
        self.app = gui.QApplication.instance() or gui.QApplication([])
        self.patch(hs, "LOCAL_MODELS", [self.model])
        self.patch(hc, "get_models_dir", lambda *a, **k: self.models)
        self.patch(hc, "check_for_updates", None)
        self.patch(gui, "_plugin_model_pools", lambda: [])
        self.patch(gui, "_PENDING_CHECKS", {})

    def window(self):
        window = gui.HarnessMainWindow()
        self.addCleanup(window.deleteLater)
        return window

    def wait(self, done):
        deadline = time.monotonic() + 30
        while not done():
            self.assertLess(time.monotonic(), deadline, "background work did not finish")
            self.app.processEvents()
            time.sleep(0.005)

    def test_window_opens_without_hashing_and_checks_in_background(self):
        window = self.window()
        self.assertNotIn(threading.get_ident(), self.hash_threads)
        self.assertEqual([m["id"] for m in window._installed_local_models], ["m"])
        self.wait(lambda: window._check_thread is None)
        self.assertEqual(len(self.hash_threads), 1)
        window.reload_all()
        self.assertIsNone(window._check_thread)
        self.assertEqual(len(self.hash_threads), 1)

    def test_damaged_model_is_reported_after_background_check(self):
        self.damage()
        window = self.window()
        self.wait(lambda: window._check_thread is None)
        self.assertEqual(window._installed_local_models, [])
        self.assertIn("model.gguf", window.console.toPlainText())

    def test_verify_button_reads_files_again(self):
        window = self.window()
        self.wait(lambda: window._check_thread is None)
        window.btn_verify_models.click()
        self.assertEqual(window.btn_verify_models.text(), "Cancel Verify")
        self.wait(lambda: window._verify_thread is None)
        self.assertEqual(len(self.hash_threads), 2)
        self.assertNotIn(threading.get_ident(), self.hash_threads)
        self.assertEqual(window.btn_verify_models.text(), "Verify Models")
        self.assertIn("Verified 1 model(s)", window.console.toPlainText())

    def test_clicks_and_refresh_do_not_repeat_work(self):
        gui.apply_theme("harness")
        window = self.window()
        window.reload_all()
        self.wait(lambda: window._check_thread is None)
        style = mock.Mock(side_effect=AssertionError("restyled without a theme change"))
        with (mock.patch.object(gui, "_parse_agent", side_effect=AssertionError("agent parsed again")),
              mock.patch.object(hw, "_parse_gguf_metadata", side_effect=AssertionError("header parsed again")),
              mock.patch.object(gui.QApplication, "setStyleSheet", style),
              mock.patch.object(hc, "split_agent", side_effect=AssertionError("agent name read again")),
              mock.patch.object(hw, "probe_live_memory", wraps=hw.probe_live_memory) as probe):
            window.reload_all()
            probes = probe.call_count
            self.assertLessEqual(probes, 1)
            for combo in (window.launch_mode, window.launch_stack, window.launch_mode):
                combo.setCurrentIndex((combo.currentIndex() + 1) % 2)
            for i in range(window.tabs.count()):
                window.tabs.setCurrentIndex(i)
            self.assertEqual(probe.call_count, probes)
        self.assertEqual(len(self.hash_threads), 1)


if __name__ == "__main__":
    unittest.main()
