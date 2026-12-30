"""Regression tests for reopened and residual issues (#10, #13, #15, #39, #42)."""

from __future__ import annotations

import ast
import base64
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import sys
import tempfile
from typing import Optional
import unittest
from unittest import mock
import urllib.parse

BIN_DIR = Path(__file__).resolve().parents[1] / "bin"
sys.path.insert(0, str(BIN_DIR))

import harness_cli as cli  # noqa: E402
import harness_schedule as hsched  # noqa: E402

HAS_QT = importlib.util.find_spec("PySide6") is not None
if HAS_QT:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import harness_gui as gui  # noqa: E402
    _resolve_editor_stack_routes = gui._resolve_editor_stack_routes
    _compute_inline_local_slots = gui._compute_inline_local_slots
else:
    # Load the pure-Python helpers from harness_gui.py without importing PySide6.
    _gui_src = (BIN_DIR / "harness_gui.py").read_text(encoding="utf-8")
    _gui_tree = ast.parse(_gui_src, filename="harness_gui.py")
    _want = {"_canonical_agent_id", "_resolve_editor_stack_routes", "_compute_inline_local_slots"}
    _mod = ast.Module(
        body=[node for node in _gui_tree.body if isinstance(node, ast.FunctionDef) and node.name in _want],
        type_ignores=[],
    )
    _ns: dict = {"Optional": Optional}
    exec(compile(_mod, "harness_gui.py", "exec"), _ns)
    _resolve_editor_stack_routes = _ns["_resolve_editor_stack_routes"]
    _compute_inline_local_slots = _ns["_compute_inline_local_slots"]


