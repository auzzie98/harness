#!/usr/bin/env python3
"""Unit tests for multi-API profile persistence, migration, and config builders."""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = REPO_ROOT / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import harness_cli as cli  # noqa: E402


class TestSavedApiProfiles(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmpdir.name)
        self.env_file = self.tmp / "cloud-coder.env"
        self.profiles_file = self.tmp / "api-profiles.json"
        self._p_env = mock.patch.object(cli, "ENV_FILE", self.env_file)
        self._p_prof = mock.patch.object(cli, "API_PROFILES_FILE", self.profiles_file)
        self._p_env.start()
        self._p_prof.start()

    def tearDown(self) -> None:
        self._p_prof.stop()
        self._p_env.stop()
        self._tmpdir.cleanup()

    def test_fresh_install_has_zero_profiles(self) -> None:
        store = cli.load_api_profiles()
        self.assertEqual(store["profiles"], [])
        self.assertEqual(store["active_id"], "")
        self.assertIsNone(cli.get_active_api_profile())
        self.assertFalse(self.profiles_file.exists())

    def test_migrates_legacy_env_file_once(self) -> None:
        cli.save_env_vars(
            {
                "CLOUD_CODER_API_KEY": "test-legacy-secret-1",
                "CLOUD_CODER_BASE_URL": "https://openrouter.ai/api/v1",
                "CLOUD_CODER_MODEL": "anthropic/claude-sonnet-4",
                "LOCAL_MODEL_ID": "qwen3.5-9b",
                "COMPUTE_MODE": "auto",
                "PROJECTS_DIR": str(self.tmp),
                "MODELS_DIR": str(self.tmp),
            }
        )
        store = cli.load_api_profiles()
        self.assertEqual(len(store["profiles"]), 1)
        prof = store["profiles"][0]
        self.assertEqual(prof["base_url"], "https://openrouter.ai/api/v1")
        self.assertEqual(prof["model"], "anthropic/claude-sonnet-4")
        self.assertEqual(prof["api_key"], "test-legacy-secret-1")
        self.assertEqual(store["active_id"], prof["id"])
        self.assertTrue(self.profiles_file.is_file())
        if os.name != "nt":
            mode = stat.S_IMODE(self.profiles_file.stat().st_mode)
            self.assertEqual(mode, 0o600)

    def test_multiple_profiles_persist_without_overwriting(self) -> None:
        p1 = cli.upsert_api_profile(
            name="OpenRouter Claude",
            base_url="https://openrouter.ai/api/v1/",
            api_key="key-one",
            model="anthropic/claude-sonnet-4",
        )
        p2 = cli.upsert_api_profile(
            name="DeepSeek Coder",
            base_url="https://api.deepseek.com/v1",
            api_key="key-two",
            model="deepseek-coder",
        )
        p3 = cli.upsert_api_profile(
            name="Local Ollama",
            base_url="http://127.0.0.1:11434/v1",
            api_key="ollama",
            model="qwen2.5-coder:32b",
        )

        saved = cli.get_saved_api_profiles()
        self.assertEqual([p["id"] for p in saved], [p1["id"], p2["id"], p3["id"]])
        self.assertEqual(cli.get_active_api_profile()["id"], p3["id"])

        # Legacy env file stays synced with active profile
        env_cfg = cli.load_env_vars()
        self.assertEqual(env_cfg["CLOUD_CODER_BASE_URL"], "http://127.0.0.1:11434/v1")
        self.assertEqual(env_cfg["CLOUD_CODER_MODEL"], "qwen2.5-coder:32b")
        self.assertEqual(env_cfg["CLOUD_CODER_API_KEY"], "ollama")

        # Switching active profile preserves all other profiles
        cli.set_active_api_profile(p1["id"])
        self.assertEqual(len(cli.get_saved_api_profiles()), 3)
        self.assertEqual(cli.get_active_api_profile()["id"], p1["id"])
        env_cfg = cli.load_env_vars()
        self.assertEqual(env_cfg["CLOUD_CODER_BASE_URL"], "https://openrouter.ai/api/v1")
        self.assertEqual(env_cfg["CLOUD_CODER_MODEL"], "anthropic/claude-sonnet-4")

    def test_edit_and_delete_profiles(self) -> None:
        p1 = cli.upsert_api_profile(
            name="OpenAI GPT",
            base_url="https://api.openai.com/v1",
            api_key="key-a",
            model="gpt-4.1",
        )
        p2 = cli.upsert_api_profile(
            name="Groq Fast",
            base_url="https://api.groq.com/openai/v1",
            api_key="key-b",
            model="llama-3.3-70b-versatile",
        )

        updated = cli.upsert_api_profile(
            name="OpenAI GPT Updated",
            base_url="https://api.openai.com/v1",
            api_key="key-a2",
            model="gpt-4.1-mini",
            profile_id=p1["id"],
        )
        self.assertEqual(updated["id"], p1["id"])
        self.assertEqual(len(cli.get_saved_api_profiles()), 2)
        self.assertEqual(cli.find_api_profile("openai gpt updated")["model"], "gpt-4.1-mini")

        self.assertTrue(cli.delete_api_profile(p1["id"]))
        remaining = cli.get_saved_api_profiles()
        self.assertEqual([p["id"] for p in remaining], [p2["id"]])
        self.assertEqual(cli.get_active_api_profile()["id"], p2["id"])

        self.assertTrue(cli.delete_api_profile(p2["id"]))
        self.assertEqual(cli.get_saved_api_profiles(), [])
        env_cfg = cli.load_env_vars()
        self.assertEqual(env_cfg["CLOUD_CODER_API_KEY"], "")
        self.assertEqual(env_cfg["CLOUD_CODER_BASE_URL"], "")
        self.assertEqual(env_cfg["CLOUD_CODER_MODEL"], "")

    def test_find_and_resolve_profile_by_id_name_or_model(self) -> None:
        p1 = cli.upsert_api_profile(
            name="Work Proxy",
            base_url="https://proxy.example.com/v1",
            api_key="secret-x",
            model="coder-large",
        )
        self.assertEqual(cli.find_api_profile(p1["id"])["id"], p1["id"])
        self.assertEqual(cli.find_api_profile("work proxy")["id"], p1["id"])
        self.assertEqual(cli.find_api_profile("CODER-LARGE")["id"], p1["id"])
        self.assertIsNone(cli.find_api_profile("nonexistent"))

        resolved = cli._resolve_api_profile_for_launch(api_profile_query="Work Proxy")
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved["id"], p1["id"])

    def test_build_configs_never_embed_api_key_in_json(self) -> None:
        local_model = {
            "id": "qwen3.5-9b",
            "label": "Qwen3.5-9B Q4",
            "single_ctx": 65536,
            "parallel_ctx": 32768,
            "tools": True,
        }
        hybrid_raw = cli.build_api_config(
            self.tmp,
            local_model,
            api_model="deepseek-coder",
            base_url="https://api.deepseek.com/v1",
            provider_name="DeepSeek Coder",
            stack="team",
        )
        hybrid = json.loads(hybrid_raw)
        self.assertEqual(hybrid["providers"]["cloud"]["name"], "DeepSeek Coder")
        self.assertEqual(hybrid["providers"]["cloud"]["env"], ["CLOUD_CODER_API_KEY"])
        self.assertEqual(hybrid["agents"]["developer"]["model"], "cloud/deepseek-coder")
        self.assertEqual(hybrid["agents"]["Chief"]["model"], "local/qwen3.5-9b")
        self.assertNotIn("apiKey", hybrid["providers"]["cloud"]["settings"])
        self.assertNotIn("api_key", hybrid["providers"]["cloud"]["settings"])

        cloud_raw = cli.build_cloud_only_config(
            self.tmp,
            api_model="deepseek-coder",
            base_url="https://api.deepseek.com/v1",
            provider_name="DeepSeek Coder",
            stack="team",
        )
        cloud = json.loads(cloud_raw)
        self.assertEqual(cloud["model"], {"providerID": "cloud", "model": "deepseek-coder"})
        self.assertEqual(cloud["providers"]["cloud"]["name"], "DeepSeek Coder")
        self.assertEqual(cloud["agents"]["Chief"]["model"], "cloud/deepseek-coder")
        self.assertEqual(cloud["agents"]["developer"]["model"], "cloud/deepseek-coder")
        self.assertNotIn("local", cloud["providers"])

    def test_gitignore_excludes_api_profiles_file(self) -> None:
        gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("api-profiles.json", gitignore)
        self.assertIn("custom-models.json", gitignore)

    def test_custom_models_loaded_privately_outside_builtin_catalog(self) -> None:
        import harness_setup as hs

        # Shipping BUILTIN_LOCAL_MODELS must never contain abliterated models
        for m in hs.BUILTIN_LOCAL_MODELS:
            self.assertNotIn("abliterat", m["id"].lower())
            self.assertNotIn("abliterat", m["label"].lower())

        custom_file = self.tmp / "custom-models.json"
        custom_file.write_text(
            json.dumps(
                {
                    "version": 1,
                    "models": [
                        {
                            "id": "custom-test-moe",
                            "label": "Custom Test MoE Q4",
                            "rel_path": "CustomTest/model.gguf",
                            "params_b": 26.0,
                            "active_b": 4.0,
                            "hf_repo": "example/custom-test-gguf",
                            "hf_file": "model.gguf",
                            "size_gib": 16.0,
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        try:
            hs.reload_local_models(custom_file)
            found = hs.get_model_by_id("custom-test-moe")
            self.assertIsNotNone(found)
            self.assertTrue(found["custom"])
            self.assertEqual(found["active_b"], 4.0)
        finally:
            hs.reload_local_models()

    def test_agent_stacks_config_routing_and_disabling(self) -> None:
        local_model = {
            "id": "qwen3.5-9b",
            "label": "Qwen3.5-9B Q4",
            "single_ctx": 131072,
            "parallel_ctx": 65536,
            "tools": True,
        }

        # Solo stack: Solo active with single_ctx; team & dual agents disabled
        solo_local = json.loads(cli.build_local_config(self.tmp, local_model, stack="solo"))
        self.assertEqual(solo_local["default_agent"], "Solo")
        self.assertEqual(solo_local["providers"]["local"]["models"]["qwen3.5-9b"]["limit"]["context"], 131072)
        self.assertEqual(solo_local["agents"]["Solo"], {"model": "local/qwen3.5-9b"})
        self.assertEqual(solo_local["agents"]["Chief"], {"disabled": True})
        self.assertEqual(solo_local["agents"]["developer"], {"disabled": True})
        self.assertEqual(solo_local["agents"]["Dual Chief"], {"disabled": True})
        self.assertEqual(solo_local["agents"]["worker"], {"disabled": True})

        # Dual stack hybrid API: worker on cloud, Dual Chief on local; team & solo agents disabled
        dual_api = json.loads(
            cli.build_api_config(
                self.tmp,
                local_model,
                api_model="claude-sonnet-4",
                base_url="https://openrouter.ai/api/v1",
                provider_name="OpenRouter",
                stack="dual",
            )
        )
        self.assertEqual(dual_api["default_agent"], "Dual Chief")
        self.assertEqual(dual_api["agents"]["Dual Chief"], {"model": "local/qwen3.5-9b"})
        self.assertEqual(dual_api["agents"]["worker"], {"model": "cloud/claude-sonnet-4"})
        self.assertEqual(dual_api["agents"]["Solo"], {"disabled": True})
        self.assertEqual(dual_api["agents"]["Chief"], {"disabled": True})
        self.assertEqual(dual_api["agents"]["developer"], {"disabled": True})

        # Full Team stack hybrid API: developer on cloud, Chief/reviewer/researcher on local; solo & dual disabled
        team_api = json.loads(
            cli.build_api_config(
                self.tmp,
                local_model,
                api_model="claude-sonnet-4",
                base_url="https://openrouter.ai/api/v1",
                provider_name="OpenRouter",
                stack="team",
            )
        )
        self.assertEqual(team_api["default_agent"], "Chief")
        self.assertEqual(team_api["agents"]["Chief"], {"model": "local/qwen3.5-9b"})
        self.assertEqual(team_api["agents"]["developer"], {"model": "cloud/claude-sonnet-4"})
        self.assertEqual(team_api["agents"]["reviewer"], {"model": "local/qwen3.5-9b"})
        self.assertEqual(team_api["agents"]["researcher"], {"model": "local/qwen3.5-9b"})
        self.assertEqual(team_api["agents"]["Solo"], {"disabled": True})
        self.assertEqual(team_api["agents"]["Dual Chief"], {"disabled": True})
        self.assertEqual(team_api["agents"]["worker"], {"disabled": True})

        # Solo stack cloud-only
        solo_cloud = json.loads(
            cli.build_cloud_only_config(
                self.tmp,
                api_model="claude-sonnet-4",
                base_url="https://openrouter.ai/api/v1",
                provider_name="OpenRouter",
                stack="solo",
            )
        )
        self.assertEqual(solo_cloud["default_agent"], "Solo")
        self.assertEqual(solo_cloud["agents"]["Solo"], {"model": "cloud/claude-sonnet-4"})
        self.assertEqual(solo_cloud["agents"]["Chief"], {"disabled": True})

    def test_execution_mode_persistence_and_defaults(self) -> None:
        cfg = cli.load_env_vars()
        self.assertEqual(cli.get_execution_mode(cfg, "solo"), "focused")
        self.assertEqual(cli.get_execution_mode(cfg, "team"), "parallel")
        self.assertEqual(cli.get_execution_mode(cfg, "team", "api"), "focused")
        for mode in ("focused", "parallel"):
            cfg["EXECUTION_MODE"] = mode
            cli.save_env_vars(cfg)
            saved = cli.load_env_vars()
            self.assertEqual(saved["EXECUTION_MODE"], mode)
            self.assertEqual(cli.get_execution_mode(saved, "dual", "api"), mode)
        self.assertEqual(cli.get_execution_mode(saved, "team", override="focused"), "focused")

    def test_execution_mode_slots_and_context(self) -> None:
        model = {"single_ctx": 65536, "parallel_ctx": 32768}
        hw = {"rec_slots": 2, "rec_single_ctx": 49152, "rec_parallel_ctx": 24576}
        for stack in ("solo", "dual", "team"):
            focused = cli.requested_slots(stack, "focused")
            parallel = cli.requested_slots(stack, "parallel")
            self.assertEqual(cli.resolve_server_slots(model, focused, None), (1, 65536))
            self.assertEqual(cli.resolve_server_slots(model, parallel, None), (2, 32768))
            self.assertEqual(cli.resolve_server_slots(model, focused, hw), (1, 49152))
            self.assertEqual(cli.resolve_server_slots(model, parallel, hw), (2, 24576))
            limited = dict(hw, rec_slots=1)
            self.assertEqual(cli.resolve_server_slots(model, parallel, limited), (1, 49152))

    def test_agent_stack_env_persistence_and_markdown_files(self) -> None:
        cfg = cli.load_env_vars()
        self.assertEqual(cfg["AGENT_STACK"], "solo")
        cfg["AGENT_STACK"] = "dual"
        cli.save_env_vars(cfg)
        self.assertEqual(cli.load_env_vars()["AGENT_STACK"], "dual")

        # Verify all new agent and skill markdown files exist and preserve least-privilege deny rules
        for agent_rel in (
            ".opencode/agents/solo.md",
            ".opencode/agents/dual-chief.md",
            ".opencode/agents/worker.md",
        ):
            text = (REPO_ROOT / agent_rel).read_text(encoding="utf-8")
            self.assertIn('action: "*"', text)
            self.assertIn("effect: deny", text)
            self.assertIn('resource: "*.env"', text)
            self.assertIn('resource: "*.env.*"', text)

        for skill_rel in (
            ".opencode/skills/solo-execution/SKILL.md",
            ".opencode/skills/dual-verification/SKILL.md",
            ".opencode/skills/dual-worker/SKILL.md",
        ):
            self.assertTrue((REPO_ROOT / skill_rel).is_file(), f"Missing {skill_rel}")

    def test_update_harness_ff_personal_merge_and_dirty_guard(self) -> None:
        import subprocess

        origin = self.tmp / "origin-repo"
        clone = self.tmp / "personal-clone"
        origin.mkdir()

        def git(repo: Path, *args: str) -> None:
            subprocess.run(
                ["git", "-C", str(repo), *args],
                check=True,
                capture_output=True,
                text=True,
            )

        git(origin, "init", "-b", "master")
        git(origin, "config", "user.email", "test@example.com")
        git(origin, "config", "user.name", "Tester")
        (origin / "app.txt").write_text("v1\n", encoding="utf-8")
        git(origin, "add", "app.txt")
        git(origin, "commit", "-m", "v1")

        subprocess.run(["git", "clone", str(origin), str(clone)], check=True, capture_output=True, text=True)
        git(clone, "config", "user.email", "test@example.com")
        git(clone, "config", "user.name", "Tester")
        git(clone, "checkout", "-b", "personal")

        # Up to date
        ok, msg = cli.update_harness(workspace=clone, auto_confirm=True)
        self.assertTrue(ok)
        self.assertIn("up to date", msg.lower())

        # Add a personal non-shipping commit on clone + a new shipping commit on origin
        (clone / "personal-only.txt").write_text("my custom tweak\n", encoding="utf-8")
        git(clone, "add", "personal-only.txt")
        git(clone, "commit", "-m", "personal tweak")

        (origin / "app.txt").write_text("v2\n", encoding="utf-8")
        git(origin, "add", "app.txt")
        git(origin, "commit", "-m", "v2")

        # Dirty tree should block update safely
        (clone / "dirty.txt").write_text("uncommitted\n", encoding="utf-8")
        ok, msg = cli.update_harness(workspace=clone, auto_confirm=True)
        self.assertFalse(ok)
        self.assertIn("uncommitted", msg.lower())
        (clone / "dirty.txt").unlink()

        # Clean tree merges origin/master while preserving personal-only.txt
        ok, msg = cli.update_harness(workspace=clone, auto_confirm=True)
        self.assertTrue(ok)
        self.assertEqual((clone / "app.txt").read_text(encoding="utf-8"), "v2\n")
        self.assertEqual((clone / "personal-only.txt").read_text(encoding="utf-8"), "my custom tweak\n")

    def test_default_projects_dir_and_saved_custom_projects(self) -> None:
        default_proj = self.tmp / "Harness" / "Projects"
        custom_file = self.tmp / "custom-projects.json"
        ext_repo = self.tmp / "my-external-app"
        ext_repo.mkdir(parents=True)

        with (
            mock.patch.object(cli, "DEFAULT_PROJECTS_DIR", default_proj),
            mock.patch.object(cli, "CUSTOM_PROJECTS_FILE", custom_file),
        ):
            # Auto-creates default Projects dir and lists it first
            labels, paths, root = cli.discover_projects()
            self.assertTrue(default_proj.is_dir())
            self.assertEqual(root, default_proj.resolve())
            self.assertEqual(paths[0], default_proj.resolve())
            self.assertIn("[default]", labels[0])

            # Subfolder inside default Projects dir appears automatically
            sub = default_proj / "demo-project"
            sub.mkdir()
            labels, paths, _root = cli.discover_projects()
            self.assertIn(sub.resolve(), paths)

            # Adding a custom directory persists until removed
            self.assertTrue(cli.add_custom_project(ext_repo))
            self.assertFalse(cli.add_custom_project(ext_repo))  # deduplicated
            labels, paths, _root = cli.discover_projects()
            self.assertIn(ext_repo.resolve(), paths)
            idx = paths.index(ext_repo.resolve())
            self.assertIn("[saved]", labels[idx])

            # Removing unpins from menu without deleting directory on disk
            self.assertTrue(cli.remove_custom_project(ext_repo))
            self.assertTrue(ext_repo.is_dir())
            labels, paths, _root = cli.discover_projects()
            self.assertNotIn(ext_repo.resolve(), paths)

    def test_visible_models_menu_shows_only_installed_or_three_stock_starters(self) -> None:
        import harness_setup as hs

        models_dir = self.tmp / "models"
        models_dir.mkdir()
        hw_profile = {
            "cpu_threads": 8,
            "ram_total_gib": 32.0,
            "ram_avail_gib": 24.0,
            "vram_total_gib": 12.0,
            "vram_free_gib": 11.0,
            "gpu_bw_gbs": 360.0,
            "ram_bw_gbs": 40.0,
            "backend": "cuda",
            "model_benchmarks": {},
        }

        # Stock (0 installed): shows only the 3 starter tiers (light/mid/heavy)
        with mock.patch.object(hs, "is_model_installed", return_value=False):
            stock_items = cli._visible_models_for_menu(models_dir, hw_profile, "auto")
        self.assertEqual([m["id"] for m, _inst, _rec in stock_items], list(cli.STOCK_STARTER_MODEL_IDS))
        self.assertTrue(all(not inst for _m, inst, _rec in stock_items))

        # Once at least 1 model is installed: shows ONLY installed models (no uninstalled models)
        with mock.patch.object(hs, "is_model_installed", side_effect=lambda m, _d: m["id"] == "gemma-4-26b-a4b"):
            installed_items = cli._visible_models_for_menu(models_dir, hw_profile, "auto")
        self.assertEqual([m["id"] for m, _inst, _rec in installed_items], ["gemma-4-26b-a4b"])
        self.assertTrue(all(inst for _m, inst, _rec in installed_items))

    def test_wipe_session_traces_per_project_and_full_preserves_accounts(self) -> None:
        import sqlite3

        db = self.tmp / "opencode.db"
        proj_a = self.tmp / "proj-a"
        proj_b = self.tmp / "proj-b"
        proj_a.mkdir()
        proj_b.mkdir()

        conn = sqlite3.connect(str(db))
        conn.executescript(
            """
            CREATE TABLE account (id TEXT PRIMARY KEY, email TEXT);
            CREATE TABLE session_v2 (id TEXT PRIMARY KEY, parent_id TEXT, directory TEXT);
            CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT);
            CREATE TABLE session_part (id TEXT PRIMARY KEY, session_id TEXT);
            CREATE TABLE event_sequence (aggregate_id TEXT PRIMARY KEY, seq INTEGER);
            CREATE TABLE event (id TEXT PRIMARY KEY, aggregate_id TEXT);
            INSERT INTO account VALUES ('acc1', 'owner@example.com');
            INSERT INTO event_sequence VALUES ('agg1', 1);
            INSERT INTO event VALUES ('ev1', 'agg1');
            """
        )
        conn.execute("INSERT INTO session_v2 VALUES ('s1', NULL, ?)", (str(proj_a.resolve()),))
        conn.execute("INSERT INTO session_v2 VALUES ('s1-child', 's1', ?)", (str(proj_a.resolve()),))
        conn.execute("INSERT INTO session_v2 VALUES ('s2', NULL, ?)", (str(proj_b.resolve()),))
        conn.execute("INSERT INTO session_message VALUES ('m1', 's1')")
        conn.execute("INSERT INTO session_message VALUES ('m2', 's1-child')")
        conn.execute("INSERT INTO session_message VALUES ('m3', 's2')")
        conn.execute("INSERT INTO session_part VALUES ('p1', 's1')")
        conn.execute("INSERT INTO session_part VALUES ('p2', 's2')")
        conn.commit()
        conn.close()

        stats = cli.get_session_trace_stats(db)
        self.assertEqual(stats["sessions"], 3)
        self.assertEqual(stats["messages"], 3)

        # Wipe only proj_a (parent + child); proj_b and account remain intact
        ok, msg = cli.wipe_session_traces(db_path=db, directory=proj_a)
        self.assertTrue(ok, msg)
        stats_after_a = cli.get_session_trace_stats(db)
        self.assertEqual(stats_after_a["sessions"], 1)
        self.assertEqual(stats_after_a["messages"], 1)

        # Wipe ALL remaining traces; account still preserved
        ok, msg = cli.wipe_session_traces(db_path=db)
        self.assertTrue(ok, msg)
        stats_after_all = cli.get_session_trace_stats(db)
        self.assertEqual(stats_after_all["sessions"], 0)
        self.assertEqual(stats_after_all["messages"], 0)

        conn = sqlite3.connect(str(db))
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM account").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM event").fetchone()[0], 0)
        finally:
            conn.close()

    def test_custom_models_sorted_into_tier_and_installer_avoids_truncation(self) -> None:
        import io
        import shutil
        from unittest import mock
        import harness_setup as hs

        custom_file = self.tmp / "custom-models-tier4.json"
        custom_label = "Custom-Long-Mid-12B-Instruct Q4_K_M"
        custom_role = "Custom mid-tier coding & planning model"
        custom_file.write_text(
            json.dumps(
                {
                    "models": [
                        {
                            "id": "custom-mid-tier4",
                            "label": custom_label,
                            "rel_path": "custom/mid.gguf",
                            "params_b": 12.0,
                            "tier": "4-Mid",
                            "role": custom_role,
                            "hf_repo": "example/custom-mid-12b",
                            "hf_file": "mid.gguf",
                            "size_gib": 7.4,
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        try:
            hs.reload_local_models(custom_file)
            order = list(hs.TIER_LABELS.keys())
            tiers = [m["tier"] for m in hs.LOCAL_MODELS]
            self.assertEqual(tiers, sorted(tiers, key=order.index))

            for cols in (80, 110, 150):
                buf = io.StringIO()
                with mock.patch.object(
                    shutil, "get_terminal_size", return_value=os.terminal_size((cols, 40))
                ), mock.patch("builtins.input", return_value="s"), mock.patch("sys.stdout", buf):
                    # A saved hardware profile opens Recommendations instead of All.
                    with mock.patch.object(hs.hhw, "load_hardware_profile", return_value=None):
                        hs.run_model_installer_menu(self.tmp, hw_profile=None)
                rendered = buf.getvalue()
                # Tier 4 header must appear exactly once, never duplicated below Tier 5
                self.assertEqual(rendered.count("Tier 4  Mid"), 1)
                self.assertLess(rendered.index("Tier 4  Mid"), rendered.index("Tier 5  Large"))
                # Full model name and full role text must appear without truncation
                self.assertIn(custom_label, rendered)
                self.assertIn("DeepSeek-R1-0528-Qwen3-8B", rendered)
                # Normalize line-wraps when checking role text
                flat = " ".join(rendered.split())
                self.assertIn(custom_role, flat)
        finally:
            hs.reload_local_models()


class TestCustomStacksAndAgentFiles(unittest.TestCase):
    MODEL = {
        "id": "qwen3.5-9b",
        "label": "Qwen3.5-9B Q4",
        "single_ctx": 131072,
        "parallel_ctx": 65536,
        "tools": True,
    }

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmpdir.name)
        self.stacks_file = self.tmp / "custom-stacks.json"
        self.workspace = self.tmp / "workspace"
        self.patches = [
            mock.patch.object(cli, "ENV_FILE", self.tmp / "cloud-coder.env"),
            mock.patch.object(cli, "CUSTOM_STACKS_FILE", self.stacks_file),
            mock.patch.object(cli, "WORKSPACE", self.workspace),
            mock.patch.object(cli.hp, "REGISTRY_FILE", self.tmp / "harness-plugins.json"),
        ]
        for p in self.patches:
            p.start()
        cli.create_agent("lead", "Lead", "primary", "Coordinates: the work", workspace=self.workspace)
        cli.create_agent("helper", "helper", "subagent", "Helps", workspace=self.workspace)

    def tearDown(self) -> None:
        for p in reversed(self.patches):
            p.stop()
        self._tmpdir.cleanup()

    def _stack(self, **overrides) -> dict:
        stack = {
            "id": "mine",
            "label": "Mine",
            "short_desc": "",
            "default_agent": "Lead",
            "active_agents": ["Lead", "helper"],
            "api_agents": ["helper"],
            "local_slots": 3,
            "supports_hybrid": True,
        }
        stack.update(overrides)
        return stack

    def test_custom_stack_persists_resolves_and_deletes(self) -> None:
        explicit = self.tmp / "other.json"
        cli.save_custom_stack(self._stack(), path=explicit)
        self.assertEqual([s["id"] for s in cli.load_custom_stacks(explicit)], ["mine"])
        self.assertFalse(self.stacks_file.exists())

        cli.save_custom_stack(self._stack())
        cli.save_custom_stack(self._stack(label="Renamed"))
        self.assertEqual(len(cli.load_custom_stacks()), 1)
        self.assertEqual(list(cli.get_all_stacks()), ["solo", "dual", "team", "mine"])
        self.assertEqual(cli.get_agent_stack(override="MINE"), "mine")
        self.assertEqual(cli.get_agent_stack_spec("mine")["label"], "Renamed")

        cfg = cli.load_env_vars()
        cfg["AGENT_STACK"] = "mine"
        cli.save_env_vars(cfg)
        self.assertEqual(cli.load_env_vars()["AGENT_STACK"], "mine")

        self.assertTrue(cli.delete_custom_stack("mine"))
        self.assertFalse(cli.delete_custom_stack("mine"))
        self.assertEqual(cli.get_agent_stack(cli.load_env_vars()), "solo")

    def test_stock_and_invalid_stacks_are_rejected(self) -> None:
        for bad in (
            self._stack(id="team"),
            self._stack(id="full"),
            self._stack(id="Bad Id"),
            self._stack(default_agent="nobody"),
            self._stack(api_agents=["nobody"]),
            self._stack(api_agents=[]),
            self._stack(local_slots=0),
        ):
            with self.assertRaises(ValueError):
                cli.save_custom_stack(bad)
        self.assertFalse(self.stacks_file.exists())

        # A corrupt file is ignored on load and never silently overwritten.
        self.stacks_file.write_text("{not json", encoding="utf-8")
        self.assertEqual(cli.load_custom_stacks(), [])
        with self.assertRaises(ValueError):
            cli.save_custom_stack(self._stack())
        self.assertEqual(self.stacks_file.read_text(encoding="utf-8"), "{not json")

    def test_custom_stack_drives_all_config_builders(self) -> None:
        cli.save_custom_stack(self._stack())
        local = json.loads(cli.build_local_config(self.tmp, self.MODEL, stack="mine"))
        self.assertEqual(local["default_agent"], "Lead")
        self.assertEqual(local["agents"]["helper"], {"model": "local/qwen3.5-9b"})

        hybrid = json.loads(
            cli.build_api_config(self.tmp, self.MODEL, "m1", "https://example.com/v1", stack="mine")
        )
        self.assertEqual(hybrid["agents"]["Lead"], {"model": "local/qwen3.5-9b"})
        self.assertEqual(hybrid["agents"]["helper"], {"model": "cloud/m1"})
        self.assertEqual(hybrid["agents"]["Chief"], {"disabled": True})

        cloud = json.loads(cli.build_cloud_only_config(self.tmp, "m1", "https://example.com/v1", stack="mine"))
        self.assertEqual(cloud["agents"]["Lead"], {"model": "cloud/m1"})

        # Stock stacks disable user-created agents.
        team = json.loads(cli.build_local_config(self.tmp, self.MODEL, stack="team"))
        self.assertEqual(team["agents"]["Lead"], {"disabled": True})

        cli.agent_file_path("helper", self.workspace).unlink()
        local = json.loads(cli.build_local_config(self.tmp, self.MODEL, stack="mine"))
        self.assertNotIn("helper", local["agents"])
        cli.agent_file_path("lead", self.workspace).unlink()
        with self.assertRaises(cli.StackError):
            cli.build_local_config(self.tmp, self.MODEL, stack="mine")

    def test_cli_stack_flag_accepts_custom_id(self) -> None:
        cli.save_custom_stack(self._stack())
        with (
            mock.patch.object(cli, "ensure_ready_for_launch", return_value=True),
            mock.patch.object(cli, "init_target_dir_for_cli", return_value=self.tmp),
            mock.patch.object(cli, "launch_cloud_only", return_value=0) as launch,
            mock.patch.object(cli.hs, "configure_windows_console"),
            mock.patch.object(cli.hs, "ensure_windows_shortcuts_auto"),
        ):
            self.assertEqual(cli.main(["--stack", "mine", "cloud"]), 0)
            self.assertEqual(launch.call_args.kwargs["stack_override"], "mine")
            self.assertEqual(cli.main(["--stack", "nope", "cloud"]), 1)

    def test_agent_scaffold_is_deny_by_default_with_starter_skill(self) -> None:
        path = cli.create_agent(
            "checker", "Checker", "subagent", 'Checks "docs": fast', "doc-check", workspace=self.workspace
        )
        text = path.read_text(encoding="utf-8")
        _, lines, _, _, _ = cli.split_agent(text)
        rules = cli.read_rules(lines)["rules"]
        self.assertEqual(
            [(r["action"], r["resource"], r["effect"]) for r in rules],
            [
                ("*", "*", "deny"),
                *(
                    (tool, resource, effect)
                    for tool in ("read", "grep", "glob")
                    for resource, effect in (("*.env", "deny"), ("*.env.*", "deny"), ("*.env.example", "allow"))
                ),
                ("skill", "doc-check", "allow"),
            ],
        )
        self.assertTrue(cli.skill_file_path("doc-check", self.workspace).is_file())
        self.assertEqual(cli.lint_markdown(path, text, self.workspace), [])

        for args in (
            ("checker", "Other", "subagent", "dup id"),
            ("other", "checker", "subagent", "dup name"),
            ("plan", "plan", "subagent", "reserved"),
            ("../x", "X", "subagent", "traversal"),
            ("x", "X", "boss", "bad mode"),
        ):
            with self.assertRaises(ValueError):
                cli.create_agent(*args, workspace=self.workspace)
        with self.assertRaises(ValueError):
            cli.create_skill("doc-check", "again", workspace=self.workspace)

    def test_attach_skill_and_edit_markdown(self) -> None:
        agent = cli.agent_file_path("helper", self.workspace)
        body = cli.split_agent(agent.read_text(encoding="utf-8"))[3]
        skill = cli.create_skill("notes", "Use for notes", workspace=self.workspace)
        cli.attach_skill_to_agent(agent, "notes")
        cli.attach_skill_to_agent(agent, "notes")
        text = agent.read_text(encoding="utf-8")
        self.assertEqual(text.count('resource: "notes"'), 1)
        self.assertEqual(cli.split_agent(text)[3], body)

        cli.write_markdown(agent, text + "Extra line.\n", self.workspace)
        self.assertTrue(agent.read_text(encoding="utf-8").endswith("Extra line.\n"))
        cli.write_markdown(skill, "---\nname: notes\ndescription: d\n---\nNew\n", self.workspace)
        self.assertIn("New", skill.read_text(encoding="utf-8"))

        before = agent.read_text(encoding="utf-8")
        for bad in (
            "no frontmatter",
            before.replace("temperature: 0.4", "temperature: hot"),
            before.replace('name: "helper"', 'name: "Lead"'),
        ):
            with self.assertRaises(ValueError):
                cli.write_markdown(agent, bad, self.workspace)
        self.assertEqual(agent.read_text(encoding="utf-8"), before)
        with self.assertRaises(ValueError):
            cli.write_markdown(self.workspace / "README.md", "x", self.workspace)

        risky = before.replace("effect: deny", "effect: allow", 1)
        self.assertTrue(cli.lint_markdown(agent, risky, self.workspace))


if __name__ == "__main__":
    unittest.main()
