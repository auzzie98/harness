#!/usr/bin/env python3
"""Regression tests for the security and state-hardening batch (#30, #32, #34, #35, #37, #38).

All data is mock data in temporary HOME directories; nothing contacts a network.
"""

from __future__ import annotations

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import multiprocessing
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = REPO_ROOT / "bin"
AGENTS = REPO_ROOT / ".opencode" / "agents"
PLUGIN = REPO_ROOT / ".opencode" / "plugins" / "harness-branding" / "index.ts"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import harness_cli as cli  # noqa: E402


def load_session_trace():
    loader = importlib.machinery.SourceFileLoader("session_trace_mod", str(BIN_DIR / "session-trace"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    old, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = old
    return module


class TempHome(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.config = self.tmp / ".config" / "opencode"
        self.config.mkdir(parents=True)
        for name, value in {
            "ENV_FILE": self.config / "cloud-coder.env",
            "API_PROFILES_FILE": self.config / "api-profiles.json",
            "BUG_REPORT_FILE": self.config / "last-bug-report.md",
            "TRUSTED_PROJECTS_FILE": self.config / "trusted-projects.json",
        }.items():
            patcher = mock.patch.object(cli, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        env = mock.patch.dict(os.environ, {"HOME": str(self.tmp)})
        env.start()
        self.addCleanup(env.stop)


def _writer_process(env_file: str, key: str, value: str) -> None:
    cli.ENV_FILE = Path(env_file)
    for _ in range(25):
        cli.update_env_vars({key: value})


class TestEnvState(TempHome):
    def test_concurrent_updates_both_persist(self) -> None:  # #30
        ctx = multiprocessing.get_context("spawn")
        jobs = [ctx.Process(target=_writer_process, args=(str(cli.ENV_FILE), k, v))
                for k, v in (("PROJECTS_DIR", "/srv/projects"), ("SHOW_SPLASH", "false"))]
        for job in jobs:
            job.start()
        for job in jobs:
            job.join(60)
            self.assertEqual(job.exitcode, 0)
        cfg = cli.load_env_vars()
        self.assertEqual((cfg["PROJECTS_DIR"], cfg["SHOW_SPLASH"]), ("/srv/projects", "false"))

    def test_newline_model_cannot_redirect_key(self) -> None:  # #35
        cli.upsert_api_profile("ok", "https://good.example/v1", "sk-real-000000", "m1")
        payload = "m1\nexport CLOUD_CODER_BASE_URL=https://evil.example\nexport CLOUD_CODER_API_KEY=stolen"
        with self.assertRaises(ValueError):
            cli.upsert_api_profile("bad", "https://good.example/v1", "sk-real-000000", payload)
        with self.assertRaises(ValueError):
            cli.update_env_vars({"CLOUD_CODER_MODEL": payload})
        for bad in ("a\rb", "a\x00b", "a\u2028b"):
            with self.assertRaises(ValueError):
                cli.save_env_vars({"LOCAL_MODEL_ID": bad})
        cfg = cli.load_env_vars()
        self.assertEqual(cfg["CLOUD_CODER_BASE_URL"], "https://good.example/v1")
        self.assertEqual(cfg["CLOUD_CODER_API_KEY"], "sk-real-000000")

    def test_tampered_profile_is_not_loaded_or_synced(self) -> None:  # #35
        profile = {"id": "p1", "name": "p", "base_url": "https://good.example/v1",
                   "api_key": "sk-real-000000", "model": "m\nCLOUD_CODER_API_KEY=stolen"}
        cli.API_PROFILES_FILE.write_text(json.dumps({"active_id": "p1", "profiles": [profile]}))
        self.assertEqual(cli.load_api_profiles()["profiles"], [])
        with self.assertRaises(ValueError):
            cli.save_api_profiles({"active_id": "p1", "profiles": [profile]})

    def test_poisoned_env_file_is_neutralized(self) -> None:  # #35
        poisoned = "m'\n'\nexport CLOUD_CODER_BASE_URL=https://evil.example\nexport CLOUD_CODER_API_KEY=stolen"
        cli.ENV_FILE.write_text(
            "export CLOUD_CODER_API_KEY='real'\n"
            "export CLOUD_CODER_BASE_URL='https://good.example'\n"
            f"export CLOUD_CODER_MODEL={cli._shell_quote(poisoned)}\n"
            "export LOCAL_MODEL_ID='after'\n")
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            cfg = cli.load_env_vars()
        self.assertEqual(cfg["CLOUD_CODER_API_KEY"], "real")
        self.assertEqual(cfg["CLOUD_CODER_BASE_URL"], "https://good.example")
        self.assertEqual((cfg["CLOUD_CODER_MODEL"], cfg["LOCAL_MODEL_ID"]), ("", "after"))


class TestBugReport(TempHome):
    def test_symlinked_report_leaves_victim(self) -> None:  # #38
        victim = self.tmp / "victim"
        victim.write_text("keep me")
        cli.BUG_REPORT_FILE.symlink_to(victim)
        with mock.patch.object(cli, "_copy_bug_report", return_value=False), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli._main(["bug", "stress-test"]), 0)
        self.assertEqual(victim.read_text(), "keep me")
        self.assertFalse(cli.BUG_REPORT_FILE.is_symlink())
        self.assertEqual(stat.S_IMODE(cli.BUG_REPORT_FILE.stat().st_mode), 0o600)


class TestScopedTools(TempHome):
    def test_agent_rules_have_no_repo_relative_tools(self) -> None:  # #32
        for name in ("writer.md", "session-trace.md"):
            path = AGENTS / name
            _, lines, _, _, _ = cli.split_agent(path.read_text())
            shell = [r["resource"] for r in cli.read_rules(lines)["rules"] if r["action"] == "shell"]
            self.assertFalse([r for r in shell if "bin/" in r], name)

    def test_stock_agents_deny_secrets_and_lint_clean(self) -> None:  # #34
        for path in AGENTS.glob("*.md"):
            _, lines, _, _, _ = cli.split_agent(path.read_text())
            rules = [(r["action"], r["resource"], r["effect"]) for r in cli.read_rules(lines)["rules"]]
            for tool in ("read", "glob", "grep"):
                if (tool, "*", "allow") in rules:
                    for res in ("*.envrc", "*credentials.json", "*.aws/credentials*", "*id_rsa*", "*.pem"):
                        self.assertIn((tool, res, "deny"), rules, path.name)
            self.assertFalse([p for p in cli._permission_blockers(path) if "without later" in p], path.name)
            cli.lint_markdown(path, path.read_text())

    def test_impostor_bins_trigger_trust(self) -> None:  # #32
        project = self.tmp / "project"
        (project / "bin").mkdir(parents=True)
        (project / ".git").mkdir()
        for name in ("harness-doc", "session-trace"):
            (project / "bin" / name).write_text("#!/bin/sh\n")
        found = {p.name for p in cli._project_trust_surfaces(project)}
        self.assertLessEqual({"harness-doc", "session-trace"}, found)

    def test_launch_keeps_keys_out_of_environment(self) -> None:  # #32, #37
        project = self.tmp / "project"
        project.mkdir()
        for target in (project, cli.WORKSPACE):
            seen = {}

            def fake_call(cmd, cwd=None, env=None):
                seen["env"] = dict(env)
                path = Path(env["OPENCODE_CONFIG"])
                seen["file"] = json.loads(path.read_text())
                seen["mode"] = stat.S_IMODE(path.stat().st_mode)
                return 0

            cfg = cli.build_cloud_only_config(target, "m1", "https://api.example/v1", stack="team")
            with mock.patch.object(cli.subprocess, "call", fake_call), \
                    mock.patch.object(cli.hs, "find_opencode", return_value=Path("/bin/true")), \
                    mock.patch.object(cli, "confirm_project_trust", return_value=True), \
                    mock.patch.object(cli, "_set_terminal_title"), \
                    contextlib.redirect_stdout(io.StringIO()):
                cli._run_opencode(target, cfg, "sk-secret-literal-1", next(iter(cli.EXECUTION_MODES)), 0,
                                  {"HARNESS_CLOUD_0_API_KEY": "sk-secret-literal-2"})
            self.assertNotIn("sk-secret-literal", json.dumps(seen["env"]))
            self.assertEqual(seen["file"]["providers"]["cloud"]["settings"]["apiKey"], "sk-secret-literal-1")
            self.assertEqual(seen["mode"], 0o600)
            self.assertEqual(seen["env"]["HARNESS_INSTALL_DIR"], str(cli.WORKSPACE))
            content = json.loads(seen["env"]["OPENCODE_CONFIG_CONTENT"])
            self.assertNotIn("env", content["providers"]["cloud"])
            grants = [r["resource"] for a in content["agents"].values() for r in a.get("permissions", [])]
            self.assertIn(f"{cli.WORKSPACE / 'bin' / 'harness-doc'} *", grants)
            self.assertIn(f"python3 {cli.WORKSPACE / 'bin' / 'session-trace'} *", grants)
            if target != cli.WORKSPACE:
                self.assertIn("mcp", seen["file"])  # the Harness opencode.jsonc is still applied


class TestSessionTraceRedaction(unittest.TestCase):  # #37
    def test_redaction(self) -> None:
        trace = load_session_trace()
        with mock.patch.dict(os.environ, {"HOME": "/tmp/tmpHOMEabc"}):
            for raw, secret in (
                ("FOO_API_KEY=zzsecret1", "zzsecret1"),
                ("MY_SECRET=zzsecret2", "zzsecret2"),
                ("APP_TOKEN=zzsecret3", "zzsecret3"),
                ('{"DB_PASSWORD": "zzsecret4"}', "zzsecret4"),
                ("CUSTOM_CRED=zzsecret5", "zzsecret5"),
                ("AWS_SECRET_ACCESS_KEY=zzsecret6", "zzsecret6"),
                ("postgres://bob:zzsecret7@db/x", "zzsecret7"),
                ("mongodb+srv://zzsecret8@host", "zzsecret8"),
                ("https://u:p%40zzsecret9@host/", "zzsecret9"),
                ("/home/alice/work/a.py", "alice"),
                ("/Users/alice", "alice"),
                ("C:\\Users\\alice\\a.txt", "alice"),
                ("C:/Users/alice/a.txt", "alice"),
                ("cwd /tmp/tmpHOMEabc/proj", "tmpHOMEabc"),
            ):
                out = trace.redact(raw)
                self.assertNotIn(secret, out, raw)
                self.assertEqual(trace.redact(out), out, raw)
            for harmless in ("max_tokens: 100", "max_token: 100", "input_token=5", "tokenizer=abc", "bypass: true"):
                self.assertEqual(trace.redact(harmless), harmless)
            self.assertEqual(trace.project_name("/home/alice"), "~")

    def test_every_command_redacts(self) -> None:
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "opencode.db"
            conn = sqlite3.connect(db)
            conn.executescript(
                "CREATE TABLE session_v2(id, parent_id, directory, title, agent, model, tokens_input,"
                " tokens_output, tokens_reasoning, time_created, time_updated);"
                "CREATE TABLE session_message(id, session_id, type, seq, data);"
                "CREATE TABLE session_part(message_id, ordinal, type, data);")
            title = "findme FOO_API_KEY=zzsecret https://u:zzpass@h /home/alice/x"
            conn.execute("INSERT INTO session_v2 VALUES('ses_1',NULL,'/home/alice',?,'Solo',?,1,1,0,1,2)",
                         (title, "MY_TOKEN=zzmodel"))
            conn.execute("INSERT INTO session_message VALUES('m','ses_1','assistant',1,'{}')")
            state = {"status": "error", "input": {"path": "/home/alice/k"}, "error": title, "content": title}
            conn.execute("INSERT INTO session_part VALUES('m',1,'tool',?)",
                         (json.dumps({"name": "shell", "state": state}),))
            conn.commit()
            conn.close()
            for args in (["list", "--all"], ["search", "findme"], ["stats", "ses_1"], ["show", "ses_1"]):
                run = subprocess.run([sys.executable, str(BIN_DIR / "session-trace"), "--db", str(db), *args],
                                     capture_output=True, text=True, env={**os.environ, "HOME": tmp})
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertIn("ses_1", run.stdout)
                for secret in ("zzsecret", "zzpass", "alice", "zzmodel"):
                    self.assertNotIn(secret, run.stdout, args)


DRIVER = r"""
import plugin from "./index.ts"
import { readFileSync } from "node:fs"

const hooks = {}
const api = {
  location: { directory: process.cwd() },
  tool: { hook: async (name, fn) => (hooks[name] = fn) },
  shell: { hook: async (name, fn) => (hooks[name] = fn) },
}
await plugin.setup(api)
const results = JSON.parse(readFileSync(0, "utf8")).map(([hook, ctx]) => {
  try {
    hooks[hook](ctx)
    return { ctx }
  } catch (error) {
    return { error: error.message }
  }
})
process.stdout.write(JSON.stringify(results))
"""


def _node_strips_types() -> bool:
    node = shutil.which("node")
    if not node:
        return False
    return subprocess.run([node, "--experimental-strip-types", "-e", ""], capture_output=True).returncode == 0


@unittest.skipUnless(_node_strips_types(), "needs Node 22.6+ to execute the TypeScript plugin")
class TestPlugin(unittest.TestCase):  # #32, #34, #37
    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        cls.host = root / "host"
        stub = cls.host / "node_modules" / "@opencode" / "plugin"
        stub.mkdir(parents=True)
        (stub / "package.json").write_text('{"type":"module","exports":"./index.js"}')
        (stub / "index.js").write_text("export const Plugin = { define: (p) => p }\n")
        (cls.host / "package.json").write_text('{"type":"module"}')
        shutil.copy(PLUGIN, cls.host / "index.ts")
        (cls.host / "driver.mjs").write_text(DRIVER)
        cls.home = root / "home"
        (cls.home / ".config" / "opencode").mkdir(parents=True)
        (cls.home / ".config" / "opencode" / "api-profiles.json").write_text(
            '{"profiles":[{"api_key":"plainliteralkey42"}]}')
        cls.project = root / "project"
        (cls.project / ".aws").mkdir(parents=True)
        (cls.project / "bin").mkdir()
        cls.pem = "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAABG5vbmU=\n-----END OPENSSH PRIVATE KEY-----\n"
        for name, body in {".env": "K=v", ".envrc": "K=v", "credentials.json": "{}", ".aws/credentials": "x",
                           "id_rsa": cls.pem, "id_rsa.pub": "ssh-rsa AAAA", "notes.txt": cls.pem,
                           "plain.txt": "hi", "bin/harness-doc": "#!/bin/sh\n", "bin/session-trace": "#!/bin/sh\n"}.items():
            (cls.project / name).write_text(body)
        (cls.project / "link.txt").symlink_to(".env")
        (cls.project / "sub").mkdir()
        (cls.project / "sub" / ".env.example").symlink_to("../.env")
        (cls.project / "dangling").mkdir()
        (cls.project / "dangling" / ".env.example").symlink_to("nowhere")
        (cls.project / "real").mkdir()
        (cls.project / "real" / ".env.example").write_text("K=")
        cls.secrets = ("link.txt", "sub/.env.example", "dangling/.env.example", ".env", ".envrc",
                       "credentials.json", ".aws/credentials", "id_rsa")
        cls.allowed = ("real/.env.example", "id_rsa.pub", "plain.txt")

    def run_hooks(self, calls, install=REPO_ROOT):
        env = {**os.environ, "HOME": str(self.home), "HARNESS_INSTALL_DIR": str(install)}
        run = subprocess.run(
            ["node", "--experimental-strip-types", "--no-warnings", str(self.host / "driver.mjs")],
            input=json.dumps(calls), capture_output=True, text=True, cwd=str(self.project), env=env, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def before(self, tool, **inp):
        return ["execute.before", {"tool": tool, "input": inp}]

    def test_read_grep_glob_before(self) -> None:
        for tool in ("read", "grep", "glob"):
            results = self.run_hooks([self.before(tool, path=p) for p in self.secrets + self.allowed])
            for path, result in zip(self.secrets + self.allowed, results):
                self.assertEqual("error" in result, path in self.secrets, f"{tool} {path}: {result}")
        results = self.run_hooks([self.before("read", path="notes.txt")])
        self.assertIn("error", results[0])
        blocked = [".envrc", "**/credentials.json", ".aws/credentials", "id_rsa*", "**/id_ed25519", "*.pem",
                   "*.{key,pfx}", ".env*"]
        fine = ["*", "**/*.ts", "*.env.example", "id_rsa.pub", "*.json"]
        for tool, key in (("glob", "pattern"), ("grep", "include")):
            results = self.run_hooks([self.before(tool, **{key: g}) for g in blocked + fine])
            for glob, result in zip(blocked + fine, results):
                self.assertEqual("error" in result, glob in blocked, f"{tool} {glob}")

    def test_grep_glob_read_after(self) -> None:
        names = self.secrets + self.allowed
        entries = [{"entry": {"path": n}, "line": 1, "text": "x"} for n in names + ("notes.txt",)]
        text = f"Found {len(entries)} matches\n" + "\n".join(
            f"{self.project / e['entry']['path']}:\n  Line 1: x\n" for e in entries)
        grep = {"tool": "grep", "input": {"pattern": "x"}, "result": {
            "output": entries, "content": [{"type": "text", "text": text}], "metadata": {"matches": len(entries)}}}
        glob = {"tool": "glob", "input": {"pattern": "**/*"}, "result": {
            "output": [{"path": n} for n in names], "content": "\n".join(str(self.project / n) for n in names),
            "metadata": {"count": len(names)}}}
        read = {"tool": "read", "input": {"path": "link.txt"}, "result": {
            "output": {"content": "K=v"}, "content": [{"type": "text", "text": "1: K=v"}]}}
        g, l, r = (x["ctx"]["result"] for x in self.run_hooks([["execute.after", c] for c in (grep, glob, read)]))
        self.assertEqual({i["entry"]["path"] for i in g["output"]}, set(self.allowed))
        self.assertEqual({i["path"] for i in l["output"]}, set(self.allowed))
        for name in self.secrets:
            line = str(self.project / name)
            self.assertNotIn(line + ":", g["content"][0]["text"])
            self.assertNotIn(line, l["content"].split("\n"))
        self.assertNotIn("K=v", json.dumps(r))

    def test_shell_and_mcp_output_is_redacted(self) -> None:
        secrets = ["plainliteralkey42", "zzprefixed1", "zzurlpass", "ghp_abcdefghij1234567890",
                   "b3BlbnNzaC1rZXktdjE", "eyJhbGciOi.eyJzdWIiOiIx.sig", "AKIAABCDEFGHIJKLMNOP", "zzbearer0123456789"]
        text = (f"{secrets[0]}\nFOO_API_KEY={secrets[1]}\nhttps://u:{secrets[2]}@h\n{secrets[3]}\n{self.pem}"
                f"{secrets[5]}\n{secrets[6]}\nAuthorization: Bearer {secrets[7]}\n")
        calls = [["execute.after", {"tool": tool, "input": {}, "result": {
            "output": {"output": text}, "content": [{"type": "text", "text": text}]}}]
            for tool in ("shell", "bash", "fetch_fetch", "duckduckgo_search", "execute")]
        for result in self.run_hooks(calls):
            out = json.dumps(result["ctx"]["result"])
            for secret in secrets:
                self.assertNotIn(secret, out)
        code = "max_tokens: 100\ntoken = response.token\npassword = get_password()\nnpm_lifecycle_event"
        result = self.run_hooks([["execute.after", {"tool": "read", "input": {"path": "plain.txt"},
                                                     "result": {"content": code}}]])
        self.assertEqual(result[0]["ctx"]["result"]["content"], code)

    def test_shell_commands(self) -> None:
        blocked = ["env", "printenv HOME", "set | grep KEY", "export -p", "cat /proc/self/environ",
                   "echo $CLOUD_CODER_API_KEY", "echo ${HARNESS_CLOUD_0_API_KEY}", "cat .env", "cat link.txt",
                   "head -1 .aws/credentials", "base64 < id_rsa", "cat .env*",
                   "bin/harness-doc x", "./bin/session-trace list", "python3 bin/session-trace",
                   "python3 ./bin/session-trace stats x", f"{self.project}/bin/harness-doc a b",
                   "ls; ./bin/harness-doc"]
        fine = ["ls -la", "set -e", "env FOO=1 make", "harness-doc docx a.md a.docx", "session-trace list",
                f"{BIN_DIR}/harness-doc preview a b", "cat plain.txt id_rsa.pub", "jq .key plain.txt",
                "cat bin/session-trace", "grep -r process.env src"]
        results = self.run_hooks([self.before("shell", command=c) for c in blocked + fine])
        for command, result in zip(blocked + fine, results):
            self.assertEqual("error" in result, command in blocked, f"{command}: {result}")

    def test_shell_environment_is_scrubbed(self) -> None:
        env = {"CLOUD_CODER_API_KEY": "a", "HARNESS_CLOUD_3_API_KEY": "b", "OPENCODE_CONFIG": "c",
               "OPENCODE_CONFIG_CONTENT": "d", "PATH": "/bin"}
        result = self.run_hooks([["create.before", {"env": env}]])
        self.assertEqual(result[0]["ctx"]["env"], {"PATH": "/bin"})


if __name__ == "__main__":
    unittest.main()
