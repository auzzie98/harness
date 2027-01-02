#!/usr/bin/env python3
"""Regression tests for the security and state-hardening batch (#30, #32, #34, #35, #37, #38, #40–42).

All data is mock data in temporary HOME directories; nothing contacts a network.
"""

from __future__ import annotations

import base64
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
import tarfile
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = REPO_ROOT / "bin"
AGENTS = REPO_ROOT / ".opencode" / "agents"
PLUGIN = REPO_ROOT / ".opencode" / "plugins" / "harness-branding" / "index.ts"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import harness_cli as cli  # noqa: E402
import harness_setup as hs  # noqa: E402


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
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(cli.BUG_REPORT_FILE.stat().st_mode), 0o600)


class TestScopedTools(TempHome):
    def test_agent_rules_have_no_repo_relative_tools(self) -> None:  # #32
        for name in ("writer.md", "session-trace.md", "chief-of-staff.md", "dual-chief.md", "solo.md"):
            path = AGENTS / name
            _, lines, _, _, _ = cli.split_agent(path.read_text())
            shell = [r["resource"] for r in cli.read_rules(lines)["rules"] if r["action"] == "shell"]
            self.assertFalse([r for r in shell if "bin/" in r], name)

    def test_stock_agents_deny_secrets_and_lint_clean(self) -> None:  # #34
        # plg-*.md are rendered from installed plugins and git-ignored.
        paths = [p for p in AGENTS.glob("*.md") if not p.name.startswith("plg-")]
        self.assertEqual(len(paths), 10)
        for path in paths:
            _, lines, _, _, _ = cli.split_agent(path.read_text())
            rules = [(r["action"], r["resource"], r["effect"]) for r in cli.read_rules(lines)["rules"]]
            for tool in ("read", "glob", "grep", "edit"):
                if any(t == tool and effect == "allow" for t, _, effect in rules):
                    for res in ("*.envrc", "*credentials.json", "*.aws/credentials*", "*id_rsa*", "*.pem",
                                "*credentials*.json", "*.aws/*", "*.aws/config*", "*.docker/config.json*",
                                "*.netrc", "*.npmrc", "*.pypirc", "*service-account*.json",
                                "*service_account*.json", "*.kube/config*", "*.kube/*config*", "*.config/gh/hosts.yml*",
                                "*.config/gh/hosts.yaml*", "*.git-credentials*", "*.gnupg/*", "*private-keys-v1.d/*",
                                "*terraform.tfstate*", "*.tfstate", "*.tfstate.*", "*secrets.yaml", "*secrets.yml",
                                "*secrets.json", "*secrets.toml", "*secret.yaml", "*secret.yml", "*secret.json",
                                "*token.txt", "*tokens.txt", "*api_key.txt", "*apikey.txt", "*api-key.txt",
                                "*wallet.dat", "*.wallet", "*.kdbx", "*.keystore", "credentials", "*/credentials",
                                "*firebase-adminsdk*.json", "*firebase_adminsdk*.json"):
                        self.assertIn((tool, res, "deny"), rules, path.name)
                    if (tool, "*", "allow") in rules:
                        for res in ("*id_*.pub", "*.env.example"):
                            self.assertIn((tool, res, "allow"), rules, path.name)
            self.assertFalse([p for p in cli._permission_blockers(path) if "without later" in p], path.name)
            cli.lint_markdown(path, path.read_text())

    def test_impostor_bins_trigger_trust(self) -> None:  # #32
        project = self.tmp / "project"
        (project / "bin").mkdir(parents=True)
        (project / ".git").mkdir()
        for name in ("harness-doc", "session-trace", "harness-schedule"):
            (project / "bin" / name).write_text("#!/bin/sh\n")
        found = {p.name for p in cli._project_trust_surfaces(project)}
        self.assertLessEqual({"harness-doc", "session-trace", "harness-schedule"}, found)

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
            if os.name != "nt":
                self.assertEqual(seen["mode"], 0o600)
            self.assertEqual(seen["env"]["HARNESS_INSTALL_DIR"], str(cli.WORKSPACE))
            content = json.loads(seen["env"]["OPENCODE_CONFIG_CONTENT"])
            self.assertNotIn("env", content["providers"]["cloud"])
            grants = [r["resource"] for a in content["agents"].values() for r in a.get("permissions", [])]
            self.assertIn(f"{cli.WORKSPACE / 'bin' / 'harness-doc'} *", grants)
            self.assertIn(f"python3 {cli.WORKSPACE / 'bin' / 'session-trace'} *", grants)
            self.assertIn(f"{cli.WORKSPACE / 'bin' / 'harness-schedule'} *", grants)
            self.assertIn(f"python3 {cli.WORKSPACE / 'bin' / 'harness-schedule'} *", grants)
            if target != cli.WORKSPACE:
                self.assertIn("mcp", seen["file"])  # the Harness opencode.jsonc is still applied


ENV_KEY = "az?>wxy+98/AK"
PROFILE_KEY = "plainliteralkey42"
HARMLESS = ["max_tokens: 4096", "pass: true", "Increase token limit for docs", "token usage 42",
            "id_rsa.pub", "docker run -p 1234", "git -u upstream", "--password --verbose"]


def redaction_cases():
    for field in ("client_assertion passphrase pass_phrase encryption_key encrypt_key signing_key sign_key "
                  "signing_secret session_cookie auth_cookie sshpass api_token private_token session_id csrf_token").split():
        yield f"{field}=zztop"
        yield json.dumps({field: "zztop"})
    yield from ["Cookie: a=abc; sess=zztop", "Set-Cookie: sess=zztop; Path=/; HttpOnly; Secure",
                '{"cookie": "sid=zztop"}', '{"set-cookie": "sid=zztop"}', "Authorization: ApiKey zztop",
                'Authorization: Digest username="somebody", response="zztop"', "Authorization: Custom zztop",
                "sshpass -p zztop", "sshpass -pzztop", 'sshpass -p "a zztop"', "sshpass -p 'a zztop'",
                "docker login -p zztop", "podman login -pzztop", "docker login --password=zztop"]
    for flag in ("-u", "--user", "-U", "--proxy-user", "-b", "--cookie", "--oauth2-bearer"):
        yield f'curl {flag} "user:a zztop"'
        if flag.startswith("--"):
            yield f"curl {flag}=user:zztop"
    for flag in "password passwd passphrase api-key token secret auth-token access-token client-secret".split():
        yield f"cmd --{flag} zztop"
        yield f"cmd --{flag}='a zztop'"


def transformed_keys():
    for key in (PROFILE_KEY, ENV_KEY):
        yield key
        yield " ".join(key)
        yield key[:3] + "\t\n" + key[3:]
        yield "".join(f"%{b:02X}" for b in key.encode())
        yield "".join(f"%{b:02x}" if i % 2 else chr(b) for i, b in enumerate(key.encode()))
        yield key[::-1]
        yield key.encode().hex().upper()
        for encode in (base64.b64encode, base64.urlsafe_b64encode):
            for suffix in ("", "\n", "\r\n"):
                encoded = encode((key + suffix).encode()).decode()
                yield encoded
                yield encoded.rstrip("=")
                yield "\n".join(encoded[i:i + 5] for i in range(0, len(encoded), 5))
            for prefix in ("a", "API_KEY=", "abc"):
                yield encode((prefix + key + ":extra").encode()).decode()