class TestTrustFingerprinting(unittest.TestCase):  # #10
    def test_large_plugin_middle_change_with_restored_size_and_mtime_changes_fingerprint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plugin = Path(tmp) / "index.ts"
            size = 3 * 1024 * 1024
            data = bytearray(b"a" * size)
            plugin.write_bytes(data)
            orig_stat = plugin.stat()

            fp1 = cli._fingerprint([plugin])

            # Flip a byte in the middle (outside the old first-1MiB / last-1MiB window)
            data[size // 2] = ord("Z")
            plugin.write_bytes(data)
            os.utime(plugin, ns=(orig_stat.st_atime_ns, orig_stat.st_mtime_ns))
            self.assertEqual(plugin.stat().st_size, orig_stat.st_size)
            self.assertEqual(plugin.stat().st_mtime_ns, orig_stat.st_mtime_ns)

            fp2 = cli._fingerprint([plugin])
            self.assertNotEqual(fp1, fp2)

    def test_outside_symlink_target_file_and_dir_changes_update_fingerprint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside_file = root / "outside.js"
            outside_file.write_text("console.log('v1');\n", encoding="utf-8")
            link = root / "plugin-link.js"
            link.symlink_to(outside_file)

            fp1 = cli._fingerprint([link])
            outside_file.write_text("console.log('v2');\n", encoding="utf-8")
            fp2 = cli._fingerprint([link])
            self.assertNotEqual(fp1, fp2)

            outside_dir = root / "outside_dir"
            outside_dir.mkdir()
            (outside_dir / "a.md").write_text("rule v1\n", encoding="utf-8")
            dir_link = root / "dir-link"
            dir_link.symlink_to(outside_dir)

            dfp1 = cli._fingerprint([dir_link])
            (outside_dir / "a.md").write_text("rule v2\n", encoding="utf-8")
            dfp2 = cli._fingerprint([dir_link])
            self.assertNotEqual(dfp1, dfp2)


class TestHardlinkLogSafety(unittest.TestCase):  # #13
    def test_open_private_log_append_refuses_hardlink_and_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            victim = root / "victim.txt"
            victim.write_text("precious\n", encoding="utf-8")

            hard = root / "hard.log"
            os.link(victim, hard)
            with self.assertRaises(OSError):
                cli._open_private_log_append(hard)
            self.assertEqual(victim.read_text(encoding="utf-8"), "precious\n")

            sym = root / "sym.log"
            sym.symlink_to(victim)
            with self.assertRaises(OSError):
                cli._open_private_log_append(sym)
            self.assertEqual(victim.read_text(encoding="utf-8"), "precious\n")

            normal = root / "ok.log"
            with cli._open_private_log_append(normal) as fh:
                fh.write("hello\n")
            self.assertEqual(normal.read_text(encoding="utf-8"), "hello\n")

    def test_schedule_log_paths_are_randomized(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(hsched, "SCHEDULE_LOGS_DIR", Path(tmp)):
                p1 = hsched.make_schedule_log_path("job-a")
                p2 = hsched.make_schedule_log_path("job-a")
            self.assertNotEqual(p1, p2)
            self.assertTrue(p1.name.startswith("job-a-"))
            self.assertTrue(p1.name.endswith(".log"))


class TestCustomStackEditorHelpers(unittest.TestCase):  # #15
    def test_legacy_api_agents_preserved_and_no_api_active_emitted(self) -> None:
        legacy = {
            "id": "legacy-stack",
            "active_agents": ("Chief", "Developer", "Reviewer"),
            "api_agents": ("Developer",),
            "local_slots": 1,
        }
        name_to_slug = {"Chief": "chief-of-staff", "Developer": "developer", "Reviewer": "reviewer"}
        routes = _resolve_editor_stack_routes(legacy, name_to_slug, "api:my-prof")
        self.assertEqual(routes["chief-of-staff"], "local")
        self.assertEqual(routes["developer"], "api:my-prof")
        self.assertEqual(routes["reviewer"], "local")

        # When no API profile is saved, never emit api:active
        unconf = _resolve_editor_stack_routes(legacy, name_to_slug, "api:unconfigured")
        self.assertEqual(unconf["developer"], "api:unconfigured")
        self.assertNotIn("api:active", unconf.values())

    def test_inline_local_slots_preserves_saved_value(self) -> None:
        prev = {"id": "my-stack", "local_slots": 1}
        models = {"chief-of-staff": "local", "developer": "local", "reviewer": "local"}
        self.assertEqual(_compute_inline_local_slots(prev, models, 4), 1)
        # New stack defaults to local agent count
        self.assertEqual(_compute_inline_local_slots(None, models, 4), 3)

    def test_clean_custom_stack_rejects_placeholder_routes(self) -> None:
        for bad in ("api:active", "api:ACTIVE", "api:unconfigured"):
            with self.assertRaises(ValueError):
                cli._clean_custom_stack({
                    "id": "bad-stack",
                    "label": "Bad Stack",
                    "active_agents": ["solo"],
                    "default_agent": "solo",
                    "agent_models": {"solo": bad},
                    "local_slots": 1,
                })


class TestStartupDiagnostic(unittest.TestCase):  # #39
    def test_fast_nonzero_exit_prints_diagnostic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            cfg = cli.build_cloud_only_config(proj, "m1", "https://api.example/v1", stack="solo")
            err = io.StringIO()
            with mock.patch.object(cli.subprocess, "call", return_value=1), \
                    mock.patch.object(cli.hs, "find_opencode", return_value=Path("/usr/bin/opencode")), \
                    mock.patch.object(cli, "confirm_project_trust", return_value=True), \
                    mock.patch.object(cli, "_set_terminal_title"), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(err):
                rc = cli._run_opencode(proj, cfg, "sk-test", "focused", 0)
        self.assertEqual(rc, 1)
        self.assertIn("[DIAGNOSTIC]", err.getvalue())
        self.assertIn("readiness", err.getvalue().lower())


class TestExpandedRedaction(unittest.TestCase):  # #42
    def test_schedule_redaction_patterns_and_transformed_keys(self) -> None:
        key = "SuperFakeKey9876"
        spaced = " ".join(key)
        pct = urllib.parse.quote(key, safe="")
        b64 = base64.b64encode(key.encode("utf-8")).decode("ascii")
        b64_unaligned = base64.b64encode(("API_KEY=" + key).encode("utf-8")).decode("ascii")
        samples = [
            f"Cookie: session=abcsecret123; theme=dark",
            f"Set-Cookie: sid=xyzsecret456; HttpOnly; Path=/",
            "client_assertion=myassertionval",
            "passphrase=mypassphraseval",
            "encryption_key=myenckeyval",
            "signing_key=mysignkeyval",
            "session_cookie=mysesscookieval",
            "Authorization: ApiKey myapikeyvalue99",
            "sshpass -p mysshpass99 ssh user@host",
            "curl -u admin:curlpass99 https://example.com",
            "docker login -u me -p dockerpass99 registry.example.com",
            spaced,
            pct,
            b64,
            b64_unaligned,
        ]
        leaks = [
            "abcsecret123", "xyzsecret456", "myassertionval", "mypassphraseval",
            "myenckeyval", "mysignkeyval", "mysesscookieval", "myapikeyvalue99",
            "mysshpass99", "curlpass99", "dockerpass99", spaced, pct, b64,
        ]
        combined = "\n".join(samples)
        redacted = hsched.redact_output(combined, extra_keys=[key])
        for leak in leaks:
            self.assertNotIn(leak, redacted)
        # Unaligned b64 must not retain the key-bearing interior slice
        self.assertNotEqual(redacted.splitlines()[-1], b64_unaligned)

    def test_bug_report_redacts_new_secret_names(self) -> None:
        report = cli.build_bug_report_markdown(
            "passphrase=secretpp\nencryption_key=secretenckey\nsigning_key=secretsign\n"
            "client_assertion=secretca\nsession_cookie=secretsc\nAuthorization: ApiKey secretak\n"
            "sshpass -p secretssh ssh host"
        )
        for leak in ("secretpp", "secretenckey", "secretsign", "secretca", "secretsc", "secretak", "secretssh"):
            self.assertNotIn(leak, report)


if __name__ == "__main__":
    unittest.main()
