"""Tests for multi-instance agent roles (e.g. developer#2, reviewer#2, solo#2, plugin clones)."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

BIN_DIR = Path(__file__).resolve().parents[1] / "bin"
REPO_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BIN_DIR))

import harness_cli as cli  # noqa: E402
import harness_plugins as hp  # noqa: E402

HAS_QT = importlib.util.find_spec("PySide6") is not None


class TestAgentInstanceHelpers(unittest.TestCase):
    def test_split_format_normalize_and_next(self) -> None:
        self.assertEqual(cli.split_agent_instance("developer"), ("developer", 1))
        self.assertEqual(cli.split_agent_instance("developer#1"), ("developer", 1))
        self.assertEqual(cli.split_agent_instance("developer#2"), ("developer", 2))
        self.assertEqual(cli.split_agent_instance("Chief#3"), ("Chief", 3))
        self.assertEqual(cli.normalize_agent_instance("developer#1"), "developer")
        self.assertEqual(cli.normalize_agent_instance("developer#2"), "developer#2")
        self.assertEqual(cli.format_agent_instance("developer", 1), "developer")
        self.assertEqual(cli.format_agent_instance("developer", 2), "developer#2")

        for bad in ("", "developer#0", "developer#abc", "#2", "dev#2#3", "dev#"):
            with self.assertRaises(ValueError, msg=bad):
                cli.split_agent_instance(bad)

        self.assertEqual(cli.next_agent_instance("developer", []), "developer")
        self.assertEqual(cli.next_agent_instance("developer", ["developer"]), "developer#2")
        self.assertEqual(
            cli.next_agent_instance("developer", ["developer", "developer#2", "developer#4"]),
            "developer#3",
        )
        self.assertEqual(cli.next_agent_instance("developer", ["DEVELOPER"]), "developer#2")

    def test_runtime_agent_name_avoids_collisions_and_respects_length(self) -> None:
        self.assertEqual(cli.runtime_agent_name("developer", 1, set()), "developer")
        self.assertEqual(cli.runtime_agent_name("developer", 2, set()), "developer-2")
        self.assertEqual(cli.runtime_agent_name("Chief", 2, set()), "Chief 2")
        self.assertEqual(cli.runtime_agent_name("Solo", 2, set()), "Solo 2")
        self.assertEqual(cli.runtime_agent_name("3D Pipeline Lead", 2, set()), "3D Pipeline Lead 2")
        # Collides with existing custom agent named developer-2
        self.assertEqual(
            cli.runtime_agent_name("developer", 2, {"developer-2"}),
            "developer-copy-2",
        )
        # Length stays <= 48 and matches AGENT_NAME_RE
        long_name = "very-long-agent-name-" * 4
        rname = cli.runtime_agent_name(long_name, 12, set())
        self.assertLessEqual(len(rname), 48)
        self.assertRegex(rname, cli.AGENT_NAME_RE)


class TestMultiInstanceConfigAndRouting(unittest.TestCase):
    MODEL = {
        "id": "qwen3.5-9b",
        "label": "Qwen 3.5 9B",
        "size_gib": 5.6,
        "single_ctx": 32768,
        "parallel_ctx": 16384,
        "tools": True,
    }

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.workspace = self.tmp / "ws"
        agents_dst = self.workspace / ".opencode" / "agents"
        agents_dst.mkdir(parents=True)
        for src in (REPO_DIR / "assets" / "defaults" / "agents").glob("*.md"):
            shutil.copy2(src, agents_dst / src.name)
        self.stacks_file = self.tmp / "custom-stacks.json"
        self.profile = {
            "id": "prof-a",
            "name": "Provider A",
            "model": "gpt-test",
            "base_url": "https://api.example.com/v1",
            "api_key": "sk-test-secret",
        }
        self._patches = [
            mock.patch.object(cli, "WORKSPACE", self.workspace),
            mock.patch.object(cli, "CUSTOM_STACKS_FILE", self.stacks_file),
            mock.patch.object(cli, "get_saved_api_profiles", return_value=[self.profile]),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    def test_custom_stack_with_multi_instance_roles_and_mixed_models(self) -> None:
        saved = cli.save_custom_stack({
            "id": "multi-dev",
            "label": "Multi Dev",
            "default_agent": "chief-of-staff#1",
            "active_agents": [
                "chief-of-staff",
                "developer",
                "developer#2",
                "developer#1",  # deduplicates to developer
                "reviewer",
                "reviewer#2",
            ],
            "agent_models": {
                "chief-of-staff": "local",
                "developer": "local",
                "developer#2": "api:prof-a",
                "reviewer": "local",
                "reviewer#2": "api:prof-a",
            },
            "local_slots": 3,
        })
        self.assertEqual(
            saved["active_agents"],
            ("chief-of-staff", "developer", "developer#2", "reviewer", "reviewer#2"),
        )
        self.assertEqual(saved["default_agent"], "chief-of-staff")
        self.assertTrue(saved["supports_hybrid"])

        cfg_json, secrets = cli._build_config(self.tmp, saved, self.MODEL, 16384, True)
        cfg = json.loads(cfg_json)
        self.assertTrue(secrets)
        self.assertEqual(cfg["default_agent"], "Chief")
        self.assertNotIn("_clones", cfg)

        dev2 = cfg["agents"]["developer-2"]
        self.assertTrue(dev2["model"].startswith("cloud_0/"))
        self.assertEqual(dev2["mode"], "subagent")
        self.assertIn("instance #2", dev2["description"])
        self.assertTrue(dev2["prompt"])
        self.assertEqual(dev2["request"]["body"], {"temperature": 0.6, "max_tokens": 8192})
        self.assertEqual(
            dev2["permissions"][0],
            {"action": "*", "resource": "*", "effect": "deny"},
        )
        self.assertIn(
            {"action": "read", "resource": "*.env", "effect": "deny"},
            dev2["permissions"],
        )

        # Chief gains explicit subagent allow rules for developer-2 and reviewer-2.
        chief_perms = cfg["agents"]["Chief"].get("permissions", [])
        self.assertIn({"action": "subagent", "resource": "developer-2", "effect": "allow"}, chief_perms)
        self.assertIn({"action": "subagent", "resource": "reviewer-2", "effect": "allow"}, chief_perms)

        # Developers must NOT gain subagent permissions.
        dev1_perms = cfg["agents"]["developer"].get("permissions", [])
        self.assertFalse(any(p.get("action") == "subagent" for p in dev1_perms))
        self.assertFalse(any(p.get("action") == "subagent" for p in dev2["permissions"]))

        # stacks_referencing_agent matches base slug across #N instances
        self.assertEqual(cli.stacks_referencing_agent("developer", self.workspace), ["Multi Dev"])
        # schedule_agent_options does not re-add base slug for cloned entries
        opts = cli.schedule_agent_options(saved)
        self.assertEqual(opts["active_agents"].count("developer"), 1)
        self.assertEqual(opts["active_agents"].count("developer#2"), 1)

    def test_cloned_primary_grants_and_plugin_runtime_clones(self) -> None:
        spec = cli._clean_custom_stack({
            "id": "dual-solo",
            "label": "Dual Solo",
            "default_agent": "solo#2",
            "active_agents": ["solo", "solo#2", "chief-of-staff", "chief-of-staff#2"],
            "agent_models": {
                "solo": "local",
                "solo#2": "local",
                "chief-of-staff": "local",
                "chief-of-staff#2": "local",
            },
            "local_slots": 2,
        })
        instances, primary, clone_bases = cli._resolve_stack_instances(spec)
        self.assertEqual(primary, "Solo 2")
        self.assertEqual(clone_bases, {"Solo 2": "solo", "Chief 2": "chief-of-staff"})
        self.assertEqual(len(instances), 4)

        cfg_json, _ = cli._build_config(self.tmp, spec, self.MODEL, 16384, True)
        cfg = json.loads(cfg_json)
        self.assertEqual(cfg["default_agent"], "Solo 2")
        self.assertEqual(cfg["agents"]["Solo 2"]["mode"], "primary")

        cli._grant_install_tools(cfg, clone_bases=clone_bases)
        solo2_shell = [
            p["resource"] for p in cfg["agents"]["Solo 2"]["permissions"]
            if p.get("action") == "shell" and p.get("effect") == "allow"
        ]
        self.assertTrue(any("harness-schedule" in r for r in solo2_shell))
        chief2_shell = [
            p["resource"] for p in cfg["agents"]["Chief 2"]["permissions"]
            if p.get("action") == "shell" and p.get("effect") == "allow"
        ]
        self.assertTrue(any("harness-schedule" in r for r in chief2_shell))

        # Plugin apply_runtime grants cloned Solo, cloned Chief, and cloned plugin agent.
        fake_plugin_file = self.workspace / ".opencode" / "agents" / "plg-demo-gen.md"
        fake_plugin_file.write_text(
            "---\nname: Demo Gen\ndescription: gen\nmode: primary\npermissions:\n"
            "  - action: \"*\"\n    resource: \"*\"\n    effect: deny\n---\nPrompt\n",
            encoding="utf-8",
        )
        fake_node = self.tmp / "node"
        fake_node.write_text("#!/bin/sh\n", encoding="utf-8")
        fake_entry = {
            "id": "demo",
            "manifest": {
                "id": "demo",
                "name": "Demo",
                "mcp": [{"id": "srv", "tools": ["run_job"]}],
                "skills": [{"id": "sk"}],
                "agents": [{
                    "id": "gen",
                    "name": "Demo Gen",
                    "description": "Generates demo assets",
                    "mode": "primary",
                    "subagents": [],
                    "optional_subagents": [],
                }],
            },
            "servers": {hp._server_key("demo", "srv"): {"command": [str(fake_node)], "discovered_tools": ["run_job"]}},
            "runtime_env": {},
        }
        cfg["agents"]["Demo Gen"] = {"model": "local/qwen3.5-9b"}
        cfg["agents"]["Demo Gen 2"] = {"model": "local/qwen3.5-9b", "mode": "primary", "permissions": []}
        clone_bases_ext = {**clone_bases, "Demo Gen 2": "plg-demo-gen"}
        with (
            mock.patch.object(hp, "_enabled_entries", return_value=[fake_entry]),
            mock.patch.object(hp, "_load_secrets", return_value={}),
            mock.patch.object(hp, "get_plugin_settings", return_value={}),
            mock.patch.object(hp, "_server_values", return_value=({}, {}, {}, {})),
        ):
            res = hp.apply_runtime(cfg, {}, self.workspace, clone_bases=clone_bases_ext)
        self.assertTrue(any(p.get("action") == hp._mcp_action(hp._server_key("demo", "srv"), "run_job") for p in cfg["agents"]["Solo 2"]["permissions"]))
        self.assertTrue(any(p.get("action") == "skill" and p.get("resource") == "plg-demo-sk" for p in cfg["agents"]["Solo 2"]["permissions"]))
        self.assertIn({"action": "subagent", "resource": "Demo Gen 2", "effect": "allow"}, cfg["agents"]["Chief 2"]["permissions"])
        self.assertEqual(cfg["agents"]["Demo Gen 2"]["mode"], "subagent")
        self.assertTrue(any("Demo Gen 2" in line for line in res["roster"]))

    def test_ephemeral_cli_overrides_support_explicit_and_repeated_slugs(self) -> None:
        base = cli.AGENT_STACKS["team"]
        spec_rep = cli._apply_agent_model_overrides(
            base,
            {"developer": "local", "developer#2": "api:prof-a"},
            run_mode="api",
            agents_override=["chief-of-staff", "developer", "developer"],
        )
        self.assertEqual(spec_rep["active_agents"], ("Chief", "developer", "developer#2"))
        self.assertEqual(spec_rep["agent_models"]["developer"], "local")
        self.assertEqual(spec_rep["agent_models"]["developer#2"], "api:prof-a")

        spec_exp = cli._apply_agent_model_overrides(
            base,
            {"developer#2": "api:prof-a"},
            run_mode="api",
            agents_override=["chief-of-staff", "developer", "developer#2"],
            default_agent_override="chief-of-staff",
        )
        self.assertEqual(spec_exp["active_agents"], ("Chief", "developer", "developer#2"))
        self.assertEqual(spec_exp["agent_models"]["developer#2"], "api:prof-a")


@unittest.skipUnless(HAS_QT, "PySide6 not installed")
class TestMultiInstanceGui(unittest.TestCase):
    def setUp(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import harness_gui as gui
        from PySide6.QtWidgets import QApplication
        self.gui = gui
        self.app = QApplication.instance() or QApplication([])
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.workspace = self.tmp / "ws"
        agents_dst = self.workspace / ".opencode" / "agents"
        agents_dst.mkdir(parents=True)
        for src in (REPO_DIR / "assets" / "defaults" / "agents").glob("*.md"):
            shutil.copy2(src, agents_dst / src.name)
        self.stacks_file = self.tmp / "custom-stacks.json"
        self.profile = {
            "id": "prof-a",
            "name": "Provider A",
            "model": "gpt-test",
            "base_url": "https://api.example.com/v1",
            "api_key": "sk-test",
        }
        def _no_modal(*args, **kwargs):
            raise AssertionError(f"Unexpected modal dialog: {args[1:]!r}")

        self._patches = [
            mock.patch.object(cli, "WORKSPACE", self.workspace),
            mock.patch.object(self.gui, "AGENTS_DIR", agents_dst),
            mock.patch.object(cli, "CUSTOM_STACKS_FILE", self.stacks_file),
            mock.patch.object(cli, "get_saved_api_profiles", return_value=[self.profile]),
            mock.patch.object(cli, "get_active_api_profile", return_value=self.profile),
            mock.patch.object(hp, "list_plugins", return_value=[]),
            mock.patch.object(hp, "_enabled_entries", return_value=[]),
            mock.patch.object(self.gui.QMessageBox, "warning", side_effect=_no_modal),
            mock.patch.object(self.gui.QMessageBox, "critical", side_effect=_no_modal),
            mock.patch.object(self.gui.QMessageBox, "question", side_effect=_no_modal),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    def test_inline_stack_builder_duplicate_route_save_and_remove(self) -> None:
        win = self.gui.HarnessMainWindow()
        try:
            # Select Team stack
            idx = win.launch_stack.findData("team")
            self.assertGreaterEqual(idx, 0)
            win.launch_stack.setCurrentIndex(idx)

            # Switch to Hybrid mode so API routes are selectable
            win.launch_mode.setCurrentIndex(win.launch_mode.findData("api"))

            # Add second developer via "+ Add Agent" combo
            dev_idx = win.cs_add_combo.findData("developer")
            self.assertGreaterEqual(dev_idx, 0)
            win.cs_add_combo.setCurrentIndex(dev_idx)
            win._cs_add_selected_agent()
            refs = [r["agent"] for r in win._cs_rows]
            self.assertIn("developer", refs)
            self.assertIn("developer#2", refs)

            # Add third developer via row '+' duplicate button
            dev_row = next(r for r in win._cs_rows if r["agent"] == "developer")
            dev_row["dup_btn"].click()
            self.assertIn("developer#3", [r["agent"] for r in win._cs_rows])

            # Route developer to local and developer#2 to Cloud API profile
            dev_row = next(r for r in win._cs_rows if r["agent"] == "developer")
            local_idx = dev_row["model_combo"].findData("local")
            self.assertGreaterEqual(local_idx, 0)
            dev_row["model_combo"].setCurrentIndex(local_idx)
            dev2_row = next(r for r in win._cs_rows if r["agent"] == "developer#2")
            api_idx = dev2_row["model_combo"].findData("api:prof-a")
            self.assertGreaterEqual(api_idx, 0)
            dev2_row["model_combo"].setCurrentIndex(api_idx)

            args = win._build_launch_args()
            self.assertIn("--agents", args)
            ag_arg = args[args.index("--agents") + 1].split(",")
            self.assertIn("developer", ag_arg)
            self.assertIn("developer#2", ag_arg)
            self.assertIn("developer#3", ag_arg)
            self.assertIn("developer#2=api:prof-a", args)
            self.assertIn("developer=local", args)

            # Save as custom stack (bypass QInputDialog)
            with mock.patch.object(
                self.gui.QInputDialog, "getText", return_value=("My Multi Dev", True)
            ):
                self.assertTrue(win._save_custom_stack_inline())

            saved = cli.get_agent_stack_spec("my-multi-dev")
            self.assertIn("developer#2", saved["active_agents"])
            self.assertEqual(saved["agent_models"]["developer#2"], "api:prof-a")
            self.assertEqual(saved["agent_models"]["developer"], "local")

            # Remove developer#3 and verify developer and developer#2 stay
            win._cs_remove_agent_row("developer#3")
            remaining = [r["agent"] for r in win._cs_rows]
            self.assertIn("developer", remaining)
            self.assertIn("developer#2", remaining)
            self.assertNotIn("developer#3", remaining)
        finally:
            win._cs_snapshot = None
            win.close()


if __name__ == "__main__":
    unittest.main()