class TestSavedKeys(TempHome):
    def test_trace_transformed_keys(self):
        (self.config / "api-profiles.json").write_text(json.dumps({"profiles": [{"api_key": PROFILE_KEY}]}))
        (self.config / "cloud-coder.env").write_text(f"export CLOUD_CODER_API_KEY='{ENV_KEY}'\n")
        trace = load_session_trace()
        for form in transformed_keys():
            with self.subTest(form=form):
                self.assertIn("[REDACTED]", trace.redact(form))

    def test_trace_refuses_symlinks_and_placeholders(self):
        (self.tmp / "other").write_text("CLOUD_CODER_API_KEY=unsafekey")
        (self.config / "cloud-coder.env").symlink_to(self.tmp / "other")
        (self.config / "api-profiles.json").write_text('{"profiles":[{"api_key":"PASTE_YOUR_KEY_HERE"}]}')
        self.assertEqual(list(load_session_trace()._load_key_literals()), [])

    def test_trace_fields_headers_and_cli(self):
        trace = load_session_trace()
        for case in redaction_cases():
            with self.subTest(case=case):
                self.assertNotIn("zztop", trace.redact(case))
        for case in HARMLESS:
            self.assertEqual(trace.redact(case), case)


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
            for harmless in ("max_tokens: 100", "max_token: 100", "input_token=5", "tokenizer=abc", "bypass: true",
                             "max-token: 100", "context_token: 4096", "cache_token: 128", "cache-token: 128",
                             "pass: true", "pass: false", '"pass": "true"', "pass=None"):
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
api.location.directory = process.env.PROJECT_ROOT || process.cwd()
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
        (cls.home / ".config" / "opencode" / "cloud-coder.env").write_text(f"CLOUD_CODER_API_KEY={ENV_KEY}\n")
        cls.project = root / "project"
        (cls.project / ".aws").mkdir(parents=True)
        (cls.project / "bin").mkdir()
        cls.pem = "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAABG5vbmU=\n-----END OPENSSH PRIVATE KEY-----\n"
        for name, body in {".env": "K=v", ".envrc": "K=v", "credentials.json": "{}", ".aws/credentials": "x",
                           "id_rsa": cls.pem, "id_rsa.pub": "ssh-rsa AAAA", "notes.txt": cls.pem,
                           "plain.txt": "hi", "bin/harness-doc": "#!/bin/sh\n", "bin/session-trace": "#!/bin/sh\n"}.items():
            (cls.project / name).write_text(body)
        (cls.project / "hardlink.txt").hardlink_to(cls.project / ".env")
        (cls.project / "credentials.ts").write_text("export {}")
        (cls.project / "src").mkdir()
        (cls.project / "src/main.py").write_text("print(42)")
        (cls.project / "link.txt").symlink_to(".env")
        (cls.project / "sub").mkdir()
        (cls.project / "sub" / ".env.example").symlink_to("../.env")
        (cls.project / "dangling").mkdir()
        (cls.project / "dangling" / ".env.example").symlink_to("nowhere")
        (cls.project / "real").mkdir()
        (cls.project / "real" / ".env.example").write_text("K=")
        (cls.project / "realdir").mkdir()
        (cls.project / "realdir" / ".env").write_text("K=v")
        (cls.project / "realdir" / "secret_link").symlink_to(".env")
        cls.alternate = (
            ".kube/config", ".kube/myconfig2", ".config/gh/hosts.yml", "gh/hosts.yaml", ".git-credentials",
            ".git-credentials.old", ".gnupg/private-keys-v1.d/key", ".gnupg/key", "private-keys-v1.d/x",
            "terraform.tfstate", "prod.tfstate.backup", "prod.tfstate", "secrets.yaml", "secrets.yml",
            "secrets.json", "secrets.toml", "secret.txt", "secret.json", "secret.yaml", "dev.secrets.toml",
            "token.txt", "tokens.txt", "api_key.txt", "api-key.txt", "apikey.txt", "auth_token.txt",
            "access_token.txt", "password.txt", "passwords.txt", "wallet.dat", "db.wallet", "db.keystore",
            "db.kdbx", "etc/credentials", "credentials.ini", "credentials.cfg", "credentials.yaml",
            "credentials.yml", "credentials.toml", "credentials.txt", "app-firebase-adminsdk-prod.json",
            "abc_firebase_adminsdk.json")
        for name in cls.alternate:
            path = cls.project / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text("opaque")
        cls.secrets = cls.alternate + ("hardlink.txt", "link.txt", "sub/.env.example", "dangling/.env.example", ".env", ".envrc",
                       "credentials.json", ".aws/credentials", "id_rsa")
        cls.allowed = ("credentials.ts", "real/.env.example", "id_rsa.pub", "plain.txt")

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

    def assert_shell(self, blocked, fine=()):
        results = self.run_hooks([self.before("shell", command=c) for c in (*blocked, *fine)])
        for command, result in zip((*blocked, *fine), results):
            with self.subTest(command=command):
                self.assertEqual("error" in result, command in blocked, result)

    def test_aliases_and_alternate_names(self):
        for name, source, body in (("home-link", ".ssh/id_rsa", "opaque"), ("env-link", "a", "DB_HOST=foo"),
                                   ("secret-link", "b", 'passphrase="abc"'), ("key-link", "c", self.pem),
                                   ("clean-link", "d", "plain text")):
            path = self.home / source
            path.parent.mkdir(exist_ok=True)
            path.write_text(body)
            (self.project / name).hardlink_to(path)
        blocked = [*self.alternate, "hardlink.txt", "home-link", "env-link", "secret-link", "key-link",
                   "*.tfstate", "*firebase-adminsdk*.json", "credentials"]
        fine = ["clean-link", "credentials.ts", "credentials.py", "*.yaml", "*.json", "*.txt", "*",
                "**/*.ts", "package.json", "config.yaml"]
        for tool, key in (("glob", "pattern"), ("grep", "include")):
            results = self.run_hooks([self.before(tool, **{key: g}) for g in blocked + fine])
            for name, result in zip(blocked + fine, results):
                self.assertEqual("error" in result, name in blocked, (tool, name, result))
        self.assert_shell([f"cat {name}" for name in blocked] + ["cat .kube", "cat .gnupg", "env cat credentials"],
                          ["cat credentials.ts", "cat clean-link", 'git commit -m "fix credentials"'])

    def test_recursive_sweeps(self):
        with tempfile.TemporaryDirectory(dir=self.project) as tmp:
            target = Path(tmp)
            (target / ".env").write_text("K=x")
            (target / "omit").write_text(".env*\n")
            self.assert_shell([
                "grep -r .", "grep -rni pattern .", "egrep -R pattern ..", "fgrep -d recurse pattern .",
                "grep --directories=recurse pattern .", "rg --hidden pattern", "ag -u pattern .", "rg -. x ~",
                "grep -rn pattern realdir/", "grep -R x /", "rg foo $HOME", "env FOO=x sudo nice timeout 5 grep -r x .",
                "cd src && cp -r .. out", "pushd src; popd; rsync -az . out", "tar -czf out.tar.gz .",
                "tar cf out .", "tar cvf out .", "tar cJf out .", "tar --create --file out --directory src ..",
                "tar -cf out -C src ..", "zip -r out .", "7za a out .", "7zz u out ~", "7z a out .",
                "cp -r . out", "cp -a -t out src .", "cp -R --target-directory=out .", "rsync -avz . out",
                "tar --exclude=.env* -cf out .", "grep -r --exclude=.env* x .", "rsync -a --exclude=.env* . out",
            ], ["grep -rn pattern src/", "cp -r src/ out/", "cp -r src .", "cd src && rg pattern .",
                "tar -cf out -C src .", "rsync -a src/ out/", "env -C src grep -r x .",
                f"bash -c 'tar --exclude=.env* -cf out {tmp}'", f"tar --exclude=.env* -czf out {tmp}", f"grep -r --exclude '.env*' x {tmp}",
                f"rsync -av --exclude-from={tmp}/omit {tmp} out", f"rg -g '!.env*' x {tmp}",
                f"cd {tmp} && zip -r out . -x '.env*'", f"7z a out {tmp} '-xr!.env*'"])

            (target / "token.txt").write_text("opaque")
            self.assert_shell(
                [f"tar --exclude=.env* -cf out {tmp}", f"grep -r --exclude=.env* x {tmp}"],
                [f"tar --exclude=.env* --exclude=token.txt -cf out {tmp}",
                 f"cd {tmp} && zip -r out . -x '.env*' token.txt",
                 f"rg --glob '!.env*' --glob '!token.txt' x {tmp}"])

    def test_plugin_extended_redaction(self):
        headers = {"cookie": "sid=zztop", "Set-Cookie": "sid=zztop", "Authorization": "Custom zztop",
                   "signing_key": "zztop", "max_tokens": 4096}
        result = self.run_hooks([["execute.after", {"tool": "fetch", "result": {"output": headers}}]])[0]
        out = result["ctx"]["result"]["output"]
        self.assertNotIn("zztop", json.dumps(out))
        self.assertEqual(out["max_tokens"], 4096)
        cases = [*redaction_cases(), *transformed_keys(), *HARMLESS]
        results = self.run_hooks([["execute.after", {"tool": "shell", "result": {"content": case}}]
                                  for case in cases])
        for case, result in zip(cases, results):
            with self.subTest(case=case):
                out = result["ctx"]["result"]["content"]
                if case in HARMLESS:
                    self.assertEqual(out, case)
                else:
                    self.assertNotIn("zztop", out)
                    self.assertIn("[REDACTED]", out)

    def test_shell_tracks_cd(self) -> None:  # #34
        self.assert_shell(
            ["cd .aws && cat credentials", "cd sub && cat .env.example", "cd realdir && cat secret_link",
             "cd realdir; cat secret_link", "(cd realdir && cat secret_link)", "pushd realdir\ncat secret_link",
             "builtin cd realdir && cat secret_link", "cd 'realdir' && cat secret_link",
             "cd real\\dir && cat secret_link", "cd sub && cd ../realdir && cat secret_link",
             "cd realdir && cd - && cd - && cat secret_link", "cd ~/.aws && cat credentials",
             "cd .aws", 'cd "$D" && cat .env', "env -C realdir cat x; cd realdir && head secret_link"],
            ["cd real && cat .env.example", "(cd realdir) && ls", "cd src/aws.example.com && ls",
             "cd nowhere && ls", "echo aws; ls my.aws.notes"])

    def test_glob_classes_braces_and_escapes(self) -> None:  # #34
        many = "{" + ",".join(f"a{i}" for i in range(33)) + ",.env}"
        blocked = [".[e]nv", ".en[v]", "[.]env", ".env[r]c", "id_rs[a]", "*.pe[m]", "credentials[.]json", many,
                   "**/.en[a-z]", ".[ef]nv", "*.e?v", ".aws/*", "**/.docker/con*.json"]
        fine = ["*", "**/*.ts", "*.json", "*.[ch]", "[a-z]*", "**/config.json", "*/config", "*.{js,ts}",
                "*.env.example", "id_rsa.pub", "[Mm]akefile"]
        for tool, key in (("glob", "pattern"), ("grep", "include")):
            results = self.run_hooks([self.before(tool, **{key: g}) for g in blocked + fine])
            for glob, result in zip(blocked + fine, results):
                with self.subTest(tool=tool, glob=glob):
                    self.assertEqual("error" in result, glob in blocked, result)
        self.assert_shell(
            ["cat .e\\nv", "cat .en[v]", 'cat ".e\\nv"', "cat .[e]nv", "grep -r '' .aws", "tar cf - .aws",
             "tar cf - .aws/", "tar czf x.tgz .docker", "cat .docker/config.json", "cat .e{n,}v",
             "cat *.e?v", "ssh host 'cat .env'", "python3 -c \"open('.env').read()\""],
            ["ls .docker", "echo aws-cli", "cat plain.tx[t]", "grep -E '[0-9]+' plain.txt", "[ -f plain.txt ]",
             "ls *.json", "curl -d '{\"a\":1,\"b\":2}' http://localhost"])

    def test_tool_path_guard_wrappers(self) -> None:  # #32
        self.assert_shell(
            ["PATH=./bin harness-doc x", "PATH=./bin:$PATH session-trace list", "env PATH=./bin harness-doc x",
             "export PATH=./bin:$PATH; harness-doc x", "env -u FOO ./bin/harness-doc x",
             "env -C /tmp ./bin/harness-doc x", "exec -a fake ./bin/harness-doc x",
             "python3 -W ignore ./bin/session-trace list", "python3 -X dev ./bin/session-trace list",
             "bash -o errexit ./bin/harness-doc x", "timeout 5 ./bin/harness-doc x",
             "timeout -k 1 -s KILL 5 ./bin/harness-doc x", "nice ./bin/harness-doc x", "nice -n 5 bin/harness-doc",
             "stdbuf -o0 ./bin/harness-doc x", "stdbuf -o L ./bin/harness-doc x", "setsid ./bin/harness-doc x",
             "nohup ./bin/harness-doc x", "time ./bin/harness-doc x", "command ./bin/harness-doc x",
             "xargs ./bin/harness-doc", "xargs -n 1 -I {} ./bin/harness-doc {}", "eval bin/harness-doc",
             "sh -c 'bin/h\\arness-doc x'", "bash -lc 'cd /tmp; true' && bash -c './bin/harness-doc'",
             "./bin/h\\arness-doc x", "echo \"$(./bin/harness-doc)\"", "find . -exec ./bin/harness-doc {} \\;",
             "python3 -c \"import subprocess; subprocess.run(['bin/session-trace'])\"",
             "cd bin && ./harness-doc x", "cd bin; bash harness-doc; ./session-trace", 'cd "$D" && ./harness-doc'],
            ["timeout 5 harness-doc preview a b", "env -u FOO session-trace list", "PATH=./bin make",
             f"cd /tmp && {BIN_DIR}/harness-doc preview a b", f"nice -n 5 {BIN_DIR}/session-trace list",
             "cd bin && cat session-trace", "python3 -c 'print(1)'", "xargs -n 1 echo"])

    def test_shell_lexer_cannot_be_desynchronized(self) -> None:  # #32, #34
        self.assert_shell(
            ["# don't\n./bin/harness-doc x", "echo don't\n./bin/harness-doc x",
             "cat <<EOF\ndon't\nEOF\n./bin/harness-doc x", "bash <<'EOF'\n./bin/harness-doc\nEOF",
             "bash -eo pipefail ./bin/harness-doc", "cat $'.env'", "cd realdir 2>/dev/null && cat secret_link"],
            ["# cd .aws isn't run\nls", "cat <<EOF\nit's fine\nEOF\nls", "ls s*", "python3 -Wdeprecation -V"])

    def test_wrapper_chdir_rechecks_words(self) -> None:  # #34
        self.assert_shell(
            ["env -C realdir cat secret_link", "env -C sub cat .env.example", "env --chdir=realdir cat secret_link",
             "env -Crealdir cat secret_link", "env -iC realdir cat secret_link",
             "bash <<'EOF'\nenv -C realdir cat secret_link\nEOF", "sudo -D realdir cat secret_link",
             "sudo --chdir=realdir cat secret_link", "sudo -u root -D realdir cat secret_link",
             "env -C realdir bash -c 'cat secret_link'", "env -C .aws tar cf - ."],
            ["env -C real cat .env.example", "sudo -u root cat plain.txt", "sudo -D real ls"])

    def test_ansi_c_quoting_is_decoded(self) -> None:  # #32, #34
        self.assert_shell(
            [r"cat $'\x2eenv'", r"cat $'.\145nv'", r"cat $'\u002eenv'", r"cat $'\U0000002eenv'",
             r"cat $'.env\0ignored'", r'cat $".env"', r'$"./bin/harness-doc" x',
             r"$'\x2e/bin/harness-doc' x", r"./bin/$'h\x61rness-doc' x"],
            [r"printf $'a\tb\n'", r"echo $'it\'s fine'", r"grep $'\cI' plain.txt"])

    def test_quotes_inside_substitutions(self) -> None:  # #32, #34
        self.assert_shell(
            ["echo \"$(echo ')'; cd realdir; cat secret_link)\"", "echo \"$(echo ')'; ./bin/harness-doc)\"",
             "echo \"$(echo ')'; PATH=./bin harness-doc)\"", 'echo "$(echo ")"; ./bin/harness-doc)"',
             "echo \"$(echo '\"'; ./bin/harness-doc)\"", "echo \"$(echo \\); ./bin/harness-doc)\"",
             "echo \"$(echo $(echo ')') `echo ')'`; ./bin/harness-doc)\"",
             "echo \"$(cat <<EOF\ndon't)\nEOF\n)\"; cd realdir; cat secret_link; echo 'x'"],
            ["echo \"$(echo ')')\"", "git commit -m \"$(cat <<'EOF'\ndon't stop :)\nEOF\n)\""])

    def test_shell_value_options_before_inline_code(self) -> None:  # #32, #34
        self.assert_shell(
            ["bash --rcfile /dev/null -c 'cd realdir && cat secret_link'",
             "bash --rcfile /dev/null -c './bin/harness-doc'", "bash --init-file /dev/null -c './bin/harness-doc'",
             "bash --rcfile=/dev/null -c './bin/harness-doc'", "bash -O extglob -c './bin/harness-doc'",
             "bash +O extglob -c './bin/harness-doc'", "bash -oerrexit -c './bin/harness-doc'"],
            ["bash --rcfile /dev/null -c 'ls'"])

    def test_directory_stack(self) -> None:  # #34
        self.assert_shell(
            ["pushd sub && pushd ../realdir && pushd .. && popd && popd && cat .env.example",
             "pushd realdir && pushd .. && popd && cat secret_link",
             "pushd realdir && pushd .. && pushd +1 && cat secret_link",
             "pushd realdir && pushd && pushd && cat secret_link"],
            ["pushd realdir && popd && cat real/.env.example", "pushd real && (popd) && cat .env.example"])

    def test_python_runner_modules(self) -> None:  # #32
        self.assert_shell(
            [f"python3 {flags} ./bin/session-trace" for flags in (
                "-m runpy", "-m pdb", "-m trace --trace", "-m cProfile -o out", "-m profile", "-mpdb", "-Im runpy")]
            + ["./bin/harness-schedule list", "PATH=./bin harness-schedule list",
               "python3 -c \"import os; os.system('./bin/harness-schedule')\""],
            [f"python3 -m pdb '{BIN_DIR}/session-trace'", "python3 -m unittest discover -s tests",
             "harness-schedule list --json"])

    def test_lowercase_and_short_secret_values_are_redacted(self) -> None:  # #37
        cases = ["api_key=onlylowercaseval", "db_password=onlylowercasepw", "service_token=onlylowercasetok",
                 "FOO_API_KEY=z1", "client_secret: abcdefgh",
                 "password=supersecretpassword", 'password="qz"', "pwd=hunterx"]
        results = self.run_hooks([["execute.after", {"tool": "mcp__github__get_file", "input": {},
                                                     "result": {"content": c}}] for c in cases])
        for case, result in zip(cases, results):
            with self.subTest(case=case):
                self.assertIn("[REDACTED]", result["ctx"]["result"]["content"])
        code = ("client(api_key=api_key)\npassword: str\naccess_token: string;\nPWD=/home/x\nmax-token: 100\n"
                "context_token: 4096\npassword = self.password\npassword = get_password()\napi_key: Optional[str]\n"
                'password = ""')
        result = self.run_hooks([["execute.after", {"tool": "read", "input": {}, "result": {"content": code}}]])
        self.assertEqual(result[0]["ctx"]["result"]["content"], code)

    def test_private_key_past_first_mebibyte(self) -> None:  # #34
        mib = 1024 * 1024
        for name, offset in (("straddle.log", mib - 20), ("late.log", 3 * mib)):
            (self.project / name).write_text("x" * (offset - 1) + "\n" + self.pem)
        (self.project / "big.log").write_text("x" * (3 * mib))
        results = self.run_hooks([self.before("read", path=n) for n in ("straddle.log", "late.log", "big.log")])
        self.assertEqual(["error" in r for r in results], [True, True, False])

    def test_shell_environment_is_scrubbed(self) -> None:
        env = {"CLOUD_CODER_API_KEY": "a", "HARNESS_CLOUD_3_API_KEY": "b", "OPENCODE_CONFIG": "c",
               "OPENCODE_CONFIG_CONTENT": "d", "PATH": "/bin"}
        result = self.run_hooks([["create.before", {"env": env}]])
        self.assertEqual(result[0]["ctx"]["env"], {"PATH": "/bin"})


