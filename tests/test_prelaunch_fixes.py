"""Regression tests for pre-beta release hardening and packaging fixes."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from unittest import mock
import urllib.error
import zipfile

BIN_DIR = Path(__file__).resolve().parents[1] / "bin"
sys.path.insert(0, str(BIN_DIR))

import harness_cli as cli  # noqa: E402
import harness_hw as hw  # noqa: E402
import harness_schedule as hsched  # noqa: E402
import harness_setup as hs  # noqa: E402


class _FakeResp(io.BytesIO):
    def __init__(self, data: bytes, content_type: str = "application/octet-stream") -> None:
        super().__init__(data)
        self.headers = {"Content-Type": content_type}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


def _make_tar_gz(path: Path, members: list[tuple[str, bytes | str, str]]) -> None:
    """Create a tar.gz archive. Each member is (name, payload_or_linkname, kind: 'file'|'symlink')."""
    with tarfile.open(path, "w:gz") as tf:
        for name, payload, kind in members:
            info = tarfile.TarInfo(name=name)
            if kind == "symlink":
                info.type = tarfile.SYMTYPE
                info.linkname = str(payload)
                tf.addfile(info)
            else:
                raw = payload if isinstance(payload, bytes) else payload.encode("utf-8")
                info.size = len(raw)
                info.mode = 0o755
                tf.addfile(info, io.BytesIO(raw))


class TestPinnedReleaseManifest(unittest.TestCase):
    def test_pinned_assets_skip_github_api(self) -> None:
        cases = [
            ("anomalyco/opencode", "v2.7.0", "opencode-linux-x64.tar.gz"),
            ("astral-sh/uv", "0.14.0", "uv-x86_64-unknown-linux-musl.tar.gz"),
            ("jgm/pandoc", "3.15", "pandoc-3.15-linux-amd64.tar.gz"),
            ("typst/typst", "v0.15.1", "typst-x86_64-unknown-linux-musl.tar.xz"),
            ("ggml-org/llama.cpp", hs.LLAMA_CPP_RELEASE_TAG, f"llama-{hs.LLAMA_CPP_RELEASE_TAG}-bin-ubuntu-x64.tar.gz"),
            ("ggml-org/llama.cpp", hs.LLAMA_CPP_RELEASE_TAG, f"llama-{hs.LLAMA_CPP_RELEASE_TAG}-bin-win-cpu-x64.zip"),
        ]
        with mock.patch.object(hs, "_urlopen", side_effect=AssertionError("must not call api.github.com")):
            for repo, tag, asset_name in cases:
                url, size, digest = hs._resolve_release_asset(repo, tag, lambda n, want=asset_name: n == want)
                self.assertEqual(url, f"https://github.com/{repo}/releases/download/{tag}/{asset_name}")
                self.assertGreater(size, 0)
                self.assertRegex(digest, r"^sha256:[a-f0-9]{64}$")

    def test_unpinned_fallback_tries_unauthenticated_first_and_retries_on_403(self) -> None:
        calls: list[dict] = []
        body = (
            '{"tag_name":"v9.9.9","assets":[{"name":"tool.tar.gz","size":12,'
            '"digest":"sha256:' + ("a" * 64) + '","browser_download_url":"https://github.com/o/r/releases/download/v9.9.9/tool.tar.gz"}]}'
        ).encode("utf-8")

        def fake_open_ok(req, timeout=None):
            calls.append({"url": req.full_url, "auth": req.get_header("Authorization"), "unredir": dict(req.unredirected_hdrs)})
            return _FakeResp(body, content_type="application/json")

        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "ghp_expired_token"}, clear=False), \
                mock.patch.object(hs, "_urlopen", side_effect=fake_open_ok):
            url, size, digest = hs._resolve_release_asset("o/r", "v9.9.9", lambda n: n == "tool.tar.gz")
        self.assertEqual(len(calls), 1)
        self.assertIsNone(calls[0]["auth"])
        self.assertEqual(size, 12)
        self.assertTrue(digest.startswith("sha256:"))

        calls.clear()

        def fake_open_403_then_ok(req, timeout=None):
            calls.append({"url": req.full_url, "auth": req.get_header("Authorization"), "unredir": dict(req.unredirected_hdrs)})
            if len(calls) == 1:
                raise urllib.error.HTTPError(req.full_url, 403, "rate limit", {}, io.BytesIO(b""))
            return _FakeResp(body, content_type="application/json")

        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "ghp_good_token"}, clear=False), \
                mock.patch.object(hs, "_urlopen", side_effect=fake_open_403_then_ok):
            hs._resolve_release_asset("o/r", "v9.9.9", lambda n: n == "tool.tar.gz")
        self.assertEqual(len(calls), 2)
        self.assertIsNone(calls[0]["auth"])
        self.assertEqual(calls[1]["unredir"].get("Authorization"), "Bearer ghp_good_token")


class TestLlamaBundleInstaller(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "POSIX tar.gz symlink test")
    def test_extract_llama_bundle_posix_with_valid_so_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "llama.tar.gz"
            _make_tar_gz(archive, [
                ("llama-b13833/llama-server", b"#!/bin/sh\necho ok\n", "file"),
                ("llama-b13833/llama-bench", b"#!/bin/sh\necho bench\n", "file"),
                ("llama-b13833/libllama.so.1.2.0", b"ELF-LIB", "file"),
                ("llama-b13833/libllama.so.1", "libllama.so.1.2.0", "symlink"),
                ("llama-b13833/libllama.so", "libllama.so.1", "symlink"),
                ("llama-b13833/LICENSE", b"MIT", "file"),
            ])
            out = root / "out"
            out.mkdir()
            with mock.patch.object(hs, "IS_WINDOWS", False):
                extracted = hs._extract_llama_bundle(archive, out)
            self.assertEqual(extracted, {"llama-server", "llama-bench", "libllama.so.1.2.0"})
            self.assertFalse((out / "LICENSE").exists())
            self.assertTrue((out / "libllama.so").is_symlink())
            self.assertEqual((out / "libllama.so").resolve(), (out / "libllama.so.1.2.0").resolve())

    def test_extract_llama_bundle_windows_zip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "llama-win.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("llama-server.exe", b"MZ-server")
                zf.writestr("llama-bench.exe", b"MZ-bench")
                zf.writestr("ggml.dll", b"MZ-dll")
                zf.writestr("README.txt", b"ignored")
            out = root / "out"
            out.mkdir()
            with mock.patch.object(hs, "IS_WINDOWS", True):
                extracted = hs._extract_llama_bundle(archive, out)
            self.assertEqual(extracted, {"llama-server.exe", "llama-bench.exe", "ggml.dll"})
            self.assertFalse((out / "README.txt").exists())

    @unittest.skipIf(os.name == "nt", "POSIX tar.gz symlink rejection test")
    def test_extract_llama_bundle_rejects_unsafe_symlinks_and_missing_server(self) -> None:
        bad_cases = [
            # Escaping symlink target
            [("llama-b13833/llama-server", b"bin", "file"),
             ("llama-b13833/libllama.so", "../etc/passwd", "symlink")],
            # Symlink posing as llama-server
            [("llama-b13833/llama-server", "libllama.so", "symlink"),
             ("llama-b13833/libllama.so", b"lib", "file")],
            # Dangling symlink
            [("llama-b13833/llama-server", b"bin", "file"),
             ("llama-b13833/libllama.so", "libllama.so.9", "symlink")],
            # Cyclic symlink
            [("llama-b13833/llama-server", b"bin", "file"),
             ("llama-b13833/liba.so", "libb.so", "symlink"),
             ("llama-b13833/libb.so", "liba.so", "symlink")],
            # Duplicate symlink name
            [("llama-b13833/llama-server", b"bin", "file"),
             ("llama-b13833/liba.so.1", b"lib", "file"),
             ("llama-b13833/liba.so", "liba.so.1", "symlink"),
             ("llama-b13833/liba.so", "liba.so.1", "symlink")],
            # Missing llama-server
            [("llama-b13833/libllama.so", b"lib", "file")],
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for idx, members in enumerate(bad_cases):
                archive = Path(tmp) / f"bad-{idx}.tar.gz"
                out = Path(tmp) / f"out-{idx}"
                out.mkdir()
                _make_tar_gz(archive, members)
                with mock.patch.object(hs, "IS_WINDOWS", False):
                    with self.assertRaises(ValueError, msg=f"case {idx} should fail"):
                        hs._extract_llama_bundle(archive, out)

    @unittest.skipIf(os.name == "nt", "POSIX managed llama.cpp install test")
    def test_install_llama_cpp_and_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "llama.tar.gz"
            _make_tar_gz(archive, [
                ("llama-b13833/llama-server", b"#!/bin/sh\necho server\n", "file"),
                ("llama-b13833/llama-bench", b"#!/bin/sh\necho bench\n", "file"),
                ("llama-b13833/libllama.so.1.2.0", b"LIB", "file"),
                ("llama-b13833/libllama.so", "libllama.so.1.2.0", "symlink"),
            ])
            raw = archive.read_bytes()
            digest = "sha256:" + hashlib.sha256(raw).hexdigest()
            managed_dir = root / "share" / "harness" / "llama.cpp"

            with mock.patch.object(hs, "_managed_llama_dir", return_value=managed_dir), \
                    mock.patch.object(hs, "_resolve_release_asset", return_value=("https://github.com/ggml-org/llama.cpp/releases/download/b13833/test.tar.gz", len(raw), digest)), \
                    mock.patch.object(hs, "_urlopen", return_value=_FakeResp(raw)), \
                    mock.patch.object(hs.Path, "home", return_value=root), \
                    mock.patch.dict(os.environ, {"LLAMA_SERVER_BIN": "", "LLAMA_BENCH_BIN": ""}, clear=False), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertTrue(hs.install_llama_cpp())
                rt = hs.find_llama_runtime()
                bench = hs.find_llama_bench()

            self.assertIsNotNone(rt)
            self.assertEqual(rt[0], [str(managed_dir / "llama-server")])
            self.assertIn(str(managed_dir), rt[1].get("LD_LIBRARY_PATH", ""))
            self.assertIsNotNone(bench)
            self.assertEqual(bench[0], [str(managed_dir / "llama-bench")])

            # Refuses symlinked install directory
            evil_dir = root / "evil-link"
            evil_dir.symlink_to(root)
            with mock.patch.object(hs, "_managed_llama_dir", return_value=evil_dir), \
                    mock.patch.object(hs, "_resolve_release_asset", return_value=("https://github.com/ggml-org/llama.cpp/releases/download/b13833/test.tar.gz", len(raw), digest)), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                self.assertFalse(hs.install_llama_cpp())

            # Failed pre-validation leaves prior install files untouched (non-destructive)
            keep_old = managed_dir / "libold.so"
            keep_old.write_bytes(b"KEEP")
            blocker_dir = managed_dir / "llama-bench"
            blocker_dir.unlink()
            blocker_dir.mkdir()
            with mock.patch.object(hs, "_managed_llama_dir", return_value=managed_dir), \
                    mock.patch.object(hs, "_resolve_release_asset", return_value=("https://github.com/ggml-org/llama.cpp/releases/download/b13833/test.tar.gz", len(raw), digest)), \
                    mock.patch.object(hs, "_urlopen", return_value=_FakeResp(raw)), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                self.assertFalse(hs.install_llama_cpp())
            self.assertTrue(keep_old.is_file())

    def test_windows_vulkan_detection_ignores_none_detected_gpu(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sysroot = Path(tmp)
            (sysroot / "System32").mkdir()
            (sysroot / "System32" / "vulkan-1.dll").write_bytes(b"dll")
            no_gpu_profile = {"gpu_name": "None detected", "gpu_vendor": "none", "gpu_has_compute": False}
            yes_gpu_profile = {"gpu_name": "RTX 4090", "gpu_vendor": "nvidia", "gpu_has_compute": True}
            with mock.patch.object(hs, "IS_WINDOWS", True), \
                    mock.patch.object(hs, "IS_LINUX", False), \
                    mock.patch.dict(os.environ, {"SYSTEMROOT": str(sysroot)}, clear=False), \
                    mock.patch.object(hs.shutil, "which", return_value=None):
                with mock.patch.object(hs.hhw, "load_hardware_profile", return_value=no_gpu_profile):
                    self.assertFalse(hs._has_vulkan_gpu_runtime())
                with mock.patch.object(hs.hhw, "load_hardware_profile", return_value=yes_gpu_profile):
                    self.assertTrue(hs._has_vulkan_gpu_runtime())


class TestVersioningAndWindowsWrappers(unittest.TestCase):
    def test_cli_version_flag_and_no_git_fallback(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["--version"])
        self.assertEqual(rc, 0)
        self.assertIn(hs.HARNESS_VERSION, buf.getvalue())

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(cli, "WORKSPACE", Path(tmp)):
                self.assertEqual(cli._bug_report_version(), f"{hs.HARNESS_VERSION} (no-git)")

    def test_windows_harness_doc_cmd_exists_and_impostors_trigger_trust(self) -> None:
        wrapper = BIN_DIR / "harness-doc.cmd"
        self.assertTrue(wrapper.is_file())
        raw_bytes = wrapper.read_bytes()
        self.assertIn(b"\r\n", raw_bytes)
        content = raw_bytes.decode("utf-8")
        self.assertIn(" -I ", content)
        self.assertIn("harness-doc", content)

        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "project"
            (project / "bin").mkdir(parents=True)
            (project / ".git").mkdir()
            expected = {
                f"{tool}{ext}"
                for tool in ("harness-doc", "session-trace", "harness-schedule")
                for ext in (".cmd", ".bat", ".exe")
            }
            for name in expected:
                (project / "bin" / name).write_text("@echo off\r\n", encoding="utf-8")
            found = {p.name for p in cli._project_trust_surfaces(project)}
            self.assertLessEqual(expected, found)

        cfg: dict = {}
        with mock.patch.object(cli.hs, "IS_WINDOWS", True):
            cli._grant_install_tools(cfg)
        grants = [r["resource"] for a in cfg["agents"].values() for r in a.get("permissions", [])]
        self.assertIn(f"{cli.WORKSPACE / 'bin' / 'harness-doc.cmd'} *", grants)


class TestAgentDeleteRevertAndFactoryReset(unittest.TestCase):
    def _make_workspace_copy(self, root: Path) -> Path:
        ws = root / "ws"
        shutil.copytree(cli.WORKSPACE / ".opencode" / "agents", ws / ".opencode" / "agents")
        shutil.copytree(cli.WORKSPACE / ".opencode" / "skills", ws / ".opencode" / "skills")
        shutil.copytree(cli.WORKSPACE / "assets" / "defaults", ws / "assets" / "defaults")
        return ws

    def test_bundled_defaults_match_stock_agents_and_skills(self) -> None:
        for slug in cli.STOCK_AGENT_SLUGS:
            live = (cli.WORKSPACE / ".opencode" / "agents" / f"{slug}.md").read_text(encoding="utf-8")
            snap = (cli.WORKSPACE / "assets" / "defaults" / "agents" / f"{slug}.md").read_text(encoding="utf-8")
            self.assertEqual(live, snap, f"default agent snapshot drifted: {slug}")
        for slug in cli.STOCK_SKILL_SLUGS:
            live = (cli.WORKSPACE / ".opencode" / "skills" / slug / "SKILL.md").read_text(encoding="utf-8")
            snap = (cli.WORKSPACE / "assets" / "defaults" / "skills" / slug / "SKILL.md").read_text(encoding="utf-8")
            self.assertEqual(live, snap, f"default skill snapshot drifted: {slug}")
        self.assertEqual(
            (cli.WORKSPACE / ".opencode" / "infinite-mode.md").read_text(encoding="utf-8"),
            (cli.WORKSPACE / "assets" / "defaults" / "infinite-mode.md").read_text(encoding="utf-8"),
        )

    def test_delete_agent_protects_core_seven_and_allows_others(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = self._make_workspace_copy(Path(tmp))
            expected_protected = {
                "chief-of-staff",
                "developer",
                "dual-chief",
                "researcher",
                "session-trace",
                "solo",
                "writer",
            }
            self.assertEqual(cli.PROTECTED_AGENT_SLUGS, expected_protected)
            for slug in expected_protected:
                with self.assertRaises(ValueError):
                    cli.delete_agent(slug, workspace=ws)
                self.assertTrue((ws / ".opencode" / "agents" / f"{slug}.md").is_file())

            # Non-protected stock agents (prompter, reviewer, worker) and custom agents are deletable
            for slug in ("prompter", "reviewer", "worker"):
                cli.delete_agent(slug, workspace=ws)
                self.assertFalse((ws / ".opencode" / "agents" / f"{slug}.md").exists())

            custom_path = cli.create_agent("my-helper", "My Helper", "subagent", "Helper", workspace=ws)
            self.assertTrue(custom_path.is_file())
            cli.delete_agent("my-helper", workspace=ws)
            self.assertFalse(custom_path.exists())

            # Stock stack still builds cleanly when optional deletable agents were removed
            with mock.patch.object(cli, "WORKSPACE", ws), \
                    contextlib.redirect_stderr(io.StringIO()):
                cfg_json = cli._stack_config(ws, cli.AGENT_STACKS["team"], {}, {"Chief": "local/m", "developer": "local/m", "reviewer": "local/m", "researcher": "local/m", "writer": "local/m", "Prompter": "local/m", "Session Trace": "local/m"}, "local/m")
            cfg = json.loads(cfg_json)
            self.assertTrue(cfg["agents"]["reviewer"]["disabled"])
            self.assertTrue(cfg["agents"]["Prompter"]["disabled"])
            self.assertEqual(cfg["agents"]["Chief"]["model"], "local/m")

    def test_revert_default_agents_restores_only_defaults_and_keeps_custom(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = self._make_workspace_copy(Path(tmp))  # note: no .git dir (ZIP install)
            custom_path = cli.create_agent("my-bot", "My Bot", "subagent", "Custom bot", workspace=ws)
            custom_before = custom_path.read_text(encoding="utf-8")

            # Delete deletable default and modify a protected default
            cli.delete_agent("prompter", workspace=ws)
            cli.delete_agent("reviewer", workspace=ws)
            solo_path = ws / ".opencode" / "agents" / "solo.md"
            solo_orig = solo_path.read_text(encoding="utf-8")
            solo_path.write_text("broken solo content\n", encoding="utf-8")

            restored, unchanged = cli.revert_default_agents(workspace=ws)
            self.assertEqual(set(restored), {"prompter", "reviewer", "solo"})
            self.assertEqual(len(unchanged), 7)
            self.assertTrue((ws / ".opencode" / "agents" / "prompter.md").is_file())
            self.assertTrue((ws / ".opencode" / "agents" / "reviewer.md").is_file())
            self.assertEqual(solo_path.read_text(encoding="utf-8"), solo_orig)
            # Custom agent MUST be untouched
            self.assertTrue(custom_path.is_file())
            self.assertEqual(custom_path.read_text(encoding="utf-8"), custom_before)

    def test_factory_reset_restores_defaults_clears_state_and_keeps_models_and_projects(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = self._make_workspace_copy(root)
            cfg_dir = root / ".config" / "opencode"
            cfg_dir.mkdir(parents=True)
            models_dir = root / "AI" / "models"
            models_dir.mkdir(parents=True)
            model_file = models_dir / "keep-me.gguf"
            model_file.write_bytes(b"GGUF")
            proj_dir = root / "Harness Projects" / "my-app"
            proj_dir.mkdir(parents=True)
            proj_file = proj_dir / "main.py"
            proj_file.write_text("print('keep')\n", encoding="utf-8")

            # Break default agent, default skill, add custom agent & custom skill, write config files
            cli.create_agent("custom-one", "Custom One", "subagent", "Custom", workspace=ws)
            cli.create_skill("custom-skill", "Custom skill", workspace=ws)
            (ws / ".opencode" / "agents" / "solo.md").write_text("corrupted\n", encoding="utf-8")
            (ws / ".opencode" / "skills" / "web-research" / "SKILL.md").write_text("corrupted\n", encoding="utf-8")
            cli.delete_agent("worker", workspace=ws)

            env_f = cfg_dir / "cloud-coder.env"
            api_f = cfg_dir / "api-profiles.json"
            stacks_f = cfg_dir / "custom-stacks.json"
            projs_f = cfg_dir / "custom-projects.json"
            llama_f = cfg_dir / "llama-overrides.json"
            trust_f = cfg_dir / "trusted-projects.json"
            upd_f = cfg_dir / "update-check.json"
            bug_f = cfg_dir / "last-bug-report.md"
            hw_f = cfg_dir / "hardware.json"
            cmod_f = cfg_dir / "custom-models.json"
            sched_f = cfg_dir / "schedules.json"
            sstate_f = cfg_dir / "schedule-state.json"
            for f in (env_f, api_f, stacks_f, projs_f, llama_f, trust_f, upd_f, bug_f, hw_f, cmod_f, sstate_f):
                f.write_text("{}\n", encoding="utf-8")
            sched_f.write_text(json.dumps({"version": 1, "schedules": [{"id": "s1"}]}), encoding="utf-8")

            with mock.patch.object(cli, "WORKSPACE", ws), \
                    mock.patch.object(cli, "ENV_FILE", env_f), \
                    mock.patch.object(cli, "API_PROFILES_FILE", api_f), \
                    mock.patch.object(cli, "CUSTOM_STACKS_FILE", stacks_f), \
                    mock.patch.object(cli, "CUSTOM_PROJECTS_FILE", projs_f), \
                    mock.patch.object(cli, "LLAMA_OVERRIDES_FILE", llama_f), \
                    mock.patch.object(cli, "TRUSTED_PROJECTS_FILE", trust_f), \
                    mock.patch.object(cli, "UPDATE_CHECK_CACHE_FILE", upd_f), \
                    mock.patch.object(cli, "BUG_REPORT_FILE", bug_f), \
                    mock.patch.object(hw, "HW_PROFILE_FILE", hw_f), \
                    mock.patch.object(hs, "CUSTOM_MODELS_FILE", cmod_f), \
                    mock.patch.object(hsched, "SCHEDULES_FILE", sched_f), \
                    mock.patch.object(hsched, "SCHEDULE_STATE_FILE", sstate_f), \
                    mock.patch.object(cli.hp, "STORE_DIR", cfg_dir / "harness-plugins"), \
                    mock.patch.object(cli.hp, "REGISTRY_FILE", cfg_dir / "harness-plugins.json"), \
                    mock.patch.object(cli.hp, "SECRETS_FILE", cfg_dir / "harness-plugin-secrets.json"), \
                    mock.patch.object(cli.hp, "BACKUP_DIR", cfg_dir / "harness-plugin-backups"), \
                    mock.patch.object(hsched, "sync_os_scheduler", return_value={"ok": True}) as mock_sync:
                summary = cli.factory_reset(workspace=ws)

            mock_sync.assert_called_once_with([], scheduler_enabled=True)
            self.assertEqual(summary["warnings"], [])
            self.assertEqual(set(summary["restored_agents"]), {"solo", "worker"})
            self.assertEqual(summary["removed_custom_agents"], ["custom-one"])
            self.assertEqual(summary["restored_skills"], ["web-research"])
            self.assertEqual(summary["removed_custom_skills"], ["custom-skill"])
            self.assertEqual(summary["schedules_cleared"], 1)
            self.assertFalse((ws / ".opencode" / "agents" / "custom-one.md").exists())
            self.assertFalse((ws / ".opencode" / "skills" / "custom-skill").exists())
            self.assertTrue((ws / ".opencode" / "agents" / "worker.md").is_file())
            self.assertFalse(env_f.exists())
            self.assertFalse(api_f.exists())
            self.assertFalse(stacks_f.exists())
            self.assertFalse(sched_f.exists())
            # Downloaded models & projects MUST survive factory reset
            self.assertTrue(model_file.is_file())
            self.assertTrue(proj_file.is_file())

    def test_cli_agents_and_factory_reset_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = self._make_workspace_copy(Path(tmp))
            cli.create_agent("temp-agent", "Temp Agent", "subagent", "Temp", workspace=ws)
            with mock.patch.object(cli, "WORKSPACE", ws):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    self.assertEqual(cli.main(["agents", "list"]), 0)
                self.assertIn("temp-agent", buf.getvalue())
                self.assertIn("[protected]", buf.getvalue())

                # Protected core agent cannot be deleted via CLI
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(cli.main(["agents", "delete", "chief-of-staff", "--yes"]), 1)

                # Deletable custom agent succeeds with --yes
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cli.main(["agents", "delete", "temp-agent", "--yes"]), 0)
                self.assertFalse((ws / ".opencode" / "agents" / "temp-agent.md").exists())

                # Non-TTY factory-reset without --yes refuses safely
                with mock.patch.object(sys, "stdin", io.StringIO("")), \
                        contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cli.main(["factory-reset"]), 1)


class TestCustomStackScheduling(unittest.TestCase):
    def test_owner_can_schedule_and_dry_run_saved_custom_stack(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proj = root / "proj"
            proj.mkdir()
            stacks_file = root / "custom-stacks.json"
            profiles_file = root / "api-profiles.json"
            sched_file = root / "schedules.json"
            state_file = root / "schedule-state.json"

            with mock.patch.object(cli, "CUSTOM_STACKS_FILE", stacks_file), \
                    mock.patch.object(cli, "API_PROFILES_FILE", profiles_file), \
                    mock.patch.object(cli, "ENV_FILE", root / "cloud-coder.env"), \
                    mock.patch.object(hsched, "SCHEDULES_FILE", sched_file), \
                    mock.patch.object(hsched, "SCHEDULE_STATE_FILE", state_file), \
                    mock.patch.object(hsched, "detect_scheduler_backend", return_value="none"):
                cli.save_api_profiles(
                    {
                        "version": 1,
                        "active_id": "openrouter",
                        "profiles": [
                            {
                                "id": "openrouter",
                                "name": "OpenRouter",
                                "base_url": "https://openrouter.ai/api/v1",
                                "api_key": "sk-test-key",
                                "model": "qwen/qwen3-coder",
                            }
                        ],
                    },
                    sync_env=False,
                )
                spec = cli.save_custom_stack(
                    {
                        "id": "my-custom-team",
                        "label": "My Custom Team",
                        "default_agent": "Chief",
                        "active_agents": ["Chief", "developer"],
                        "agent_models": {"Chief": "api:openrouter", "developer": "api:openrouter"},
                    }
                )
                self.assertIn("my-custom-team", cli.get_all_stacks())
                entry = {
                    "id": "nightly-custom",
                    "name": "Nightly Custom",
                    "enabled": True,
                    "schedule": {"kind": "daily", "time": "09:00"},
                    "project": str(proj),
                    "prompt": "Audit repo",
                    "stack": spec["id"],
                    "mode": "cloud",
                    "exec_mode": "focused",
                }
                saved = hsched.upsert_schedule(entry, allowed_stacks=set(cli.get_all_stacks().keys()))
                self.assertEqual(saved["stack"], "my-custom-team")

                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = cli.run_scheduled_task("nightly-custom", dry_run=True)
                self.assertEqual(rc, 0)
                self.assertIn("my-custom-team", buf.getvalue())
                self.assertIn("Chief=api:openrouter", buf.getvalue())

    def test_stop_scheduled_task_cancels_live_runner_and_blocks_agent_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sched_file = root / "schedules.json"
            state_file = root / "schedule-state.json"
            locks_dir = root / "schedule-locks"
            with mock.patch.object(hsched, "SCHEDULES_FILE", sched_file), \
                    mock.patch.object(hsched, "SCHEDULE_STATE_FILE", state_file), \
                    mock.patch.object(hsched, "SCHEDULE_LOCKS_DIR", locks_dir):
                # Spawn a benign sleeper whose argv looks like a scheduled runner's.
                proc = subprocess.Popen(
                    [sys.executable, "-c", "import time; time.sleep(30)",
                     "harness_cli.py", "schedule", "run", "--force", "live-job"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                try:
                    hsched.record_run_start("live-job", proc.pid, root / "run.log", status="running")
                    with mock.patch.object(hsched, "_is_named_lock_held", return_value=True):
                        self.assertTrue(hsched.is_schedule_running("live-job"))
                        ok, msg = hsched.stop_scheduled_task("live-job", wait_seconds=2.0)
                    self.assertTrue(ok, msg)
                    proc.wait(timeout=3)
                    st = hsched.load_schedule_state().get("live-job", {})
                    self.assertEqual(st.get("status"), "cancelled")
                    self.assertIsNone(st.get("pid"))
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=2)

                # Stale/non-matching PID clears state without signalling an unrelated process
                hsched.record_run_start("stale-job", 999999999, None, status="running")
                ok, msg = hsched.stop_scheduled_task("stale-job")
                self.assertTrue(ok, msg)
                self.assertEqual(hsched.load_schedule_state()["stale-job"]["status"], "cancelled")

                # Agent mode (harness-schedule) forbids stop/cancel
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    rc = hsched.run_schedule_cli(["stop", "live-job"], allow_run=False, agent_mode=True)
                self.assertNotEqual(rc, 0)

    def test_run_now_with_open_window_spawns_terminal_when_not_in_window(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proj = root / "proj"
            proj.mkdir()
            sched_file = root / "schedules.json"
            state_file = root / "schedule-state.json"
            locks_dir = root / "schedule-locks"
            with mock.patch.object(hsched, "SCHEDULES_FILE", sched_file), \
                    mock.patch.object(hsched, "SCHEDULE_STATE_FILE", state_file), \
                    mock.patch.object(hsched, "SCHEDULE_LOCKS_DIR", locks_dir), \
                    mock.patch.object(hsched, "detect_scheduler_backend", return_value="none"):
                hsched.upsert_schedule(
                    {
                        "id": "watch-me",
                        "name": "Watch Me",
                        "enabled": True,
                        "schedule": {"kind": "daily", "time": "09:00"},
                        "project": str(proj),
                        "prompt": "Watch live",
                        "stack": "team",
                        "mode": "local",
                        "exec_mode": "focused",
                        "run_when": "background",
                        "window_mode": "open",
                    },
                    allowed_stacks={"team"},
                )
                spawned: dict = {}

                def fake_spawn(sid, wmode, *, force=False, launch_token=""):
                    spawned.update({"sid": sid, "wmode": wmode, "force": force, "token": launch_token})
                    hsched.claim_window_launch(sid, launch_token)
                    return True

                with mock.patch.object(cli, "_spawn_scheduled_in_terminal", side_effect=fake_spawn), \
                        mock.patch.object(sys.stdout, "isatty", return_value=False):
                    rc = cli.run_scheduled_task("watch-me", force=True, in_window=False)
                self.assertEqual(rc, 0)
                self.assertEqual(spawned["sid"], "watch-me")
                self.assertEqual(spawned["wmode"], "open")
                self.assertTrue(spawned["force"])

    def test_infinite_mode_validation_agent_block_instructions_and_cycle_loop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proj = root / "proj"
            proj.mkdir()
            sched_file = root / "schedules.json"
            state_file = root / "schedule-state.json"
            locks_dir = root / "schedule-locks"
            logs_dir = root / "schedule-logs"

            with mock.patch.object(hsched, "SCHEDULES_FILE", sched_file), \
                    mock.patch.object(hsched, "SCHEDULE_STATE_FILE", state_file), \
                    mock.patch.object(hsched, "SCHEDULE_LOCKS_DIR", locks_dir), \
                    mock.patch.object(hsched, "SCHEDULE_LOGS_DIR", logs_dir), \
                    mock.patch.object(hsched, "detect_scheduler_backend", return_value="none"):
                # Agent mode cannot create infinite schedules
                err = io.StringIO()
                with contextlib.redirect_stderr(err), \
                        mock.patch.object(cli, "is_project_trusted", return_value=True):
                    rc = hsched.run_schedule_cli(
                        ["add", "--name", "Loop", "--infinite", "--dir", str(proj), "--prompt", "Build app"],
                        allow_run=False,
                        agent_mode=True,
                        default_project=str(proj),
                    )
                self.assertNotEqual(rc, 0)
                self.assertIn("owner-only", err.getvalue().lower())

                # Owner can create an infinite schedule (no OS timer registered)
                saved = hsched.upsert_schedule(
                    {
                        "id": "big-build",
                        "name": "Big Build",
                        "enabled": True,
                        "schedule": {"kind": "infinite", "cycle_pause_seconds": 5},
                        "project": str(proj),
                        "prompt": "Build an ambitious app",
                        "stack": "team",
                        "mode": "cloud",
                        "exec_mode": "focused",
                    },
                    allowed_stacks={"team"},
                )
                self.assertEqual(saved["schedule"]["kind"], "infinite")
                self.assertEqual(saved["schedule"]["cycle_pause_seconds"], 5)
                self.assertIn("Infinite Mode [Experimental]", hsched.describe_schedule(saved["schedule"]))
                self.assertIn("no OS timer", hsched.preview_os_trigger(saved["schedule"]))

                # Sync excludes infinite schedules from OS timer count
                sync_res = hsched.sync_os_scheduler()
                self.assertEqual(sync_res["saved_enabled"], 0)

                # Multi-cycle execution passes infinite-mode.md + cycle numbers and stops on cancel (130)
                seen_cycles: list[dict] = []

                def fake_run_opencode(target_dir, cfg_json, api_key, exec_mode, slots, **kwargs):
                    seen_cycles.append({
                        "infinite_mode": kwargs.get("infinite_mode"),
                        "cycle_number": kwargs.get("cycle_number"),
                        "prev_cycle_summary": kwargs.get("prev_cycle_summary"),
                    })
                    return 0 if len(seen_cycles) < 2 else 130

                with mock.patch.object(cli, "_run_opencode", side_effect=fake_run_opencode), \
                        mock.patch.object(cli, "is_project_trusted", return_value=True), \
                        mock.patch.object(cli.hs, "find_opencode", return_value=Path("/usr/bin/opencode")), \
                        mock.patch.object(cli, "_resolve_scheduled_api_profile", return_value={"name": "Demo", "base_url": "https://api.example/v1", "api_key": "sk-test", "model": "m1"}), \
                        mock.patch.object(cli.time, "sleep", return_value=None), \
                        contextlib.redirect_stdout(io.StringIO()), \
                        contextlib.redirect_stderr(io.StringIO()):
                    rc = cli.run_scheduled_task("big-build", force=True, in_window=True)
                self.assertEqual(rc, 130)
                self.assertEqual([c["cycle_number"] for c in seen_cycles], [1, 2])
                self.assertTrue(all(c["infinite_mode"] for c in seen_cycles))
                self.assertEqual(hsched.load_schedule_state()["big-build"]["status"], "cancelled")

                # _run_opencode injects .opencode/infinite-mode.md into instructions when infinite_mode=True
                captured: dict = {}

                def fake_headless(cmd, cwd, env, **kwargs):
                    captured["cmd"] = cmd
                    captured["cfg"] = json.loads(env["OPENCODE_CONFIG_CONTENT"])
                    task_path = Path(captured["cfg"]["instructions"][-1])
                    captured["task_md"] = task_path.read_text(encoding="utf-8")
                    return 0

                cfg_json = cli.build_cloud_only_config(proj, "m1", "https://api.example/v1", stack="team")
                with mock.patch.object(cli, "_run_opencode_headless", side_effect=fake_headless), \
                        mock.patch.object(cli.hs, "find_opencode", return_value=Path("/usr/bin/opencode")), \
                        mock.patch.object(cli, "is_project_trusted", return_value=True), \
                        mock.patch.object(cli, "_set_terminal_title"), \
                        contextlib.redirect_stdout(io.StringIO()):
                    rc2 = cli._run_opencode(
                        proj,
                        cfg_json,
                        "sk-test",
                        "focused",
                        0,
                        prompt="Build a unique app",
                        unattended=True,
                        schedule_meta=saved,
                        infinite_mode=True,
                        cycle_number=3,
                        prev_cycle_summary="Shipped interactive graph view",
                    )
                self.assertEqual(rc2, 0)
                self.assertIn(str(cli.WORKSPACE / ".opencode" / "infinite-mode.md"), captured["cfg"]["instructions"])
                self.assertIn("--agent", captured["cmd"])
                self.assertEqual(captured["cmd"][captured["cmd"].index("--agent") + 1], "Chief")
                self.assertIn("Cycle:** `#3`", captured["task_md"])
                self.assertIn("Shipped interactive graph view", captured["task_md"])

    def test_opencode_ui_result_waits_for_active_subagents_and_detects_build_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "opencode.db"
            conn = sqlite3.connect(db)
            conn.executescript(
                """
                CREATE TABLE session_v2 (
                    id TEXT PRIMARY KEY,
                    parent_id TEXT,
                    time_created INTEGER NOT NULL,
                    time_updated INTEGER NOT NULL
                );
                CREATE TABLE session_message (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    type TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    time_created INTEGER NOT NULL,
                    time_updated INTEGER NOT NULL,
                    data TEXT NOT NULL
                );
                CREATE TABLE session_part (
                    message_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    ordinal INTEGER NOT NULL,
                    type TEXT NOT NULL,
                    data TEXT NOT NULL
                );
                """
            )
            now_ms = int(time.time() * 1000)
            # Parent Chief went idle while child developer is still running (no idle row yet).
            conn.execute("INSERT INTO session_v2 VALUES ('ses_root', NULL, ?, ?)", (now_ms - 5000, now_ms - 2000))
            conn.execute("INSERT INTO session_v2 VALUES ('ses_child', 'ses_root', ?, ?)", (now_ms - 3000, now_ms - 1000))
            conn.execute(
                "INSERT INTO session_message VALUES ('m1', 'ses_root', 'assistant', 1, ?, ?, ?)",
                (now_ms - 4000, now_ms - 2100, json.dumps({"agent": "Chief"})),
            )
            conn.execute(
                "INSERT INTO session_part VALUES ('m1', 'ses_root', 0, 'text', ?)",
                (json.dumps({"text": "Dispatched developer."}),),
            )
            conn.execute(
                "INSERT INTO session_message VALUES ('m2', 'ses_root', 'idle', 2, ?, ?, ?)",
                (now_ms - 2000, now_ms - 2000, json.dumps({"time": {"created": now_ms - 2000}, "outcome": "succeeded"})),
            )
            conn.execute(
                "INSERT INTO session_message VALUES ('c1', 'ses_child', 'assistant', 1, ?, ?, ?)",
                (now_ms - 2500, now_ms - 1000, json.dumps({"agent": "developer"})),
            )
            conn.commit()

            # Must NOT end cycle while child subagent is still running!
            self.assertIsNone(cli._opencode_ui_result(db, "ses_root", expected_agent="Chief"))

            # Child just finished after parent's idle -> still within 5s wake-up grace window.
            conn.execute(
                "INSERT INTO session_message VALUES ('c2', 'ses_child', 'idle', 2, ?, ?, ?)",
                (now_ms, now_ms, json.dumps({"time": {"created": now_ms}, "outcome": "succeeded"})),
            )
            conn.commit()
            self.assertIsNone(cli._opencode_ui_result(db, "ses_root", expected_agent="Chief"))

            # Parent wakes up, writes synthesis, and goes idle AFTER child finished -> now complete!
            conn.execute(
                "INSERT INTO session_message VALUES ('m3', 'ses_root', 'assistant', 3, ?, ?, ?)",
                (now_ms + 100, now_ms + 500, json.dumps({"agent": "Chief"})),
            )
            conn.execute(
                "INSERT INTO session_part VALUES ('m3', 'ses_root', 0, 'text', ?)",
                (json.dumps({"text": "All work verified."}),),
            )
            conn.execute(
                "INSERT INTO session_message VALUES ('m4', 'ses_root', 'idle', 4, ?, ?, ?)",
                (now_ms + 600, now_ms + 600, json.dumps({"time": {"created": now_ms + 600}, "outcome": "succeeded"})),
            )
            conn.commit()
            self.assertEqual(
                cli._opencode_ui_result(db, "ses_root", expected_agent="Chief"),
                (0, "All work verified."),
            )

            # Startup race where prompt landed on fallback 'build' instead of 'Chief' is detected.
            conn.execute("INSERT INTO session_v2 VALUES ('ses_race', NULL, ?, ?)", (now_ms, now_ms))
            conn.execute(
                "INSERT INTO session_message VALUES ('r1', 'ses_race', 'assistant', 1, ?, ?, ?)",
                (now_ms, now_ms, json.dumps({"agent": "build"})),
            )
            conn.execute(
                "INSERT INTO session_message VALUES ('r2', 'ses_race', 'idle', 2, ?, ?, ?)",
                (now_ms + 10, now_ms + 10, json.dumps({"time": {"created": now_ms + 10}, "outcome": "succeeded"})),
            )

            # Startup race that fails on fallback 'build' (e.g. OpenCode free-limit on opencode/big-pickle)
            # must still return _BUILD_FALLBACK_RC so the caller retries instead of failing the cycle.
            conn.execute("INSERT INTO session_v2 VALUES ('ses_race_fail', NULL, ?, ?)", (now_ms, now_ms))
            conn.execute(
                "INSERT INTO session_message VALUES ('rf1', 'ses_race_fail', 'assistant', 1, ?, ?, ?)",
                (now_ms, now_ms, json.dumps({"agent": "build"})),
            )
            conn.execute(
                "INSERT INTO session_message VALUES ('rf2', 'ses_race_fail', 'idle', 2, ?, ?, ?)",
                (
                    now_ms + 10,
                    now_ms + 10,
                    json.dumps({
                        "time": {"created": now_ms + 10},
                        "outcome": "failed",
                        "error": {"type": "provider.free-limit", "message": "Free usage limit reached."},
                    }),
                ),
            )

            # A genuine failure on the expected agent must still return exit code 1.
            conn.execute("INSERT INTO session_v2 VALUES ('ses_chief_fail', NULL, ?, ?)", (now_ms, now_ms))
            conn.execute(
                "INSERT INTO session_message VALUES ('cf1', 'ses_chief_fail', 'assistant', 1, ?, ?, ?)",
                (now_ms, now_ms, json.dumps({"agent": "Chief"})),
            )
            conn.execute(
                "INSERT INTO session_message VALUES ('cf2', 'ses_chief_fail', 'idle', 2, ?, ?, ?)",
                (
                    now_ms + 10,
                    now_ms + 10,
                    json.dumps({
                        "time": {"created": now_ms + 10},
                        "outcome": "failed",
                        "error": {"message": "Upstream provider error"},
                    }),
                ),
            )
            conn.commit()
            conn.close()
            res = cli._opencode_ui_result(db, "ses_race", expected_agent="Chief")
            self.assertIsNotNone(res)
            self.assertEqual(res[0], cli._BUILD_FALLBACK_RC)

            res_fail = cli._opencode_ui_result(db, "ses_race_fail", expected_agent="Chief")
            self.assertIsNotNone(res_fail)
            self.assertEqual(res_fail[0], cli._BUILD_FALLBACK_RC)

            res_chief = cli._opencode_ui_result(db, "ses_chief_fail", expected_agent="Chief")
            self.assertEqual(res_chief, (1, "OpenCode failed: Upstream provider error"))


if __name__ == "__main__":
    unittest.main()
