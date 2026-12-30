#!/usr/bin/env python3
"""Tests for OS-driven scheduled tasks (harness_schedule, harness-schedule, CLI runner).

All data lives in temporary directories and all OS scheduler calls are mocked;
nothing touches the real user crontab, systemd --user, or Windows Task Scheduler.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from xml.etree import ElementTree as ET

REPO_ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = REPO_ROOT / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import harness_cli as cli  # noqa: E402
import harness_schedule as hsched  # noqa: E402


class TempScheduleEnv(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.config = self.tmp / ".config" / "opencode"
        self.config.mkdir(parents=True)
        self.project = self.tmp / "My Project"
        self.project.mkdir()
        self.systemd_dir = self.tmp / ".config" / "systemd" / "user"

        for mod, attrs in (
            (hsched, {
                "CONFIG_DIR": self.config,
                "SCHEDULES_FILE": self.config / "schedules.json",
                "SCHEDULE_STATE_FILE": self.config / "schedule-state.json",
                "SCHEDULE_LOGS_DIR": self.config / "schedule-logs",
                "SCHEDULE_LOCKS_DIR": self.config / "schedule-locks",
                "ACTIVE_SESSIONS_DIR": self.config / "active-sessions",
            }),
            (cli, {
                "ENV_FILE": self.config / "cloud-coder.env",
                "API_PROFILES_FILE": self.config / "api-profiles.json",
                "TRUSTED_PROJECTS_FILE": self.config / "trusted-projects.json",
            }),
        ):
            for name, val in attrs.items():
                p = mock.patch.object(mod, name, val)
                p.start()
                self.addCleanup(p.stop)

        env_p = mock.patch.dict(os.environ, {
            "HOME": str(self.tmp),
            "XDG_CONFIG_HOME": str(self.tmp / ".config"),
            "HARNESS_SCHEDULER_BACKEND": "none",
        })
        env_p.start()
        self.addCleanup(env_p.stop)

    def _make_entry(self, **overrides) -> dict:
        entry = {
            "id": "morning-audit",
            "name": "Morning Audit",
            "enabled": True,
            "schedule": {"kind": "daily", "time": "08:30"},
            "project": str(self.project),
            "prompt": "Audit the repo and summarize issues.",
            "stack": "team",
            "mode": "cloud",
            "exec_mode": "focused",
            "timeout_minutes": 20,
            "max_steps": 30,
        }
        entry.update(overrides)
        return entry


class TestValidationAndCron(TempScheduleEnv):
    def test_valid_and_invalid_ids_and_control_chars(self) -> None:
        clean = hsched.validate_schedule(self._make_entry(prompt="Line 1\r\nLine 2\tindented"))
        self.assertEqual(clean["prompt"], "Line 1\nLine 2\tindented")
        self.assertEqual(clean["id"], "morning-audit")

        for bad_id in ("", "BadCaps", "-leading", "has space", "a;rm", "a" * 49):
            with self.assertRaises(ValueError, msg=bad_id):
                hsched.validate_schedule(self._make_entry(id=bad_id))

        for bad_name in ("", "line1\nline2", "a\x00b", "a\u2028b", "x" * 81):
            with self.assertRaises(ValueError, msg=bad_name):
                hsched.validate_schedule(self._make_entry(name=bad_name))

        with self.assertRaises(ValueError):
            hsched.validate_schedule(self._make_entry(prompt="hello\x00world"))

        with self.assertRaises(ValueError):
            hsched.validate_schedule(self._make_entry(prompt="   \n  "))

    def test_cron5_validator(self) -> None:
        self.assertEqual(hsched.parse_cron5("30 8 * * 1-5"), ("30", "8", "*", "*", "1-5"))
        self.assertEqual(hsched.parse_cron5("*/15 * * * mon,wed,fri"), ("*/15", "*", "*", "*", "mon,wed,fri"))
        self.assertEqual(hsched.parse_cron5("0 9 1-15/2 1,6 0"), ("0", "9", "1-15/2", "1,6", "0"))
        for bad in ("0 9 * *", "0 9 * * * *", "60 9 * * *", "0 24 * * *", "0 9 0 * *", "0 9 * 13 *", "0 9 * * 8", "0 9 * * *;id", "0 9\n* * *"):
            with self.assertRaises(ValueError, msg=bad):
                hsched.parse_cron5(bad)

    def test_slugify_and_describe(self) -> None:
        self.assertEqual(hsched.slugify_schedule_id("Morning Audit!"), "morning-audit")
        self.assertEqual(hsched.slugify_schedule_id("Morning Audit", {"morning-audit"}), "morning-audit-2")
        self.assertEqual(hsched.describe_schedule({"kind": "daily", "time": "08:30"}), "Daily at 08:30")
        self.assertEqual(hsched.describe_schedule({"kind": "weekly", "days": ["mon", "tue", "wed", "thu", "fri"], "time": "09:00"}), "Mon-Fri at 09:00")
        self.assertEqual(hsched.describe_schedule({"kind": "interval", "every_minutes": 30}), "Every 30 min")
        self.assertEqual(hsched.describe_schedule({"kind": "once", "date": "2026-12-31", "time": "14:00"}), "Once on 2026-12-31 at 14:00")
        self.assertEqual(hsched.describe_schedule({"kind": "cron", "cron": "0 9 * * 1-5"}), "Cron: 0 9 * * 1-5")


class TestCompilers(TempScheduleEnv):
    def test_systemd_compilers_and_quoting(self) -> None:
        cli_with_space = Path("/home/user/Agent Harness/harness/bin/harness_cli.py")
        sched = self._make_entry()
        svc = hsched.compile_systemd_service(sched, "/usr/bin/python3", cli_with_space)
        self.assertIn(hsched.SYSTEMD_MARKER, svc)
        self.assertIn('ExecStart="/usr/bin/python3" "/home/user/Agent Harness/harness/bin/harness_cli.py" "schedule" "run" "morning-audit"', svc)

        self.assertEqual(hsched.compile_systemd_timer_lines({"kind": "daily", "time": "08:30"}), ["OnCalendar=*-*-* 08:30:00"])
        self.assertEqual(hsched.compile_systemd_timer_lines({"kind": "weekly", "days": ["mon", "wed", "fri"], "time": "09:15"}), ["OnCalendar=Mon,Wed,Fri *-*-* 09:15:00"])
        self.assertEqual(hsched.compile_systemd_timer_lines({"kind": "once", "date": "2026-12-31", "time": "14:00"}), ["OnCalendar=2026-12-31 14:00:00"])
        self.assertEqual(hsched.compile_systemd_timer_lines({"kind": "interval", "every_minutes": 15}), ["OnCalendar=*-*-* *:0/15:00"])
        self.assertEqual(hsched.compile_systemd_timer_lines({"kind": "interval", "every_minutes": 120}), ["OnCalendar=*-*-* 0/2:00:00"])
        self.assertEqual(hsched.compile_systemd_timer_lines({"kind": "interval", "every_minutes": 45}), ["OnBootSec=1min", "OnUnitActiveSec=45m"])
        self.assertEqual(hsched.compile_systemd_timer_lines({"kind": "cron", "cron": "0 9 * * 1-5"}), ["OnCalendar=Mon..Fri *-*-* 9:0:00"])
        # Dual dom+dow must emit two OnCalendar lines to preserve cron OR semantics.
        dual = hsched.compile_systemd_timer_lines({"kind": "cron", "cron": "0 9 15 * 1"})
        self.assertEqual(len(dual), 2)
        self.assertIn("OnCalendar=*-*-15 9:0:00", dual)
        self.assertIn("OnCalendar=Mon *-*-* 9:0:00", dual)

    def test_crontab_compiler_and_block_merge(self) -> None:
        self.assertEqual(hsched.compile_cron5({"kind": "daily", "time": "08:30"}), "30 8 * * *")
        self.assertEqual(hsched.compile_cron5({"kind": "weekly", "days": ["mon", "fri"], "time": "09:05"}), "5 9 * * 1,5")
        self.assertEqual(hsched.compile_cron5({"kind": "once", "date": "2026-12-31", "time": "14:00"}), "0 14 31 12 *")
        self.assertEqual(hsched.compile_cron5({"kind": "interval", "every_minutes": 15}), "*/15 * * * *")
        self.assertEqual(hsched.compile_cron5({"kind": "interval", "every_minutes": 120}), "0 */2 * * *")
        with self.assertRaises(ValueError):
            hsched.compile_cron5({"kind": "interval", "every_minutes": 45})

        existing = "0 3 * * * /usr/local/bin/backup.sh\n# old note\n"
        with_block = hsched._update_crontab_block(existing, ["30 8 * * * echo hi"])
        self.assertIn("0 3 * * * /usr/local/bin/backup.sh", with_block)
        self.assertIn(hsched.CRON_BEGIN, with_block)
        self.assertIn("30 8 * * * echo hi", with_block)
        self.assertIn(hsched.CRON_END, with_block)
        cleared = hsched._update_crontab_block(with_block, [])
        self.assertIn("0 3 * * * /usr/local/bin/backup.sh", cleared)
        self.assertNotIn(hsched.CRON_BEGIN, cleared)

    def test_windows_task_xml_compiler(self) -> None:
        cli_win = Path(r"C:\Users\Alice\Agent Harness\harness\bin\harness_cli.py")
        for spec in (
            {"kind": "daily", "time": "08:30"},
            {"kind": "weekly", "days": ["mon", "wed"], "time": "09:00"},
            {"kind": "once", "date": "2026-12-31", "time": "14:00"},
            {"kind": "interval", "every_minutes": 45},
            {"kind": "cron", "cron": "0 9 * * 1-5"},
        ):
            with self.subTest(spec=spec):
                xml_text = hsched.compile_windows_task_xml(self._make_entry(schedule=spec), r"C:\Python312\python.exe", cli_win)
                self.assertTrue(xml_text.startswith('<?xml version="1.0" encoding="UTF-16"?>'))
                root = ET.fromstring(xml_text)
                ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
                args = root.findtext(".//t:Actions/t:Exec/t:Arguments", namespaces=ns)
                self.assertIn('"C:\\Users\\Alice\\Agent Harness\\harness\\bin\\harness_cli.py" schedule run morning-audit', args)
                self.assertEqual(root.findtext(".//t:Settings/t:MultipleInstancesPolicy", namespaces=ns), "IgnoreNew")

        with self.assertRaises(ValueError):
            hsched.compile_windows_task_xml(self._make_entry(schedule={"kind": "cron", "cron": "0 9 15 * 1"}), "python.exe", cli_win)


class TestSyncBackends(TempScheduleEnv):
    def test_systemd_sync_and_orphan_cleanup(self) -> None:
        self.systemd_dir.mkdir(parents=True)
        # Non-managed unit must never be removed.
        unmanaged = self.systemd_dir / "harness-schedule-custom.timer"
        unmanaged.write_text("[Unit]\nDescription=User owned\n")
        stale = self.systemd_dir / "harness-schedule-old-task.timer"
        stale.write_text(f"{hsched.SYSTEMD_MARKER}\n[Unit]\nDescription=Old\n")
        stale_svc = self.systemd_dir / "harness-schedule-old-task.service"
        stale_svc.write_text(f"{hsched.SYSTEMD_MARKER}\n[Unit]\nDescription=Old\n")

        calls: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            calls.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, "", "")

        sched = hsched.validate_schedule(self._make_entry())
        with mock.patch.object(hsched.subprocess, "run", side_effect=fake_run):
            res = hsched.sync_os_scheduler([sched], backend="systemd", harness_cli_path=Path("/opt/Agent Harness/harness_cli.py"), python_exe="/usr/bin/python3")

        self.assertEqual(res["backend"], "systemd")
        self.assertEqual(res["synced"], ["morning-audit"])
        self.assertEqual(res["removed"], ["old-task"])
        self.assertTrue((self.systemd_dir / "harness-schedule-morning-audit.timer").is_file())
        self.assertFalse(stale.exists())
        self.assertFalse(stale_svc.exists())
        self.assertTrue(unmanaged.exists())
        self.assertIn(["systemctl", "--user", "daemon-reload"], calls)
        self.assertIn(["systemctl", "--user", "enable", "--now", "harness-schedule-morning-audit.timer"], calls)
        self.assertIn(["systemctl", "--user", "disable", "--now", "harness-schedule-old-task.timer"], calls)

    def test_crontab_sync_preserves_user_lines(self) -> None:
        user_cron = "15 4 * * * /home/alice/backup.sh\n"
        captured_stdin: list[str] = []

        def fake_run(cmd, **kwargs):
            if cmd == ["crontab", "-l"]:
                return subprocess.CompletedProcess(cmd, 0, user_cron, "")
            if cmd == ["crontab", "-"]:
                captured_stdin.append(kwargs.get("input", ""))
                return subprocess.CompletedProcess(cmd, 0, "", "")
            raise AssertionError(f"Unexpected cmd: {cmd}")

        sched = hsched.validate_schedule(self._make_entry())
        with mock.patch.object(hsched.subprocess, "run", side_effect=fake_run):
            res = hsched.sync_os_scheduler([sched], backend="cron", harness_cli_path=Path("/opt/Agent Harness/harness_cli.py"), python_exe="/usr/bin/python3")

        self.assertEqual(res["synced"], ["morning-audit"])
        installed = captured_stdin[0]
        self.assertIn("/home/alice/backup.sh", installed)
        self.assertIn("'/opt/Agent Harness/harness_cli.py'", installed)
        self.assertIn(hsched.CRON_BEGIN, installed)
        self.assertIn(hsched.CRON_END, installed)

    def test_windows_sync_create_and_delete(self) -> None:
        calls: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            calls.append(list(cmd))
            if cmd[:2] == ["schtasks", "/Query"]:
                return subprocess.CompletedProcess(cmd, 0, '"\\Harness\\stale-one","Ready"\n"\\Other\\keep","Ready"\n', "")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        sched = hsched.validate_schedule(self._make_entry())
        with mock.patch.object(hsched.subprocess, "run", side_effect=fake_run):
            res = hsched.sync_os_scheduler([sched], backend="windows", harness_cli_path=Path(r"C:\Agent Harness\harness_cli.py"), python_exe=r"C:\Python\python.exe")

        self.assertEqual(res["synced"], ["morning-audit"])
        self.assertEqual(res["removed"], ["stale-one"])
        delete_cmds = [c for c in calls if "/Delete" in c]
        self.assertEqual(delete_cmds, [["schtasks", "/Delete", "/TN", "\\Harness\\stale-one", "/F"]])

    def test_master_pause_resume_preserves_saved_schedules_all_backends(self) -> None:
        s1 = hsched.upsert_schedule(self._make_entry(id="job-on", enabled=True))
        s2 = hsched.upsert_schedule(self._make_entry(id="job-off", enabled=False))
        self.assertTrue(hsched.is_scheduler_enabled())

        # Pausing persists across CRUD edits without touching individual enabled flags.
        self.assertFalse(hsched.set_scheduler_enabled(False))
        self.assertFalse(hsched.is_scheduler_enabled())
        hsched.upsert_schedule(self._make_entry(id="job-on", name="Job On Updated", enabled=True))
        self.assertFalse(hsched.is_scheduler_enabled())
        by_id = {s["id"]: s for s in hsched.load_schedules()}
        self.assertTrue(by_id["job-on"]["enabled"])
        self.assertFalse(by_id["job-off"]["enabled"])

        # systemd: pause removes managed timers; resume restores only individually-enabled ones.
        self.systemd_dir.mkdir(parents=True)
        for p_name in ("harness-schedule-job-on.timer", "harness-schedule-job-on.service"):
            (self.systemd_dir / p_name).write_text(f"{hsched.SYSTEMD_MARKER}\n[Unit]\nDescription=On\n")
        sys_calls: list[list[str]] = []
        with mock.patch.object(hsched.subprocess, "run", side_effect=lambda cmd, **kw: (sys_calls.append(list(cmd)), subprocess.CompletedProcess(cmd, 0, "", ""))[1]):
            paused_res = hsched.sync_os_scheduler(backend="systemd", harness_cli_path=Path("/opt/h/harness_cli.py"), python_exe="/usr/bin/python3")
            self.assertFalse(paused_res["scheduler_enabled"])
            self.assertEqual(paused_res["saved_enabled"], 1)
            self.assertEqual(paused_res["synced"], [])
            self.assertEqual(paused_res["removed"], ["job-on"])
            self.assertFalse((self.systemd_dir / "harness-schedule-job-on.timer").exists())

            hsched.set_scheduler_enabled(True)
            resumed_res = hsched.sync_os_scheduler(backend="systemd", harness_cli_path=Path("/opt/h/harness_cli.py"), python_exe="/usr/bin/python3")
            self.assertTrue(resumed_res["scheduler_enabled"])
            self.assertEqual(resumed_res["synced"], ["job-on"])
            self.assertTrue((self.systemd_dir / "harness-schedule-job-on.timer").exists())
            self.assertFalse((self.systemd_dir / "harness-schedule-job-off.timer").exists())

        # cron: pause clears managed block while preserving unrelated user cron lines.
        cron_inputs: list[str] = []
        existing_cron = f"0 3 * * * /bin/backup\n\n{hsched.CRON_BEGIN}\n30 8 * * * old\n{hsched.CRON_END}\n"
        def fake_cron(cmd, **kw):
            if cmd == ["crontab", "-l"]:
                return subprocess.CompletedProcess(cmd, 0, existing_cron, "")
            cron_inputs.append(kw.get("input", ""))
            return subprocess.CompletedProcess(cmd, 0, "", "")
        hsched.set_scheduler_enabled(False)
        with mock.patch.object(hsched.subprocess, "run", side_effect=fake_cron):
            cres = hsched.sync_os_scheduler(backend="cron", harness_cli_path=Path("/opt/h/harness_cli.py"), python_exe="/usr/bin/python3")
        self.assertEqual(cres["synced"], [])
        self.assertIn("/bin/backup", cron_inputs[0])
        self.assertNotIn(hsched.CRON_BEGIN, cron_inputs[0])

        # windows: pause deletes existing \Harness\ tasks without recreating them.
        win_calls: list[list[str]] = []
        def fake_win(cmd, **kw):
            win_calls.append(list(cmd))
            if cmd[:2] == ["schtasks", "/Query"]:
                return subprocess.CompletedProcess(cmd, 0, '"\\Harness\\job-on","Ready"\n', "")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        with mock.patch.object(hsched.subprocess, "run", side_effect=fake_win):
            wres = hsched.sync_os_scheduler(backend="windows", harness_cli_path=Path(r"C:\h\harness_cli.py"), python_exe="python.exe")
        self.assertEqual(wres["synced"], [])
        self.assertEqual(wres["removed"], ["job-on"])
        self.assertIn(["schtasks", "/Delete", "/TN", "\\Harness\\job-on", "/F"], win_calls)

        # CLI pause / list --json / resume round-trip.
        def run_cli(*args: str) -> tuple[int, str, str]:
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = hsched.run_schedule_cli(list(args), allow_run=False, default_project=str(self.project))
            return rc, out.getvalue(), err.getvalue()

        rc, out, _ = run_cli("pause")
        self.assertEqual(rc, 0)
        self.assertIn("PAUSED", out)
        rc, out, _ = run_cli("list", "--json")
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertFalse(data["scheduler_enabled"])
        self.assertEqual(len(data["schedules"]), 2)
        rc, out, _ = run_cli("resume")
        self.assertEqual(rc, 0)
        rc, out, _ = run_cli("list", "--json")
        self.assertTrue(json.loads(out)["scheduler_enabled"])


class TestScheduleCliAndRedaction(TempScheduleEnv):
    def test_cli_crud_logs_redaction_and_forbids_run(self) -> None:
        def run_cli(*args: str) -> tuple[int, str, str]:
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = hsched.run_schedule_cli(list(args), allow_run=False, default_project=str(self.project))
            return rc, out.getvalue(), err.getvalue()

        rc, out, err = run_cli("add", "--name", "Morning Audit", "--daily", "08:30", "--dir", str(self.project), "--prompt", "Check repo", "--mode", "cloud")
        self.assertEqual(rc, 0, err)
        self.assertEqual(stat.S_IMODE(hsched.SCHEDULES_FILE.stat().st_mode), 0o600)

        rc, out, _ = run_cli("list", "--json")
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertEqual(len(data["schedules"]), 1)
        self.assertEqual(data["schedules"][0]["id"], "morning-audit")

        rc, out, err = run_cli("edit", "morning-audit", "--daily", "09:15", "--prompt", "Updated prompt")
        self.assertEqual(rc, 0, err)
        rc, out, _ = run_cli("show", "morning-audit", "--json")
        self.assertEqual(json.loads(out)["schedule"]["schedule"]["time"], "09:15")

        rc, _, _ = run_cli("disable", "morning-audit")
        self.assertEqual(rc, 0)
        self.assertFalse(hsched.get_schedule("morning-audit")["enabled"])
        rc, _, _ = run_cli("enable", "morning-audit")
        self.assertEqual(rc, 0)
        self.assertTrue(hsched.get_schedule("morning-audit")["enabled"])

        # Log redaction
        (self.config / "api-profiles.json").write_text(json.dumps({"profiles": [{"id": "p1", "api_key": "mycustomsecret123"}]}))
        log_path = hsched.make_schedule_log_path("morning-audit")
        log_path.write_text("ok\nkey=mycustomsecret123\ntoken=sk-1234567890abcdef\nAPI_KEY=plainsecret\n")
        rc, out, _ = run_cli("logs", "morning-audit")
        self.assertEqual(rc, 0)
        for secret in ("mycustomsecret123", "sk-1234567890abcdef", "plainsecret"):
            self.assertNotIn(secret, out)

        # Agent wrapper forbids run
        rc, _, err = run_cli("run", "morning-audit")
        self.assertNotEqual(rc, 0)

        rc, _, err = run_cli("delete", "morning-audit", "--yes")
        self.assertEqual(rc, 0, err)
        self.assertEqual(hsched.load_schedules(), [])


class TestHeadlessAndRunner(TempScheduleEnv):
    def test_headless_run_opencode_unattended_and_timeout(self) -> None:
        cfg = cli.build_cloud_only_config(self.project, "m1", "https://api.example/v1", stack="team")
        log_path = hsched.make_schedule_log_path("morning-audit")
        captured: dict = {}

        class FakeProc:
            def __init__(self, cmd, cwd=None, env=None, **kwargs):
                captured["cmd"] = cmd
                captured["env"] = dict(env)
                captured["config"] = json.loads(env["OPENCODE_CONFIG_CONTENT"])
                instr_files = captured["config"].get("instructions", [])
                task_files = [Path(p) for p in instr_files if p.endswith("scheduled-task.md")]
                captured["task_mode"] = stat.S_IMODE(task_files[0].stat().st_mode)
                captured["task_text"] = task_files[0].read_text()
                self.stdout = io.StringIO("running...\nAPI_KEY=zzsecret99\ndone\n")
                self.pid = 4242

            def wait(self, timeout=None):
                return 0

            def poll(self):
                return 0

        with mock.patch.object(cli.subprocess, "Popen", FakeProc), \
                mock.patch.object(cli.hs, "find_opencode", return_value=Path("/usr/bin/opencode")), \
                mock.patch.object(cli, "confirm_project_trust", return_value=True), \
                mock.patch.object(cli, "_set_terminal_title"), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = cli._run_opencode(
                self.project,
                cfg,
                "sk-super-secret-value",
                "focused",
                0,
                prompt="Audit repo carefully",
                timeout_seconds=30,
                max_steps=12,
                log_file=log_path,
                unattended=True,
                schedule_meta={"id": "morning-audit", "name": "Morning Audit"},
            )
        self.assertEqual(rc, 0)
        self.assertEqual(captured["cmd"][:3], ["/usr/bin/opencode", "run", "--standalone"])
        self.assertNotIn("sk-super-secret-value", json.dumps(captured["env"]))
        self.assertEqual(captured["env"]["HARNESS_SCHEDULE_RUN_ID"], "morning-audit")
        self.assertEqual(captured["task_mode"], 0o600)
        self.assertIn("Audit repo carefully", captured["task_text"])
        for name, agent in captured["config"]["agents"].items():
            if not agent.get("disabled") and not agent.get("hidden"):
                self.assertEqual(agent["steps"], 12, name)
                self.assertIn({"action": "question", "resource": "*", "effect": "deny"}, agent["permissions"], name)
        log_text = log_path.read_text()
        self.assertNotIn("zzsecret99", log_text)
        self.assertIn("[REDACTED]", log_text)

        # Timeout test returns 124 and calls stop_process_tree
        import threading
        stopped: list = []

        class SlowProc:
            def __init__(self, *args, **kwargs):
                r, w = os.pipe()
                self._w = w
                self.stdout = os.fdopen(r, "r", encoding="utf-8", errors="replace")
                self.pid = 9999
                self._rc = None
                self._done = threading.Event()

            def wait(self, timeout=None):
                self._done.wait(timeout=timeout if timeout is not None else 5.0)
                return self._rc if self._rc is not None else 0

            def poll(self):
                return self._rc

        def fake_stop(proc):
            stopped.append(proc.pid)
            proc._rc = -9
            proc._done.set()
            with contextlib.suppress(OSError):
                os.close(proc._w)

        with mock.patch.object(cli.subprocess, "Popen", SlowProc), \
                mock.patch.object(cli.hw, "stop_process_tree", side_effect=fake_stop), \
                mock.patch.object(cli.hs, "find_opencode", return_value=Path("/usr/bin/opencode")), \
                mock.patch.object(cli, "confirm_project_trust", return_value=True), \
                mock.patch.object(cli, "_set_terminal_title"), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = cli._run_opencode(
                self.project,
                cfg,
                "sk-super-secret-value",
                "focused",
                0,
                prompt="Hang forever",
                timeout_seconds=1,
                max_steps=5,
                log_file=log_path,
                unattended=True,
                schedule_meta={"id": "slow-task", "name": "Slow"},
            )
        self.assertEqual(rc, 124)
        self.assertTrue(stopped)
        self.assertIn("TIMEOUT", log_path.read_text().upper())

    def test_untrusted_project_fails_unattended(self) -> None:
        (self.project / "AGENTS.md").write_text("# untrusted\n")
        self.assertFalse(cli.is_project_trusted(self.project))
        cfg = cli.build_cloud_only_config(self.project, "m1", "https://api.example/v1", stack="solo")
        with mock.patch.object(cli.hs, "find_opencode", return_value=Path("/usr/bin/opencode")), \
                mock.patch.object(cli.sys, "stdin", io.StringIO("")), \
                contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            rc = cli._run_opencode(self.project, cfg, "sk-x", "focused", 0, prompt="hi", unattended=True)
        self.assertEqual(rc, 1)

        ok, files = cli.trust_project_explicitly(self.project)
        self.assertTrue(ok)
        self.assertTrue(files)
        self.assertTrue(cli.is_project_trusted(self.project))

    def test_run_scheduled_task_lock_and_once_disable(self) -> None:
        hsched.upsert_schedule(self._make_entry(id="cloud-once", schedule={"kind": "once", "date": "2099-01-01", "time": "09:00"}, mode="cloud"))
        cli.upsert_api_profile("Demo", "https://api.example/v1", "sk-demo-key-123", "m1")

        # Overlapping lock skips cleanly without running OpenCode
        with hsched.acquire_named_lock("schedule-cloud-once", blocking=False) as locked:
            self.assertTrue(locked)
            with mock.patch.object(cli, "_run_opencode") as mock_run, contextlib.redirect_stdout(io.StringIO()):
                rc = cli.run_scheduled_task("cloud-once")
            self.assertEqual(rc, 0)
            mock_run.assert_not_called()

        # Future once date skips cleanly
        with mock.patch.object(cli, "_run_opencode") as mock_run, contextlib.redirect_stdout(io.StringIO()):
            rc = cli.run_scheduled_task("cloud-once")
        self.assertEqual(rc, 0)
        mock_run.assert_not_called()
        self.assertTrue(hsched.get_schedule("cloud-once")["enabled"])

        # Due once date runs in cloud mode without local server, then auto-disables
        from datetime import datetime
        today = datetime.now().strftime("%Y-%m-%d")
        hsched.upsert_schedule(self._make_entry(id="cloud-once", schedule={"kind": "once", "date": today, "time": "09:00"}, mode="cloud"))
        with mock.patch.object(cli, "_run_opencode", return_value=0) as mock_run, \
                mock.patch.object(cli, "ensure_local_server") as mock_srv, \
                mock.patch.object(cli.hs, "find_opencode", return_value=Path("/usr/bin/opencode")), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = cli.run_scheduled_task("cloud-once")
        self.assertEqual(rc, 0)
        mock_run.assert_called_once()
        mock_srv.assert_not_called()
        self.assertFalse(hsched.get_schedule("cloud-once")["enabled"])

    def test_run_scheduled_task_local_mismatch_fails_cleanly(self) -> None:
        hsched.upsert_schedule(self._make_entry(id="local-job", mode="local", local_model="qwen3-4b"))
        fake_model = {"id": "qwen3-4b", "label": "Qwen3 4B", "ctx_limit": 8192}
        with mock.patch.object(cli, "resolve_active_local_model", return_value=fake_model), \
                mock.patch.object(cli, "get_running_model_ids", return_value=["other-model"]), \
                mock.patch.object(cli, "cleanup_server") as mock_cleanup, \
                mock.patch.object(cli, "_run_opencode") as mock_run, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = cli.run_scheduled_task("local-job")
        self.assertEqual(rc, 1)
        mock_run.assert_not_called()
        # Server cleanup only stops our spawned proc, never kills an unrelated running server
        self.assertEqual(hsched.load_schedule_state()["local-job"]["status"], "error")
        mock_cleanup.assert_called()

    def test_active_session_lock_lifecycle_and_stale_cleanup(self) -> None:
        self.assertFalse(hsched.has_active_session())
        with hsched.register_active_session(self.project) as lock_path:
            self.assertTrue(lock_path.is_file())
            self.assertTrue(hsched.has_active_session())
        self.assertFalse(lock_path.exists())
        self.assertFalse(hsched.has_active_session())

        # Stale unlocked lock file is cleaned up and reported as inactive.
        hsched.ACTIVE_SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
        stale = hsched.ACTIVE_SESSIONS_DIR / "session-999999-deadbeef.lock"
        stale.write_text('{"pid": 999999}\n')
        self.assertFalse(hsched.has_active_session())
        self.assertFalse(stale.exists())

    def test_run_when_and_window_mode_validation_xml_and_cli(self) -> None:
        # Backwards-compatible defaults when omitted
        entry = self._make_entry()
        entry.pop("run_when", None)
        entry.pop("window_mode", None)
        clean = hsched.validate_schedule(entry)
        self.assertEqual(clean["run_when"], "background")
        self.assertEqual(clean["window_mode"], "hidden")

        with self.assertRaises(ValueError):
            hsched.validate_schedule(self._make_entry(run_when="sometimes"))
        with self.assertRaises(ValueError):
            hsched.validate_schedule(self._make_entry(window_mode="maximized"))

        # Windows XML <Hidden> reflects background window mode
        ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
        hidden_xml = hsched.compile_windows_task_xml(self._make_entry(run_when="background", window_mode="hidden"), "python.exe", Path("harness_cli.py"))
        self.assertEqual(ET.fromstring(hidden_xml).findtext(".//t:Settings/t:Hidden", namespaces=ns), "true")
        for wmode in ("minimized", "open"):
            vis_xml = hsched.compile_windows_task_xml(self._make_entry(run_when="background", window_mode=wmode), "python.exe", Path("harness_cli.py"))
            self.assertEqual(ET.fromstring(vis_xml).findtext(".//t:Settings/t:Hidden", namespaces=ns), "false")

        # CLI add/edit/show round-trip
        def run_cli(*args: str) -> tuple[int, str, str]:
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = hsched.run_schedule_cli(list(args), allow_run=False, default_project=str(self.project))
            return rc, out.getvalue(), err.getvalue()

        rc, _, err = run_cli(
            "add", "--name", "Session Job", "--daily", "10:00",
            "--dir", str(self.project), "--prompt", "Check status",
            "--run-when", "session_only", "--window", "minimized",
        )
        self.assertEqual(rc, 0, err)
        rc, out, _ = run_cli("show", "session-job")
        self.assertEqual(rc, 0)
        self.assertIn("Run when: session_only", out)

        rc, _, err = run_cli("edit", "session-job", "--run-when", "background", "--window", "open")
        self.assertEqual(rc, 0, err)
        rc, out, _ = run_cli("show", "session-job")
        self.assertIn("Run when: background", out)
        self.assertIn("Window:   open", out)

    def test_session_only_schedule_skip_active_and_force(self) -> None:
        from datetime import datetime
        today = datetime.now().strftime("%Y-%m-%d")
        cli.upsert_api_profile("Demo", "https://api.example/v1", "sk-demo-key-123", "m1")
        hsched.upsert_schedule(self._make_entry(
            id="sess-once",
            schedule={"kind": "once", "date": today, "time": "09:00"},
            mode="cloud",
            run_when="session_only",
        ))

        # No active session: skips cleanly, records skipped, does NOT disable due once job.
        with mock.patch.object(cli, "_run_opencode") as mock_run, \
                mock.patch.object(cli, "ensure_local_server") as mock_srv, \
                mock.patch.object(cli.hs, "find_opencode", return_value=Path("/usr/bin/opencode")), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = cli.run_scheduled_task("sess-once")
        self.assertEqual(rc, 0)
        mock_run.assert_not_called()
        mock_srv.assert_not_called()
        self.assertEqual(hsched.load_schedule_state()["sess-once"]["status"], "skipped")
        self.assertTrue(hsched.get_schedule("sess-once")["enabled"])

        # Force overrides session_only even without an active session.
        with mock.patch.object(cli, "_run_opencode", return_value=0) as mock_run, \
                mock.patch.object(cli.hs, "find_opencode", return_value=Path("/usr/bin/opencode")), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = cli.run_scheduled_task("sess-once", force=True)
        self.assertEqual(rc, 0)
        mock_run.assert_called_once()
        # Re-enable for the active-session test below.
        hsched.set_schedule_enabled("sess-once", True)

        # With an active Harness session registered: runs normally.
        with hsched.register_active_session(self.project):
            with mock.patch.object(cli, "_run_opencode", return_value=0) as mock_run, \
                    mock.patch.object(cli.hs, "find_opencode", return_value=Path("/usr/bin/opencode")), \
                    contextlib.redirect_stdout(io.StringIO()):
                rc = cli.run_scheduled_task("sess-once")
        self.assertEqual(rc, 0)
        mock_run.assert_called_once()

    def test_background_window_mode_handoff_and_fallback(self) -> None:
        cli.upsert_api_profile("Demo", "https://api.example/v1", "sk-demo-key-123", "m1")
        hsched.upsert_schedule(self._make_entry(
            id="win-job",
            mode="cloud",
            run_when="background",
            window_mode="minimized",
        ))
        non_tty = mock.Mock()
        non_tty.isatty.return_value = False
        non_tty.write = lambda *_a, **_kw: 0
        non_tty.flush = lambda: None

        # Non-TTY + in_window=False hands off to _spawn_scheduled_in_terminal.
        with mock.patch.object(cli.sys, "stdout", non_tty), \
                mock.patch.object(cli, "_spawn_scheduled_in_terminal", return_value=True) as mock_spawn, \
                mock.patch.object(cli, "_run_opencode") as mock_run:
            rc = cli.run_scheduled_task("win-job")
        self.assertEqual(rc, 0)
        mock_spawn.assert_called_once_with("win-job", "minimized", force=False)
        mock_run.assert_not_called()

        # If spawn fails (no display / terminal), falls back to headless run.
        with mock.patch.object(cli.sys, "stdout", non_tty), \
                mock.patch.object(cli, "_spawn_scheduled_in_terminal", return_value=False) as mock_spawn, \
                mock.patch.object(cli, "_run_opencode", return_value=0) as mock_run, \
                mock.patch.object(cli.hs, "find_opencode", return_value=Path("/usr/bin/opencode")):
            rc = cli.run_scheduled_task("win-job")
        self.assertEqual(rc, 0)
        mock_spawn.assert_called_once()
        mock_run.assert_called_once()

        # in_window=True executes directly without re-spawning.
        with mock.patch.object(cli.sys, "stdout", non_tty), \
                mock.patch.object(cli, "_spawn_scheduled_in_terminal") as mock_spawn, \
                mock.patch.object(cli, "_run_opencode", return_value=0) as mock_run, \
                mock.patch.object(cli.hs, "find_opencode", return_value=Path("/usr/bin/opencode")):
            rc = cli.run_scheduled_task("win-job", in_window=True)
        self.assertEqual(rc, 0)
        mock_spawn.assert_not_called()
        mock_run.assert_called_once()

    def test_interactive_run_opencode_registers_active_session(self) -> None:
        cfg = cli.build_cloud_only_config(self.project, "m1", "https://api.example/v1", stack="solo")
        seen_active: list[bool] = []

        def fake_call(cmd, cwd=None, env=None):
            seen_active.append(hsched.has_active_session())
            return 0

        with mock.patch.object(cli.subprocess, "call", side_effect=fake_call), \
                mock.patch.object(cli.hs, "find_opencode", return_value=Path("/bin/true")), \
                mock.patch.object(cli, "confirm_project_trust", return_value=True), \
                mock.patch.object(cli, "_set_terminal_title"), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = cli._run_opencode(self.project, cfg, "sk-x", "focused", 0)
        self.assertEqual(rc, 0)
        self.assertEqual(seen_active, [True])
        self.assertFalse(hsched.has_active_session())


class TestScheduleSecurityAndReliability(TempScheduleEnv):
    def test_agent_created_schedule_requires_owner_approval_and_edit_resets_it(self) -> None:
        def run_agent(*args: str) -> tuple[int, str, str]:
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = hsched.run_schedule_cli(
                    list(args), allow_run=False, agent_mode=True, default_project=str(self.project)
                )
            return rc, out.getvalue(), err.getvalue()

        def run_owner(*args: str) -> tuple[int, str, str]:
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = hsched.run_schedule_cli(
                    list(args), allow_run=True, agent_mode=False, default_project=str(self.project)
                )
            return rc, out.getvalue(), err.getvalue()

        with mock.patch.object(hsched, "sync_os_scheduler", return_value={"backend": "none", "scheduler_enabled": True, "saved_enabled": 0, "enabled": 0, "synced": [], "removed": [], "warnings": []}) as mock_sync:
            rc, out, err = run_agent(
                "add", "--id", "agent-job", "--name", "Agent Job", "--daily", "09:00",
                "--dir", str(self.project), "--prompt", "Check status",
            )
            self.assertEqual(rc, 0, err)
            self.assertIn("PENDING OWNER APPROVAL", out)
            mock_sync.assert_not_called()

        saved = hsched.get_schedule("agent-job")
        self.assertFalse(saved["approved"])
        self.assertFalse(saved["enabled"])
        self.assertEqual(saved["created_by"], "agent")

        # Agent cannot enable, resume, or approve
        rc, _, err = run_agent("enable", "agent-job")
        self.assertNotEqual(rc, 0)
        self.assertIn("pending owner approval", err.lower())
        rc, _, err = run_agent("resume")
        self.assertNotEqual(rc, 0)
        rc, _, _ = run_agent("approve", "agent-job", "--yes")
        self.assertNotEqual(rc, 0)

        # OS sync skips unapproved entries even if enabled=True were planted
        unit_dir = self.config / "systemd" / "user"
        with mock.patch.object(hsched, "_systemd_unit_dir", return_value=unit_dir), \
                mock.patch.object(hsched, "detect_scheduler_backend", return_value="systemd"), \
                mock.patch.object(hsched.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")):
            res = hsched.sync_os_scheduler(
                schedules=[{**saved, "enabled": True, "approved": False}],
                harness_cli_path=Path("/opt/h/harness_cli.py"),
                python_exe="/usr/bin/python3",
            )
            self.assertEqual(res["synced"], [])
            self.assertEqual(res["enabled"], 0)

        # Runtime refuses unapproved even with force=True
        with mock.patch.object(cli, "_run_opencode") as mock_run:
            rc = cli.run_scheduled_task("agent-job", force=True)
        self.assertEqual(rc, 1)
        mock_run.assert_not_called()

        # Owner approves -> enabled & runnable
        with mock.patch.object(hsched, "sync_os_scheduler", return_value={"backend": "none", "scheduler_enabled": True, "saved_enabled": 1, "enabled": 1, "synced": [], "removed": [], "warnings": []}):
            rc, out, err = run_owner("approve", "agent-job", "--yes")
        self.assertEqual(rc, 0, err)
        approved = hsched.get_schedule("agent-job")
        self.assertTrue(approved["approved"])
        self.assertTrue(approved["enabled"])

        # Agent edit resets approval and disables the schedule
        with mock.patch.object(hsched, "sync_os_scheduler", return_value={"backend": "none", "scheduler_enabled": True, "saved_enabled": 0, "enabled": 0, "synced": [], "removed": [], "warnings": []}):
            rc, out, err = run_agent("edit", "agent-job", "--prompt", "Modified prompt")
        self.assertEqual(rc, 0, err)
        re_edited = hsched.get_schedule("agent-job")
        self.assertFalse(re_edited["approved"])
        self.assertFalse(re_edited["enabled"])

    def test_runtime_enforces_pause_and_disable(self) -> None:
        hsched.upsert_schedule(self._make_entry(id="paused-job", enabled=True))
        hsched.set_scheduler_enabled(False)
        with mock.patch.object(cli, "_run_opencode") as mock_run:
            rc = cli.run_scheduled_task("paused-job")
        self.assertEqual(rc, 0)
        mock_run.assert_not_called()
        self.assertEqual(hsched.load_schedule_state()["paused-job"]["status"], "skipped")

        # Per-task disable enforced when master is active
        hsched.set_scheduler_enabled(True)
        hsched.set_schedule_enabled("paused-job", False)
        with mock.patch.object(cli, "_run_opencode") as mock_run:
            rc = cli.run_scheduled_task("paused-job")
        self.assertEqual(rc, 0)
        mock_run.assert_not_called()
        self.assertEqual(hsched.load_schedule_state()["paused-job"]["status"], "skipped")

        # Explicit --force overrides pause/disable on an approved task
        fake_prof = {"id": "p1", "name": "Test", "model": "m1", "base_url": "https://api.example/v1", "api_key": "sk-test"}
        with mock.patch.object(cli, "_run_opencode", return_value=0) as mock_run, \
                mock.patch.object(cli, "_resolve_scheduled_api_profile", return_value=fake_prof), \
                mock.patch.object(cli.hs, "find_opencode", return_value=Path("/usr/bin/opencode")):
            rc = cli.run_scheduled_task("paused-job", force=True)
        self.assertEqual(rc, 0)
        mock_run.assert_called_once()

    def test_corrupt_schedules_json_fails_closed(self) -> None:
        corrupt = "{ this is not valid json"
        hsched.SCHEDULES_FILE.write_text(corrupt, encoding="utf-8")
        for fn in (
            hsched.load_schedules,
            hsched.is_scheduler_enabled,
            lambda: hsched.set_scheduler_enabled(False),
            lambda: hsched.upsert_schedule(self._make_entry(id="new-job")),
            lambda: hsched.delete_schedule("new-job"),
            lambda: hsched.set_schedule_enabled("new-job", False),
            lambda: hsched.sync_os_scheduler(backend="none"),
        ):
            with self.assertRaises(hsched.CorruptSchedulesError):
                fn()
            self.assertEqual(hsched.SCHEDULES_FILE.read_text(encoding="utf-8"), corrupt)

    def test_sync_reconciles_stale_timers_on_failure_and_scrubs_env(self) -> None:
        unit_dir = self.config / "systemd" / "user"
        unit_dir.mkdir(parents=True, exist_ok=True)
        stale_timer = unit_dir / "harness-schedule-stale-job.timer"
        stale_svc = unit_dir / "harness-schedule-stale-job.service"
        stale_timer.write_text(f"{hsched.SYSTEMD_MARKER}\n[Timer]\n")
        stale_svc.write_text(f"{hsched.SYSTEMD_MARKER}\n[Service]\n")

        seen_envs: list[dict] = []

        def fake_systemctl(cmd, **kwargs):
            seen_envs.append(dict(kwargs.get("env") or {}))
            if "enable" in cmd and "bad-enable" in " ".join(cmd):
                return subprocess.CompletedProcess(cmd, 1, "", "unit error")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with mock.patch.dict(os.environ, {"FAKE_SUPER_SECRET_ENV": "must-not-leak"}, clear=False), \
                mock.patch.object(hsched, "_systemd_unit_dir", return_value=unit_dir), \
                mock.patch.object(hsched.subprocess, "run", side_effect=fake_systemctl):
            res = hsched.sync_os_scheduler(
                schedules=[self._make_entry(id="bad-enable", enabled=True)],
                backend="systemd",
                harness_cli_path=Path("/opt/h/harness_cli.py"),
                python_exe="/usr/bin/python3",
            )
        self.assertEqual(res["synced"], [])
        self.assertEqual(res["removed"], ["stale-job"])
        self.assertTrue(res["warnings"])
        self.assertFalse(stale_timer.exists())
        self.assertFalse((unit_dir / "harness-schedule-bad-enable.timer").exists())
        self.assertTrue(seen_envs)
        for env in seen_envs:
            self.assertNotIn("FAKE_SUPER_SECRET_ENV", env)

        # Cron: a single uncompilable interval still allows valid tasks & removes stale lines
        old_cron = (
            "0 1 * * * /usr/bin/echo user\n"
            f"{hsched.CRON_BEGIN}\n"
            "0 2 * * * /usr/bin/python3 /opt/h/harness_cli.py schedule run old-stale\n"
            f"{hsched.CRON_END}\n"
        )
        written: list[str] = []

        def fake_cron(cmd, **kwargs):
            seen_envs.append(dict(kwargs.get("env") or {}))
            if "-l" in cmd:
                return subprocess.CompletedProcess(cmd, 0, old_cron, "")
            written.append(kwargs.get("input", ""))
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with mock.patch.dict(os.environ, {"FAKE_SUPER_SECRET_ENV": "must-not-leak"}, clear=False), \
                mock.patch.object(hsched.subprocess, "run", side_effect=fake_cron):
            res = hsched.sync_os_scheduler(
                schedules=[
                    self._make_entry(id="odd-interval", schedule={"kind": "interval", "every_minutes": 7}),
                    self._make_entry(id="good-daily", schedule={"kind": "daily", "time": "08:00"}),
                ],
                backend="cron",
                harness_cli_path=Path("/opt/h/harness_cli.py"),
                python_exe="/usr/bin/python3",
            )
        self.assertEqual(res["synced"], ["good-daily"])
        self.assertTrue(res["warnings"])
        self.assertNotIn("old-stale", written[0])
        self.assertIn("good-daily", written[0])
        self.assertIn(">/dev/null 2>&1", written[0])
        self.assertNotIn("cron.log", written[0])

    def test_prompt_file_rejects_secrets_and_show_redacts(self) -> None:
        secret_file = self.project / "secret-prompt.txt"
        secret_file.write_text("Use api_key=supersecretvalue123", encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = hsched.run_schedule_cli(
                ["add", "--name", "Bad Prompt", "--daily", "09:00", "--dir", str(self.project), "--prompt-file", str(secret_file)],
                allow_run=False,
                agent_mode=True,
                default_project=str(self.project),
            )
        self.assertNotEqual(rc, 0)
        self.assertNotIn("supersecretvalue123", out.getvalue() + err.getvalue())

        env_file = self.project / ".env"
        env_file.write_text("PLAIN=hello", encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = hsched.run_schedule_cli(
                ["add", "--name", "Env Prompt", "--daily", "09:00", "--dir", str(self.project), "--prompt-file", str(env_file)],
                allow_run=False,
                agent_mode=True,
                default_project=str(self.project),
            )
        self.assertNotEqual(rc, 0)

        # Stored prompt with secret is redacted on show & list --json
        hsched.upsert_schedule(self._make_entry(id="stored-secret", prompt="Authorization: ApiKey xyz987654321"))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = hsched.run_schedule_cli(["show", "stored-secret"], allow_run=False)
        self.assertEqual(rc, 0)
        self.assertNotIn("xyz987654321", out.getvalue())

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = hsched.run_schedule_cli(["list", "--json"], allow_run=False)
        self.assertEqual(rc, 0)
        self.assertNotIn("xyz987654321", out.getvalue())


if __name__ == "__main__":
    unittest.main()