@unittest.skipUnless(_node_strips_types(), "needs Node 22.6+ to execute the TypeScript plugin")
class PluginCase(unittest.TestCase):
    """A fresh project, outside directory and HOME per test."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.host, self.home, self.project, self.outside = (
            root / n for n in ("host", "home", "project", "outside"))
        stub = self.host / "node_modules" / "@opencode" / "plugin"
        stub.mkdir(parents=True)
        (stub / "package.json").write_text('{"type":"module","exports":"./index.js"}')
        (stub / "index.js").write_text("export const Plugin = { define: (p) => p }\n")
        (self.host / "package.json").write_text('{"type":"module"}')
        shutil.copy(PLUGIN, self.host / "index.ts")
        (self.host / "driver.mjs").write_text(DRIVER)
        for directory in (self.home, self.project, self.outside):
            directory.mkdir()
        self.install = root / "harness"
        (self.install / "brain").mkdir(parents=True)

    def put(self, name: str, body: str = "plain text", base: Path | None = None) -> Path:
        path = (base or self.project) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
        return path

    def run_hooks(self, calls):
        env = {**os.environ, "HOME": str(self.home), "HARNESS_INSTALL_DIR": str(self.install),
               "PROJECT_ROOT": str(self.project)}
        run = subprocess.run(
            ["node", "--experimental-strip-types", "--no-warnings", str(self.host / "driver.mjs")],
            input=json.dumps(calls), capture_output=True, text=True, cwd=str(self.project), env=env, timeout=120)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def assert_calls(self, tool, blocked=(), fine=(), agent="developer"):
        inputs = [*blocked, *fine]
        calls = [["execute.before", {"tool": tool, "agent": agent,
                                     "input": {"command": i} if isinstance(i, str) else i}] for i in inputs]
        for index, (given, result) in enumerate(zip(inputs, self.run_hooks(calls))):
            with self.subTest(agent=agent, tool=tool, input=given):
                self.assertEqual("error" in result, index < len(blocked), result)

    def shell(self, blocked=(), fine=(), agent="developer"):
        self.assert_calls("shell", blocked, fine, agent)

    def after(self, result, tool="shell", **inp):
        return self.run_hooks([["execute.after", {"tool": tool, "input": inp, "result": result}]])[0]["ctx"]["result"]


class TestShellLeaks(PluginCase):  # #44
    def test_globs_expand_against_real_files(self) -> None:
        for name in (".env", ".envrc", "credentials.json", ".editorconfig", ".eslintrc", "package.json",
                     "notes.txt", "a.txt", "src/b.ts", "conf/app.json", "conf/credentials.json"):
            self.put(name)
        self.shell(
            ["cat .e*", "cat .*rc", "cat *.json", "cat *", "head -n1 .[e]n?", "cat conf/*.json", "cat c*/*", "cat */*.json",
             "cat **/*.json", "cat {conf,src}/*", "cat < cred*", "cd conf && cat *.json", "cd src && cat ../*.json",
             "for f in *.json; do cat $f; done", "f='*.json'; cat $f", "bash -c 'cat *.json'", "echo $(cat *.json)",
             "ls *.json | xargs cat", "cat $(ls *.json)", "shopt -s dotglob; cat *", "python3 dump.py *.json",
             "tar -cf - conf/*.json"],
            ["cat *.txt", "cat src/*.ts", "cat src/*", "ls *.json", "ls -la .*", "rm -f *.json", "echo *",
             "find . -name '*.json'", "git add *.json", "[[ a == *.json ]] && ls",
             "case x in *.json) echo y;; *) echo n;; esac", "curl 'http://localhost/?q=*'", "grep -E 'a.*b' a.txt"])

    def test_everyday_commands_stay_allowed(self) -> None:
        self.put(".env", "K=v")
        for name in ("credentials.json", "a.txt", "src/main.py"):
            self.put(name, "{}")
        bullets = "* one\n* see *.json\n"
        self.shell(
            ["bash <<'EOF'\ncat .e*\nEOF", "cat <<EOF\n$(cat .e*)\nEOF", "find . | xargs cat"],
            [f"cat <<'EOF' > notes.md\n{bullets}EOF", f"cat <<EOF > notes.md\n{bullets}EOF",
             f"git commit -m \"$(cat <<'EOF'\n{bullets}EOF\n)\"", "python3 - <<'EOF'\nx = 2 * 3\nEOF",
             "find . | xargs ls", "find . -type f | xargs wc -l", "npm test 2>&1 | tail -20",
             "for f in src/*.py; do echo $f; done", "diff <(sort a.txt) <(sort src/main.py)",
             "x=$(git rev-parse --show-toplevel); cat \"$x/a.txt\""])

    def test_symlinked_and_quoted_glob_matches(self) -> None:
        self.put(".env")
        (self.project / "innocent.log").symlink_to(".env")
        self.put("sp ace/.env")
        self.shell(["cat *.log", "cat inno*", 'cat "sp ace"/.e*'], ["ls *.log"])

    def test_huge_glob_is_refused(self) -> None:
        for directory in range(60):
            for name in range(100):
                self.put(f"big/{directory}/{name}")
        self.shell(["cat big/*/* big/*/* big/*/* big/*/* big/*/* big/*/* big/*/* big/*/* big/*/*"], ["cat big/1/*"])

    def test_constructed_file_names(self) -> None:
        self.put("a.txt")
        self.shell(
            ["cat ${x:-.env}", "cat ${x-.env}", "cat ${x:=.env}", 'cat "${x:-.env}"', "cat ${x:-$(printf .env)}",
             r"cat $(printf '\x2eenv')", r"cat $(printf '\56env')", "cat $(printf '%s%s' .e nv)", "cat $(echo .e)nv",
             "cat .$(echo env)", "cat `printf '.%s' env`", r"cat $(echo -e '\x2eenv')", "cat .e${empty}nv",
             'cat ".e$(:)nv"', "a=.e; b=nv; cat $a$b", "f=$(printf '\\x2eenv'); cat \"$f\"", "f=.e; f+=nv; cat $f",
             "export f=.env; cat $f", "printf -v f '\\x2eenv'; cat $f", r"eval $(printf 'cat \x2eenv')",
             r"""bash -c "cat $(printf '\x2eenv')" """, "for f in .env; do cat $f; done", r"cat < $(printf '\x2eenv')",
             r"printf '\x2eenv' | xargs cat", "echo .env | xargs -I{} cat {}",
             "echo LmVudg== | base64 -d | xargs cat", "cat $(echo LmVudg== | base64 -d)", "cat $(echo vne. | rev)",
             "x=abc; cat ${x/abc/.env}", "cat $(printf 'cred%sjson' entials.)"],
            ["cat ${x:-a.txt}", "cat $(echo a).txt", "cat $(printf '%s' a.txt)", "cat $(pwd)/a.txt",
             "f=a.txt; cat $f", 'echo "$(date)"', "cat $(git ls-files | head -1)", "echo abc | rev",
             "printf 'a.txt' | xargs cat", 'jq ".$field.key" a.txt', 'for s in dev prod; do cat "config/$s.yaml"; done',
             "echo $((1+2))", "cd $(pwd) && cat a.txt"])

    def test_archive_and_database_dumps(self) -> None:
        self.put("a.zip")
        self.put("plain.db", "SQLite format 3\x00CREATE TABLE items(id, name)")
        self.put("app.db", "SQLite format 3\x00CREATE TABLE users(id, password_hash)")
        self.put("Cookies")
        self.shell(
            ["unzip -p a.zip", "unzip -qp a.zip", "unzip -c a.zip", "unzip -p a.zip '*'", "unzip -p a.zip .env",
             "unzip -p a.zip dir/id_rsa", "tar -xOf a.tar", "tar xOf a.tar", "tar -x -O -f a.tar",
             "tar --to-stdout -xf a.tar", "tar -xf a.tar --to-command=cat", "tar -xOf a.tar .env",
             "tar -xOf a.tar --wildcards 'x*'", "7z x -so a.7z", "sqlite3 app.db 'select * from users'",
             "sqlite3 app.db", "sqlite3 app.db < q.sql", "sqlite3 plain.db .dump",
             "sqlite3 plain.db 'select password from x'", "sqlite3 Cookies 'select 1'",
             "sqlite3 plain.db '.shell cat x'", "echo a.zip | xargs unzip -p"],
            ["unzip -l a.zip", "unzip a.zip -d out", "unzip -p a.zip word/document.xml", "tar -xf a.tar",
             "tar -tf a.tar", "tar -xOf a.tar README.md", "sqlite3 plain.db 'select * from items'",
             "sqlite3 app.db 'select count(1) from users'", "sqlite3 plain.db .tables"])

    def git(self, *args: str) -> None:
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                       cwd=self.project, check=True, capture_output=True,
                       env={**os.environ, "HOME": str(self.home)})

    def test_git_dumps_with_a_committed_secret(self) -> None:
        self.git("init", "-q")
        self.put(".env", "TOKEN=deleted-secret-123")
        self.put("main.py", "print(1)")
        self.git("add", "-f", ".")
        self.git("commit", "-qm", "one")
        self.git("rm", "-q", ".env")
        self.git("commit", "-qm", "two")
        self.put("main.py", "print(2)")
        self.shell(
            ["git log -p", "git log --patch", "git log -u -1", "git --no-pager log -p --all", "git log -p -- .env",
             "git log -p -- .", "git log -G TOKEN -p", "git show HEAD", "git show", "git diff HEAD~1",
             "git diff HEAD~1 HEAD", "git show HEAD:.env", "git show HEAD~1:./.env", "git show :0:.env",
             "git -C . show HEAD~1:.env", "git cat-file --batch-all-objects --batch", "git cat-file --batch",
             "git cat-file -p HEAD~1:.env", "git cat-file -p 1234abcd", "git cat-file blob 1234abcd",
             "git grep . HEAD~1", "git fast-export --all", "git diff -- .env"],
            ["git status", "git log --oneline", "git log --oneline -5 --stat", "git diff", "git diff --cached",
             "git diff -- main.py", "git log -p -- main.py", "git show HEAD~1:main.py", "git show --stat HEAD",
             "git cat-file -p HEAD:main.py", "git cat-file -t HEAD", "git cat-file --batch-check",
             "git grep print", "git branch -a"])

    def test_git_is_unrestricted_without_secrets(self) -> None:
        self.git("init", "-q")
        self.put("main.py", "print(1)")
        self.git("add", ".")
        self.git("commit", "-qm", "one")
        self.shell(fine=["git log -p", "git show", "git show HEAD", "git diff HEAD", "git grep print"])

    def test_git_diff_before_the_first_commit(self) -> None:
        self.git("init", "-q")
        self.put("main.py", "print(1)")
        self.git("add", ".")
        self.shell(fine=["git diff", "git diff --cached"])

    def test_tracked_secret_blocks_working_diff(self) -> None:
        self.git("init", "-q")
        self.put(".env", "A=1")
        self.git("add", "-f", ".env")
        self.git("commit", "-qm", "one")
        self.put(".env", "A=22222")
        self.shell(["git diff", "git diff HEAD", "git stash show -p", "git grep A"], ["git diff --stat"])

    def test_find_exec_reader(self) -> None:
        self.put(".env")
        self.put("src/a.py")
        self.shell(["find . -type f -exec cat {} +", "find . -name '.e*' -exec cat {} ;",
                    "find . -type f | xargs cat"],
                   ["find . -name '*.py' -exec cat {} +", "find . -type f"])

    def test_shell_output_drops_stored_secret_values(self) -> None:
        self.put(".env", "DB_HOST=db.internal.example\nSECRET_THING=hunter2hunter\nOPAQUE=Zx81Qq99aaLL\n"
                         "DATABASE_URL=postgres://u:pw99word@h/db\nNODE_ENV=development\n")
        self.put("conf/credentials.json", '{"private_token_value": "tok-abcdef-123456", "name": "demo"}')
        self.put(".pgpass", "host:5432:db:user:pgsecretvalue\n")
        leaked = ["hunter2hunter", "Zx81Qq99aaLL", "pw99word", "tok-abcdef-123456", "pgsecretvalue"]
        text = " | ".join(leaked) + " development demo"
        for tool in ("shell", "bash", "execute"):
            out = json.dumps(self.after({"output": {"output": text}, "content": [{"type": "text", "text": text}],
                                         "title": text, "extra": {"deep": [text]}}, tool=tool))
            for secret in leaked:
                self.assertNotIn(secret, out, tool)
            self.assertIn("development demo", out)
        self.put(".env", "AWS_REGION=us-east-1\nAUTH_PROVIDER=github\nAPP=my-app-v2\n")
        self.put("conf/credentials.json", '{"auth_uri": "https://accounts.example/o/auth"}')
        settings = "us-east-1 github my-app-v2 https://accounts.example/o/auth"
        self.assertEqual(self.after({"content": settings})["content"], settings)


class TestWriteTargets(PluginCase):  # #45
    SCOPED = ("writer", "chief-of-staff", "dual-chief", "session-trace", "researcher", "reviewer", "prompter",
              "my-custom-agent", "")

    def setUp(self) -> None:
        super().setUp()
        self.victim = self.put("victim.md", "keep", self.outside)
        self.put(".env", "K=v")
        self.put("notes.md")
        (self.project / "leak.md").symlink_to(self.victim)
        (self.project / "outdir").symlink_to(self.outside, target_is_directory=True)
        (self.project / "envlink.md").symlink_to(".env")
        (self.project / "dangling.md").symlink_to(self.outside / "new.md")
        (self.project / "sub").mkdir()

    def test_redirections_for_scoped_agents(self) -> None:
        v = self.victim
        outside = [f"ls > {v}", f"ls >> {v}", f"ls >| {v}", f"ls <> {v}", f"ls &> {v}", f"ls &>> {v}",
                   f"ls 1> {v}", f"ls 2> {v}", f"ls 2>> {v}", f"ls >& {v}", f"> {v}", f"ls | tee {v}",
                   f"ls | tee -a notes.md {v}", "ls > ../outside/victim.md", "ls > leak.md", "ls > outdir/x",
                   "ls > outdir/../victim.md", "ls > dangling.md", "cd .. && ls > x", "ls > ~/.bashrc",
                   'ls > "$TARGET"', 'cd "$D" && ls > x', f"f={v}; ls > $f", "(ls) > leak.md",
                   "bash -c 'ls > leak.md'", "echo $(ls > leak.md)"]
        secret = ["ls > .env", "ls >> envlink.md", "ls | tee envlink.md", "ls > .e*", "ls > new.key",
                  "ls > credentials.json.", "cd sub && ls > ../.env"]
        fine = ["ls > out.txt", "ls >> sub/out.txt", "ls 2>&1", "ls >&2", "ls > /dev/null", "ls 2>/dev/null",
                "ls &> /dev/null", "ls | tee sub/log.txt", "cd sub && ls > ../out.txt", "cat < notes.md"]
        for agent in self.SCOPED:
            self.shell(outside + secret, fine, agent)
        for agent in ("developer", "worker", "solo"):
            self.shell(secret + ["ls > leak.md", "ls > outdir/x", "ls > dangling.md", "ls | tee leak.md"],
                       fine + [f"ls > {self.outside}/log.txt", 'ls > "$TARGET"'], agent)

    def test_workdir_does_not_move_the_project_root(self) -> None:
        for agent, blocked in (("writer", True), ("developer", False)):
            call = {"command": "ls > x.txt", "workdir": str(self.outside)}
            self.assert_calls("shell", [call] if blocked else [], [] if blocked else [call], agent)

    def patches(self, path: str):
        return [
            {"patchText": f"*** Begin Patch\n*** Add File: {path}\n+x\n*** End Patch"},
            {"patchText": f"*** Begin Patch\n*** Update File: {path}\n@@\n-a\n+b\n*** End Patch"},
            {"patchText": f"*** Begin Patch\n*** Delete File: {path}\n*** End Patch"},
            {"patchText": f"*** Begin Patch\n*** Update File: notes.md\n*** Move to: {path}\n*** End Patch"},
            {"patchText": f"--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-a\n+b\n"},
        ]

    def test_edit_write_patch_escapes(self) -> None:
        escapes = ["leak.md", "outdir/victim.md", "outdir/new/deep.md", "outdir/../victim.md", "dangling.md"]
        secrets = [".env", "envlink.md", str(self.project / "envlink.md"), "sub/../.env", "new/.env.local",
                   ".env::$DATA"]
        fine = ["notes.md", "sub/new/file.md", str(self.project / "new.md"), ".env.example"]
        for agent in ("writer", "chief-of-staff", "dual-chief", "session-trace", "developer", "worker", "solo"):
            for tool in ("edit", "write"):
                self.assert_calls(tool, [{"path": p} for p in escapes + secrets], [{"path": p} for p in fine], agent)
            self.assert_calls("write", [{"filePath": "leak.md"}], [], agent)
            for tool in ("patch", "apply_patch"):
                self.assert_calls(tool, [c for p in escapes + secrets for c in self.patches(p)],
                                  [c for p in fine for c in self.patches(p)], agent)
        self.assert_calls("patch", [{"patchText": "garbage"}, {}], [], "developer")

    def test_outside_paths_and_brain_exception(self) -> None:
        brain = str(self.install / "brain" / "note.md")
        self.assert_calls("write", [{"path": str(self.victim)}, {"path": brain}], [], "writer")
        self.assert_calls("write", [{"path": str(self.victim)}], [{"path": brain}], "session-trace")
        self.shell([f"ls > {self.victim}"], [f"ls > {brain}"], "session-trace")
        # Full agents may name an outside file openly; OpenCode's own permissions decide that.
        self.assert_calls("write", [], [{"path": str(self.victim)}], "developer")

    def test_harness_doc_write_targets(self) -> None:
        outside = [
            "harness-doc docx notes.md ../outside/out.docx",
            f"harness-doc pdf notes.md {self.outside}/out.pdf",
            "harness-doc preview notes.pdf ../outside/page",
            f"harness-doc reference {self.outside}/ref.docx",
            f"harness-doc -- reference {self.outside}/ref.docx",
            "harness-doc docx notes.md outdir/out.docx",
            "harness-doc docx notes.md leak.md",
            "harness-doc docx notes.md dangling.md",
            'harness-doc docx notes.md "$OUT"',
            "harness-doc $ARGS",
            "cd .. && harness-doc docx notes.md out.docx",
            "env harness-doc docx notes.md ../outside/out.docx",
        ]
        secrets = [
            "harness-doc docx notes.md .env",
            "harness-doc docx notes.md envlink.md",
            "harness-doc reference .env",
        ]
        fine = [
            "harness-doc docx notes.md out.docx",
            "harness-doc pdf notes.md sub/out.pdf",
            "harness-doc preview notes.pdf sub/page",
            "harness-doc reference sub/ref.docx",
            "harness-doc --help",
        ]
        for agent in self.SCOPED:
            self.shell(outside + secrets, fine, agent)
        for agent in ("developer", "worker", "solo"):
            self.shell(
                secrets + [
                    "harness-doc docx notes.md outdir/out.docx",
                    "harness-doc docx notes.md leak.md",
                    "harness-doc docx notes.md dangling.md",
                ],
                fine + [
                    f"harness-doc docx notes.md {self.outside}/out.docx",
                    f"harness-doc reference {self.outside}/ref.docx",
                ],
                agent,
            )


class TestSecretStores(PluginCase):  # #46
    STORES = {
        "postgres": [".pgpass", "cfg/pgpass.conf"],
        "cargo": [".cargo/credentials", ".cargo/credentials.toml"],
        "solana": [".config/solana/id.json", "solana/keys/id.json"],
        "opencode": [".local/share/opencode/auth.json", "opencode/auth.json"],
        "vault": [".vault-token"],
        "terraform": ["prod.tfvars", "prod.tfvars.json", "terraform.tfstate", "terraform.tfstate.backup"],
        "keys": ["host.ppk", "db.kdbx", ".gnupg/pubring.kbx", "secring.gpg", "private-keys-v1.d/a.key"],
        "browser": ["p/Login Data", "p/Cookies", "p/Local State", "p/Web Data", "p/logins.json", "p/key4.db",
                    "p/key3.db", "p/cookies.sqlite", "p/cert9.db"],
        "age": ["age/keys.txt", "x.agekey", "age-key.txt"],
        "standard": [".netrc", "_netrc", ".git-credentials", ".npmrc", ".pypirc", ".docker/config.json",
                     ".kube/config", ".aws/credentials", ".aws/config", ".ssh/id_ed25519_sk", ".composer/auth.json",
                     ".gem/credentials", "gh/hosts.yml", ".rclone.conf", "rclone/rclone.conf", ".s3cfg", ".boto",
                     ".m2/settings.xml", ".nuget/NuGet.Config", ".password-store/site.gpg"],
        "harness": ["api-profiles.json", "cloud-coder.env", "cfg/.cloud-coder.env.tmp"],
    }
    BENIGN = ["id.json", "auth.json", "keys.txt", "settings.xml", "config.json", "src/Cookies.tsx", "age-keygen.md",
              "main.tf", ".ssh/id_ed25519.pub", ".ssh/known_hosts"]

    def test_each_store_class(self) -> None:
        for name in [*sum(self.STORES.values(), []), *self.BENIGN]:
            self.put(name, "{}")
        for label, names in self.STORES.items():
            with self.subTest(store=label):
                for tool in ("read", "grep", "glob"):
                    self.assert_calls(tool, [{"path": n} for n in names], [{"path": n} for n in self.BENIGN])
                self.shell([f"cat '{n}'" for n in names], [f"cat '{n}'" for n in self.BENIGN])
                self.assert_calls("write", [{"path": n} for n in names], [], "developer")
                entries = [{"path": n} for n in names + self.BENIGN]
                listing = "\n".join(str(self.project / n) for n in names + self.BENIGN)
                out = self.after({"output": entries, "content": listing}, tool="glob", pattern="**/*")
                self.assertEqual([e["path"] for e in out["output"]], self.BENIGN)
                self.assertEqual(out["content"].split("\n"), [str(self.project / n) for n in self.BENIGN])

    def test_patterns_aimed_at_stores(self) -> None:
        blocked = [".pgpass", "*.tfvars", "*.ppk", "*.kdbx", "*.agekey", ".vault-*", "**/solana/*.json",
                   "cloud-coder.*", "api-profiles*", "*.rclone.conf", "key[34].db", "cookies.sqlite"]
        for tool, key in (("glob", "pattern"), ("grep", "include")):
            self.assert_calls(tool, [{key: g} for g in blocked],
                              [{key: g} for g in ("*.json", "*.db", "*.conf", "*.xml", "*.sqlite", "*.tf", "c*", "*")])
        self.shell(fine=["grep -rn cookies src", "grep 'local state' a.txt", "npm i cookies",
                         "python3 -c 'print(response.cookies)'"])

    def test_windows_spellings(self) -> None:
        blocked = [".env::$DATA", ".ENV::$data", "credentials.json::$DATA", ".env:stream", "credentials.json.",
                   "credentials.json ", "credentials.json. .", ".env.", ".npmrc ", "Credentials.JSON.",
                   r"C:\Users\a\.aws\credentials.", r"dir\.env::$DATA", "id_rsa::$DATA", ".pgpass."]
        fine = ["notes.txt.", "a.txt::$DATA", r"C:\work\main.py", "host:8080", "src/..."]
        for tool in ("read", "grep", "glob"):
            self.assert_calls(tool, [{"path": p} for p in blocked], [{"path": p} for p in fine])
        self.assert_calls("write", [{"path": p} for p in blocked], [], "developer")
        self.shell([f"cat '{p}'" for p in blocked], [f"cat '{p}'" for p in fine])

    def test_stock_agents_deny_every_store(self) -> None:
        resources = ["*.pgpass", "*pgpass.conf", "*.cargo/credentials*", "*solana/*id.json", "*opencode/auth.json",
                     "*.vault-token", "*.tfvars", "*.tfvars.json", "*.ppk", "*secring.gpg", "*.password-store/*",
                     "Login Data", "*/Login Data", "Cookies", "*/Cookies", "Local State", "*/Local State", "Web Data",
                     "*/Web Data", "logins.json", "*/logins.json", "*key4.db", "*key3.db", "*cookies.sqlite",
                     "*cert9.db", "age/keys.txt", "*/age/keys.txt", "*.agekey", "age-key*", "*/age-key*", "_netrc",
                     "*/_netrc", "*.ssh/id_*", "*composer/auth.json", "*.gem/credentials*", "*.rclone.conf",
                     "*rclone/rclone.conf", "*.s3cfg", "*.boto", "*.m2/settings.xml", "*.nuget/NuGet.Config",
                     "*api-profiles.json*", "*cloud-coder.env*"]
        for path in AGENTS.glob("*.md"):
            _, lines, _, _, _ = cli.split_agent(path.read_text())
            rules = [(r["action"], r["resource"], r["effect"]) for r in cli.read_rules(lines)["rules"]]
            for tool in ("read", "glob", "grep", "edit"):
                allows = [i for i, (t, _, e) in enumerate(rules) if t == tool and e == "allow"]
                if not allows:
                    continue
                for resource in resources:
                    with self.subTest(agent=path.name, tool=tool, resource=resource):
                        self.assertIn((tool, resource, "deny"), rules[allows[0]:])


PEM_BODY = "b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQ"
WIF = "5Hwgr3u458GLafKBgxtssHSPqJnYoGrSzgQsPwLFhLNYskDPyyA"
XPRV = ("xprv9s21ZrQH143K3QTDL4LXw2F7HEK3wJUD2nW2nRk4stbPy6cq3jPPqjiChkVvvNKmPGJxWUtg6LnF5kejMRNNU3TGtRBeJgk33yuGBxrMPHi")
# (text holding a secret, the secret)
LEAKS = [
    ("DefaultEndpointsProtocol=https;AccountName=a;AccountKey=Zm9vYmFyc2VjcmV0a2V5MTIz==;x", "Zm9vYmFyc2VjcmV0"),
    ("https://a.blob.core.windows.net/c?sv=2021&sig=abc%2Fdefsecret%3D", "defsecret"),
    ("sv=2021-08-06&se=2030&sig=Qm9ndXNTaWduYXR1cmU", "Qm9ndXNTaWdu"),
    ("GET /a?token=qrystringsecret&x=1", "qrystringsecret"),
    ("retry with token=plainline4ssigned", "plainline4ssigned"),
    ("https://h/p?access_token=accsecret99", "accsecret99"),
    ("https://h/p?a=1&api_key=apisecret99", "apisecret99"),
    ("https://h/p?secret=plainsecretvalue", "plainsecretvalue"),
    ('{"token": "tk9aQ8bW7cX6"}', "tk9aQ8bW7cX6"),
    ('{"key":"k3yMaterial99xx"}', "k3yMaterial99xx"),
    ('{"auths":{"r":{"auth": "dXNlcjpwYXNzd29yZA=="}}}', "dXNlcjpwYXNzd29yZA"),
    ("password:\n  nextlinesecret1", "nextlinesecret1"),
    ("token=\nnextlinesecret2", "nextlinesecret2"),
    ("api_key: |\r\n  nextlinesecret3\r\n", "nextlinesecret3"),
    ("db.example.com:5432:appdb:appuser:pgpassw0rd!", "pgpassw0rd!"),
    ("1: *:*:*:postgres:pgstarsecret", "pgstarsecret"),
    ("AGE-SECRET-KEY-1QQPQYQSZQGPQYQSZQGPQYQSZQGPQYQSZQGPQYQSZQGPQYQSZQGPQ", "QQPQYQSZQGPQ"),
    ("-----BEGIN PGP PRIVATE KEY BLOCK-----\nComment: x\n\nlQOYBFpgpsecretbody\n=ab12\n"
     "-----END PGP PRIVATE KEY BLOCK-----", "pgpsecretbody"),
    ("-----BEGIN PGP PRIVATE KEY BLOCK-----\n\nlQOYBFtruncatedpgpbody0000", "truncatedpgpbody"),
    ("-----BEGIN RSA PRIVATE KEY-----\n" + (PEM_BODY + "\n") * 800 + "-----END RSA PRIVATE KEY-----", PEM_BODY),
    ("PuTTY-User-Key-File-3: ssh-ed25519\nEncryption: none\nPublic-Lines: 1\nAAAApublic\nPrivate-Lines: 1\n"
     "AAAAputtyprivate\nPrivate-MAC: 0123456789abcdef0123456789abcdef", "puttyprivate"),
    ("Private-Lines: 2\nAAAAputtyfragment1\nAAAAputtyfragment2", "puttyfragment"),
    ("Private-MAC: 0123456789abcdef0123456789abcdef", "0123456789abcdef"),
    (f"wallet {WIF} end", WIF),
    ("KxFC1jmwwCoACiCAWZ3eXa96mBM6tb3TYzGmf6YwgdGWZgawvrtJ", "KxFC1jmwwCoACi"),
    (f"root {XPRV}", XPRV[4:40]),
]
LEAK_BENIGN = [
    "AccountName=devstoreaccount1", "https://h/p?page=2&sort=key", "url = `?token=${token}`", "?token=<token>",
    '{"key": "Enter"}', '{"key": "ctrl+s"}', '{"token": "identifier"}', '{"auth": "none"}', '{"key": "user.name"}',
    "password:\n  type: string", "token:\n\nSee the docs.", "secrets:\n  inherit", "password:\n  - name",
    "src/main.c:12:5:error:expected", "12:34:56:78:90", "app.py:120:def main():",
    "a PRIVATE KEY is required", "xprv format", "sig=short words only", "token = response.token",
]
# session-trace already redacted any quoted "key"/"token" and any "password:" next word before #51.
TRACE_BENIGN = [
    "AccountName=devstoreaccount1", "https://h/p?page=2&sort=key", '{"auth": "none"}', "secrets:\n  inherit",
    "src/main.c:12:5:error:expected", "12:34:56:78:90", "app.py:120:def main():", "a PRIVATE KEY is required",
    "xprv format", "sig=short words only",
]


class TestBroadRedaction(PluginCase):  # #51
    def test_plugin_forms(self) -> None:
        calls = [["execute.after", {"tool": "read", "input": {}, "result": {"content": text}}]
                 for text in [*(t for t, _ in LEAKS), *LEAK_BENIGN]]
        results = [r["ctx"]["result"]["content"] for r in self.run_hooks(calls)]
        for (text, secret), out in zip(LEAKS, results):
            with self.subTest(text=text[:60]):
                self.assertNotIn(secret, out)
        for text, out in zip(LEAK_BENIGN, results[len(LEAKS):]):
            self.assertEqual(out, text)

    def test_every_field_and_depth(self) -> None:
        deep = {"password": "deepsecret1", "note": "FOO_API_KEY=deepsecret2", "key": "deepK3ymaterial"}
        for _ in range(500):
            deep = {"n": [deep]}
        result = self.after({"output": {"output": "x"}, "title": "FOO_API_KEY=titlesecret",
                             "metadata": deep, "attachments": [{"url": "https://u:extrasecret@h"}],
                             "sessionID": "ses_abc123"}, tool="fetch")
        out = json.dumps(result)
        for secret in ("deepsecret1", "deepsecret2", "deepK3ymaterial", "titlesecret", "extrasecret"):
            self.assertNotIn(secret, out)
        self.assertEqual(result["sessionID"], "ses_abc123")

    def test_errors_are_redacted(self) -> None:
        ctx = {"tool": "shell", "input": {}, "error": {"message": "FOO_API_KEY=errsecret1",
                                                       "data": {"stderr": "token=errsecret2"}}}
        out = json.dumps(self.run_hooks([["execute.after", ctx]])[0]["ctx"])
        self.assertNotIn("errsecret", out)

    def test_grep_crlf_lines(self) -> None:
        self.put(".env", "K=v")
        self.put("a.txt")
        for text in (f"Found 2 matches\r\n{self.project}/.env:\r\n  Line 1: zzcrlf\r\n\r\n"
                     f"{self.project}/a.txt:\r\n  Line 1: kept\r\n",
                     ".env:1:zzcrlf\r\na.txt:1:kept\r\n", ".env\r\na.txt:1:kept\r\n"):
            out = self.after({"content": [{"type": "text", "text": text}]}, tool="grep", pattern="x")
            with self.subTest(text=text):
                self.assertNotIn("zzcrlf", out["content"][0]["text"])
                self.assertNotIn(".env", out["content"][0]["text"])
                self.assertIn("kept", out["content"][0]["text"])

    def test_private_key_past_sixteen_mebibytes(self) -> None:
        mib = 1024 * 1024
        pem = f"-----BEGIN OPENSSH PRIVATE KEY-----\n{PEM_BODY}\n-----END OPENSSH PRIVATE KEY-----\n"
        overlap, step = 8192, mib - 8192
        for name, offset in (("late.log", 20 * mib), ("straddle.log", 17 * step + overlap - 20),
                             ("edge.log", 18 * step - 5)):
            self.put(name, "x" * (offset - 1) + "\n" + pem)
        self.put("clean.log", "x" * (20 * mib))
        with (self.project / "huge.log").open("wb") as stream:
            stream.truncate(600 * mib)
        self.assert_calls("read", [{"path": n} for n in ("late.log", "straddle.log", "edge.log", "huge.log")],
                          [{"path": "clean.log"}, {"path": "missing.log"}])


class TestTraceBroadRedaction(TempHome):  # #51
    def test_forms(self) -> None:
        trace = load_session_trace()
        for text, secret in LEAKS:
            with self.subTest(text=text[:60]):
                out = trace.redact(text)
                self.assertNotIn(secret, out)
                self.assertEqual(trace.redact(out), out)
        for text in TRACE_BENIGN:
            with self.subTest(text=text):
                self.assertEqual(trace.redact(text), text)


class TestArchiveExtraction(unittest.TestCase):  # #51
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.out = self.tmp / "out"
        self.out.mkdir()
        for name, value in {"ARCHIVE_MEMBER_LIMIT": 50, "ARCHIVE_FILE_LIMIT": 1 << 20,
                            "ARCHIVE_TOTAL_LIMIT": 3 << 20}.items():
            patcher = mock.patch.object(hs, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def extract(self, archive: Path, names=("tool",)):
        hs._extract_release_binaries(archive, names, self.out)

    def zip(self, members, compression=zipfile.ZIP_DEFLATED) -> Path:
        path = self.tmp / "a.zip"
        with warnings.catch_warnings(), zipfile.ZipFile(path, "w", compression) as zf:
            warnings.simplefilter("ignore")
            for name, data in members:
                zf.writestr(name, data)
        return path

    def tar(self, members, mode="w:gz") -> Path:
        path = self.tmp / "a.tar"
        with tarfile.open(path, mode) as tf:
            for name, data, *kind in members:
                info = tarfile.TarInfo(name)
                if kind:
                    info.type, info.linkname = kind[0], "elsewhere"
                    tf.addfile(info)
                else:
                    info.size = len(data)
                    tf.addfile(info, io.BytesIO(data))
        return path

    def assert_refused(self, archive: Path, names=("tool",)) -> None:
        with self.assertRaises(ValueError):
            self.extract(archive, names)
        for path in self.out.iterdir():
            self.assertLessEqual(path.stat().st_size, 1 << 20)
            path.unlink()

    def test_valid_archives(self) -> None:
        for make in (self.zip, self.tar, lambda m: self.tar(m, "w:xz"), lambda m: self.tar(m, "w")):
            archive = make([("d/tool", b"binary"), ("d/extra", b"more"), ("d/readme", b"hi")])
            self.extract(archive, ("tool", "extra"))
            self.assertEqual((self.out / "tool").read_bytes(), b"binary")
            self.assertEqual((self.out / "extra").read_bytes(), b"more")
            for path in self.out.iterdir():
                path.unlink()
        # Real releases carry harmless alias links beside the binary; they are never created.
        self.extract(self.tar([("d/tool", b"binary"), ("d/tool-alias", b"", tarfile.SYMTYPE)]))
        self.assertEqual([p.name for p in self.out.iterdir()], ["tool"])

    def test_missing_binary(self) -> None:
        for archive in (self.zip([("d/other", b"x")]), self.tar([("d/other", b"x")])):
            self.assert_refused(archive)

    def test_oversized_streams(self) -> None:
        big = b"\0" * (8 << 20)
        self.assert_refused(self.zip([("tool", big)]))
        self.assert_refused(self.tar([("tool", big)]))
        # A bomb in a member nobody asked for still has to be decompressed to get past it.
        self.assert_refused(self.tar([("junk", big), ("tool", b"x")]))
        self.assert_refused(self.tar([("junk", b"\0" * (1 << 20))] * 4 + [("tool", b"x")], "w:xz"))
        self.assert_refused(self.zip([("tool", b"\0" * (900 << 10)), ("b", b"\0" * (900 << 10)),
                                      ("c", b"\0" * (900 << 10)), ("d", b"\0" * (900 << 10))]),
                            ("tool", "b", "c", "d"))

    def test_forged_zip_metadata(self) -> None:
        archive = self.zip([("tool", b"\0" * (8 << 20))])
        real = (8 << 20).to_bytes(4, "little")
        data = archive.read_bytes()
        self.assertEqual(data.count(real), 2)
        archive.write_bytes(data.replace(real, (10).to_bytes(4, "little")))
        self.assert_refused(archive)

    def test_actual_bytes_are_counted_not_declared_size(self) -> None:
        class Member(io.BytesIO):
            def __init__(self):
                super().__init__(b"\0" * (4 << 20))

        archive = self.zip([("tool", b"x")])
        with mock.patch.object(zipfile.ZipFile, "open", lambda *a, **k: Member()):
            self.assert_refused(archive)

    def test_member_count(self) -> None:
        many = [(f"f{i}", b"") for i in range(60)] + [("tool", b"x")]
        self.assert_refused(self.zip(many))
        self.assert_refused(self.tar(many))

    def test_traversal(self) -> None:
        for name in ("../tool", "d/../../tool", "/tool", "C:/tool", "C:tool", "..\\tool", "\\\\host\\tool"):
            with self.subTest(name=name):
                self.assert_refused(self.zip([(name, b"x"), ("tool", b"x")]))
                self.assert_refused(self.tar([(name, b"x"), ("tool", b"x")]))
        self.assertFalse((self.tmp / "tool").exists())

    def test_links_and_devices(self) -> None:
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
            self.assert_refused(self.tar([("d/tool", b"", kind)]))
        for kind in (tarfile.FIFOTYPE, tarfile.CHRTYPE, tarfile.BLKTYPE):
            self.assert_refused(self.tar([("d/pipe", b"", kind), ("tool", b"x")]))
        for name, mode in (("tool", stat.S_IFLNK), ("pipe", stat.S_IFIFO), ("dev", stat.S_IFCHR)):
            path = self.tmp / "l.zip"
            with zipfile.ZipFile(path, "w") as zf:
                info = zipfile.ZipInfo(name)
                info.external_attr = (mode | 0o644) << 16
                zf.writestr(info, "elsewhere")
            with self.subTest(name=name):
                self.assert_refused(path)


if __name__ == "__main__":
    unittest.main()
