#!/usr/bin/env python3
"""Standalone native Qt 6 (PySide6) desktop GUI for Harness.

Industrial, functional desktop control panel that directly imports Harness's
Python launcher modules (harness_cli, harness_setup, harness_hw) with zero
web server, browser, or Node.js overhead.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QEvent, QPoint, QProcess, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import harness_cli as hc  # noqa: E402
import harness_hw as hw  # noqa: E402
import harness_setup as hs  # noqa: E402

WORKSPACE = hc.WORKSPACE
AGENTS_DIR = WORKSPACE / ".opencode" / "agents"
SKILLS_DIR = WORKSPACE / ".opencode" / "skills"

# Matches strict role boundaries enforced in AGENTS.md
EDITABLE_TOOLS = [
    "read",
    "glob",
    "grep",
    "edit",
    "shell",
    "question",
    "websearch",
    "webfetch",
    "duckduckgo_*",
    "fetch_*",
]
READONLY_ROLES = {"reviewer", "chief-of-staff", "dual-chief", "researcher", "prompter", "session-trace"}
ROLE_RESTRICTED_TOOLS = {"shell", "edit", "websearch", "webfetch", "duckduckgo_*", "fetch_*"}
ENV_GUARDED_TOOLS = {"read", "glob", "grep", "edit"}
ENV_RULES = [
    ("*.env", "deny"),
    ("*.env.*", "deny"),
    ("*.env.example", "allow"),
]
FRONTMATTER_RE = re.compile(r"^(---\r?\n)([\s\S]*?)(\r?\n---[ \t]*(?:\r?\n|$))")

INDUSTRIAL_QSS = """
QMainWindow, QWidget {
    background-color: #16181d;
    color: #d8dde6;
    font-family: "Inter", "Segoe UI", "Ubuntu", sans-serif;
    font-size: 13px;
}
QTabWidget::pane {
    border: 1px solid #2b303b;
    background-color: #1b1e25;
    top: -1px;
}
QTabBar::tab {
    background-color: #16181d;
    color: #8c95a6;
    border: 1px solid #2b303b;
    border-bottom: none;
    padding: 7px 16px;
    margin-right: 2px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #1b1e25;
    color: #eef2f8;
    border-top: 2px solid #4e8df5;
}
QTabBar::tab:hover:!selected {
    background-color: #20242d;
    color: #cfd6e3;
}
QGroupBox {
    border: 1px solid #2b303b;
    margin-top: 10px;
    padding: 12px 10px 10px 10px;
    font-weight: 600;
    color: #a9b4c7;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit {
    background-color: #111318;
    border: 1px solid #303644;
    padding: 5px 8px;
    color: #e6ebf4;
    selection-background-color: #365ea6;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus {
    border: 1px solid #4e8df5;
}
QLineEdit:read-only {
    background-color: #14171d;
    color: #9aa5b8;
}
QPushButton {
    background-color: #252a35;
    border: 1px solid #3a4152;
    padding: 6px 14px;
    color: #e4e9f2;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #2f3644;
    border-color: #4d576d;
}
QPushButton:pressed {
    background-color: #1f242e;
}
QPushButton:disabled {
    background-color: #1b1e25;
    color: #5d6575;
    border-color: #272b35;
}
QPushButton#primary {
    background-color: #2c5eb8;
    border-color: #4678d4;
    color: #ffffff;
}
QPushButton#primary:hover {
    background-color: #366cc9;
}
QPushButton#danger {
    background-color: #5c2329;
    border-color: #7d323a;
    color: #f8d7da;
}
QPushButton#danger:hover {
    background-color: #722b33;
}
QTableWidget {
    background-color: #111318;
    alternate-background-color: #151820;
    border: 1px solid #2b303b;
    gridline-color: #232732;
    selection-background-color: #28467a;
    selection-color: #ffffff;
}
QHeaderView::section {
    background-color: #1f232c;
    color: #a9b4c7;
    padding: 5px 8px;
    border: none;
    border-right: 1px solid #2b303b;
    border-bottom: 1px solid #2b303b;
    font-weight: 600;
}
QCheckBox {
    spacing: 6px;
}
QCheckBox:disabled {
    color: #5f6778;
}
QStatusBar {
    background-color: #121419;
    border-top: 1px solid #2b303b;
    color: #8f99ab;
}
QToolTip {
    background-color: #111318;
    color: #e6ebf4;
    border: 1px solid #4e8df5;
    padding: 6px 8px;
}
QLabel#infoBadge {
    background-color: #252a35;
    color: #8ab4f8;
    border: 1px solid #3f4a60;
    border-radius: 9px;
    font-weight: 700;
    font-size: 11px;
}
QLabel#infoBadge:hover {
    background-color: #2f384a;
    border-color: #4e8df5;
    color: #ffffff;
}
"""


# ---------------------------------------------------------------------------
# Agent markdown frontmatter reader/writer (preserves body, scoped rules, env)
# ---------------------------------------------------------------------------


def _unquote(raw: str) -> str:
    s = raw.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'"):
        return s[1:-1]
    return s


def _split_agent(text: str) -> tuple[str, list[str], str, str, str]:
    m = FRONTMATTER_RE.match(text)
    if not m:
        raise ValueError("Agent file has no YAML frontmatter")
    open_delim, body_fm, close_delim = m.group(1), m.group(2), m.group(3)
    eol = "\r\n" if open_delim.endswith("\r\n") else "\n"
    return open_delim, body_fm.splitlines(), close_delim, text[m.end() :], eol


def _read_rules(lines: list[str]) -> Optional[dict]:
    start = next((i for i, l in enumerate(lines) if re.match(r"^permissions:\s*$", l)), -1)
    if start < 0:
        return None
    end = start + 1
    while end < len(lines) and not re.match(r"^[^\s#-]", lines[end]):
        end += 1
    lead: list[str] = []
    rules: list[dict] = []
    for line in lines[start + 1 : end]:
        if re.match(r"^\s*-\s", line):
            rules.append({"lines": [line]})
        elif rules:
            rules[-1]["lines"].append(line)
        else:
            lead.append(line)
    for rule in rules:
        for line in rule["lines"]:
            fm = re.match(r"^\s*(?:-\s+)?(action|resource|effect):\s*(.+?)\s*$", line)
            if fm:
                rule[fm.group(1)] = _unquote(fm.group(2))
    return {"start": start, "end": end, "lead": lead, "rules": rules}


def _format_rule(action: str, resource: str, effect: str) -> dict:
    q_action = action if re.match(r"^[a-z_-]+$", action) else f'"{action}"'
    q_res = resource.replace("\\", "\\\\").replace('"', '\\"')
    return {
        "action": action,
        "resource": resource,
        "effect": effect,
        "lines": [
            f"  - action: {q_action}",
            f'    resource: "{q_res}"',
            f"    effect: {effect}",
        ],
    }


def _allows(rules: list[dict], action: str) -> list[dict]:
    return [r for r in rules if r.get("action") == action and r.get("effect") == "allow"]


def load_skills() -> list[str]:
    if not SKILLS_DIR.is_dir():
        return []
    return sorted(
        d.name for d in SKILLS_DIR.iterdir() if d.is_dir() and (d / "SKILL.md").is_file()
    )


def load_agents() -> list[dict]:
    if not AGENTS_DIR.is_dir():
        return []
    result: list[dict] = []
    for path in sorted(AGENTS_DIR.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        _, lines, _, _, _ = _split_agent(text)

        def _get(pattern: str) -> str:
            for l in lines:
                m = re.match(pattern, l)
                if m:
                    return _unquote(m.group(1))
            return ""

        block = _read_rules(lines)
        rules = block["rules"] if block else []
        tools = [t for t in [*EDITABLE_TOOLS, "subagent"] if _allows(rules, t)]
        scoped = [t for t in tools if not any(r.get("resource") == "*" for r in _allows(rules, t))]
        temp_s = _get(r"^\s+temperature:\s*(.+)$")
        tok_s = _get(r"^\s+max_tokens:\s*(.+)$")
        agent_id = path.stem
        result.append(
            {
                "id": agent_id,
                "name": _get(r"^name:\s*(.+)$") or agent_id,
                "description": _get(r"^description:\s*(.+)$"),
                "mode": _get(r"^mode:\s*(.+)$") or "subagent",
                "path": path,
                "temperature": float(temp_s) if temp_s else 0.4,
                "max_tokens": int(tok_s) if tok_s else 4096,
                "tools": tools,
                "scoped_tools": scoped,
                "skills": [r.get("resource", "") for r in _allows(rules, "skill")],
            }
        )
    return result


def _set_request_value(lines: list[str], key: str, value: str) -> None:
    pat = re.compile(rf"^\s+{re.escape(key)}:")
    for i, line in enumerate(lines):
        if pat.match(line):
            lines[i] = re.sub(r":.*$", f": {value}", line)
            return
    body_idx = next((i for i, l in enumerate(lines) if re.match(r"^\s+body:\s*$", l)), -1)
    if body_idx < 0:
        lines.extend(["request:", "  body:"])
        body_idx = len(lines) - 1
    lines.insert(body_idx + 1, f"    {key}: {value}")


def _toggle_tool(rules: list[dict], action: str, enabled: bool) -> list[dict]:
    if not enabled:
        return [r for r in rules if not (r.get("action") == action and r.get("effect") == "allow")]
    rest = [r for r in rules if r.get("action") != action]
    denies = [
        r
        for r in rules
        if r.get("action") == action and r.get("effect") == "deny" and r.get("resource") != "*"
    ]
    added = [_format_rule(action, "*", "allow")]
    if action in ENV_GUARDED_TOOLS:
        env_resources = {res for res, _ in ENV_RULES}
        added.extend(d for d in denies if d.get("resource") not in env_resources)
        for res, eff in ENV_RULES:
            if action != "read" and eff == "allow":
                continue
            added.append(_format_rule(action, res, eff))
    else:
        added.extend(denies)
    return rest + added


def save_agent(
    agent: dict,
    temperature: float,
    max_tokens: int,
    desired_tools: list[str],
    desired_skills: list[str],
    valid_skills: list[str],
) -> None:
    path: Path = agent["path"]
    text = path.read_text(encoding="utf-8")
    open_d, lines, close_d, body, eol = _split_agent(text)

    _set_request_value(lines, "temperature", f"{round(temperature, 2):g}")
    _set_request_value(lines, "max_tokens", str(int(max_tokens)))

    block = _read_rules(lines)
    if block is None:
        raise ValueError(f"{agent['id']}: missing permissions block")
    rules = list(block["rules"])

    for tool in EDITABLE_TOOLS:
        if tool in agent["scoped_tools"]:
            continue
        if agent["id"] in READONLY_ROLES and tool in ROLE_RESTRICTED_TOOLS:
            if tool in desired_tools and tool not in agent["tools"]:
                raise ValueError(f"Role '{agent['id']}' cannot be granted '{tool}'")
        enabled = tool in desired_tools
        if enabled != (tool in agent["tools"]):
            rules = _toggle_tool(rules, tool, enabled)

    for skill in desired_skills:
        if skill not in valid_skills and skill not in agent["skills"]:
            raise ValueError(f"Unknown skill '{skill}'")
        if skill not in agent["skills"]:
            rules = [r for r in rules if not (r.get("action") == "skill" and r.get("resource") == skill)]
            rules.append(_format_rule("skill", skill, "allow"))
    rules = [
        r
        for r in rules
        if not (r.get("action") == "skill" and r.get("effect") == "allow" and r.get("resource") not in desired_skills)
    ]

    flat_lines = list(block["lead"])
    for r in rules:
        flat_lines.extend(r["lines"])
    lines[block["start"] + 1 : block["end"]] = flat_lines

    updated = open_d + eol.join(lines) + close_d + body
    if updated == text:
        return

    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(updated)
        if not hs.IS_WINDOWS:
            os.chmod(tmp_name, path.stat().st_mode)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# Terminal launcher helper (opens interactive Harness TUI in native terminal)
# ---------------------------------------------------------------------------


def _harness_argv(extra_args: list[str]) -> list[str]:
    return [sys.executable, str(SCRIPT_DIR / "harness_cli.py"), *extra_args]


def spawn_in_terminal(args: list[str], cwd: Optional[Path] = None) -> tuple[bool, str]:
    cmd = _harness_argv(args)
    work_dir = str(cwd or WORKSPACE)
    if hs.IS_WINDOWS:
        try:
            subprocess.Popen(
                ["cmd.exe", "/k", *cmd],
                cwd=work_dir,
                creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
            )
            return True, "Launched in Windows Console"
        except OSError as exc:
            return False, str(exc)

    shell_cmd = " ".join(shlex.quote(c) for c in cmd)
    shell_wrap = f"{shell_cmd}; echo; read -r -p 'Press Enter to close...'"
    candidates: list[list[str]] = []
    for term, flag in [
        ("x-terminal-emulator", ["-e", "bash", "-lc", shell_wrap]),
        ("gnome-terminal", ["--", "bash", "-lc", shell_wrap]),
        ("konsole", ["-e", "bash", "-lc", shell_wrap]),
        ("xfce4-terminal", ["-e", f"bash -lc {shlex.quote(shell_wrap)}"]),
        ("kitty", ["bash", "-lc", shell_wrap]),
        ("alacritty", ["-e", "bash", "-lc", shell_wrap]),
        ("xterm", ["-e", "bash", "-lc", shell_wrap]),
    ]:
        exe = shutil.which(term)
        if exe:
            candidates.append([exe, *flag])
    for term_cmd in candidates:
        try:
            subprocess.Popen(term_cmd, cwd=work_dir, start_new_session=True)
            return True, f"Launched in {Path(term_cmd[0]).name}"
        except OSError:
            continue
    return False, "No terminal emulator found on PATH. Copy the command and run it in a terminal."


class _InfoBadge(QLabel):
    """Compact '!' badge that shows an instant tooltip popup on hover or click."""

    def __init__(self, tooltip: str, parent: Optional[QWidget] = None) -> None:
        super().__init__("!", parent)
        self._tip = tooltip
        self.setObjectName("infoBadge")
        self.setAlignment(Qt.AlignCenter)
        self.setFixedSize(18, 18)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tooltip)
        self.setAttribute(Qt.WA_Hover, True)

    def _show_popup(self) -> None:
        QToolTip.showText(self.mapToGlobal(QPoint(0, self.height() + 2)), self._tip, self)

    def enterEvent(self, event: QEvent) -> None:
        super().enterEvent(event)
        self._show_popup()

    def leaveEvent(self, event: QEvent) -> None:
        super().leaveEvent(event)
        QToolTip.hideText()

    def mousePressEvent(self, event) -> None:
        super().mousePressEvent(event)
        self._show_popup()


# ---------------------------------------------------------------------------
# Main Window
# ---------------------------------------------------------------------------


class HarnessMainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Harness — Control Panel")
        self.resize(1040, 680)
        self.setMinimumSize(860, 560)

        icon_path = WORKSPACE / "assets" / "harness.png"
        if icon_path.is_file():
            self.setWindowIcon(QIcon(str(icon_path)))

        self.cfg = hc.load_env_vars()
        self.agents: list[dict] = []
        self.skills: list[str] = []
        self.active_proc: Optional[QProcess] = None
        self.switch_to_cli_requested = False

        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self.status = QStatusBar()
        self.setStatusBar(self.status)

        self.tabs.addTab(self._build_launch_tab(), "Launch")
        self.tabs.addTab(self._build_agents_tab(), "Agents")
        self.tabs.addTab(self._build_models_tab(), "Models & Diagnostics")
        self.tabs.addTab(self._build_settings_tab(), "Settings")

        self.reload_all()

    # ----- Tab 1: Launch -----

    def _build_launch_tab(self) -> QWidget:
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setSpacing(10)

        cfg_box = QGroupBox("Session Configuration")
        form = QFormLayout(cfg_box)
        form.setLabelAlignment(Qt.AlignRight)

        proj_row = QHBoxLayout()
        self.launch_project = QComboBox()
        self.launch_project.setEditable(True)
        self.launch_project.currentTextChanged.connect(self._update_launch_preview)
        btn_browse_proj = QPushButton("Browse...")
        btn_browse_proj.clicked.connect(self._browse_launch_project)
        proj_row.addWidget(self.launch_project, 1)
        proj_row.addWidget(btn_browse_proj)
        form.addRow("Project Directory:", proj_row)

        self.launch_stack = QComboBox()
        for sid in ("team", "dual", "solo"):
            spec = hc.AGENT_STACKS[sid]
            self.launch_stack.addItem(f"{spec['label']} — {spec['short_desc']}", sid)
        self.launch_stack.currentIndexChanged.connect(self._on_launch_stack_changed)
        form.addRow("Agent Stack:", self.launch_stack)

        self.launch_stack_info = QLabel("")
        self.launch_stack_info.setStyleSheet("color: #8f99ab;")
        form.addRow("Active Roles:", self.launch_stack_info)

        self.launch_mode = QComboBox()
        self.launch_mode.addItem("Local (100% local llama.cpp)", "local")
        self.launch_mode.addItem("Hybrid API (API worker/dev + local team)", "api")
        self.launch_mode.addItem("Cloud API (all agents on saved API profile)", "cloud")
        self.launch_mode.currentIndexChanged.connect(self._update_launch_preview)
        form.addRow("Run Mode:", self.launch_mode)

        self.launch_local_model = QComboBox()
        self.launch_local_model.currentIndexChanged.connect(self._update_launch_preview)
        form.addRow("Local Model:", self.launch_local_model)

        self.launch_api_profile = QComboBox()
        self.launch_api_profile.currentIndexChanged.connect(self._update_launch_preview)
        form.addRow("API Profile:", self.launch_api_profile)

        layout.addWidget(cfg_box)

        cmd_box = QGroupBox("Command Preview")
        cmd_layout = QHBoxLayout(cmd_box)
        self.launch_cmd_preview = QLineEdit()
        self.launch_cmd_preview.setReadOnly(True)
        self.launch_cmd_preview.setStyleSheet("font-family: monospace;")
        btn_copy = QPushButton("Copy")
        btn_copy.clicked.connect(self._copy_launch_command)
        cmd_layout.addWidget(self.launch_cmd_preview, 1)
        cmd_layout.addWidget(btn_copy)
        layout.addWidget(cmd_box)

        actions = QHBoxLayout()
        btn_launch = QPushButton("Launch Harness in Terminal")
        btn_launch.setObjectName("primary")
        btn_launch.clicked.connect(self._launch_session)
        btn_open_cli = QPushButton("Open CLI Menu")
        btn_open_cli.clicked.connect(self._switch_to_cli)
        btn_refresh = QPushButton("Refresh")
        btn_refresh.clicked.connect(self.reload_all)
        actions.addWidget(btn_launch)
        actions.addWidget(btn_open_cli)
        actions.addStretch(1)
        actions.addWidget(btn_refresh)
        layout.addLayout(actions)
        layout.addStretch(1)
        return root

    def _browse_launch_project(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Select Project Directory", self.launch_project.currentText())
        if d:
            self.launch_project.setCurrentText(d)

    def _on_launch_stack_changed(self) -> None:
        sid = self.launch_stack.currentData() or "team"
        spec = hc.AGENT_STACKS[sid]
        roles = ", ".join(spec["active_agents"])
        slots = spec["local_slots"]
        self.launch_stack_info.setText(f"{roles}  ({slots} local slot{'s' if slots != 1 else ''})")
        self._update_launch_preview()

    def _build_launch_args(self) -> list[str]:
        args: list[str] = []
        proj = self.launch_project.currentData() or self.launch_project.currentText().strip()
        if proj:
            args.extend(["--dir", str(proj)])
        sid = self.launch_stack.currentData() or "team"
        args.extend(["--stack", sid])
        mode = self.launch_mode.currentData() or "local"
        model_id = self.launch_local_model.currentData() or ""
        if mode != "cloud" and model_id:
            args.extend(["--local-model", model_id])
        api_id = self.launch_api_profile.currentData() or ""
        if mode != "local" and api_id:
            args.extend(["--api-profile", api_id])
        args.append(mode)
        return args

    def _update_launch_preview(self) -> None:
        mode = self.launch_mode.currentData() or "local"
        self.launch_local_model.setEnabled(mode != "cloud")
        self.launch_api_profile.setEnabled(mode != "local")
        args = self._build_launch_args()
        rendered = " ".join(["harness", *(shlex.quote(a) for a in args)])
        self.launch_cmd_preview.setText(rendered)

    def _copy_launch_command(self) -> None:
        QApplication.clipboard().setText(self.launch_cmd_preview.text())
        self.status.showMessage("Launch command copied to clipboard.", 3000)

    def _launch_session(self) -> None:
        ok, msg = spawn_in_terminal(self._build_launch_args())
        if ok:
            self.status.showMessage(msg, 4000)
        else:
            QMessageBox.warning(self, "Launch Failed", msg)

    # ----- Tab 2: Agents -----

    def _build_agents_tab(self) -> QWidget:
        root = QWidget()
        layout = QVBoxLayout(root)

        splitter = QSplitter(Qt.Horizontal)

        self.agent_table = QTableWidget(0, 5)
        self.agent_table.setHorizontalHeaderLabels(["Agent", "Mode", "Temp", "Max Tokens", "Skills"])
        self.agent_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.agent_table.setSelectionMode(QTableWidget.SingleSelection)
        self.agent_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.agent_table.setAlternatingRowColors(True)
        self.agent_table.verticalHeader().setVisible(False)
        self.agent_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.agent_table.itemSelectionChanged.connect(self._on_agent_selected)
        splitter.addWidget(self.agent_table)

        editor_wrap = QWidget()
        ed_layout = QVBoxLayout(editor_wrap)
        ed_layout.setContentsMargins(6, 0, 0, 0)

        meta_box = QGroupBox("Agent Parameters")
        meta_form = QFormLayout(meta_box)
        self.ag_title = QLabel("Select an agent")
        self.ag_title.setStyleSheet("font-weight: 700; color: #eef2f8;")
        self.ag_desc = QLabel("")
        self.ag_desc.setWordWrap(True)
        self.ag_desc.setStyleSheet("color: #8f99ab;")
        temp_tip = (
            "Controls response randomness and creativity (0.00–2.00).\n"
            "• 0.0–0.2: deterministic & strict (best for code review / audits)\n"
            "• 0.3–0.5: balanced & clear (best for planning, research, writing)\n"
            "• 0.6+: more varied / exploratory (useful for coding & brainstorming)"
        )
        tokens_tip = (
            "Maximum number of tokens this agent can generate in a single reply.\n"
            "• 4096: concise coordination, reviews, and summaries\n"
            "• 8192+: larger code edits, multi-file diffs, and long-form documents"
        )

        self.ag_temp = QDoubleSpinBox()
        self.ag_temp.setRange(0.0, 2.0)
        self.ag_temp.setSingleStep(0.05)
        self.ag_temp.setDecimals(2)
        self.ag_temp.setToolTip(temp_tip)
        temp_row = QHBoxLayout()
        temp_row.setContentsMargins(0, 0, 0, 0)
        temp_row.addWidget(self.ag_temp, 1)
        temp_row.addWidget(self._make_info_badge(temp_tip))

        self.ag_tokens = QSpinBox()
        self.ag_tokens.setRange(256, 1_000_000)
        self.ag_tokens.setSingleStep(512)
        self.ag_tokens.setToolTip(tokens_tip)
        tokens_row = QHBoxLayout()
        tokens_row.setContentsMargins(0, 0, 0, 0)
        tokens_row.addWidget(self.ag_tokens, 1)
        tokens_row.addWidget(self._make_info_badge(tokens_tip))

        meta_form.addRow("Role:", self.ag_title)
        meta_form.addRow("Description:", self.ag_desc)
        meta_form.addRow("Temperature:", temp_row)
        meta_form.addRow("Max Tokens:", tokens_row)
        ed_layout.addWidget(meta_box)

        tools_box = QGroupBox("Tools (scoped & read-only boundaries locked)")
        tools_layout = QVBoxLayout(tools_box)
        self.tool_checks: dict[str, QCheckBox] = {}
        row1, row2 = QHBoxLayout(), QHBoxLayout()
        for idx, tool in enumerate(EDITABLE_TOOLS):
            cb = QCheckBox(tool)
            self.tool_checks[tool] = cb
            (row1 if idx < 5 else row2).addWidget(cb)
        row1.addStretch(1)
        row2.addStretch(1)
        tools_layout.addLayout(row1)
        tools_layout.addLayout(row2)
        tools_footer = QHBoxLayout()
        self.ag_locked_note = QLabel("")
        self.ag_locked_note.setStyleSheet("color: #8f99ab; font-size: 11px;")
        btn_revert_tools = QPushButton("Revert Tools")
        btn_revert_tools.clicked.connect(self._revert_agent_tools)
        tools_footer.addWidget(self.ag_locked_note, 1)
        tools_footer.addWidget(btn_revert_tools)
        tools_layout.addLayout(tools_footer)
        ed_layout.addWidget(tools_box)

        skills_box = QGroupBox("Skills")
        skills_outer = QVBoxLayout(skills_box)
        self.skills_layout = QVBoxLayout()
        skills_outer.addLayout(self.skills_layout)
        skills_footer = QHBoxLayout()
        skills_footer.addStretch(1)
        btn_revert_skills = QPushButton("Revert Skills")
        btn_revert_skills.clicked.connect(self._revert_agent_skills)
        skills_footer.addWidget(btn_revert_skills)
        skills_outer.addLayout(skills_footer)
        self.skill_checks: dict[str, QCheckBox] = {}
        ed_layout.addWidget(skills_box)

        ag_btns = QHBoxLayout()
        self.btn_save_agent = QPushButton("Save Agent")
        self.btn_save_agent.setObjectName("primary")
        self.btn_save_agent.clicked.connect(self._save_selected_agent)
        btn_reset = QPushButton("Agent Reset")
        btn_reset.setToolTip("Revert temperature, max tokens, tools, and skills for this agent to saved values.")
        btn_reset.clicked.connect(self._reset_selected_agent)
        ag_btns.addWidget(self.btn_save_agent)
        ag_btns.addWidget(btn_reset)
        ag_btns.addStretch(1)
        ed_layout.addLayout(ag_btns)
        ed_layout.addStretch(1)

        splitter.addWidget(editor_wrap)
        splitter.setSizes([420, 560])
        layout.addWidget(splitter)
        return root

    @staticmethod
    def _make_info_badge(tooltip: str) -> QLabel:
        return _InfoBadge(tooltip)

    def _current_agent(self) -> Optional[dict]:
        rows = self.agent_table.selectionModel().selectedRows()
        if not rows:
            return None
        idx = rows[0].row()
        return self.agents[idx] if 0 <= idx < len(self.agents) else None

    def _apply_agent_tools(self, ag: dict) -> None:
        is_ro = ag["id"] in READONLY_ROLES
        locked_notes: list[str] = []
        if ag["scoped_tools"]:
            locked_notes.append("Scoped rules preserved: " + ", ".join(ag["scoped_tools"]))
        if is_ro:
            locked_notes.append("Read-only role: shell/edit/web escalation blocked")
        self.ag_locked_note.setText(" · ".join(locked_notes))

        for tool, cb in self.tool_checks.items():
            cb.setChecked(tool in ag["tools"])
            locked = tool in ag["scoped_tools"] or (is_ro and tool in ROLE_RESTRICTED_TOOLS and tool not in ag["tools"])
            cb.setEnabled(not locked)

    def _apply_agent_skills(self, ag: dict) -> None:
        for skill, cb in self.skill_checks.items():
            cb.setChecked(skill in ag["skills"])

    def _on_agent_selected(self) -> None:
        ag = self._current_agent()
        if ag is None:
            return
        self.ag_title.setText(f"{ag['name']}  ({ag['path'].name} · {ag['mode']})")
        self.ag_desc.setText(ag["description"])
        self.ag_temp.setValue(ag["temperature"])
        self.ag_tokens.setValue(ag["max_tokens"])
        self._apply_agent_tools(ag)
        self._apply_agent_skills(ag)

    def _revert_agent_tools(self) -> None:
        ag = self._current_agent()
        if ag is None:
            return
        self._apply_agent_tools(ag)
        self.status.showMessage(f"Reverted tools for {ag['name']}.", 3000)

    def _revert_agent_skills(self) -> None:
        ag = self._current_agent()
        if ag is None:
            return
        self._apply_agent_skills(ag)
        self.status.showMessage(f"Reverted skills for {ag['name']}.", 3000)

    def _reset_selected_agent(self) -> None:
        ag = self._current_agent()
        if ag is None:
            return
        self._on_agent_selected()
        self.status.showMessage(f"Reset all unsaved changes for {ag['name']}.", 3000)

    def _save_selected_agent(self) -> None:
        ag = self._current_agent()
        if ag is None:
            return
        tools = [t for t, cb in self.tool_checks.items() if cb.isChecked()]
        skills = [s for s, cb in self.skill_checks.items() if cb.isChecked()]
        try:
            save_agent(ag, self.ag_temp.value(), self.ag_tokens.value(), tools, skills, self.skills)
        except Exception as exc:
            QMessageBox.critical(self, "Save Failed", str(exc))
            return
        selected_id = ag["id"]
        self._reload_agents(select_id=selected_id)
        self.status.showMessage(f"Saved {ag['path'].name}", 3500)

    # ----- Tab 3: Models & Diagnostics -----

    def _build_models_tab(self) -> QWidget:
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setSpacing(8)

        self.hw_label = QLabel("Hardware: (loading...)")
        self.hw_label.setStyleSheet("padding: 6px 8px; background: #111318; border: 1px solid #2b303b; font-family: monospace;")
        layout.addWidget(self.hw_label)

        self.models_table = QTableWidget(0, 5)
        self.models_table.setHorizontalHeaderLabels(["Model ID", "Label", "Tier", "Size", "Role"])
        self.models_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.models_table.setAlternatingRowColors(True)
        self.models_table.verticalHeader().setVisible(False)
        self.models_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        layout.addWidget(self.models_table, 2)

        btn_row = QHBoxLayout()
        btn_doctor = QPushButton("Run Doctor")
        btn_doctor.setObjectName("primary")
        btn_doctor.clicked.connect(lambda: self._run_cli_console(["doctor"]))
        btn_bench = QPushButton("Run Hardware Bench")
        btn_bench.clicked.connect(lambda: self._run_cli_console(["bench"]))
        btn_catalog = QPushButton("Browse / Download Models (Terminal)")
        btn_catalog.clicked.connect(lambda: self._spawn_tool_terminal(["models"]))
        btn_clear = QPushButton("Clear Output")
        btn_clear.clicked.connect(lambda: self.console.clear())
        btn_row.addWidget(btn_doctor)
        btn_row.addWidget(btn_bench)
        btn_row.addWidget(btn_catalog)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_clear)
        layout.addLayout(btn_row)

        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setStyleSheet("font-family: monospace; font-size: 12px;")
        self.console.setPlaceholderText("Diagnostic output appears here...")
        layout.addWidget(self.console, 2)
        return root

    def _run_cli_console(self, args: list[str]) -> None:
        if self.active_proc and self.active_proc.state() != QProcess.NotRunning:
            self.status.showMessage("A diagnostic command is already running.", 3000)
            return
        self.console.clear()
        self.console.appendPlainText(f"$ harness {' '.join(args)}\n")
        proc = QProcess(self)
        env = proc.processEnvironment()
        env.insert("NO_COLOR", "1")
        proc.setProcessEnvironment(env)
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(
            lambda: self.console.appendPlainText(bytes(proc.readAllStandardOutput()).decode("utf-8", errors="replace").rstrip("\n"))
        )
        proc.finished.connect(
            lambda code, _: (
                self.status.showMessage(f"Command finished (exit {code}).", 4000),
                self.reload_all(),
            )
        )
        self.active_proc = proc
        proc.start(sys.executable, [str(SCRIPT_DIR / "harness_cli.py"), *args])
        self.status.showMessage(f"Running 'harness {' '.join(args)}'...")

    def _spawn_tool_terminal(self, args: list[str]) -> None:
        ok, msg = spawn_in_terminal(args)
        if ok:
            self.status.showMessage(msg, 4000)
        else:
            QMessageBox.warning(self, "Terminal Launch Failed", msg)

    # ----- Tab 4: Settings -----

    def _build_settings_tab(self) -> QWidget:
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setSpacing(10)

        box = QGroupBox("Harness Preferences (~/.config/opencode/cloud-coder.env)")
        form = QFormLayout(box)
        form.setLabelAlignment(Qt.AlignRight)

        self.set_interface = QComboBox()
        self.set_interface.addItem("CLI (terminal menu, default)", "cli")
        self.set_interface.addItem("Frontend (this standalone desktop app)", "frontend")
        form.addRow("Interface Mode:", self.set_interface)

        self.set_stack = QComboBox()
        for sid in ("team", "dual", "solo"):
            self.set_stack.addItem(hc.AGENT_STACKS[sid]["label"], sid)
        form.addRow("Default Agent Stack:", self.set_stack)

        self.set_local_model = QComboBox()
        form.addRow("Default Local Model:", self.set_local_model)

        self.set_compute = QComboBox()
        for mode in ("auto", "gpu", "combined", "cpu"):
            self.set_compute.addItem(mode, mode)
        form.addRow("Compute Mode:", self.set_compute)

        proj_row = QHBoxLayout()
        self.set_projects_dir = QLineEdit()
        btn_p = QPushButton("Browse...")
        btn_p.clicked.connect(lambda: self._browse_dir_into(self.set_projects_dir))
        proj_row.addWidget(self.set_projects_dir, 1)
        proj_row.addWidget(btn_p)
        form.addRow("Projects Directory:", proj_row)

        mod_row = QHBoxLayout()
        self.set_models_dir = QLineEdit()
        btn_m = QPushButton("Browse...")
        btn_m.clicked.connect(lambda: self._browse_dir_into(self.set_models_dir))
        mod_row.addWidget(self.set_models_dir, 1)
        mod_row.addWidget(btn_m)
        form.addRow("Models Directory:", mod_row)

        layout.addWidget(box)

        api_box = QGroupBox("Saved API Profiles (private in ~/.config/opencode/api-profiles.json)")
        api_layout = QVBoxLayout(api_box)
        self.api_summary_label = QLabel("")
        self.api_summary_label.setWordWrap(True)
        self.api_summary_label.setStyleSheet("font-family: monospace; color: #a9b4c7;")
        btn_api_cli = QPushButton("Manage API Profiles in CLI Settings...")
        btn_api_cli.clicked.connect(lambda: self._spawn_tool_terminal(["settings"]))
        api_layout.addWidget(self.api_summary_label)
        api_layout.addWidget(btn_api_cli, 0, Qt.AlignLeft)
        layout.addWidget(api_box)

        btn_row = QHBoxLayout()
        btn_save = QPushButton("Save Settings")
        btn_save.setObjectName("primary")
        btn_save.clicked.connect(self._save_settings)
        btn_cli = QPushButton("Switch to CLI & Exit")
        btn_cli.clicked.connect(self._switch_to_cli)
        btn_update = QPushButton("Update Harness")
        btn_update.clicked.connect(self._update_harness_gui)
        btn_wipe = QPushButton("Wipe Session Traces")
        btn_wipe.setObjectName("danger")
        btn_wipe.clicked.connect(self._wipe_traces_gui)
        btn_row.addWidget(btn_save)
        btn_row.addWidget(btn_cli)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_update)
        btn_row.addWidget(btn_wipe)
        layout.addLayout(btn_row)
        layout.addStretch(1)
        return root

    def _browse_dir_into(self, field: QLineEdit) -> None:
        d = QFileDialog.getExistingDirectory(self, "Select Directory", field.text())
        if d:
            field.setText(d)

    def _save_settings(self) -> None:
        cfg = hc.load_env_vars()
        cfg["INTERFACE"] = self.set_interface.currentData() or "cli"
        cfg["AGENT_STACK"] = self.set_stack.currentData() or "team"
        cfg["LOCAL_MODEL_ID"] = self.set_local_model.currentData() or ""
        cfg["COMPUTE_MODE"] = self.set_compute.currentData() or "auto"
        cfg["PROJECTS_DIR"] = self.set_projects_dir.text().strip()
        cfg["MODELS_DIR"] = self.set_models_dir.text().strip()
        hc.save_env_vars(cfg)
        self.reload_all()
        self.status.showMessage("Settings saved to ~/.config/opencode/cloud-coder.env", 4000)

    def _switch_to_cli(self) -> None:
        cfg = hc.load_env_vars()
        cfg["INTERFACE"] = "cli"
        hc.save_env_vars(cfg)
        self.switch_to_cli_requested = True
        self.close()

    def _wipe_traces_gui(self) -> None:
        reply = QMessageBox.question(
            self,
            "Wipe Session Traces",
            "Permanently wipe ALL saved OpenCode session traces?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        ok, msg = hc.wipe_session_traces(directory=None)
        if ok:
            self.status.showMessage(msg, 5000)
        else:
            QMessageBox.warning(self, "Wipe Traces", msg)

    def _update_harness_gui(self) -> None:
        self.tabs.setCurrentIndex(2)
        self._run_cli_console(["update"])

    # ----- Data reload -----

    def _reload_agents(self, select_id: Optional[str] = None) -> None:
        self.skills = load_skills()
        self.agents = load_agents()

        # Rebuild skill checkboxes cleanly
        while self.skills_layout.count():
            item = self.skills_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.skill_checks.clear()
        for skill in self.skills:
            cb = QCheckBox(skill)
            self.skill_checks[skill] = cb
            self.skills_layout.addWidget(cb)

        self.agent_table.setRowCount(len(self.agents))
        target_row = 0
        for row, ag in enumerate(self.agents):
            if select_id and ag["id"] == select_id:
                target_row = row
            self.agent_table.setItem(row, 0, QTableWidgetItem(ag["name"]))
            self.agent_table.setItem(row, 1, QTableWidgetItem(ag["mode"]))
            self.agent_table.setItem(row, 2, QTableWidgetItem(f"{ag['temperature']:.2f}"))
            self.agent_table.setItem(row, 3, QTableWidgetItem(str(ag["max_tokens"])))
            self.agent_table.setItem(row, 4, QTableWidgetItem(", ".join(ag["skills"])))
        if self.agents:
            self.agent_table.selectRow(target_row)

    def reload_all(self) -> None:
        self.cfg = hc.load_env_vars()
        models_dir = hc.get_models_dir(self.cfg)
        installed = [m for m in hs.LOCAL_MODELS if hs.is_model_installed(m, models_dir)]

        # Projects
        self.launch_project.blockSignals(True)
        self.launch_project.clear()
        labels, paths, _ = hc.discover_projects()
        for lbl, p in zip(labels, paths):
            self.launch_project.addItem(f"{lbl}  ({p})", str(p))
        self.launch_project.blockSignals(False)

        # Stack
        active_stack = hc.get_agent_stack(self.cfg)
        for combo in (self.launch_stack, self.set_stack):
            idx = combo.findData(active_stack)
            if idx >= 0:
                combo.setCurrentIndex(idx)
        self._on_launch_stack_changed()

        # Models dropdowns + table
        saved_model = self.cfg.get("LOCAL_MODEL_ID", "")
        for combo, include_auto in ((self.launch_local_model, True), (self.set_local_model, True)):
            combo.blockSignals(True)
            combo.clear()
            if include_auto:
                combo.addItem("(auto — default local model)", "")
            for m in installed:
                combo.addItem(f"{m['id']}  —  {m['label']} ({m['size_gib']:.2f} GiB)", m["id"])
            idx = combo.findData(saved_model)
            combo.setCurrentIndex(idx if idx >= 0 else 0)
            combo.blockSignals(False)

        self.models_table.setRowCount(len(installed))
        for row, m in enumerate(installed):
            self.models_table.setItem(row, 0, QTableWidgetItem(m["id"]))
            self.models_table.setItem(row, 1, QTableWidgetItem(m["label"]))
            self.models_table.setItem(row, 2, QTableWidgetItem(m.get("tier", "")))
            self.models_table.setItem(row, 3, QTableWidgetItem(f"{m['size_gib']:.2f} GiB"))
            self.models_table.setItem(row, 4, QTableWidgetItem(m.get("role", "")))

        # Hardware
        hw_prof = hw.load_hardware_profile()
        self.hw_label.setText(
            f"Hardware: {hs.hardware_summary(hw_prof)}" if hw_prof else "Hardware: not benchmarked yet (click Run Hardware Bench)"
        )

        # API Profiles
        profiles = hc.get_saved_api_profiles()
        self.launch_api_profile.blockSignals(True)
        self.launch_api_profile.clear()
        self.launch_api_profile.addItem("(default saved profile)", "")
        summary_lines: list[str] = []
        for p in profiles:
            pid = p.get("id") or p.get("name", "")
            label = f"{p.get('name', pid)}  ({p.get('model', '')})"
            self.launch_api_profile.addItem(label, pid)
            summary_lines.append(f"• {p.get('name', pid)} — {p.get('model', '')} @ {p.get('base_url', '')}")
        self.launch_api_profile.blockSignals(False)
        self.api_summary_label.setText("\n".join(summary_lines) if summary_lines else "No saved API profiles yet.")

        # Settings fields
        iface_idx = self.set_interface.findData(hc.get_interface(self.cfg))
        if iface_idx >= 0:
            self.set_interface.setCurrentIndex(iface_idx)
        comp_idx = self.set_compute.findData(hc.get_compute_mode(self.cfg))
        if comp_idx >= 0:
            self.set_compute.setCurrentIndex(comp_idx)
        self.set_projects_dir.setText(str(hc.get_projects_dir(self.cfg)))
        self.set_models_dir.setText(str(models_dir))

        self._reload_agents()
        self._update_launch_preview()
        self.status.showMessage(f"Loaded {len(self.agents)} agents, {len(self.skills)} skills, {len(installed)} installed models.", 3000)


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(INDUSTRIAL_QSS)
    win = HarnessMainWindow()
    win.show()
    rc = app.exec()
    return 42 if win.switch_to_cli_requested else rc


if __name__ == "__main__":
    raise SystemExit(main())
