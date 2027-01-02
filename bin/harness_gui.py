#!/usr/bin/env python3
"""Standalone native Qt 6 (PySide6) desktop GUI for Harness.

Industrial, functional desktop control panel that directly imports Harness's
Python launcher modules (harness_cli, harness_setup, harness_hw) with zero
web server, browser, or Node.js overhead.
"""

from __future__ import annotations

import atexit
import copy
from functools import partial
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

_QT_ERROR = ""
try:
    from PySide6.QtCore import QDate, QEvent, QPoint, QProcess, QProcessEnvironment, Qt, QThread, QTime, QTimer, Signal, QUrl
    from PySide6.QtGui import QColor, QDesktopServices, QIcon, QKeyEvent, QPixmap, QTextCursor
    from PySide6.QtWidgets import (
        QApplication,
        QButtonGroup,
        QCheckBox,
        QComboBox,
        QDateEdit,
        QDialog,
        QDialogButtonBox,
        QDoubleSpinBox,
        QFileDialog,
        QFormLayout,
        QFrame,
        QGridLayout,
        QGroupBox,
        QHBoxLayout,
        QHeaderView,
        QInputDialog,
        QLabel,
        QLineEdit,
        QListWidget,
        QListWidgetItem,
        QMainWindow,
        QMessageBox,
        QPlainTextEdit,
        QProgressBar,
        QPushButton,
        QRadioButton,
        QScrollArea,
        QSizePolicy,
        QSpinBox,
        QSplitter,
        QStackedWidget,
        QStatusBar,
        QTableWidget,
        QTableWidgetItem,
        QTabWidget,
        QTimeEdit,
        QToolTip,
        QVBoxLayout,
        QWidget,
    )
except (ImportError, OSError) as _qt_exc:
    # Leave pure editor helpers importable on machines without the desktop dependencies.
    _QT_ERROR = str(_qt_exc) or "PySide6 unavailable"
    QLabel = QDialog = QThread = QWidget = QMainWindow = object

    def Signal(*args):
        return None


import harness_cli as hc  # noqa: E402
import harness_hw as hw  # noqa: E402
import harness_plugins as hp  # noqa: E402
import harness_schedule as hsched  # noqa: E402
import harness_setup as hs  # noqa: E402
from harness_cli import format_rule as _format_rule  # noqa: E402
from harness_cli import read_rules as _read_rules  # noqa: E402
from harness_cli import split_agent as _split_agent  # noqa: E402
from harness_cli import unquote_yaml as _unquote  # noqa: E402

WORKSPACE = hc.WORKSPACE
AGENTS_DIR = WORKSPACE / ".opencode" / "agents"
SKILLS_DIR = WORKSPACE / ".opencode" / "skills"

MEMORY_PROBE_SECS = 5.0

COMPUTE_MODES = (
    ("Auto (Optimal)", "auto"),
    ("GPU only", "gpu"),
    ("Combined (GPU + RAM)", "combined"),
    ("CPU only", "cpu"),
)

TOOL_CATEGORIES = [
    ("Read & Inspect", ["read", "glob", "grep", "question"]),
    ("Write & Execute", ["edit", "shell"]),
    ("Web & MCP", ["websearch", "webfetch", "duckduckgo_*", "fetch_*"]),
]
EDITABLE_TOOLS = [tool for _, tools in TOOL_CATEGORIES for tool in tools]
UTILITY_AGENTS = ("Prompter", "Session Trace")  # available in stacks, rarely the lead
CUSTOM_STACK_SENTINEL = "__custom__"
NEW_AGENT_SENTINEL = "__new_agent__"
DEFAULT_CUSTOM_TEMPLATE = ("chief-of-staff", "developer", "reviewer")
ENV_GUARDED_TOOLS = {"read", "glob", "grep", "edit"}
ENV_RULES = [
    ("*.env", "deny"),
    ("*.env.*", "deny"),
    ("*.env.example", "allow"),
]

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
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QTimeEdit, QPlainTextEdit {
    background-color: #111318;
    border: 1px solid #303644;
    padding: 5px 8px;
    color: #e6ebf4;
    selection-background-color: #365ea6;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QDateEdit:focus, QTimeEdit:focus, QPlainTextEdit:focus {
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
QPushButton#primary:disabled {
    background-color: #1f2a3f;
    border-color: #2a364d;
    color: #6b768c;
}
QPushButton#danger {
    background-color: #5c2329;
    border-color: #7d323a;
    color: #f8d7da;
}
QPushButton#danger:hover {
    background-color: #722b33;
}
QPushButton#danger:disabled {
    background-color: #291c1e;
    border-color: #3a2629;
    color: #6e5a5d;
}
QLabel#muted {
    color: #8f99ab;
}
QLabel#mutedSmall {
    color: #8f99ab;
    font-size: 11px;
}
QLabel#sectionMuted {
    color: #8f99ab;
    font-weight: 600;
    font-size: 12px;
}
QLabel#strongLabel {
    font-weight: 700;
    color: #eef2f8;
}
QLabel#banner {
    padding: 6px 8px;
    background-color: #111318;
    border: 1px solid #2b303b;
    color: #a9b4c7;
}
QLabel#bannerWarn {
    padding: 5px 8px;
    background-color: #332419;
    border: 1px solid #8a5a2b;
    color: #f5c98e;
    font-size: 12px;
}
QListWidget {
    background-color: #111318;
    border: 1px solid #2b303b;
}
QListWidget::item:selected {
    background-color: #28467a;
    color: #ffffff;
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
QCheckBox::indicator:indeterminate {
    background-color: #6b4e1d;
    border: 1px solid #d49b3e;
    border-radius: 3px;
}
QCheckBox[scoped="true"]:disabled {
    color: #e6c281;
}
QFrame#emptyCard {
    background-color: #14171d;
    border: 1px solid #2b303b;
    border-radius: 4px;
}
QFrame#starterRow {
    background-color: #191d25;
    border: 1px solid #2b303b;
    border-radius: 4px;
}
QFrame#emptyCard QLabel, QFrame#starterRow QLabel {
    background-color: transparent;
}
QPlainTextEdit#cmdPreview {
    background-color: #14171d;
    color: #c8d2e3;
    font-family: monospace;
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

HARNESS_THEME_QSS = """
QMainWindow, QWidget {
    background-color: #0D0B1A;
    color: #F5F7FF;
    font-family: "Inter", "Segoe UI", "Ubuntu", sans-serif;
    font-size: 13px;
}
QTabWidget::pane {
    border: 1px solid #2D2357;
    background-color: #14102A;
    top: -1px;
}
QTabBar::tab {
    background-color: #0D0B1A;
    color: #A69EC9;
    border: 1px solid #2D2357;
    border-bottom: none;
    padding: 7px 16px;
    margin-right: 2px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #14102A;
    color: #F5F7FF;
    border-bottom: 2px solid #5CECC0;
}
QTabBar::tab:hover:!selected {
    background-color: #1B1536;
    color: #F5F7FF;
}
QGroupBox {
    border: 1px solid #2D2357;
    border-radius: 4px;
    margin-top: 10px;
    padding: 12px 10px 10px 10px;
    font-weight: 600;
    color: #A69EC9;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
    color: #A69EC9;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QTimeEdit, QPlainTextEdit {
    background-color: #14102A;
    border: 1px solid #2D2357;
    border-radius: 3px;
    padding: 5px 8px;
    color: #F5F7FF;
    selection-background-color: #7C5CFF;
    selection-color: #F5F7FF;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QDateEdit:focus, QTimeEdit:focus, QPlainTextEdit:focus {
    border: 1px solid #5CECC0;
}
QLineEdit:read-only {
    background-color: #110D22;
    color: #A69EC9;
}
QComboBox QAbstractItemView {
    background-color: #14102A;
    color: #F5F7FF;
    border: 1px solid #2D2357;
    selection-background-color: #2D2357;
    selection-color: #5CECC0;
}
QPushButton {
    background-color: #1B1536;
    border: 1px solid #2D2357;
    border-radius: 4px;
    padding: 6px 14px;
    color: #F5F7FF;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #241C47;
    border-color: #7C5CFF;
}
QPushButton:pressed {
    background-color: #14102A;
}
QPushButton:disabled {
    background-color: #14102A;
    color: #5B527F;
    border-color: #221B42;
}
QPushButton#primary {
    background-color: #5CECC0;
    border: 1px solid #6FF7C7;
    color: #0D0B1A;
    font-weight: 700;
}
QPushButton#primary:hover {
    background-color: #6FF7C7;
    border-color: #6FF7C7;
    color: #0D0B1A;
}
QPushButton#primary:pressed {
    background-color: #47D4A9;
    color: #0D0B1A;
}
QPushButton#primary:disabled {
    background-color: #1E2E35;
    border-color: #2D2357;
    color: #5B527F;
}
QPushButton#danger {
    background-color: #3D1622;
    border: 1px solid #f85149;
    color: #FFD8D6;
}
QPushButton#danger:hover {
    background-color: #521D2C;
    border-color: #ff6b63;
    color: #ffffff;
}
QPushButton#danger:disabled {
    background-color: #21121B;
    border: 1px solid #44232E;
    color: #6B5360;
}
QLabel#muted {
    color: #A69EC9;
}
QLabel#mutedSmall {
    color: #A69EC9;
    font-size: 11px;
}
QLabel#sectionMuted {
    color: #A69EC9;
    font-weight: 600;
    font-size: 12px;
}
QLabel#strongLabel {
    font-weight: 700;
    color: #F5F7FF;
}
QLabel#banner {
    padding: 6px 8px;
    background-color: #14102A;
    border: 1px solid #2D2357;
    color: #A69EC9;
}
QLabel#bannerWarn {
    padding: 5px 8px;
    background-color: #2E1F1A;
    border: 1px solid #E3A052;
    color: #FFD8A8;
    font-size: 12px;
}
QListWidget {
    background-color: #14102A;
    border: 1px solid #2D2357;
}
QListWidget::item:selected {
    background-color: #2D2357;
    color: #5CECC0;
}
QTableWidget {
    background-color: #14102A;
    alternate-background-color: #181332;
    border: 1px solid #2D2357;
    gridline-color: #231B45;
    selection-background-color: #2D2357;
    selection-color: #F5F7FF;
}
QHeaderView::section {
    background-color: #1B1536;
    color: #A69EC9;
    padding: 5px 8px;
    border: none;
    border-right: 1px solid #2D2357;
    border-bottom: 1px solid #2D2357;
    font-weight: 600;
}
QCheckBox {
    spacing: 6px;
}
QCheckBox:disabled {
    color: #5B527F;
}
QCheckBox::indicator {
    width: 15px;
    height: 15px;
    border: 1px solid #2D2357;
    border-radius: 3px;
    background-color: #14102A;
}
QCheckBox::indicator:hover {
    border-color: #7C5CFF;
}
QCheckBox::indicator:checked {
    background-color: #5CECC0;
    border-color: #6FF7C7;
}
QCheckBox::indicator:indeterminate {
    background-color: #4A3520;
    border: 1px solid #E3A052;
    border-radius: 3px;
}
QCheckBox[scoped="true"]:disabled {
    color: #F0C484;
}
QFrame#emptyCard {
    background-color: #110D22;
    border: 1px solid #2D2357;
    border-radius: 4px;
}
QFrame#starterRow {
    background-color: #181332;
    border: 1px solid #2D2357;
    border-radius: 4px;
}
QFrame#emptyCard QLabel, QFrame#starterRow QLabel {
    background-color: transparent;
}
QPlainTextEdit#cmdPreview {
    background-color: #110D22;
    color: #D2CCE8;
    font-family: monospace;
}
QRadioButton::indicator {
    width: 14px;
    height: 14px;
    border: 1px solid #2D2357;
    border-radius: 7px;
    background-color: #14102A;
}
QRadioButton::indicator:hover {
    border-color: #7C5CFF;
}
QRadioButton::indicator:checked {
    background-color: #5CECC0;
    border-color: #6FF7C7;
}
QStatusBar {
    background-color: #0B0918;
    border-top: 1px solid #2D2357;
    color: #A69EC9;
}
QToolTip {
    background-color: #14102A;
    color: #F5F7FF;
    border: 1px solid #7C5CFF;
    padding: 6px 8px;
}
QLabel#infoBadge {
    background-color: #1B1536;
    color: #5CECC0;
    border: 1px solid #7C5CFF;
    border-radius: 9px;
    font-weight: 700;
    font-size: 11px;
}
QLabel#infoBadge:hover {
    background-color: #2D2357;
    border-color: #5CECC0;
    color: #F5F7FF;
}
"""


def get_theme_qss(theme_id: str) -> str:
    return INDUSTRIAL_QSS if (theme_id or "").strip().lower() == "industrial" else HARNESS_THEME_QSS


def apply_theme(theme_id: str) -> None:
    """Restyling touches every widget, so do it only when the theme really changes."""
    app = QApplication.instance()
    qss = get_theme_qss(theme_id)
    if app is not None and app.styleSheet() != qss:
        app.setStyleSheet(qss)


# ---------------------------------------------------------------------------
# Agent markdown frontmatter reader/writer (preserves body, scoped rules, env)
# ---------------------------------------------------------------------------


def _allows(rules: list[dict], action: str) -> list[dict]:
    return [r for r in rules if r.get("action") == action and r.get("effect") == "allow"]


def load_skills() -> list[str]:
    if not SKILLS_DIR.is_dir():
        return []
    return sorted(
        d.name for d in SKILLS_DIR.iterdir() if d.is_dir() and (d / "SKILL.md").is_file()
    )


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")[:64]


def _available_agent_names() -> list[str]:
    fn = getattr(hc, "get_available_agent_names", None)
    if callable(fn):
        try:
            names = [str(n).strip() for n in fn() if str(n).strip()]
            if names:
                return names
        except Exception:
            pass
    if AGENTS_DIR.is_dir():
        return sorted(p.stem for p in AGENTS_DIR.glob("*.md"))
    return []


def _agent_slug_maps(agents: list[dict]) -> tuple[dict[str, str], dict[str, str]]:
    """Return (slug_to_name, name_to_slug) maps for loaded agents."""
    slug_to_name = {a["id"]: a["name"] for a in agents if a.get("id")}
    name_to_slug = {a["name"]: a["id"] for a in agents if a.get("id") and a.get("name")}
    return slug_to_name, name_to_slug


def _resolve_editor_stack_routes(
    spec: dict,
    name_to_slug: dict[str, str],
    preferred_api_route: str,
) -> dict[str, str]:
    """Compute lossless route choices for the inline custom stack editor."""
    raw_active = list(spec.get("active_agents") or ())
    active = list(dict.fromkeys(_canonical_agent_id(a, name_to_slug) for a in raw_active))
    canonical_api = {_canonical_agent_id(a, name_to_slug) for a in (spec.get("api_agents") or ())}
    saved_models = spec.get("agent_models")
    routes: dict[str, str] = {}
    if isinstance(saved_models, dict):
        canon_saved = {_canonical_agent_id(k, name_to_slug): str(v or "local") for k, v in saved_models.items()}
        for slug in active:
            route = canon_saved.get(slug, "local")
            if route.casefold() == "api:active":
                route = preferred_api_route
            routes[slug] = route
    else:
        for slug in active:
            routes[slug] = preferred_api_route if slug in canonical_api else "local"
    return routes


def _compute_inline_local_slots(
    prev_spec: Optional[dict],
    agent_models: dict[str, str],
    max_slots: int,
) -> int:
    """Preserve saved local_slots when editing an existing stack; default to local agent count for new stacks."""
    local_count = sum(1 for route in agent_models.values() if route == "local")
    if prev_spec and isinstance(prev_spec.get("local_slots"), int):
        cap = max(1, local_count)
        return max(1, min(max_slots, prev_spec["local_slots"], cap))
    return min(max_slots, max(1, local_count))


def _canonical_agent_id(raw: str, name_to_slug: dict[str, str]) -> str:
    cleaned = str(raw or "").strip()
    base, sep, suffix = cleaned.partition("#")
    if sep and suffix.isdigit():
        n = int(suffix)
        if n >= 1:
            canon_base = name_to_slug.get(base.strip(), base.strip())
            return canon_base if n == 1 else f"{canon_base}#{n}"
    return name_to_slug.get(cleaned, cleaned)


def _short_endpoint_url(raw_url: str) -> str:
    """Return scheme://host only, stripping embedded credentials, path, query, and fragment."""
    cleaned = str(raw_url or "").strip()
    if not cleaned:
        return "(none)"
    try:
        parsed = urllib.parse.urlsplit(cleaned)
        if parsed.scheme in ("http", "https") and parsed.hostname:
            host = parsed.hostname
            if parsed.port:
                host = f"{host}:{parsed.port}"
            return f"{parsed.scheme}://{host}"
    except ValueError:
        pass
    return "(custom endpoint)"


def _format_cli_command(args: list[str]) -> str:
    if hs.IS_WINDOWS:
        return subprocess.list2cmdline(["Harness.bat", *args])
    return " ".join(["harness", *(shlex.quote(a) for a in args)])


def _is_broad_allow_rule(rule: dict) -> bool:
    if rule.get("effect") != "allow":
        return False
    action = str(rule.get("action") or "")
    resource = str(rule.get("resource") or "")
    broad_res = hc._is_broad_wildcard(resource) if hasattr(hc, "_is_broad_wildcard") else (resource.strip() == "*")
    if action == "*" or "*" in action or "?" in action:
        return action not in EDITABLE_TOOLS
    if action in ("subagent", "external_directory") and ("*" in resource or "?" in resource or broad_res):
        return True
    if action not in EDITABLE_TOOLS and action != "skill" and action != "subagent":
        return True
    return False


def _is_hard_dangerous_rule(action: str, resource: str, effect: str) -> bool:
    broad_res = hc._is_broad_wildcard(resource) if hasattr(hc, "_is_broad_wildcard") else (resource.strip() == "*")
    return effect == "allow" and (
        (action == "*" and broad_res) or (action == "subagent" and broad_res)
    )


def _missing_env_denies(rules: list[dict]) -> list[str]:
    missing: list[str] = []
    for tool in ("read", "glob", "grep", "edit"):
        has_allow = any(
            r.get("action") == tool and r.get("effect") == "allow" and r.get("resource") == "*"
            for r in rules
        )
        if not has_allow:
            continue
        denied = {
            r.get("resource") for r in rules if r.get("action") == tool and r.get("effect") == "deny"
        }
        if "*.env" not in denied or "*.env.*" not in denied:
            missing.append(tool)
    return missing


UTILITY_ROLES = {"Prompter", "Session Trace", "prompter", "session-trace"}


def _format_scoped_resources(resources: list[str]) -> str:
    """Compact human-readable summary of scoped resource patterns (e.g. 'TASKS.md only')."""
    cleaned = [r.strip() for r in resources if r and r.strip()]
    if not cleaned:
        return "scoped"
    deduped: list[str] = []
    seen: set[str] = set()
    for res in cleaned:
        base = res[2:] if res.startswith("*/") else res
        if base in seen:
            continue
        seen.add(base)
        deduped.append(base)
    if len(deduped) == 1:
        return f"{deduped[0]} only"
    if len(deduped) == 2:
        return f"{deduped[0]}, {deduped[1]} only"
    return f"{deduped[0]}, {deduped[1]} +{len(deduped) - 2} more"


def _parse_agent(path: Path) -> dict:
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
    scoped_tool_resources = {
        t: [str(r.get("resource") or "") for r in _allows(rules, t) if str(r.get("resource") or "")]
        for t in scoped
    }
    broad_rules = [
        (str(r.get("action") or ""), str(r.get("resource") or ""))
        for r in rules
        if _is_broad_allow_rule(r)
    ]
    hard_rules = [
        (str(r.get("action") or ""), str(r.get("resource") or ""))
        for r in rules
        if _is_hard_dangerous_rule(
            str(r.get("action") or ""), str(r.get("resource") or ""), str(r.get("effect") or "")
        )
    ]
    temp_s = _get(r"^\s+temperature:\s*(.+)$")
    tok_s = _get(r"^\s+max_tokens:\s*(.+)$")
    return {
        "id": path.stem,
        "name": _get(r"^name:\s*(.+)$") or path.stem,
        "description": _get(r"^description:\s*(.+)$"),
        "mode": _get(r"^mode:\s*(.+)$") or "subagent",
        "path": path,
        "temperature": float(temp_s) if temp_s else 0.4,
        "max_tokens": int(tok_s) if tok_s else 4096,
        "tools": tools,
        "scoped_tools": scoped,
        "scoped_tool_resources": scoped_tool_resources,
        "skills": [r.get("resource", "") for r in _allows(rules, "skill")],
        "broad_rules": broad_rules,
        "hard_rules": hard_rules,
        "missing_env_denies": _missing_env_denies(rules),
        "error": "",
    }


_AGENT_CACHE: dict[Path, tuple[tuple, dict]] = {}


def _cached_agent(path: Path) -> dict:
    """Parsed agent file, parsed again only after the file changes."""
    st = path.stat()
    identity = (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    known = _AGENT_CACHE.get(path)
    if known is None or known[0] != identity:
        known = _AGENT_CACHE[path] = (identity, _parse_agent(path))
    return copy.deepcopy(known[1])


def load_agents() -> list[dict]:
    if not AGENTS_DIR.is_dir():
        return []
    result: list[dict] = []
    for path in sorted(AGENTS_DIR.glob("*.md")):
        try:
            result.append(_cached_agent(path))
        except (OSError, ValueError) as exc:
            result.append(
                {
                    "id": path.stem,
                    "name": path.stem,
                    "description": f"Could not parse this file: {exc}",
                    "mode": "invalid",
                    "path": path,
                    "temperature": 0.4,
                    "max_tokens": 4096,
                    "tools": [],
                    "scoped_tools": [],
                    "scoped_tool_resources": {},
                    "skills": [],
                    "broad_rules": [],
                    "hard_rules": [],
                    "missing_env_denies": [],
                    "error": str(exc),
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
    revoke_rules: Optional[set[tuple[str, str]]] = None,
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

    if revoke_rules:
        rules = [
            r
            for r in rules
            if not (
                r.get("effect") == "allow"
                and (str(r.get("action") or ""), str(r.get("resource") or "")) in revoke_rules
            )
        ]

    for tool in EDITABLE_TOOLS:
        if tool in agent["scoped_tools"]:
            continue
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

    if path.resolve().parent == AGENTS_DIR.resolve():
        hc.lint_markdown(path, updated)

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


def _child_qprocess_env(extra: Optional[dict[str, str]] = None) -> QProcessEnvironment:
    qenv = QProcessEnvironment()
    for k, v in hs.augmented_env(hw.child_env(extra)).items():
        qenv.insert(k, v)
    return qenv


def spawn_in_terminal(args: list[str], cwd: Optional[Path] = None) -> tuple[bool, str]:
    cmd = _harness_argv(args)
    work_dir = str(cwd or WORKSPACE)
    env = hs.augmented_env(hw.child_env())
    if hs.IS_WINDOWS:
        try:
            subprocess.Popen(
                cmd,
                cwd=work_dir,
                env=env,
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
        exe = shutil.which(term, path=env.get("PATH"))
        if exe:
            candidates.append([exe, *flag])
    for term_cmd in candidates:
        try:
            subprocess.Popen(term_cmd, cwd=work_dir, env=env, start_new_session=True)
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
# Creation and stack-management dialogs
# ---------------------------------------------------------------------------


class NewAgentDialog(QDialog):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("New Agent")
        self.setMinimumWidth(460)
        self.created_id = ""

        form = QFormLayout(self)
        self.agent_id = QLineEdit()
        self.agent_id.setPlaceholderText("doc-checker")
        self.agent_name = QLineEdit()
        self.agent_name.setPlaceholderText("(defaults to the ID)")
        self.mode = QComboBox()
        self.mode.addItem("subagent (delegated by a primary agent)", "subagent")
        self.mode.addItem("primary (can lead a stack)", "primary")
        self.desc = QLineEdit()
        self.skill = QLineEdit()
        self.skill.setPlaceholderText("optional, e.g. doc-checking")
        form.addRow("Agent ID:", self.agent_id)
        form.addRow("Name:", self.agent_name)
        form.addRow("Mode:", self.mode)
        form.addRow("Description:", self.desc)
        form.addRow("Starter Skill:", self.skill)
        note = QLabel("Starts with all tools denied. Grant tools under Agents → Settings, then add it to a custom stack.")
        note.setWordWrap(True)
        note.setObjectName("muted")
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def accept(self) -> None:
        agent_id = self.agent_id.text().strip()
        try:
            hc.create_agent(
                agent_id,
                self.agent_name.text().strip() or agent_id,
                self.mode.currentData(),
                self.desc.text(),
                self.skill.text(),
            )
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Create Agent Failed", str(exc))
            return
        self.created_id = agent_id
        super().accept()


class NewSkillDialog(QDialog):
    def __init__(self, parent: QWidget, agent: Optional[dict]) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add Skill (.md)")
        self.setMinimumWidth(460)
        self.agent = agent
        self.created_path: Optional[Path] = None

        form = QFormLayout(self)
        self.skill = QLineEdit()
        self.skill.setPlaceholderText("release-notes")
        self.desc = QLineEdit()
        self.desc.setPlaceholderText("Use when ...")
        form.addRow("Skill Name:", self.skill)
        form.addRow("Description:", self.desc)
        self.attach = QCheckBox(f"Attach to {agent['name']}" if agent else "Attach to selected agent")
        usable = bool(agent and not agent["error"])
        self.attach.setEnabled(usable)
        self.attach.setChecked(usable)
        form.addRow(self.attach)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def accept(self) -> None:
        name = self.skill.text().strip()
        try:
            path = hc.create_skill(name, self.desc.text())
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Create Skill Failed", str(exc))
            return
        if self.attach.isChecked() and self.agent:
            try:
                hc.attach_skill_to_agent(self.agent["path"], name)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "Attach Failed", f"Skill created but not attached: {exc}")
        self.created_path = path
        super().accept()


class _ApiModelProbeThread(QThread):
    finished_probe = Signal(bool, list, str)

    def __init__(self, base_url: str, api_key: str) -> None:
        super().__init__()
        self.base_url = base_url
        self.api_key = api_key

    def run(self) -> None:
        try:
            ok, models, msg = hc.probe_api_models(self.base_url, self.api_key, limit=None)
        except Exception as exc:
            ok, models, msg = False, [], str(exc) or type(exc).__name__
        # Provider and transport errors can echo the credential.
        self.finished_probe.emit(bool(ok), list(models), hsched.redact_output(str(msg), [self.api_key]))


class ApiProfileManagerDialog(QDialog):
    """Native GUI manager for saved OpenAI-compatible Cloud API profiles."""

    _PRESETS = (
        ("Custom URL...", ""),
        ("OpenRouter", "https://openrouter.ai/api/v1"),
        ("Google AI Studio (Gemini)", "https://generativelanguage.googleapis.com/v1beta/openai"),
        ("Groq", "https://api.groq.com/openai/v1"),
        ("NVIDIA NIM", "https://integrate.api.nvidia.com/v1"),
        ("Cerebras", "https://api.cerebras.ai/v1"),
        ("SambaNova", "https://api.sambanova.ai/v1"),
    )

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("API Profiles")
        self.resize(900, 580)
        self.setMinimumSize(760, 500)
        self._profiles: list[dict] = []
        self._active_id = ""
        self._editing_id = ""
        self._all_fetched_models: list[str] = []
        self._probe_thread: Optional[_ApiModelProbeThread] = None

        root = QHBoxLayout(self)

        left = QVBoxLayout()
        left.addWidget(QLabel("Saved API Profiles"))
        self.profile_list = QListWidget()
        self.profile_list.setFixedWidth(250)
        self.profile_list.currentItemChanged.connect(self._on_profile_selected)
        left.addWidget(self.profile_list, 1)

        left_btns = QHBoxLayout()
        self.btn_new = QPushButton("+ New")
        self.btn_new.clicked.connect(self._start_new)
        self.btn_default = QPushButton("Set Default")
        self.btn_default.clicked.connect(self._set_default)
        self.btn_delete = QPushButton("Delete")
        self.btn_delete.setObjectName("danger")
        self.btn_delete.clicked.connect(self._delete_selected)
        left_btns.addWidget(self.btn_new)
        left_btns.addWidget(self.btn_default)
        left_btns.addWidget(self.btn_delete)
        left.addLayout(left_btns)
        root.addLayout(left)

        right = QVBoxLayout()
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)

        self.preset_combo = QComboBox()
        for label, url in self._PRESETS:
            self.preset_combo.addItem(label, url)
        self.preset_combo.activated.connect(self._on_preset_chosen)
        form.addRow("Provider Preset:", self.preset_combo)

        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("https://openrouter.ai/api/v1")
        form.addRow("Base URL:", self.url_edit)

        key_row = QHBoxLayout()
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.Password)
        self.key_edit.setPlaceholderText("Paste API key (leave blank when editing to keep saved key)")
        self.btn_show_key = QPushButton("Show")
        self.btn_show_key.setCheckable(True)
        self.btn_show_key.toggled.connect(
            lambda checked: (
                self.key_edit.setEchoMode(QLineEdit.Normal if checked else QLineEdit.Password),
                self.btn_show_key.setText("Hide" if checked else "Show"),
            )
        )
        key_row.addWidget(self.key_edit, 1)
        key_row.addWidget(self.btn_show_key)
        form.addRow("API Key:", key_row)

        self.model_edit = QLineEdit()
        self.model_edit.setPlaceholderText("Type Model ID directly (e.g. z-ai/glm-5.3:free) or browse below")
        form.addRow("Model ID:", self.model_edit)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Optional display name (auto-generated if blank)")
        form.addRow("Profile Name:", self.name_edit)
        right.addLayout(form)

        browse_box = QGroupBox("Optional: Test Connection && Browse Models")
        browse_layout = QVBoxLayout(browse_box)
        probe_row = QHBoxLayout()
        self.btn_probe = QPushButton("Test Connection && Fetch Models")
        self.btn_probe.clicked.connect(self._probe_models)
        self.probe_status = QLabel("Optional — type a Model ID above directly, or click to browse all models from this endpoint.")
        self.probe_status.setWordWrap(True)
        self.probe_status.setObjectName("mutedSmall")
        probe_row.addWidget(self.btn_probe)
        probe_row.addWidget(self.probe_status, 1)
        browse_layout.addLayout(probe_row)

        self.model_filter = QLineEdit()
        self.model_filter.setPlaceholderText("Filter fetched models (e.g. :free, glm, deepseek, gemini)...")
        self.model_filter.textChanged.connect(self._apply_model_filter)
        browse_layout.addWidget(self.model_filter)

        self.model_list = QListWidget()
        self.model_list.setSelectionMode(QListWidget.ExtendedSelection)
        self.model_list.itemClicked.connect(self._on_model_clicked)
        self.model_list.itemDoubleClicked.connect(self._on_model_clicked)
        browse_layout.addWidget(self.model_list, 1)
        right.addWidget(browse_box, 1)

        actions = QHBoxLayout()
        self.btn_save = QPushButton("Save Profile")
        self.btn_save.setObjectName("primary")
        self.btn_save.clicked.connect(self._save_profile)
        self.btn_save_multi = QPushButton("Save Selected Models")
        self.btn_save_multi.setToolTip("Save one profile for each model highlighted in the list above.")
        self.btn_save_multi.clicked.connect(self._save_selected_models)
        self.btn_save_multi.setEnabled(False)
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.accept)
        actions.addWidget(self.btn_save)
        actions.addWidget(self.btn_save_multi)
        actions.addStretch(1)
        actions.addWidget(btn_close)
        right.addLayout(actions)
        root.addLayout(right, 1)

        self._reload_profiles()
        if not self._profiles:
            self._start_new()

    def _reload_profiles(self, select_id: str = "") -> None:
        store = hc.load_api_profiles()
        self._profiles = list(store.get("profiles") or [])
        self._active_id = str(store.get("active_id") or "")
        self.profile_list.blockSignals(True)
        self.profile_list.clear()
        target_row = -1
        for idx, p in enumerate(self._profiles):
            pid = p.get("id", "")
            star = "★ " if pid == self._active_id else ""
            item = QListWidgetItem(f"{star}{p.get('name', pid)}\n  {p.get('model', '')}")
            item.setData(Qt.UserRole, pid)
            self.profile_list.addItem(item)
            if select_id and pid == select_id:
                target_row = idx
        self.profile_list.blockSignals(False)
        if target_row >= 0:
            self.profile_list.setCurrentRow(target_row)
        elif self._profiles:
            self.profile_list.setCurrentRow(0)
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        has_sel = bool(self._editing_id)
        self.btn_default.setEnabled(has_sel and self._editing_id != self._active_id)
        self.btn_delete.setEnabled(has_sel)

    def _on_profile_selected(self, current: Optional[QListWidgetItem], _prev: Optional[QListWidgetItem]) -> None:
        if current is None:
            return
        pid = str(current.data(Qt.UserRole) or "")
        prof = next((p for p in self._profiles if p.get("id") == pid), None)
        if not prof:
            return
        self._editing_id = pid
        self.url_edit.setText(str(prof.get("base_url") or ""))
        self.key_edit.clear()
        self.key_edit.setPlaceholderText("Saved key set — leave blank to keep, or enter new key")
        self.model_edit.setText(str(prof.get("model") or ""))
        self.name_edit.setText(str(prof.get("name") or ""))
        self.preset_combo.setCurrentIndex(0)
        self._sync_buttons()

    def _start_new(self) -> None:
        self.profile_list.blockSignals(True)
        self.profile_list.clearSelection()
        self.profile_list.setCurrentRow(-1)
        self.profile_list.blockSignals(False)
        self._editing_id = ""
        self.preset_combo.setCurrentIndex(0)
        self.url_edit.clear()
        self.key_edit.clear()
        self.key_edit.setPlaceholderText("Paste API key")
        self.model_edit.clear()
        self.name_edit.clear()
        self.url_edit.setFocus()
        self._sync_buttons()

    def _on_preset_chosen(self, idx: int) -> None:
        url = str(self.preset_combo.itemData(idx) or "")
        if url:
            self.url_edit.setText(url)

    def _resolve_effective_key(self, url: str) -> str:
        typed = self.key_edit.text().strip()
        if typed:
            return typed
        if self._editing_id:
            prof = next((p for p in self._profiles if p.get("id") == self._editing_id), None)
            if prof and hc._url_origin(url) == hc._url_origin(str(prof.get("base_url") or "")):
                return str(prof.get("api_key") or "")
        # Reuse saved key for the same endpoint origin if user is adding another model from same provider
        for prof in self._profiles:
            if hc._url_origin(url) == hc._url_origin(str(prof.get("base_url") or "")) and prof.get("api_key"):
                return str(prof["api_key"])
        return ""

    def _probe_models(self) -> None:
        url = self.url_edit.text().strip()
        if not hc.is_valid_http_url(url):
            QMessageBox.warning(self, "Invalid URL", "Base URL must start with http:// or https://.")
            return
        key = self._resolve_effective_key(url)
        if not key:
            QMessageBox.warning(self, "API Key Required", "Enter an API key first to test and fetch models.")
            self.key_edit.setFocus()
            return
        self.btn_probe.setEnabled(False)
        self.probe_status.setText(f"Fetching models from {url.rstrip('/')}/models ...")
        self._probe_url = url
        self._probe_thread = _ApiModelProbeThread(url, key)
        self._probe_thread.finished_probe.connect(self._on_probe_done)
        # Retained globally so closing the dialog cannot destroy a running QThread.
        _start_thread(self._probe_thread)

    def _on_probe_done(self, ok: bool, models: list, msg: str) -> None:
        self.btn_probe.setEnabled(True)
        if self.url_edit.text().strip() != self._probe_url:
            # These results belong to the endpoint that was there when the test started.
            ok, msg = False, "the Base URL changed during the test; run it again."
        self._all_fetched_models = models if ok else []
        self.probe_status.setText(msg if ok else f"Connection failed: {msg}")
        self._apply_model_filter()
        if ok and models:
            self.model_filter.setFocus()

    def _apply_model_filter(self) -> None:
        q = self.model_filter.text().strip().lower()
        self.model_list.clear()
        matched = [m for m in self._all_fetched_models if not q or q in m.lower()]
        for mid in matched:
            self.model_list.addItem(mid)
        self.btn_save_multi.setEnabled(bool(matched))
        if self._all_fetched_models:
            self.probe_status.setText(
                f"Showing {len(matched)} of {len(self._all_fetched_models)} model(s) — click one to fill Model ID."
            )

    def _on_model_clicked(self, item: QListWidgetItem) -> None:
        self.model_edit.setText(item.text().strip())

    def _save_profile(self) -> None:
        url = self.url_edit.text().strip()
        if not hc.is_valid_http_url(url):
            QMessageBox.warning(self, "Invalid URL", "Base URL must start with http:// or https://.")
            self.url_edit.setFocus()
            return
        key = self._resolve_effective_key(url)
        if not key:
            QMessageBox.warning(self, "API Key Required", "Enter an API key for this provider.")
            self.key_edit.setFocus()
            return
        model = self.model_edit.text().strip()
        if not model:
            QMessageBox.warning(self, "Model ID Required", "Enter a Model ID (or click one from the model browser).")
            self.model_edit.setFocus()
            return
        name = self.name_edit.text().strip()
        try:
            saved = hc.upsert_api_profile(
                name=name,
                base_url=url,
                api_key=key,
                model=model,
                profile_id=self._editing_id,
                make_active=True,
            )
        except Exception as exc:
            QMessageBox.warning(self, "Save Failed", str(exc))
            return
        self._reload_profiles(select_id=saved["id"])

    def _save_selected_models(self) -> None:
        items = self.model_list.selectedItems()
        if not items:
            QMessageBox.information(self, "Select Models", "Highlight one or more models in the list first.")
            return
        url = self.url_edit.text().strip()
        key = self._resolve_effective_key(url)
        if not hc.is_valid_http_url(url) or not key:
            QMessageBox.warning(self, "Missing Connection Details", "Enter a valid Base URL and API key first.")
            return
        last_id = ""
        for item in items:
            mid = item.text().strip()
            try:
                saved = hc.upsert_api_profile(
                    name="",
                    base_url=url,
                    api_key=key,
                    model=mid,
                    profile_id="",
                    make_active=True,
                )
                last_id = saved["id"]
            except Exception as exc:
                QMessageBox.warning(self, "Save Failed", f"{mid}: {exc}")
                break
        if last_id:
            self._reload_profiles(select_id=last_id)

    def _set_default(self) -> None:
        if not self._editing_id:
            return
        hc.set_active_api_profile(self._editing_id)
        self._reload_profiles(select_id=self._editing_id)

    def _delete_selected(self) -> None:
        if not self._editing_id:
            return
        if QMessageBox.question(self, "Delete API Profile", f"Delete API profile '{self._editing_id}'?") != QMessageBox.Yes:
            return
        hc.delete_api_profile(self._editing_id)
        self._editing_id = ""
        self._reload_profiles()
        if not self._profiles:
            self._start_new()


class StackManagerDialog(QDialog):
    """Create, edit, and delete custom agent stacks. Stock stacks are view-only."""

    def __init__(self, parent: QWidget, agents: list[dict], select_id: str) -> None:
        super().__init__(parent)
        self.setWindowTitle("Agent Stacks")
        self.resize(820, 560)
        self.setMinimumSize(720, 480)
        self.agents = [a for a in agents if not a["error"]]
        self._slug_to_name, self._name_to_slug = _agent_slug_maps(self.agents)
        self._saved_routes: dict[str, str] = {}
        self._had_agent_models = False
        self.current_id = ""
        self.saved_id = ""
        self._snapshot: dict = {}

        root = QHBoxLayout(self)
        self.stack_list = QListWidget()
        self.stack_list.setFixedWidth(220)
        self.stack_list.currentItemChanged.connect(self._on_stack_picked)
        root.addWidget(self.stack_list)

        right = QVBoxLayout()
        root.addLayout(right, 1)
        form = QFormLayout()
        right.addLayout(form)
        self.f_id = QLineEdit()
        self.f_label = QLineEdit()
        self.f_desc = QLineEdit()
        self.f_desc.setPlaceholderText("(generated if left blank)")
        form.addRow("Stack ID:", self.f_id)
        form.addRow("Label:", self.f_label)
        form.addRow("Short Description:", self.f_desc)

        self.agent_grid = QTableWidget(0, 3)
        self.agent_grid.setHorizontalHeaderLabels(["Agent (check to enable)", "Mode", "Cloud API in hybrid"])
        self.agent_grid.verticalHeader().setVisible(False)
        self.agent_grid.setEditTriggers(QTableWidget.NoEditTriggers)
        self.agent_grid.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.agent_grid.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.agent_grid.itemChanged.connect(lambda _item: self._refresh_default_choices())
        right.addWidget(self.agent_grid, 1)

        opts = QFormLayout()
        right.addLayout(opts)
        self.f_default = QComboBox()
        self.f_slots = QSpinBox()
        self.f_slots.setRange(1, hc.MAX_LOCAL_SLOTS)
        self.f_hybrid = QCheckBox("Supports hybrid mode (selected agents on cloud, the rest local)")
        opts.addRow("Default (primary) Agent:", self.f_default)
        opts.addRow("Local Slots:", self.f_slots)
        opts.addRow(self.f_hybrid)

        row = QHBoxLayout()
        btn_new = QPushButton("New Stack")
        btn_new.clicked.connect(self._new_stack)
        self.btn_dup = QPushButton("Duplicate Row")
        self.btn_dup.setToolTip("Add another independent copy (#2, #3, ...) of the selected agent row")
        self.btn_dup.clicked.connect(self._duplicate_selected_row)
        self.btn_save = QPushButton("Save Stack")
        self.btn_save.setObjectName("primary")
        self.btn_save.clicked.connect(self._save_stack)
        self.btn_delete = QPushButton("Delete")
        self.btn_delete.setObjectName("danger")
        self.btn_delete.clicked.connect(self._delete_stack)
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.reject)
        row.addWidget(btn_new)
        row.addWidget(self.btn_dup)
        row.addWidget(self.btn_save)
        row.addWidget(self.btn_delete)
        row.addStretch(1)
        row.addWidget(btn_close)
        right.addLayout(row)

        self._fill_list(select_id)

    def _fill_list(self, select_id: str) -> None:
        self.stack_list.blockSignals(True)
        self.stack_list.clear()
        target = None
        for sid, spec in hc.get_all_stacks().items():
            item = QListWidgetItem(spec["label"] + ("  (stock, read-only)" if sid in hc.AGENT_STACKS else ""))
            item.setData(Qt.UserRole, sid)
            self.stack_list.addItem(item)
            if sid == select_id:
                target = item
        self.stack_list.setCurrentItem(target or self.stack_list.item(0))
        self.stack_list.blockSignals(False)
        self._show_stack(self.stack_list.currentItem().data(Qt.UserRole))

    def _show_stack(self, stack_id: str) -> None:
        """Load a saved stack into the form; an empty id means a new blank stack."""
        self.current_id = stack_id
        spec = hc.get_all_stacks().get(stack_id) or {
            "label": "",
            "short_desc": "",
            "default_agent": "",
            "active_agents": ("Prompter", "Session Trace"),
            "api_agents": (),
            "local_slots": 1,
            "supports_hybrid": False,
        }
        self.f_id.setText(stack_id)
        self.f_id.setReadOnly(bool(stack_id))
        self.f_label.setText(spec["label"])
        self.f_desc.setText(spec["short_desc"])
        self.f_slots.setValue(spec["local_slots"])
        self.f_hybrid.setChecked(spec["supports_hybrid"])

        editable = stack_id not in hc.AGENT_STACKS
        check_flags = Qt.ItemIsEnabled | Qt.ItemIsUserCheckable if editable else Qt.ItemIsEnabled
        modes = {a["id"]: a["mode"] for a in self.agents}
        raw_active = [str(n) for n in (spec.get("active_agents") or ())]
        raw_api = [str(n) for n in (spec.get("api_agents") or ())]
        active_refs = list(dict.fromkeys(_canonical_agent_id(n, self._name_to_slug) for n in raw_active))
        active_slugs = set(active_refs)
        api_slugs = {_canonical_agent_id(n, self._name_to_slug) for n in raw_api}
        default_slug = _canonical_agent_id(spec.get("default_agent") or "", self._name_to_slug)

        self._saved_media_models = spec.get("media_models")
        self._had_agent_models = isinstance(spec.get("agent_models"), dict)
        self._saved_routes = {}
        if self._had_agent_models:
            for k, v in spec["agent_models"].items():
                slug = _canonical_agent_id(k, self._name_to_slug)
                self._saved_routes[slug] = str(v or "local")

        slugs = list(modes)
        for ref in active_refs:
            base_slug, _num = hc.split_agent_instance(ref)
            if ref not in modes and ref not in slugs:
                # Insert clones right after their base role when present.
                if base_slug in slugs:
                    insert_at = len(slugs)
                    for i, existing_ref in enumerate(slugs):
                        if hc.split_agent_instance(existing_ref)[0] == base_slug:
                            insert_at = i + 1
                    slugs.insert(insert_at, ref)
                else:
                    slugs.append(ref)
        self.agent_grid.blockSignals(True)
        self.agent_grid.setRowCount(len(slugs))
        for row, ref in enumerate(slugs):
            base_slug, inst_num = hc.split_agent_instance(ref)
            display = self._slug_to_name.get(base_slug, base_slug)
            if inst_num >= 2:
                label = f"{display} #{inst_num} ({ref})" if display != base_slug else f"{base_slug} #{inst_num}"
            else:
                label = f"{display} ({base_slug})" if display != base_slug else base_slug
            active = QTableWidgetItem(label)
            active.setData(Qt.UserRole, ref)
            active.setFlags(check_flags)
            active.setCheckState(Qt.Checked if ref in active_slugs else Qt.Unchecked)
            cloud = QTableWidgetItem("")
            cloud.setFlags(check_flags)
            is_api = (
                self._saved_routes.get(ref, "local") != "local"
                if self._had_agent_models
                else ref in api_slugs
            )
            cloud.setCheckState(Qt.Checked if is_api else Qt.Unchecked)
            self.agent_grid.setItem(row, 0, active)
            self.agent_grid.setItem(row, 1, QTableWidgetItem(modes.get(base_slug, "missing")))
            self.agent_grid.setItem(row, 2, cloud)
        self.agent_grid.blockSignals(False)
        self._refresh_default_choices(default_slug)

        for widget in (self.f_label, self.f_desc):
            widget.setReadOnly(not editable)
        for widget in (self.f_default, self.f_slots, self.f_hybrid, self.btn_dup, self.btn_save):
            widget.setEnabled(editable)
        self.btn_delete.setEnabled(editable and bool(stack_id))
        self._snapshot = self._form_values()

    def _duplicate_selected_row(self) -> None:
        if self.current_id in hc.AGENT_STACKS:
            return
        row = self.agent_grid.currentRow()
        if row < 0:
            QMessageBox.information(self, "Duplicate Row", "Select an agent row to duplicate first.")
            return
        src_ref = self._row_slug(row)
        base_slug, _ = hc.split_agent_instance(src_ref)
        existing_refs = [self._row_slug(r) for r in range(self.agent_grid.rowCount())]
        new_ref = hc.next_agent_instance(base_slug, existing_refs)
        _, inst_num = hc.split_agent_instance(new_ref)
        display = self._slug_to_name.get(base_slug, base_slug)
        label = f"{display} #{inst_num} ({new_ref})" if display != base_slug else f"{base_slug} #{inst_num}"
        modes = {a["id"]: a["mode"] for a in self.agents}
        check_flags = Qt.ItemIsEnabled | Qt.ItemIsUserCheckable
        src_cloud_checked = self.agent_grid.item(row, 2).checkState() == Qt.Checked

        insert_at = row + 1
        while insert_at < self.agent_grid.rowCount():
            if hc.split_agent_instance(self._row_slug(insert_at))[0] != base_slug:
                break
            insert_at += 1

        self.agent_grid.blockSignals(True)
        self.agent_grid.insertRow(insert_at)
        active = QTableWidgetItem(label)
        active.setData(Qt.UserRole, new_ref)
        active.setFlags(check_flags)
        active.setCheckState(Qt.Checked)
        cloud = QTableWidgetItem("")
        cloud.setFlags(check_flags)
        cloud.setCheckState(Qt.Checked if src_cloud_checked else Qt.Unchecked)
        self.agent_grid.setItem(insert_at, 0, active)
        self.agent_grid.setItem(insert_at, 1, QTableWidgetItem(modes.get(base_slug, "missing")))
        self.agent_grid.setItem(insert_at, 2, cloud)
        self.agent_grid.blockSignals(False)
        if src_ref in self._saved_routes:
            self._saved_routes[new_ref] = self._saved_routes[src_ref]
        self.agent_grid.setCurrentCell(insert_at, 0)
        self._refresh_default_choices()

    def _row_slug(self, row: int) -> str:
        item = self.agent_grid.item(row, 0)
        return str(item.data(Qt.UserRole) or item.text())

    def _checked(self, column: int) -> list[str]:
        return [
            self._row_slug(row)
            for row in range(self.agent_grid.rowCount())
            if self.agent_grid.item(row, column).checkState() == Qt.Checked
        ]

    def _refresh_default_choices(self, preferred: str = "") -> None:
        if not preferred:
            cur = str(self.f_default.currentData() or "")
            cur_base, _ = hc.split_agent_instance(cur) if cur else ("", 1)
            if self._slug_to_name.get(cur_base, cur_base) not in UTILITY_AGENTS:
                preferred = cur
        primary = {a["id"] for a in self.agents if a["mode"] in ("primary", "all")}
        self.f_default.clear()
        choices = [s for s in self._checked(0) if hc.split_agent_instance(s)[0] in primary]
        ordered = sorted(
            choices,
            key=lambda s: self._slug_to_name.get(hc.split_agent_instance(s)[0], hc.split_agent_instance(s)[0]) in UTILITY_AGENTS,
        )
        for ref in ordered:
            base_slug, inst_num = hc.split_agent_instance(ref)
            display = self._slug_to_name.get(base_slug, base_slug)
            if inst_num >= 2:
                label = f"{display} #{inst_num} ({ref})" if display != base_slug else f"{base_slug} #{inst_num}"
            else:
                label = f"{display} ({base_slug})" if display != base_slug else base_slug
            self.f_default.addItem(label, ref)
        idx = self.f_default.findData(preferred)
        if idx >= 0:
            self.f_default.setCurrentIndex(idx)

    def _form_values(self) -> dict:
        active = self._checked(0)
        checked_api = [s for s in self._checked(2) if s in active]
        values: dict = {
            "id": self.f_id.text().strip(),
            "label": self.f_label.text(),
            "short_desc": self.f_desc.text(),
            "default_agent": str(self.f_default.currentData() or ""),
            "active_agents": active,
            "api_agents": checked_api,
            "local_slots": self.f_slots.value(),
            "supports_hybrid": self.f_hybrid.isChecked(),
        }
        if getattr(self, "_saved_media_models", None) is not None:
            values["media_models"] = self._saved_media_models
        if self._had_agent_models or checked_api:
            active_profile = hc.get_active_api_profile()
            default_api_route = f"api:{active_profile['id']}" if active_profile else ""
            routes: dict[str, str] = {}
            for slug in active:
                if slug in checked_api:
                    prev = self._saved_routes.get(slug, "local")
                    if prev.startswith("api:") and prev[4:].strip().casefold() not in ("", "active", "unconfigured"):
                        routes[slug] = prev
                    elif default_api_route:
                        routes[slug] = default_api_route
                    else:
                        routes[slug] = "local"
                else:
                    routes[slug] = "local"
            if self._had_agent_models or any(r.startswith("api:") for r in routes.values()):
                values["agent_models"] = routes
                values["api_agents"] = [s for s, r in routes.items() if r.startswith("api:")]
                values["supports_hybrid"] = bool(values["api_agents"]) and any(
                    r == "local" for r in routes.values()
                )
        return values

    def _may_discard(self) -> bool:
        if self._form_values() == self._snapshot:
            return True
        return (
            QMessageBox.question(self, "Unsaved Stack", "Discard unsaved stack changes?") == QMessageBox.Yes
        )

    def _on_stack_picked(self, item: Optional[QListWidgetItem], previous: Optional[QListWidgetItem]) -> None:
        if item is None:
            return
        if not self._may_discard():
            self.stack_list.blockSignals(True)
            self.stack_list.setCurrentItem(previous)
            self.stack_list.blockSignals(False)
            return
        self._show_stack(item.data(Qt.UserRole))

    def _new_stack(self) -> None:
        if not self._may_discard():
            return
        self.stack_list.blockSignals(True)
        self.stack_list.setCurrentRow(-1)
        self.stack_list.blockSignals(False)
        self._show_stack("")

    def _save_stack(self) -> None:
        values = self._form_values()
        try:
            if not self.current_id and values["id"] in hc.get_all_stacks():
                raise ValueError(f"A stack with ID '{values['id']}' already exists.")
            if not values["default_agent"]:
                raise ValueError("Enable a primary agent and select it as the default.")
            known = {a["id"] for a in self.agents}
            missing = [s for s in values["active_agents"] if hc.split_agent_instance(s)[0] not in known]
            if missing:
                raise ValueError("Uncheck missing agent(s): " + ", ".join(missing))
            checked_api = [s for s in self._checked(2) if s in values["active_agents"]]
            if checked_api:
                missing_route = [
                    s for s in checked_api
                    if not (
                        (
                            self._saved_routes.get(s, "").startswith("api:")
                            and self._saved_routes.get(s, "")[4:].strip().casefold() not in ("", "active", "unconfigured")
                        )
                        or hc.get_active_api_profile()
                    )
                ]
                if missing_route:
                    raise ValueError(
                        "Save at least one API profile in Settings before marking agents as Cloud API."
                    )
            if checked_api and not values.get("api_agents"):
                raise ValueError(
                    "Save at least one API profile in Settings before marking agents as Cloud API."
                )
            spec = hc.save_custom_stack(values)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Save Stack Failed", str(exc))
            return
        self.saved_id = spec["id"]
        self._fill_list(spec["id"])

    def _delete_stack(self) -> None:
        stack_id = self.current_id
        if not stack_id or stack_id in hc.AGENT_STACKS:
            return
        if QMessageBox.question(self, "Delete Stack", f"Delete custom stack '{stack_id}'?") != QMessageBox.Yes:
            return
        was_default = hc.load_env_vars().get("AGENT_STACK") == stack_id
        try:
            hc.delete_custom_stack(stack_id)
            if was_default:
                hc.update_env_vars({"AGENT_STACK": hc.DEFAULT_STACK})
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Delete Failed", str(exc))
            return
        if self.saved_id == stack_id:
            self.saved_id = ""
        self._fill_list(hc.DEFAULT_STACK)

    def reject(self) -> None:
        if self._may_discard():
            super().reject()


# ---------------------------------------------------------------------------
# Model catalog and custom model downloads
# ---------------------------------------------------------------------------

# Parentless and referenced here so closing a dialog never destroys a running QThread.
_LIVE_THREADS: set[QThread] = set()


def _start_thread(thread: QThread) -> None:
    _LIVE_THREADS.add(thread)
    thread.finished.connect(lambda: _LIVE_THREADS.discard(thread))
    thread.start()


def _stop_live_threads() -> None:
    for thread in list(_LIVE_THREADS):
        cancel = getattr(thread, "cancel", None)
        if callable(cancel):
            cancel()
        if not thread.wait(20000):
            thread.terminate()
            thread.wait(500)


# Qt aborts the process if a running thread is destroyed, so cover every way out.
atexit.register(_stop_live_threads)


class _ScheduleModelsThread(QThread):
    ready = Signal(str, list, str)

    def __init__(self, profile: dict) -> None:
        super().__init__()
        self.profile = profile

    def run(self) -> None:
        p = self.profile
        try:
            ok, models, message = hc.probe_api_models(p["base_url"], p["api_key"], limit=None)
        except ValueError as exc:
            ok, models, message = False, [], str(exc)
        self.ready.emit(p["id"], models, "" if ok and models else hsched.redact_output(message, [p["api_key"]]))


class ScheduleAgentsDialog(QDialog):
    """Edit a schedule's roster and model overrides independently of the shared stack."""
    def __init__(self, parent, spec: dict, choices: dict, mode: str, profile_id: str) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Agents and models — {spec['label']}")
        self.resize(880, 540)
        self.spec = spec
        self.mode = mode
        self.profile_id = profile_id
        self.rows = {}
        self.profiles = {p["id"]: p for p in hc.get_saved_api_profiles()}
        self.catalogs = {}
        self.pending = set()
        layout = QVBoxLayout(self)
        hint = QLabel("Your stack is selected by default. Check any other installed agents to include them. "
                      "Select an API profile to fetch models or type a model ID. Blank uses the profile default.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        grid = QGridLayout(body)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(2, 2)
        for col, label in enumerate(("Include", "Agent route", "API model")):
            grid.addWidget(QLabel(label), 0, col)
        grid.setAlignment(Qt.AlignTop)
        self.grid = grid
        self.scroll = scroll
        scroll.setWidget(body)
        layout.addWidget(scroll)
        self._populate(choices)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        create = buttons.addButton("+ Create Agent", QDialogButtonBox.ActionRole)
        create.clicked.connect(self._create_agent)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _populate(self, choices: dict) -> None:
        labels = {agent["id"]: agent["name"] for agent in load_agents()}
        options = hc.schedule_agent_options(self.spec, labels)
        defaults = hc.resolve_effective_routes(options, self.mode, api_profile_id=self.profile_id)["routes"]
        for name in options["active_agents"]:
            if name in self.rows:
                continue
            checked = name in choices if choices else name in self.spec["active_agents"]
            self._add_row(name, labels.get(name, name), defaults[name], checked, choices.get(name, {}))

    def _create_agent(self) -> None:
        slug = self.parent()._new_agent(parent=self)
        if not slug:
            return
        self._populate(self.selection())
        check = self.rows[slug][0]
        check.setChecked(True)
        QTimer.singleShot(0, lambda: self.scroll.ensureWidgetVisible(check))

    def _add_row(self, name: str, label: str, default: str, checked: bool, choice: dict) -> None:
        primary = name == self.spec["default_agent"]
        check = QCheckBox(label + (" (primary)" if primary else ""))
        check.setToolTip(name)
        check.setChecked(primary or checked)
        check.setEnabled(not primary)
        source = QComboBox()
        if default.startswith("api:"):
            pid = default[4:]
            profile = hc.get_active_api_profile() if pid == "active" else self.profiles.get(pid)
            default = f"{profile['name']} / {profile['model']}" if profile else f"{pid} (missing)"
        source.addItem(f"Default · {default}", "inherit")
        source.addItem("Local", "local")
        for pid, p in self.profiles.items():
            source.addItem(f"API · {p['name']}", f"api:{pid}")
        route = choice.get("route", "inherit")
        if source.findData(route) < 0:
            source.addItem(f"{route} (missing)", route)
        source.setCurrentIndex(source.findData(route))
        model = QComboBox()
        model.setEditable(True)
        model.setInsertPolicy(QComboBox.NoInsert)
        model.completer().setFilterMode(Qt.MatchContains)
        for combo in (source, model):
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(12)
        fetch = QPushButton("Fetch models")
        self.rows[name] = (check, source, model, fetch)
        for col, widget in enumerate(self.rows[name]):
            self.grid.addWidget(widget, len(self.rows), col)
        check.toggled.connect(lambda _, n=name: self._refresh(n))
        source.currentIndexChanged.connect(lambda _, n=name: self._refresh(n, reset=True))
        fetch.clicked.connect(lambda _, n=name: self._fetch(n))
        self._refresh(name)
        model.setEditText(choice.get("model", ""))

    def _refresh(self, name: str, reset: bool = False) -> None:
        check, source, model, fetch = self.rows[name]
        pid = source.currentData().removeprefix("api:")
        profile = self.profiles.get(pid) if source.currentData().startswith("api:") else None
        source.setEnabled(check.isChecked())
        source.setToolTip(source.currentText())
        model.setEnabled(check.isChecked() and bool(profile))
        fetch.setEnabled(model.isEnabled() and pid not in self.pending)
        fetch.setText("Loading…" if pid in self.pending else "Fetch models")
        text = "" if reset else model.currentText()
        model.clear()
        if profile:
            model.addItems(list(dict.fromkeys([profile["model"], *self.catalogs.get(pid, [])])))
        model.setCurrentIndex(-1)
        model.setEditText(text)
        model.lineEdit().setPlaceholderText(profile["model"] if profile else "—")

    def _fetch(self, name: str) -> None:
        pid = self.rows[name][1].currentData()[4:]
        self.pending.add(pid)
        for role, (_, source, _, _) in self.rows.items():
            if source.currentData() == f"api:{pid}":
                self._refresh(role)
        thread = _ScheduleModelsThread(self.profiles[pid])
        thread.ready.connect(self._loaded)
        _start_thread(thread)

    def _loaded(self, pid: str, models: list, error: str) -> None:
        self.pending.discard(pid)
        if models:
            self.catalogs[pid] = models
        for name, (_, source, _, _) in self.rows.items():
            if source.currentData() == f"api:{pid}":
                self._refresh(name)
        if error and self.isVisible():
            QMessageBox.warning(self, "Model list unavailable", error + "\nYou can enter a model ID manually.")

    def selection(self) -> dict:
        return {name: {"route": source.currentData(), "model": model.currentText().strip()}
                for name, (check, source, model, _) in self.rows.items() if check.isChecked()}


class _PluginOperationThread(QThread):
    progress = Signal(int, str)
    log_line = Signal(str)
    finished_result = Signal(bool, str, dict)

    def __init__(self, op: str, source: str, local: bool = False) -> None:
        super().__init__()
        self.op = op
        self.source = source
        self.local = local
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def _on_progress(self, fraction: float, message: str) -> None:
        self.progress.emit(int(round(fraction * 100)), message)

    def run(self) -> None:
        try:
            if self.op == "doctor":
                result = hp.doctor(self.source, log=self.log_line.emit)
                count = len(result["problems"])
                message = "MCP check passed." if result["ok"] else f"MCP check found {count} problem(s)."
                self.finished_result.emit(result["ok"], message, result)
                return
            callbacks = dict(progress=self._on_progress, log=self.log_line.emit, cancel=self._cancel)
            if self.op == "install":
                result = hp.install(self.source, local=self.local, **callbacks)
            elif self.op == "update":
                result = hp.update(self.source, **callbacks)
            else:
                raise ValueError(f"Unknown plugin operation: {self.op}")
            self.finished_result.emit(True, f"{self.op.title()} complete: {result['name']}", result)
        except Exception as exc:
            self.finished_result.emit(False, str(exc) or type(exc).__name__, {})


def _plugin_source_text(plugin: dict) -> str:
    source = plugin["source"]
    location = source.get("path") or source.get("repo") or plugin["id"]
    ref = source.get("commit") or source.get("ref")
    if ref:
        location += f"@{ref}"
    if source.get("origin") == "local" and source.get("type") == "catalog":
        location += " (bundled copy)"
    return location


def _plugin_contents(plugin: dict) -> str:
    agents = ", ".join(a["name"] or a["slug"] for a in plugin["agents"])
    skills = ", ".join(s["slug"] for s in plugin["skills"])
    stacks = ", ".join(s["label"] for s in plugin["stacks"])
    return f"Agents: {agents or '—'}\nSkills: {skills or '—'}\nStacks: {stacks or '—'}"


class _PluginPreviewThread(QThread):
    def __init__(self, source: str) -> None:
        super().__init__()
        self.source = source
        self.preview = {}
        self.error = ""

    def run(self) -> None:
        try:
            self.preview = hp.resolve_source_preview(self.source)
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


class PluginSourceDialog(QDialog):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Install from GitHub…")
        self.resize(600, 440)
        self.source = ""
        self.local = False
        self._worker = None
        self._closing = False
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.input = QLineEdit()
        self.input.setPlaceholderText("owner/repo[@ref], https://github.com/owner/repo or local folder")
        row.addWidget(self.input, 1)
        browse = QPushButton("Browse folder…")
        browse.clicked.connect(self._browse)
        row.addWidget(browse)
        layout.addLayout(row)
        self.inspect = QPushButton("Inspect / Preview")
        self.inspect.setDefault(True)
        self.inspect.clicked.connect(self._inspect)
        layout.addWidget(self.inspect)
        self.warning = QLabel("Unverified external source")
        self.warning.setObjectName("bannerWarn")
        layout.addWidget(self.warning)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        layout.addWidget(self.details)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.install = buttons.addButton("Install", QDialogButtonBox.AcceptRole)
        self.install.setObjectName("primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.input.textChanged.connect(self._invalidate)
        self._invalidate()

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select plugin folder")
        if folder:
            self.input.setText(folder)

    def _invalidate(self) -> None:
        self.source = ""
        self.local = False
        self.install.setEnabled(False)
        self.warning.hide()
        self.details.clear()
        self.inspect.setEnabled(self._worker is None and bool(self.input.text().strip()))

    def _inspect(self) -> None:
        self._invalidate()
        self.inspect.setEnabled(False)
        self.details.setPlainText("Inspecting source…")
        self._worker = _PluginPreviewThread(self.input.text().strip())
        self._worker.finished.connect(self._show_preview)
        self._worker.start()

    def _show_preview(self) -> None:
        worker = self._worker
        self._worker = None
        if self._closing:
            self.reject()
            return
        self.inspect.setEnabled(bool(self.input.text().strip()))
        if worker.source != self.input.text().strip():
            return
        if worker.error:
            self.details.setPlainText(worker.error)
            return
        plugin = worker.preview
        self.local = plugin["source"]["type"] == "local"
        self.source = plugin["source"]["path"] if self.local else worker.source
        self.warning.setVisible(not plugin["curated"])
        lines = [f"{plugin['name']}  {plugin['version']}", plugin["description"],
                 f"Source: {_plugin_source_text(plugin)}", "", _plugin_contents(plugin), "", "Capabilities:"]
        for agent in plugin["agents"]:
            grants = ", ".join(agent["capabilities"]) or "none"
            lines.append(f"  {agent['name'] or agent['slug']}: {grants}")
            for key, label in (("edit_globs", "Edit"), ("shell_commands", "Shell"), ("mcp", "MCP")):
                if agent[key]:
                    lines.append(f"    {label}: {', '.join(agent[key])}")
        lines.append("\nMCP packages:")
        for server in plugin["mcp"]:
            lines.append(f"  {server['id']} ({server['runner']}): {server['package']}")
        if not plugin["mcp"]:
            lines.append("  None")
        if plugin["installed"]:
            lines.append("\nAlready installed. Use Update in Settings.")
        self.details.setPlainText("\n".join(lines))
        self.install.setEnabled(not plugin["installed"])

    def reject(self) -> None:
        if self._worker is not None:
            self.details.setPlainText("Waiting for inspection to finish before closing…")
            self.setEnabled(False)
            self._closing = True
            return
        super().reject()


def _setting_option(option) -> tuple[str, str]:
    if isinstance(option, dict):
        value = str(option.get("value", option.get("id", "")))
        return value, str(option.get("label") or value)
    return str(option), str(option)


def _setting_bool(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "on")
    return bool(value)


def _plugin_secret_specs(plugin: dict) -> list[dict]:
    try:
        entry = hp.load_registry().get("plugins", {}).get(plugin["id"], {})
        specs = entry.get("manifest", {}).get("secrets")
    except Exception:
        specs = None
    return [s for s in specs or plugin.get("secrets") or [] if isinstance(s, dict) and s.get("key")]


def _plugin_setting_key(plugin: dict, suffix: str) -> str:
    """Find a plugin's namespaced setting without assuming its prefix."""
    return next((str(spec["key"]) for spec in plugin.get("settings") or []
                 if isinstance(spec, dict) and str(spec.get("key", "")).endswith(suffix)), "")


def _plugin_byo_ready(plugin: dict, values: dict) -> bool:
    provider = str(values.get(_plugin_setting_key(plugin, "_BYO_PROVIDER")) or "")
    declared = {spec["key"] for spec in plugin.get("secrets") or []
                if isinstance(spec, dict) and spec.get("key")}
    configured = declared & set(plugin.get("secrets_configured") or [])
    if provider == "custom":
        raw = str(values.get(_plugin_setting_key(plugin, "_BYO_BASE_URL")) or "").strip()
        try:
            url = urllib.parse.urlsplit(raw)
            return bool(url.hostname and not url.username and not url.password
                        and (url.scheme == "https" or (url.scheme == "http" and url.hostname
                             in ("localhost", "127.0.0.1", "::1"))) and url.port != 0)
        except ValueError:
            return False
    key = {"tripo": "TRIPO_API_KEY", "meshy": "MESHY_API_KEY",
           "elevenlabs": "ELEVENLABS_API_KEY", "fal": "FAL_KEY",
           "replicate": "REPLICATE_API_TOKEN", "openai": "OPENAI_API_KEY"}.get(provider)
    return key in configured


def _plugin_model_owner_hint(plugin: dict, pid: str) -> str:
    agents = [a for a in plugin.get("agents") or [] if isinstance(a, dict) and a.get("mcp")]
    generator = next((a for a in agents if a.get("id") == "generator"), None)
    owner = generator or next(iter(agents), {})
    return str(owner.get("name") or f"plg-{pid}-*")


class _PluginRuntimeInstallThread(QThread):
    log_line = Signal(str)
    finished_result = Signal(bool, dict, str)

    def __init__(self, pid: str, profile: str = "") -> None:
        super().__init__()
        self.pid = pid
        self.profile = profile
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        try:
            result = hp.run_plugin_runtime_installer(
                self.pid,
                self.profile,
                log=self.log_line.emit,
                cancel=self.cancel_event,
            )
            self.finished_result.emit(True, result, "")
        except Exception as exc:
            self.finished_result.emit(False, {}, str(exc) or type(exc).__name__)


class PluginSettingsDialog(QDialog):
    def __init__(self, parent: QWidget, plugin: dict) -> None:
        super().__init__(parent)
        self.pid = plugin["id"]
        self.changed = False
        self.setWindowTitle(f"Configure — {plugin.get('name') or self.pid}")
        self.resize(580, 440)
        self.specs = [s for s in plugin.get("settings") or [] if isinstance(s, dict) and s.get("key")]
        self.widgets: dict = {}
        self.initial: dict = {}
        self.secret_rows: dict = {}
        self._runtime_thread: Optional[_PluginRuntimeInstallThread] = None
        self.runtime_installer = plugin.get("runtime_installer") if isinstance(plugin.get("runtime_installer"), dict) else None
        self.runtime_profile_combo: Optional[QComboBox] = None
        self.btn_runtime_install: Optional[QPushButton] = None
        self.btn_runtime_cancel: Optional[QPushButton] = None
        self.runtime_log: Optional[QPlainTextEdit] = None
        self.runtime_status: Optional[QLabel] = None
        try:
            values = hp.get_plugin_settings(self.pid)
        except Exception:
            values = plugin.get("setting_values") or {}

        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        body_layout = QVBoxLayout(body)
        if self.specs:
            box = QGroupBox("Settings")
            form = QFormLayout(box)
            form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
            for spec in self.specs:
                key = spec["key"]
                label = str(spec.get("label") or key)
                kind = spec.get("type")
                if kind == "bool":
                    widget = QCheckBox(label.replace("&", "&&"))
                    widget.toggled.connect(self._update_warnings)
                    form.addRow(widget)
                else:
                    if kind == "select":
                        widget = QComboBox()
                        widget.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
                        widget.setMinimumContentsLength(20)
                        for option in spec.get("options") or []:
                            value, text = _setting_option(option)
                            widget.addItem(text, value)
                    else:
                        widget = QLineEdit()
                    name = _plain_label()
                    name.setWordWrap(False)
                    name.setText(f"{label}:")
                    form.addRow(name, widget)
                if spec.get("description"):
                    note = _plain_label("mutedSmall")
                    note.setText(str(spec["description"]))
                    form.addRow(note)
                self.widgets[key] = widget
            body_layout.addWidget(box)

        secrets = _plugin_secret_specs(plugin)
        if secrets:
            configured = set(plugin.get("secrets_configured") or [])
            box = QGroupBox("Secrets / API Keys")
            form = QFormLayout(box)
            form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
            for secret in secrets:
                key = secret["key"]
                edit = QLineEdit()
                edit.setEchoMode(QLineEdit.Password)
                edit.setPlaceholderText("Configured (leave blank to keep)" if key in configured
                                        else str(secret.get("prompt") or key))
                clear = QCheckBox("Clear")
                clear.toggled.connect(edit.setDisabled)
                row = QHBoxLayout()
                row.addWidget(edit, 1)
                row.addWidget(clear)
                name = _plain_label()
                name.setWordWrap(False)
                name.setText(f"{key}:")
                form.addRow(name, row)
                self.secret_rows[key] = (edit, clear)
            body_layout.addWidget(box)

        if self.runtime_installer:
            box = QGroupBox(str(self.runtime_installer.get("label") or "Local Runtime"))
            rl = QVBoxLayout(box)
            if self.runtime_installer.get("description"):
                desc = _plain_label("mutedSmall")
                desc.setText(str(self.runtime_installer["description"]))
                rl.addWidget(desc)
            row = QHBoxLayout()
            profiles = self.runtime_installer.get("profiles") or []
            if profiles:
                self.runtime_profile_combo = QComboBox()
                for prof in profiles:
                    self.runtime_profile_combo.addItem(str(prof.get("label") or prof["id"]), str(prof["id"]))
                row.addWidget(self.runtime_profile_combo, 1)
            self.btn_runtime_install = QPushButton("Install / Repair Local Runtime")
            self.btn_runtime_install.setObjectName("primary")
            self.btn_runtime_install.clicked.connect(self._start_runtime_install)
            self.btn_runtime_cancel = QPushButton("Cancel")
            self.btn_runtime_cancel.setEnabled(False)
            self.btn_runtime_cancel.hide()
            self.btn_runtime_cancel.clicked.connect(self._cancel_runtime_install)
            row.addWidget(self.btn_runtime_install)
            row.addWidget(self.btn_runtime_cancel)
            rl.addLayout(row)
            self.runtime_status = _plain_label("mutedSmall")
            self.runtime_status.hide()
            rl.addWidget(self.runtime_status)
            self.runtime_log = QPlainTextEdit()
            self.runtime_log.setReadOnly(True)
            self.runtime_log.setMaximumBlockCount(2000)
            self.runtime_log.setMinimumHeight(130)
            self.runtime_log.setStyleSheet("font-family: monospace; font-size: 11px;")
            self.runtime_log.hide()
            rl.addWidget(self.runtime_log)
            body_layout.addWidget(box)

        body_layout.addStretch(1)
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)

        self.warning_label = _plain_label("bannerWarn")
        layout.addWidget(self.warning_label)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        reset = buttons.addButton("Reset Defaults", QDialogButtonBox.ResetRole)
        reset.setEnabled(bool(self.specs))
        reset.clicked.connect(self._reset)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._load(values)

    def _load(self, values: dict) -> None:
        for spec in self.specs:
            key = spec["key"]
            widget = self.widgets[key]
            value = values.get(key, spec.get("default"))
            if isinstance(widget, QCheckBox):
                widget.setChecked(_setting_bool(value))
            elif isinstance(widget, QComboBox):
                value = "" if value is None else str(value)
                if widget.findData(value) < 0:
                    widget.addItem(value or "(unset)", value)
                widget.setCurrentIndex(widget.findData(value))
            else:
                widget.setText("" if value is None else str(value))
        self.initial = self._values()
        self._update_warnings()

    def _values(self) -> dict:
        values = {}
        for key, widget in self.widgets.items():
            if isinstance(widget, QCheckBox):
                values[key] = widget.isChecked()
            elif isinstance(widget, QComboBox):
                values[key] = widget.currentData()
            else:
                values[key] = widget.text().strip()
        return values

    def _warnings(self, keys=None) -> list[str]:
        found = []
        for spec in self.specs:
            widget = self.widgets.get(spec["key"])
            if not isinstance(widget, QCheckBox) or (keys is not None and spec["key"] not in keys):
                continue
            text = spec.get("warning_on_true_local" if widget.isChecked() else "warning_on_false")
            if text:
                found.append(str(text))
        return found

    def _update_warnings(self) -> None:
        if not hasattr(self, "warning_label"):
            return
        warnings = self._warnings()
        self.warning_label.setText("\n\n".join(warnings))
        self.warning_label.setVisible(bool(warnings))

    def _confirm(self, title: str, text: str, icon) -> bool:
        box = QMessageBox(icon, title, "", QMessageBox.Yes | QMessageBox.No, self)
        box.setTextFormat(Qt.PlainText)
        box.setText(text)
        box.setDefaultButton(QMessageBox.No)
        return box.exec() == QMessageBox.Yes

    def _save(self) -> None:
        values = self._values()
        risky = self._warnings({k for k, v in values.items() if v != self.initial.get(k)})
        if risky and not self._confirm("Confirm Settings", "\n\n".join(risky) + "\n\nSave anyway?",
                                       QMessageBox.Warning):
            return
        updates = {}
        for key, (edit, clear) in self.secret_rows.items():
            if clear.isChecked():
                updates[key] = ""
            elif edit.text().strip():
                updates[key] = edit.text().strip()
        saved_settings = False
        try:
            if self.specs:
                hp.set_plugin_settings(self.pid, values)
                self.changed = saved_settings = True
            if updates:
                hp.set_plugin_secrets(self.pid, updates)
                self.changed = True
        except Exception as exc:
            reason = str(exc) or type(exc).__name__
            if saved_settings:
                reason = f"Settings were saved, but secrets were not: {reason}"
            QMessageBox.warning(self, "Save Failed", reason)
            return
        self.accept()

    def _start_runtime_install(self) -> None:
        if self._runtime_thread is not None or not self.runtime_installer:
            return
        profile = self.runtime_profile_combo.currentData() if self.runtime_profile_combo else ""
        if self.runtime_log is not None:
            self.runtime_log.clear()
            self.runtime_log.show()
        if self.runtime_status is not None:
            self.runtime_status.setText("Installing isolated local runtime...")
            self.runtime_status.show()
        if self.btn_runtime_install is not None:
            self.btn_runtime_install.setEnabled(False)
        if self.runtime_profile_combo is not None:
            self.runtime_profile_combo.setEnabled(False)
        if self.btn_runtime_cancel is not None:
            self.btn_runtime_cancel.setEnabled(True)
            self.btn_runtime_cancel.show()
        thread = _PluginRuntimeInstallThread(self.pid, str(profile or ""))
        thread.log_line.connect(self._append_runtime_log)
        thread.finished_result.connect(self._runtime_install_finished)
        self._runtime_thread = thread
        _start_thread(thread)

    def _append_runtime_log(self, line: str) -> None:
        if self.runtime_log is not None:
            self.runtime_log.appendPlainText(line)

    def _cancel_runtime_install(self) -> None:
        if self._runtime_thread is not None:
            self._runtime_thread.cancel()
        if self.btn_runtime_cancel is not None:
            self.btn_runtime_cancel.setEnabled(False)
        if self.runtime_status is not None:
            self.runtime_status.setText("Cancelling runtime installation...")

    def _runtime_install_finished(self, ok: bool, result: dict, error: str) -> None:
        # _LIVE_THREADS keeps the thread alive until it has actually finished.
        self._runtime_thread = None
        if self.btn_runtime_install is not None:
            self.btn_runtime_install.setEnabled(True)
        if self.runtime_profile_combo is not None:
            self.runtime_profile_combo.setEnabled(True)
        if self.btn_runtime_cancel is not None:
            self.btn_runtime_cancel.setEnabled(False)
            self.btn_runtime_cancel.hide()
        if not ok:
            if self.runtime_status is not None:
                self.runtime_status.setText(f"Failed: {error}")
            return
        self.changed = True
        saved_key = str(result.get("saved_setting") or "")
        py_path = str(result.get("python_path") or "")
        if saved_key and py_path and saved_key in self.widgets and isinstance(self.widgets[saved_key], QLineEdit):
            self.widgets[saved_key].setText(py_path)
            self.initial[saved_key] = py_path
        cuda_text = "yes" if result.get("cuda_available") else "no"
        summary = f"Ready — {py_path} (CUDA available: {cuda_text})"
        warnings = result.get("warnings") or []
        if warnings:
            summary += "\n" + "\n".join(str(w) for w in warnings)
        if self.runtime_status is not None:
            self.runtime_status.setText(summary)

    def done(self, result: int) -> None:
        if self._runtime_thread is not None:
            self._runtime_thread.cancel()
            self._runtime_thread.wait(3000)
        super().done(result)

    def _reset(self) -> None:
        if not self._confirm("Reset Defaults", "Reset this plugin's settings to their defaults?\n"
                             "Saved secrets are not changed.", QMessageBox.Question):
            return
        try:
            values = hp.reset_plugin_settings(self.pid)
        except Exception as exc:
            QMessageBox.warning(self, "Reset Failed", str(exc) or type(exc).__name__)
            return
        self.changed = True
        self._load(values or {})


class _ModelDownloadThread(QThread):
    progress = Signal(int, str)
    status = Signal(str)
    finished_result = Signal(bool, str)

    def __init__(self, model: dict, models_dir: Path) -> None:
        super().__init__()
        self.model = dict(model)
        self.models_dir = models_dir
        self._cancel = threading.Event()
        self._last_message = ""
        self._last_emit = ("", 0.0)

    def cancel(self) -> None:
        self._cancel.set()

    def _on_status(self, message: str) -> None:
        self._last_message = str(message)
        self.status.emit(self._last_message)

    def _on_progress(self, downloaded: int, total: int, speed: float, stage: str) -> None:
        now = time.monotonic()
        if stage == self._last_emit[0] and now - self._last_emit[1] < 0.2 and downloaded < total:
            return
        self._last_emit = (stage, now)
        percent = max(0, min(100, int(downloaded * 100 / total))) if total > 0 else 0
        detail = {"metadata": "Reading metadata", "downloading": "Downloading",
                  "verifying": "Verifying", "done": "Done"}.get(stage, stage)
        if total > 0:
            detail += f" — {downloaded / 1024**3:.2f} / {total / 1024**3:.2f} GiB"
        if stage == "downloading" and speed > 0:
            detail += f" at {speed:.1f} MB/s"
        self.progress.emit(percent, detail)

    def run(self) -> None:
        try:
            ok = hs.download_model(
                self.model,
                self.models_dir,
                confirmed=True,
                progress_cb=self._on_progress,
                cancel_event=self._cancel,
                status_cb=self._on_status,
            )
        except Exception as exc:
            ok, self._last_message = False, str(exc) or type(exc).__name__
        if ok:
            self.finished_result.emit(True, "Download complete.")
        elif self._cancel.is_set():
            self.finished_result.emit(False, "Download cancelled.")
        else:
            self.finished_result.emit(False, self._last_message or "Download failed.")


class _HfInspectThread(QThread):
    files_ready = Signal(list)
    file_ready = Signal(dict)
    failed = Signal(str)

    def __init__(self, mode: str, repo: str = "", filename: str = "", revision: str = "main",
                 model: Optional[dict] = None) -> None:
        super().__init__()
        self.mode = mode
        self.model = model
        self.repo = repo
        self.filename = filename
        self.revision = revision or "main"

    def run(self) -> None:
        try:
            if self.mode == "model":
                self.file_ready.emit(hs.inspect_hf_model(self.model))
            elif self.mode == "list":
                self.files_ready.emit(hs.list_hf_gguf_files(self.repo, revision=self.revision))
            else:
                self.file_ready.emit(hs.inspect_hf_model_file(self.repo, self.filename, revision=self.revision))
        except Exception as exc:
            self.failed.emit(str(exc) or type(exc).__name__)


def _clean_sha(raw: object) -> str:
    return str(raw or "").strip().lower().removeprefix("sha256:")


def _fit_result(model: dict, profile: Optional[dict], compute: str) -> Optional[dict]:
    if not profile or not model.get("size_gib"):
        return None
    try:
        return hw.evaluate_model(model, profile, compute_override=compute)
    except Exception:
        return None


def _fit_text(result: Optional[dict]) -> str:
    if result is None:
        return "Unknown"
    if not result["fits"]:
        return "Too Big"
    return f"Fits ({result['mode']})"


def _plain_label(object_name: str = "") -> QLabel:
    label = QLabel("")
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    if object_name:
        label.setObjectName(object_name)
    return label


def _plugin_model_pools() -> list[dict]:
    """Plugin model pools, or [] when the runtime helpers are unavailable."""
    try:
        pools = hp.get_plugin_model_pools(include_catalog_fallback=True)
        return [p for p in pools if isinstance(p, dict) and p.get("pool")]
    except Exception:
        return []


def _fill_pool_combo(combo: QComboBox, pools: list[dict], selected: str) -> None:
    combo.blockSignals(True)
    combo.clear()
    combo.addItem("LLM Models (GGUF)", "llm")
    for pool in pools:
        label = pool.get("label") or pool["pool"]
        combo.addItem(f"{label} ({pool.get('plugin_id', '')})", pool["pool"])
    combo.setCurrentIndex(max(0, combo.findData(selected)))
    combo.blockSignals(False)


# Large model files the window has shown as installed but whose checksum is not known
# yet: {path: sha256}. Hashing takes seconds per file, so the UI thread must never do it;
# HarnessMainWindow._start_model_check() hands these to a background thread.
_PENDING_CHECKS: dict[str, str] = {}


def _is_pool_model_installed(model: dict, models_dir: Path) -> bool:
    try:
        with hs.cached_digests_only(_PENDING_CHECKS):
            return bool(hs.is_plugin_model_installed(model, models_dir))
    except Exception:
        return False


def _is_llm_installed(model: dict, models_dir: Path) -> bool:
    with hs.cached_digests_only(_PENDING_CHECKS):
        return hs.is_model_installed(model, models_dir)


def _local_api_models(models_dir: Path) -> dict[str, dict]:
    with hs.cached_digests_only(_PENDING_CHECKS):
        return hc.local_api_models(models_dir)


def _model_gguf(model: dict, models_dir: Path) -> Optional[Path]:
    with hs.cached_digests_only(_PENDING_CHECKS):
        return hs.resolve_model_gguf_for_bench(model, models_dir)


class _ModelCheckThread(QThread):
    """Hash model files in the background; later launches reuse the saved result."""
    progress = Signal(str)
    checked = Signal(list)

    def __init__(self, files: dict[str, str]) -> None:
        super().__init__()
        self._files = dict(files)
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        failed = []
        for i, (path, expected) in enumerate(self._files.items(), start=1):
            self.progress.emit(f"Checking model files {i}/{len(self._files)}…")
            try:
                if not hs.check_pending_file(path, expected, self._cancel):
                    failed.append(path)
            except InterruptedError:
                return
            except OSError:
                continue  # Removed or unreadable: the next refresh shows it as not installed.
        self.checked.emit(failed)


class _VerifyModelsThread(QThread):
    """Re-read every installed model file, ignoring saved results."""
    progress = Signal(str)
    verified = Signal(dict)

    def __init__(self, models: list[dict], models_dir: Path) -> None:
        super().__init__()
        self._models = models
        self._models_dir = models_dir
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            result = hs.verify_model_files(
                self._models, self._models_dir, cancel_event=self._cancel,
                progress_cb=lambda _i, _n, label: self.progress.emit(f"Verifying {label}…"))
        except InterruptedError:
            result = {"cancelled": True}
        except Exception as exc:
            result = {"error": str(exc) or type(exc).__name__}
        self.verified.emit(result)


def _pool_model_dir(model: dict, models_dir: Path) -> Optional[Path]:
    try:
        return hs.plugin_model_dir(model, models_dir)
    except Exception:
        return None


def _pool_size_text(model: dict) -> str:
    try:
        size = float(model.get("size_gib") or 0)
    except (TypeError, ValueError):
        size = 0
    return f"{size:.2f} GiB" if size > 0 else "unknown"


def _pool_vram_text(model: dict) -> str:
    if model.get("vram_hint"):
        return str(model["vram_hint"])
    return f"{model['min_vram_gib']} GiB+" if model.get("min_vram_gib") else "unknown"


class _HfAccessThread(QThread):
    done = Signal(str)

    def __init__(self, model: dict) -> None:
        super().__init__()
        self.model = dict(model)

    def run(self) -> None:
        try:
            self.done.emit(hs.check_hf_access(self.model))
        except Exception as exc:
            self.done.emit(str(exc) or type(exc).__name__)


class HfAccessDialog(QDialog):
    """Walk the user through unlocking a gated Hugging Face model."""

    def __init__(self, parent: QWidget, model: dict, problem: str) -> None:
        super().__init__(parent)
        self.model, self._thread = dict(model), None
        self.setWindowTitle(f"Unlock {model.get('label') or model.get('id')}")
        self.setMinimumWidth(640)
        layout = QVBoxLayout(self)
        intro = _plain_label("banner")
        intro.setText("This model is gated: its owner asks you to accept their terms before downloading. "
                      "It is free, and you only set up the token once.")
        layout.addWidget(intro)

        def step(text: str, button: str, url: str) -> None:
            label = _plain_label("strongLabel")
            label.setText(text)
            layout.addWidget(label)
            if button:
                btn = QPushButton(button)
                btn.setAutoDefault(False)
                btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(url)))
                layout.addWidget(btn)

        step("1. Sign in (or sign up), then accept the terms on the model page.", "Open Model Page",
             f"https://huggingface.co/{model.get('hf_repo')}")
        step("2. Create a token. Choose token type \"Read\" and copy it.", "Open Token Page",
             "https://huggingface.co/settings/tokens")
        step("3. Paste the token here. Leave blank if you saved one already.", "", "")
        self.token = QLineEdit()
        self.token.setEchoMode(QLineEdit.Password)
        self.token.setPlaceholderText("hf_...")
        layout.addWidget(self.token)
        note = _plain_label("mutedSmall")
        note.setText("Saved on this computer only, in the standard Hugging Face token file. "
                     "Agents that can run shell commands could read it, so use a \"Read\" token.")
        layout.addWidget(note)
        self.status = _plain_label("muted")
        self.status.setText(problem)
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        self.btn_check = QPushButton("Save && Check Access")
        self.btn_check.setObjectName("primary")
        self.btn_check.setDefault(True)
        self.btn_check.clicked.connect(self._check)
        close = QPushButton("Cancel")
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)
        buttons.addStretch(1)
        buttons.addWidget(self.btn_check)
        buttons.addWidget(close)
        layout.addLayout(buttons)

    def _check(self) -> None:
        if self.token.text().strip():
            try:
                hs.save_hf_token(self.token.text())
            except (OSError, ValueError) as exc:
                self.status.setText(str(exc))
                return
        self.btn_check.setEnabled(False)
        self.status.setText("Checking with Hugging Face...")
        self._thread = _HfAccessThread(self.model)
        self._thread.done.connect(self._checked)
        _start_thread(self._thread)

    def _checked(self, problem: str) -> None:
        self.btn_check.setEnabled(True)
        if problem:
            self.status.setText(problem)
        else:
            self.accept()


class _PluginModelInspectThread(QThread):
    ready = Signal(dict)
    failed = Signal(str)

    def __init__(self, model: dict, token: str = "") -> None:
        super().__init__()
        self.model = dict(model)
        self.token = token

    def run(self) -> None:
        try:
            info = hs.inspect_hf_plugin_model(self.model, self.token)
            if info.get("gated"):
                info["access_problem"] = hs.check_hf_access(self.model)
            self.ready.emit(info)
        except Exception as exc:
            self.failed.emit(str(exc) or type(exc).__name__)


class _PluginModelDownloadThread(_ModelDownloadThread):
    """Same progress, status and cancel handling as LLM downloads."""

    def run(self) -> None:
        try:
            ok = hs.download_plugin_model(
                self.model,
                self.models_dir,
                confirmed=True,
                progress_cb=self._on_progress,
                cancel_event=self._cancel,
                status_cb=self._on_status,
            )
        except Exception as exc:
            ok, self._last_message = False, str(exc) or type(exc).__name__
        if ok:
            message = "Download complete."
            try:
                if hp.model_runtime_profile(self.model)[0]:
                    self._on_status("Installing what this model needs to run (can take several minutes)...")
                    if hp.ensure_model_runtime(self.model, log=self._on_status, cancel=self._cancel):
                        message = "Download complete. The model is ready to use."
            except Exception as exc:
                message = f"Downloaded, but its dependencies failed to install: {str(exc) or type(exc).__name__}"
                self.finished_result.emit(False, message)
                return
            self.finished_result.emit(True, message)
        elif self._cancel.is_set():
            self.finished_result.emit(False, "Download cancelled.")
        else:
            self.finished_result.emit(False, self._last_message or "Download failed.")


class _ModelDialog(QDialog):
    """Shared metadata lookup, confirmation, download and close handling."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.changed = False
        cfg = hc.load_env_vars()
        self.models_dir = hc.get_models_dir(cfg)
        self.compute = hc.get_compute_mode(cfg)
        self.profile = hw.load_hardware_profile()
        hs.reload_local_models()
        self._dl_thread: Optional[_ModelDownloadThread] = None
        self._inspect_thread: Optional[_HfInspectThread] = None
        self._dl_model: dict = {}
        self._on_file = None
        self._on_files = None
        self._closed = False
        self._close_pending = False

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.status_label = _plain_label("muted")
        self.btn_cancel = QPushButton("Cancel Download")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self._cancel_download)
        self.btn_close = QPushButton("Close")
        self.btn_close.clicked.connect(self.reject)

    def _busy(self) -> bool:
        return self._dl_thread is not None or self._inspect_thread is not None

    def _sync_controls(self) -> None:
        raise NotImplementedError

    def _inspect(self, mode: str, repo: str, filename: str, revision: str, callback, model=None) -> None:
        if self._busy():
            return
        if mode == "list":
            self._on_files = callback
        else:
            self._on_file = callback
        thread = _HfInspectThread(mode, repo, filename, revision, model)
        thread.files_ready.connect(self._files_ready)
        thread.file_ready.connect(self._file_ready)
        thread.failed.connect(self._inspect_failed)
        self._inspect_thread = thread
        self.status_label.setText(f"Contacting Hugging Face about {repo}...")
        self.progress_bar.setRange(0, 0)
        self._sync_controls()
        _start_thread(thread)

    def _inspect_done(self) -> bool:
        self._inspect_thread = None
        if self._closed:
            return False
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.status_label.setText("")
        self._sync_controls()
        return True

    def _files_ready(self, files: list) -> None:
        if self._inspect_done():
            self._on_files(files)

    def _file_ready(self, info: dict) -> None:
        if self._inspect_done():
            self._on_file(info)

    def _inspect_failed(self, message: str) -> None:
        if self._inspect_done():
            self.status_label.setText("Hugging Face lookup failed.")
            QMessageBox.warning(self, "Metadata Lookup Failed", message)

    def _sha_conflict(self, pinned: str, published: str) -> bool:
        pinned, published = _clean_sha(pinned), _clean_sha(published)
        if pinned and published and pinned != published:
            QMessageBox.critical(
                self,
                "SHA256 Mismatch",
                f"The pinned SHA256 does not match the one Hugging Face publishes.\n\n"
                f"Pinned:    {pinned}\nPublished: {published}",
            )
            return True
        return False

    def _confirm_download(self, model: dict, info: dict) -> bool:
        target = hs.model_file_path(model, self.models_dir)
        if target is None:
            QMessageBox.warning(self, "Unsafe Path", "The target path is not a safe .gguf path inside the models directory.")
            return False
        if self._sha_conflict(model.get("sha256", ""), info.get("sha256", "")):
            return False
        pinned = _clean_sha(model.get("sha256"))
        published = _clean_sha(info.get("sha256"))
        result = _fit_result({**model, "size_gib": info["size_gib"]}, self.profile, self.compute)
        lines = [
            f"Repository: {info['repo']}",
            f"File: {info['filename']}",
            f"Revision: {info['revision']}",
            f"Size: {info['size_gib']:.2f} GiB",
            f"Target: {target}",
        ]
        count = info.get("shard_count", 1)
        verified = info.get("all_verified", bool(published or pinned))
        if count > 1:
            lines[3] = f"Total size: {info['size_gib']:.2f} GiB ({count} shards)"
            if not verified:
                QMessageBox.warning(self, "Unverified Shards", "One or more shards have no published or pinned SHA256.")
                return False
            lines.append("SHA256: available for every shard")
        elif published:
            lines.append(f"SHA256: published ({published[:12]}…)")
        elif pinned:
            lines.append(f"SHA256: pinned ({pinned[:12]}…); none published by Hugging Face")
        else:
            lines.append("\nWARNING: No SHA256 is published or pinned. The file contents cannot be verified.")
        if result is None:
            lines.append("Hardware fit: unknown (run Hardware Bench to estimate)")
        elif not result["fits"]:
            lines.append("\n⚠ TOO BIG: this model will not fit the detected RAM/VRAM and may fail to load.")
        else:
            lines.append(f"Hardware fit: {_fit_text(result)}")
        if target.exists():
            lines.append("\nNote: a file already exists at the target path.")
        risky = not verified or (result is not None and not result["fits"])
        box = QMessageBox(self)
        box.setWindowTitle("Confirm Download")
        box.setIcon(QMessageBox.Warning if risky else QMessageBox.Question)
        box.setTextFormat(Qt.PlainText)
        box.setText("\n".join(lines))
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        return box.exec() == QMessageBox.Yes

    def _start_download(self, model: dict) -> None:
        thread = _ModelDownloadThread(model, self.models_dir)
        thread.progress.connect(self._download_progress)
        thread.status.connect(self.status_label.setText)
        thread.finished_result.connect(self._download_finished)
        self._dl_thread = thread
        self._dl_model = dict(model)
        self.progress_bar.setValue(0)
        self.status_label.setText("Starting download...")
        self._sync_controls()
        _start_thread(thread)

    def _download_progress(self, percent: int, detail: str) -> None:
        self.progress_bar.setValue(percent)
        self.status_label.setText(detail)

    def _cancel_download(self) -> None:
        if self._dl_thread is not None:
            self._dl_thread.cancel()
            self.btn_cancel.setEnabled(False)
            self.status_label.setText("Cancelling...")

    def _download_finished(self, ok: bool, message: str) -> None:
        cancelled = self._dl_thread is not None and self._dl_thread._cancel.is_set()
        self._dl_thread = None
        if ok:
            self.changed = True
            self.progress_bar.setValue(100)
        self.status_label.setText(message)
        self._sync_controls()
        if self._close_pending:
            self.reject()
            return
        if ok:
            self._download_succeeded(self._dl_model)
        elif not cancelled:
            QMessageBox.warning(self, "Download Failed", message)

    def _download_succeeded(self, model: dict) -> None:
        QMessageBox.information(self, "Download Complete", f"{model['label']} is ready.")

    def _set_default(self, model: dict) -> bool:
        try:
            hc.update_env_vars({"LOCAL_MODEL_ID": model["id"]})
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Save Failed", str(exc))
            return False
        self.changed = True
        self.status_label.setText(f"Default local model set to {model['id']}.")
        return True

    def reject(self) -> None:
        # Also covers Escape and the window close button (QDialog.closeEvent calls reject).
        if self._dl_thread is not None:
            if not self._close_pending and QMessageBox.question(
                self, "Download In Progress", "Cancel the active download and close?"
            ) != QMessageBox.Yes:
                return
            # The download may have finished while the question was open.
            if self._dl_thread is not None:
                self._close_pending = True
                self._cancel_download()
                return
        super().reject()

    def done(self, result: int) -> None:
        self._closed = True
        super().done(result)


class ModelCatalogDialog(_ModelDialog):
    def __init__(self, parent: QWidget, initial_model_id: str = "", initial_pool: str = "llm") -> None:
        super().__init__(parent)
        self._initial_model_id = initial_model_id
        self._pools = _plugin_model_pools()
        self.setWindowTitle("Browse & Download Models")
        self.setMinimumSize(860, 560)
        self._models: list[dict] = []
        self._installed: list[bool] = []
        layout = QVBoxLayout(self)

        banner = _plain_label("banner")
        banner.setStyleSheet("font-family: monospace;")
        text = (
            f"Hardware: {hs.hardware_summary(self.profile)}"
            if self.profile
            else "Hardware: not benchmarked yet (run Hardware Bench to see fit estimates)"
        )
        try:
            live = hw.probe_live_memory(self.profile)
            text += f"\nFree now: RAM {live['ram_avail_gib']:.1f} / {live['ram_total_gib']:.1f} GiB"
            if live["vram_total_gib"]:
                text += f"  ·  VRAM {live['vram_free_gib']:.1f} / {live['vram_total_gib']:.1f} GiB"
        except Exception:
            text += "\nFree memory: unavailable"
        banner.setText(text)
        layout.addWidget(banner)
        if self.profile:
            note = _plain_label("mutedSmall")
            note.setText(
                "\"Too Big\" means the model file plus its context memory is estimated to exceed the usable "
                "RAM/VRAM in your hardware profile for the current Compute Mode."
            )
            layout.addWidget(note)

        pool_row = QHBoxLayout()
        pool_label = QLabel("Model Pool:")
        pool_label.setObjectName("strongLabel")
        self.pool_combo = QComboBox()
        _fill_pool_combo(self.pool_combo, self._pools, initial_pool)
        pool_row.addWidget(pool_label)
        pool_row.addWidget(self.pool_combo, 1)
        layout.addLayout(pool_row)

        filters = QHBoxLayout()
        self.tier_filter = QComboBox()
        self.tier_filter.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search ID, label, role, or Hugging Face repo/file...")
        filters.addWidget(self.tier_filter)
        filters.addWidget(self.search, 1)
        layout.addLayout(filters)

        self.table = QTableWidget(0, 6)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        layout.addWidget(self.table, 1)

        self.detail = _plain_label("banner")
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.detail)
        layout.addWidget(self.progress_bar)
        layout.addWidget(self.status_label)

        buttons = QHBoxLayout()
        self.btn_download = QPushButton("Download Selected")
        self.btn_download.setObjectName("primary")
        self.btn_download.clicked.connect(self._download_selected)
        self.btn_default = QPushButton("Set as Default")
        self.btn_default.clicked.connect(self._default_selected)
        self.btn_delete = QPushButton("Delete Custom Entry")
        self.btn_delete.setObjectName("danger")
        self.btn_delete.clicked.connect(self._delete_selected)
        for btn in (self.btn_download, self.btn_cancel, self.btn_default, self.btn_delete):
            buttons.addWidget(btn)
        buttons.addStretch(1)
        buttons.addWidget(self.btn_close)
        layout.addLayout(buttons)
        for btn in self.findChildren(QPushButton):
            btn.setAutoDefault(False)

        self._configure_pool_view()
        self.pool_combo.currentIndexChanged.connect(self._on_pool_changed)
        self.tier_filter.currentIndexChanged.connect(self._apply_filter)
        self.search.textChanged.connect(self._apply_filter)
        self.table.itemSelectionChanged.connect(self._show_selected)
        self._refresh()
        if self._initial_model_id:
            for row, m in enumerate(self._models):
                if m.get("id") == self._initial_model_id:
                    self.table.selectRow(row)
                    self.table.scrollToItem(self.table.item(row, 0))
                    self._show_selected()
                    break

    def _selected(self) -> Optional[dict]:
        rows = self.table.selectionModel().selectedRows()
        return self._models[rows[0].row()] if rows else None

    def _pool(self) -> str:
        return self.pool_combo.currentData() or "llm"

    def _configure_pool_view(self) -> None:
        """Filter items and column headers for the selected pool."""
        self.tier_filter.blockSignals(True)
        self.tier_filter.clear()
        if self._pool() == "llm":
            items = [("All Tiers", ""), ("Starter Picks", "starter"), ("Installed Only", "installed"),
                     ("Custom Models", "custom")]
            items += [(label, key) for key, label in hs.TIER_LABELS.items()]
            headers = ["Model", "Tier", "Size", "Fit", "Tools", "Status"]
        else:
            items = [("All", ""), ("Image-to-3D", "image-to-3d"), ("Text-to-3D", "text-to-3d"),
                     ("Starter Picks", "starter"), ("Installed Only", "installed")]
            headers = ["Model", "Task", "Size", "VRAM", "License", "Status"]
        for label, key in items:
            self.tier_filter.addItem(label, key)
        self.tier_filter.blockSignals(False)
        self.table.setHorizontalHeaderLabels(headers)

    def _on_pool_changed(self) -> None:
        self.table.blockSignals(True)
        self.table.clearSelection()
        self.table.setRowCount(0)
        self.table.blockSignals(False)
        self._models, self._installed = [], []
        self.status_label.setText("")
        self.progress_bar.setValue(0)
        self._configure_pool_view()
        self._refresh()

    def _refresh_plugin_pool(self) -> None:
        current = self._selected()
        self._pools = _plugin_model_pools()
        pool = next((p for p in self._pools if p["pool"] == self._pool()), {})
        inherited = {k: pool[k] for k in ("plugin_id", "plugin_installed", "plugin_enabled") if k in pool}
        self._models = [{**inherited, "pool": self._pool(), "pool_label": pool.get("label", ""), **m}
                        for m in pool.get("models") or []]
        self._installed = [_is_pool_model_installed(m, self.models_dir) for m in self._models]
        self.table.blockSignals(True)
        self.table.clearSelection()
        self.table.setRowCount(len(self._models))
        for row, (m, installed) in enumerate(zip(self._models, self._installed)):
            state = "Installed" if installed else "Available"
            if m.get("gated"):
                state += " (Gated)"
            values = (m.get("label") or m.get("id"), m.get("task"), _pool_size_text(m),
                      _pool_vram_text(m), m.get("license") or "unknown", state)
            for col, value in enumerate(values):
                self.table.setItem(row, col, QTableWidgetItem(str(value or "")))
            if current and m.get("id") == current.get("id"):
                self.table.selectRow(row)
        self.table.blockSignals(False)
        self._apply_filter()

    def _refresh(self) -> None:
        if self._pool() != "llm":
            self._refresh_plugin_pool()
            return
        current = self._selected()
        self._models = list(hs.LOCAL_MODELS)
        self._installed = [_is_llm_installed(m, self.models_dir) for m in self._models]
        self.table.blockSignals(True)
        self.table.clearSelection()
        self.table.setRowCount(len(self._models))
        for row, (m, installed) in enumerate(zip(self._models, self._installed)):
            tools = hs.model_supports_tools(m, self.models_dir if installed else None)
            if installed:
                state = "Installed (Custom)" if m.get("custom") else "Installed"
            else:
                state = "Custom" if m.get("custom") else "Available"
            values = (
                m["label"],
                hs.TIER_LABELS.get(m.get("tier", ""), m.get("tier", "")),
                f"{m['size_gib']:.2f} GiB" if m.get("size_gib") else "unknown",
                _fit_text(_fit_result(m, self.profile, self.compute)),
                "Yes" if tools else ("Unknown" if m.get("tools") is None else "No"),
                state,
            )
            for col, value in enumerate(values):
                self.table.setItem(row, col, QTableWidgetItem(value))
            if current and m["id"] == current["id"]:
                self.table.selectRow(row)
        self.table.blockSignals(False)
        self._apply_filter()

    def _apply_filter(self) -> None:
        key = self.tier_filter.currentData()
        needle = self.search.text().strip().lower()
        first = -1
        for row, (m, installed) in enumerate(zip(self._models, self._installed)):
            if key == "starter":
                show = bool(m.get("starter"))
            elif key in ("image-to-3d", "text-to-3d"):
                show = m.get("task") == key
            elif key == "installed":
                show = installed
            elif key == "custom":
                show = bool(m.get("custom"))
            else:
                show = not key or m.get("tier") == key
            haystack = " ".join(str(m.get(k) or "") for k in ("id", "label", "role", "hf_repo", "hf_file"))
            show = show and needle in haystack.lower()
            self.table.setRowHidden(row, not show)
            if show and first < 0:
                first = row
        selected = self.table.selectionModel().selectedRows()
        if not selected or self.table.isRowHidden(selected[0].row()):
            self.table.clearSelection()
            if first >= 0:
                self.table.selectRow(first)
        self._show_selected()

    def _show_selected(self) -> None:
        m = self._selected()
        if m is None:
            self.detail.setText("No model selected.")
        elif self._pool() != "llm":
            files = m.get("hf_files") or []
            lines = [
                f"ID: {m.get('id', '')}", f"Label: {m.get('label', '')}",
                f"Pool: {m.get('pool_label') or m.get('pool', '')}", f"Task: {m.get('task', '')}",
                f"HF Repo: {m.get('hf_repo') or 'No Hugging Face source'}",
                f"Files: {len(files) if files else 'all repository files'}",
                f"VRAM: {_pool_vram_text(m)}", f"License: {m.get('license') or 'unknown'}",
                f"Target: {_pool_model_dir(m, self.models_dir) or 'unsafe or unavailable path'}",
            ]
            if m.get("gated"):
                lines.append("Gated: clicking Download Selected walks you through unlocking it.")
            self.detail.setText("\n".join(lines))
        else:
            source = f"{m['hf_repo']} / {m.get('hf_file', '')}" if m.get("hf_repo") else "No Hugging Face source"
            result = _fit_result(m, self.profile, self.compute)
            fit = _fit_text(result)
            if result and result["fits"]:
                fit += f", {result['speed_display']}"
            target = hs.model_file_path(m, self.models_dir)
            self.detail.setText(
                f"ID: {m['id']}\nLabel: {m['label']}\nSource: {source}\n"
                f"Role: {m.get('role') or m.get('starter_blurb', '')}\n"
                f"Hardware fit: {fit}\nTarget: {target or 'unsafe or invalid path'}"
            )
        self._sync_controls()

    def _sync_controls(self) -> None:
        m = self._selected()
        idle = not self._busy()
        installed = m is not None and self._installed[self.table.selectionModel().selectedRows()[0].row()]
        llm = self._pool() == "llm"
        custom = bool(m and m.get("custom"))
        self.btn_download.setEnabled(idle and m is not None)
        self.btn_default.setEnabled(idle and installed and (llm or bool(m.get("plugin_installed"))))
        self.btn_delete.setVisible(custom)
        self.btn_delete.setEnabled(idle and custom)
        self.btn_cancel.setEnabled(self._dl_thread is not None)
        for widget in (self.table, self.search, self.tier_filter, self.pool_combo):
            widget.setEnabled(idle)

    def _download_selected(self) -> None:
        m = self._selected()
        if m is None:
            return
        if self._pool() != "llm":
            self._download_plugin_selected(dict(m))
            return
        if _is_llm_installed(m, self.models_dir):
            QMessageBox.information(self, "Already Installed", f"{m['label']} is already installed.")
            return
        if not hs.is_model_downloadable(m) or not m.get("hf_file"):
            QMessageBox.warning(self, "Not Downloadable", f"{m['label']} has no Hugging Face source to download from.")
            return
        model = dict(m)

        def confirm(info: dict) -> None:
            if self._confirm_download(model, info):
                self._start_download(model)

        self._inspect("model", model["hf_repo"], model["hf_file"], model.get("hf_revision") or "main", confirm, model)

    def _download_plugin_selected(self, model: dict) -> None:
        if self._busy():
            return
        if _is_pool_model_installed(model, self.models_dir):
            QMessageBox.information(self, "Already Installed", f"{model.get('label')} is already installed.")
            return
        if not model.get("hf_repo") or not all(
                hasattr(hs, name) for name in ("inspect_hf_plugin_model", "download_plugin_model")):
            QMessageBox.warning(self, "Not Downloadable", f"{model.get('label')} cannot be downloaded from here.")
            return
        thread = _PluginModelInspectThread(model)
        thread.ready.connect(self._plugin_inspected)
        thread.failed.connect(self._inspect_failed)
        self._inspect_thread = thread
        self._dl_model = model
        self.status_label.setText(f"Contacting Hugging Face about {model['hf_repo']}...")
        self.progress_bar.setRange(0, 0)
        self._sync_controls()
        _start_thread(thread)

    def _plugin_inspected(self, info: dict) -> None:
        model = dict(self._dl_model)
        if not self._inspect_done():
            return
        problem = info.get("access_problem")
        if problem and HfAccessDialog(self, model, problem).exec() != QDialog.Accepted:
            self.status_label.setText("Download cancelled: model not unlocked yet.")
            return
        if self._confirm_plugin_download(model, info):
            self._start_plugin_download(model)

    def _confirm_plugin_download(self, model: dict, info: dict) -> bool:
        target = _pool_model_dir(model, self.models_dir)
        if target is None:
            QMessageBox.warning(self, "Unsafe Path", "The target is not a safe path inside the models directory.")
            return False
        files = info.get("files") or []
        count = files if isinstance(files, int) else len(files)
        size = info.get("size_bytes") or 0
        gated = bool(info.get("gated") or model.get("gated"))
        verified = bool(info.get("all_verified"))
        lines = [
            f"Repository: {info.get('repo') or model.get('hf_repo')}",
            f"Revision: {info.get('revision') or model.get('hf_revision') or 'main'}",
            f"Files: {count}",
            f"Total size: {size / 1024**3:.2f} GiB" if size else "Total size: unknown",
            f"License: {model.get('license') or 'unknown'}",
            f"Gated: {'yes' if gated else 'no'}",
            f"Target: {target}",
        ]
        if gated:
            lines.append("\nYour account has access to this gated model.")
        if not verified:
            lines.append("\nWARNING: Not every file has a published checksum.")
        box = QMessageBox(self)
        box.setWindowTitle("Confirm Download")
        box.setIcon(QMessageBox.Question if verified else QMessageBox.Warning)
        box.setTextFormat(Qt.PlainText)
        box.setText("\n".join(lines))
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        return box.exec() == QMessageBox.Yes

    def _start_plugin_download(self, model: dict) -> None:
        thread = _PluginModelDownloadThread(model, self.models_dir)
        thread.progress.connect(self._download_progress)
        thread.status.connect(self.status_label.setText)
        thread.finished_result.connect(self._download_finished)
        self._dl_thread = thread
        self._dl_model = dict(model)
        self.progress_bar.setValue(0)
        self.status_label.setText("Starting download...")
        self._sync_controls()
        _start_thread(thread)

    def _set_plugin_default(self, model: dict) -> None:
        pid = model.get("plugin_id")
        try:
            plugin = next((p for p in hp.list_plugins() if p["id"] == pid), {})
            keys = [
                spec["key"] for spec in plugin.get("settings") or []
                if str(spec.get("key", "")).endswith("_DEFAULT_MODEL")
                and model["id"] in [_setting_option(o)[0] for o in spec.get("options") or []]
            ]
            if not keys:
                self.status_label.setText(f"Plugin '{pid}' has no default-model setting that accepts {model['id']}.")
                return
            key = keys[0]
            hp.set_plugin_settings(pid, {key: model["id"]})
        except Exception as exc:
            QMessageBox.warning(self, "Save Failed", str(exc) or type(exc).__name__)
            return
        self.changed = True
        self.status_label.setText(f"{key} for plugin '{pid}' set to {model['id']}.")

    def _download_succeeded(self, model: dict) -> None:
        self._refresh()
        if self._pool() != "llm":
            self.status_label.setText(f"{model.get('label')} is ready.")
            QMessageBox.information(self, "Download Complete", f"{model.get('label')} is ready.")
            return
        if QMessageBox.question(
            self, "Download Complete", f"{model['label']} is ready. Set it as the default Local Model?"
        ) == QMessageBox.Yes:
            self._set_default(model)

    def _download_finished(self, ok: bool, message: str) -> None:
        super()._download_finished(ok, message)
        if not ok and not self._closed:
            self._refresh()

    def _default_selected(self) -> None:
        m = self._selected()
        if m is None:
            return
        if self._pool() == "llm":
            self._set_default(m)
        else:
            self._set_plugin_default(m)

    def _delete_selected(self) -> None:
        m = self._selected()
        if m is None or not m.get("custom"):
            return
        if QMessageBox.question(
            self,
            "Delete Custom Entry",
            f"Delete the custom model entry '{m['id']}'?\nDownloaded model files are not removed.",
        ) != QMessageBox.Yes:
            return
        try:
            if self._pool() == "llm":
                deleted = hs.delete_custom_model(m["id"])
            else:
                deleted = hp.delete_custom_media_model(m.get("plugin_id"), m["id"])
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Delete Failed", str(exc))
            return
        hs.reload_local_models()
        if deleted:
            self.changed = True
            self.status_label.setText(f"Deleted custom entry {m['id']}.")
        else:
            QMessageBox.warning(self, "Delete Failed", f"No custom entry '{m['id']}' was found.")
        self._refresh()


class _AddMediaModelThread(QThread):
    done = Signal(str)

    def __init__(self, entry: dict, source_dir: str, models_dir: Path) -> None:
        super().__init__()
        self.args = (entry, source_dir, models_dir)

    def run(self) -> None:
        entry, source_dir, models_dir = self.args
        try:
            hp.add_custom_media_model(entry, source_dir=source_dir, models_dir=models_dir)
        except Exception as exc:
            self.done.emit(str(exc) or type(exc).__name__)
        else:
            self.done.emit("")


class AddMediaModelDialog(QDialog):
    """Register the user's own 3D or audio model from a folder or a Hugging Face repo."""

    def __init__(self, parent: QWidget, pid: str) -> None:
        super().__init__(parent)
        self.pid, self.changed, self._thread = pid, False, None
        self.models_dir = hc.get_models_dir(hc.load_env_vars())
        self.setWindowTitle(f"Add Custom Model — {hp.MEDIA_POOLS[pid][1]}")
        self.setMinimumWidth(620)
        form = QFormLayout(self)
        self.model_id = QLineEdit()
        self.model_id.setPlaceholderText("lowercase-with-hyphens")
        self.label = QLineEdit()
        self.backend = QComboBox()
        self.backend.addItems(list(hp.MEDIA_BACKENDS[pid]))
        self.task = QComboBox()
        self.needs = _plain_label("mutedSmall")
        self.folder = QLineEdit()
        browse = QPushButton("Browse...")
        browse.clicked.connect(self._browse)
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder, 1)
        folder_row.addWidget(browse)
        self.repo = QLineEdit()
        self.repo.setPlaceholderText("owner/name (leave blank when using a folder)")
        self.status = _plain_label("muted")
        form.addRow("Model ID:", self.model_id)
        form.addRow("Label (optional):", self.label)
        form.addRow("Model type:", self.backend)
        form.addRow("Task:", self.task)
        form.addRow("", self.needs)
        form.addRow("Local folder:", folder_row)
        form.addRow("or Hugging Face repo:", self.repo)
        form.addRow(self.status)
        buttons = QHBoxLayout()
        self.btn_add = QPushButton("Add Model")
        self.btn_add.setObjectName("primary")
        self.btn_add.clicked.connect(self._add)
        self.btn_close = QPushButton("Close")
        self.btn_close.clicked.connect(self.reject)
        buttons.addStretch(1)
        buttons.addWidget(self.btn_add)
        buttons.addWidget(self.btn_close)
        form.addRow(buttons)
        self.backend.currentTextChanged.connect(self._backend_changed)
        self._backend_changed(self.backend.currentText())

    def _backend_changed(self, backend: str) -> None:
        tasks, files = hp.MEDIA_BACKENDS[self.pid][backend]
        self.task.clear()
        self.task.addItems(list(tasks))
        self.needs.setText(f"Must contain: {', '.join(files)}")

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select model folder")
        if folder:
            self.folder.setText(folder)

    def _add(self) -> None:
        folder, repo = self.folder.text().strip(), self.repo.text().strip()
        if bool(folder) == bool(repo):
            self.status.setText("Fill in either a local folder or a Hugging Face repo.")
            return
        entry = {"plugin": self.pid, "id": self.model_id.text().strip(), "label": self.label.text().strip(),
                 "backend": self.backend.currentText(), "task": self.task.currentText(), "hf_repo": repo}
        self.btn_add.setEnabled(False)
        self.btn_close.setEnabled(False)
        self.status.setText("Copying model files..." if folder else "Reading the repository...")
        self._thread = _AddMediaModelThread(entry, folder, self.models_dir)
        self._thread.done.connect(self._added)
        _start_thread(self._thread)

    def _added(self, error: str) -> None:
        self._thread = None
        self.btn_add.setEnabled(True)
        self.btn_close.setEnabled(True)
        if error:
            self.status.setText(error)
            return
        self.changed = True
        self.accept()

    def reject(self) -> None:
        # A copy in progress cannot be interrupted safely.
        if self._thread is None:
            super().reject()


class CustomModelDialog(_ModelDialog):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Download Custom Model")
        self.setMinimumSize(760, 540)
        self._info: Optional[dict] = None
        self._files: dict[str, dict] = {}
        self._applied_source = ""
        self._id_edited = False
        self._label_edited = False
        self._tier_edited = False
        self._sha_edited = False

        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        content = QWidget()
        form_layout = QVBoxLayout(content)

        source_box = QGroupBox("Hugging Face Source")
        source_form = QFormLayout(source_box)
        self.source = QLineEdit()
        self.source.setPlaceholderText("owner/repo or https://huggingface.co/.../model.gguf")
        self.revision = QLineEdit("main")
        self.btn_fetch = QPushButton("Fetch GGUF Files")
        self.btn_fetch.clicked.connect(self._fetch)
        self.file_combo = QComboBox()
        self.file_combo.setEditable(True)
        self.file_combo.setInsertPolicy(QComboBox.NoInsert)
        self.file_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.info_label = _plain_label("muted")
        source_form.addRow("Source:", self.source)
        source_form.addRow("Revision:", self.revision)
        source_form.addRow("", self.btn_fetch)
        source_form.addRow("GGUF File:", self.file_combo)
        source_form.addRow("", self.info_label)
        form_layout.addWidget(source_box)

        detail_box = QGroupBox("Custom Model Details")
        detail_form = QFormLayout(detail_box)
        self.model_id = QLineEdit()
        self.label_edit = QLineEdit()
        self.tier = QComboBox()
        for key, label in hs.TIER_LABELS.items():
            self.tier.addItem(label, key)
        self.role = QLineEdit("Custom user model")
        self.sha = QLineEdit()
        self.sha.setPlaceholderText("Optional 64-hex SHA256 (auto-filled when available)")
        detail_form.addRow("Model ID:", self.model_id)
        detail_form.addRow("Display Label:", self.label_edit)
        detail_form.addRow("Tier:", self.tier)
        detail_form.addRow("Role:", self.role)
        detail_form.addRow("Pinned SHA256:", self.sha)
        form_layout.addWidget(detail_box)
        form_layout.addStretch(1)
        scroll.setWidget(content)
        self._form = content
        layout.addWidget(scroll, 1)

        layout.addWidget(self.progress_bar)
        layout.addWidget(self.status_label)
        buttons = QHBoxLayout()
        self.btn_download = QPushButton("Save && Download")
        self.btn_download.setObjectName("primary")
        self.btn_download.clicked.connect(self._save_and_download)
        self.btn_save = QPushButton("Save Entry Only")
        self.btn_save.clicked.connect(self._save_only)
        for btn in (self.btn_download, self.btn_save, self.btn_cancel):
            buttons.addWidget(btn)
        buttons.addStretch(1)
        buttons.addWidget(self.btn_close)
        layout.addLayout(buttons)
        for btn in self.findChildren(QPushButton):
            btn.setAutoDefault(False)

        self.source.textEdited.connect(self._source_edited)
        self.revision.textEdited.connect(self._source_edited)
        self.file_combo.currentTextChanged.connect(self._file_changed)
        self.model_id.textEdited.connect(lambda _t: setattr(self, "_id_edited", True))
        self.label_edit.textEdited.connect(self._label_typed)
        self.tier.activated.connect(lambda _i: setattr(self, "_tier_edited", True))
        self.sha.textEdited.connect(lambda t: setattr(self, "_sha_edited", bool(t.strip())))

    def _sync_controls(self) -> None:
        idle = not self._busy()
        self._form.setEnabled(idle)
        self.btn_download.setEnabled(idle)
        self.btn_save.setEnabled(idle)
        self.btn_cancel.setEnabled(self._dl_thread is not None)

    def _filename(self) -> str:
        index = self.file_combo.currentIndex()
        text = self.file_combo.currentText()
        if index >= 0 and text == self.file_combo.itemText(index):
            return str(self.file_combo.itemData(index) or "")
        return text.strip()

    def _source_edited(self, _text: str) -> None:
        # A fetched file list belongs to the previous repo/revision.
        if self._files:
            keep = self._filename() if self.sender() is self.revision else ""
            self._files = {}
            self.file_combo.clear()
            self.file_combo.setEditText(keep)

    def _label_typed(self, text: str) -> None:
        self._label_edited = True
        if not self._id_edited:
            self.model_id.setText(_slugify(text))

    def _file_changed(self, _text: str) -> None:
        filename = self._filename()
        stem = re.sub(r"\.gguf$", "", filename.rpartition("/")[2], flags=re.I)
        if not self._label_edited:
            self.label_edit.setText(stem)
            if not self._id_edited:
                self.model_id.setText(_slugify(stem))
        if not self._sha_edited:
            self.sha.clear()
        self._show_file_info(self._files.get(filename))

    def _show_file_info(self, info: Optional[dict]) -> None:
        if not info:
            self.info_label.setText("")
            return
        size = info["size_gib"]
        published = _clean_sha(info.get("sha256"))
        if not self._tier_edited:
            key = next((k for limit, k in ((2.0, "1-Tiny"), (3.2, "2-Small"), (6.0, "3-Medium"), (11.0, "4-Mid"), (24.0, "5-Large"), (52.0, "6-XL"))
                        if size <= limit), "7-Frontier")
            self.tier.setCurrentIndex(max(0, self.tier.findData(key)))
        if not self._sha_edited:
            self.sha.setText(published)
        fit = _fit_text(_fit_result({"id": self.model_id.text(), "size_gib": size}, self.profile, self.compute))
        self.info_label.setText(
            f"Size: {size:.2f} GiB  ·  SHA256: {'published' if published else 'NOT published'}  ·  Hardware fit: {fit}"
        )

    def _read_source(self) -> Optional[tuple[str, str, str]]:
        text = self.source.text().strip()
        try:
            parsed = hs.parse_hf_source_input(text)
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid Source", str(exc))
            return None
        # Apply values embedded in a URL once, so later manual edits win.
        if text != self._applied_source:
            self._applied_source = text
            if parsed.get("filename"):
                self.file_combo.setEditText(parsed["filename"])
                self.revision.setText(parsed.get("revision") or "main")
            elif parsed.get("revision") not in (None, "", "main"):
                self.revision.setText(parsed["revision"])
        return parsed["repo"], self._filename(), self.revision.text().strip() or "main"

    def _fetch(self) -> None:
        text = self.source.text().strip()
        source = self._read_source()
        if source is None:
            return
        repo, _, revision = source
        filename = hs.parse_hf_source_input(text).get("filename")
        if filename:
            self._inspect("inspect", repo, source[1], revision, self._inspected)
        else:
            self._inspect("list", repo, "", revision, self._listed)

    def _listed(self, files: list) -> None:
        if not files:
            QMessageBox.information(self, "No GGUF Files", "No downloadable GGUF files were found in that repository.")
            return
        self._files = {f["filename"]: f for f in files}
        self.file_combo.blockSignals(True)
        self.file_combo.clear()
        for f in files:
            sha = "SHA256 ✓" if f.get("sha256") else "no SHA256"
            self.file_combo.addItem(f"{f['filename']}  ({f['size_gib']:.2f} GiB)  {sha}", f["filename"])
        self.file_combo.blockSignals(False)
        self._file_changed("")
        self.status_label.setText(f"Found {len(files)} GGUF file(s).")

    def _inspected(self, info: dict) -> None:
        self._info = info
        self._files[info["filename"]] = info
        self._show_file_info(info)

    def _cached_info(self, repo: str, filename: str, revision: str) -> Optional[dict]:
        info = self._info
        if info and (info["repo"], info["filename"], info["revision"]) == (repo, filename, revision):
            return info
        return None

    def _build_entry(self) -> Optional[dict]:
        source = self._read_source()
        if source is None:
            return None
        repo, filename, revision = source
        model_id = self.model_id.text().strip()
        label = self.label_edit.text().strip()
        sha = _clean_sha(self.sha.text())
        name = filename.rpartition("/")[2]
        problem = ""
        if not filename.lower().endswith(".gguf") or ".." in filename.split("/"):
            problem = "Choose or type a .gguf filename from the repository."
        elif not model_id or not label:
            problem = "Model ID and Display Label are required."
        elif sha and not re.fullmatch(r"[0-9a-f]{64}", sha):
            problem = "Pinned SHA256 must be exactly 64 hexadecimal characters (or empty)."
        hs.reload_local_models()
        existing = hs.get_model_by_id(model_id)
        if not problem and existing and not existing.get("custom"):
            problem = f"'{model_id}' is a built-in model ID. Choose a different Model ID."
        if problem:
            QMessageBox.warning(self, "Check Model Details", problem)
            return None

        # Keep different sources that share a filename from resolving to one local file.
        rel_path = name
        for other in hs.LOCAL_MODELS:
            if (other["id"] != model_id and str(other.get("rel_path", "")).lower() == name.lower()
                    and (other.get("hf_repo"), other.get("hf_file")) != (repo, filename)):
                rel_path = f"{model_id}/{name}"
                break
        entry = {
            "id": model_id,
            "label": label,
            "kind": "gguf",
            "rel_path": rel_path,
            "tier": self.tier.currentData(),
            "role": self.role.text().strip() or "Custom user model",
            "hf_repo": repo,
            "hf_file": filename,
            "hf_revision": revision,
        }
        if sha:
            entry["sha256"] = sha
        info = self._cached_info(repo, filename, revision) or self._files.get(filename)
        if info:
            entry["size_gib"] = round(info["size_gib"], 2)
        if hs.model_file_path(entry, self.models_dir) is None:
            QMessageBox.warning(self, "Unsafe Path", f"'{rel_path}' is not a safe path inside the models directory.")
            return None
        return entry

    def _confirm_replace(self, model_id: str) -> Optional[bool]:
        """False: new entry. True: replace approved. None: user declined."""
        if not hs.get_model_by_id(model_id):
            return False
        answer = QMessageBox.question(self, "Replace Custom Model", f"Replace the existing custom model '{model_id}'?")
        return True if answer == QMessageBox.Yes else None

    def _save_entry(self, entry: dict, replace: bool) -> Optional[dict]:
        try:
            saved = hs.save_custom_model(entry, replace=replace)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Save Failed", str(exc))
            return None
        hs.reload_local_models()
        self.changed = True
        return saved

    def _save_only(self) -> None:
        entry = self._build_entry()
        if entry is None:
            return
        replace = self._confirm_replace(entry["id"])
        if replace is None or self._save_entry(entry, replace) is None:
            return
        self.status_label.setText(f"Saved custom model '{entry['id']}'.")
        QMessageBox.information(self, "Entry Saved", f"Saved custom model '{entry['id']}'.")

    def _save_and_download(self) -> None:
        entry = self._build_entry()
        if entry is None:
            return
        key = (entry["hf_repo"], entry["hf_file"], entry["hf_revision"])
        info = self._cached_info(*key)
        if info is None:
            self._inspect("inspect", *key, self._inspected_then_download)
            return
        entry["size_gib"] = round(info["size_gib"], 2)
        if self._sha_conflict(entry.get("sha256", ""), info.get("sha256", "")):
            return
        replace = self._confirm_replace(entry["id"])
        if replace is None or not self._confirm_download(entry, info):
            return
        saved = self._save_entry(entry, replace)
        if saved is not None:
            self._start_download(saved)

    def _inspected_then_download(self, info: dict) -> None:
        self._inspected(info)
        filename, revision = self._filename(), self.revision.text().strip() or "main"
        if self._cached_info(info["repo"], filename, revision) is None:
            QMessageBox.warning(
                self, "Metadata Mismatch",
                f"Hugging Face returned different details than requested for {filename} @ {revision}.",
            )
            return
        self._save_and_download()


# ---------------------------------------------------------------------------
# Main Window
# ---------------------------------------------------------------------------


class _UpdateCheckThread(QThread):
    checked = Signal(dict)

    def __init__(self, force: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._force = force

    def run(self) -> None:
        checker = getattr(hc, "check_for_updates", None)
        if not callable(checker):
            return
        try:
            result = checker(force=self._force)
        except Exception:
            result = {"status": "offline"}
        if isinstance(result, dict):
            self.checked.emit(result)


class _SplashPage(QWidget):
    """Full-window startup splash screen dismissed by Enter/Return/Space/Escape or click."""

    def __init__(self, image_path: Path, on_dismiss, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._on_dismiss = on_dismiss
        self._pixmap = QPixmap(str(image_path)) if image_path.is_file() else QPixmap()
        self.setObjectName("splashPage")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("QWidget#splashPage { background-color: #0B0918; }")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(0)

        self.image_label = QLabel()
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.image_label.setCursor(Qt.PointingHandCursor)
        self.image_label.setStyleSheet("background-color: transparent;")
        if self._pixmap.isNull():
            self.image_label.setText("HARNESS")
            self.image_label.setStyleSheet(
                "background-color: transparent; color: #5CECC0; font-size: 42px; font-weight: 700;"
            )
        layout.addWidget(self.image_label, 1)

    def _update_pixmap(self) -> None:
        if self._pixmap.isNull():
            return
        size = self.image_label.size()
        if size.width() > 0 and size.height() > 0:
            scaled = self._pixmap.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.image_label.setPixmap(scaled)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_pixmap()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._update_pixmap()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._on_dismiss()
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space, Qt.Key_Escape):
            self._on_dismiss()
            event.accept()
            return
        super().keyPressEvent(event)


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
        self.hw_profile = None
        self.llama_models: dict[str, dict] = {}
        self.active_proc: Optional[QProcess] = None
        self.sched_proc: Optional[QProcess] = None
        self._update_thread: Optional[_UpdateCheckThread] = None
        self._check_thread: Optional[_ModelCheckThread] = None
        self._verify_thread: Optional[_VerifyModelsThread] = None
        self._memory_probe: Optional[tuple[float, dict]] = None
        self.switch_to_cli_requested = False
        self.shown_agent_id = ""
        self.md_path: Optional[Path] = None
        self.md_loaded = ""  # editor baseline (LF line endings)
        self.md_crlf = False
        self._cs_rows: list[dict] = []
        self._cs_loaded_key: Optional[str] = None
        self._cs_editing_id = ""
        self._cs_id_edited = False
        self._cs_snapshot: Optional[dict] = None
        self._launch_local_model_id = ""
        self._installed_local_models: list[dict] = []
        self._settings_snapshot: Optional[dict] = None
        self._llama_snapshot: Optional[dict] = None
        self._sched_entries: list[dict] = []
        self._sched_state: dict = hsched.load_schedule_state()
        self._sched_next_runs: dict[str, str] = {}
        self._sched_editing_id = ""
        self._sched_original = None
        self._sched_id_edited = False
        self._sched_snapshot: Optional[dict] = None
        self._sched_user_modified = False
        self._sched_guarding = False
        self._sched_running_id = ""
        self._sched_backend = "none"
        self._revoked_rules: set[tuple[str, str]] = set()
        self._last_tab_idx = 0
        self._last_stack_idx = -1
        self._guarding_tab = False
        self._guarding_stack = False
        self._initial_load = True

        self.root_stack = QStackedWidget()
        self.splash_page = _SplashPage(WORKSPACE / "assets" / "harness-splash.jpg", self.dismiss_splash)
        self.tabs = QTabWidget()
        self.root_stack.addWidget(self.splash_page)
        self.root_stack.addWidget(self.tabs)
        show_splash = hc.is_splash_enabled(self.cfg)
        self.root_stack.setCurrentIndex(0 if show_splash else 1)
        self.setCentralWidget(self.root_stack)

        self.status = QStatusBar()
        self.setStatusBar(self.status)
        if show_splash:
            self.status.hide()
        self.update_badge = QLabel("")
        self.update_badge.setStyleSheet("padding: 0 6px;")
        self.update_badge.hide()
        self.model_check_label = QLabel("")
        self.model_check_label.setObjectName("mutedSmall")
        self.model_check_label.hide()
        self.status.addPermanentWidget(self.model_check_label)
        self.status.addPermanentWidget(self.update_badge)

        self.launch_tab = self._build_launch_tab()
        self.agents_tab = self._build_agents_tab()
        self.models_tab = self._build_models_tab()
        self.local_api_tab = self._build_local_api_tab()
        self.schedules_tab = self._build_schedules_tab()
        self.settings_tab = self._build_settings_tab()

        self.tabs.addTab(self.launch_tab, "Launch")
        self.tabs.addTab(self.agents_tab, "Agents")
        self.tabs.addTab(self.models_tab, "Models && Diagnostics")
        self.tabs.addTab(self.local_api_tab, "Local API")
        self.tabs.addTab(self.schedules_tab, "Schedules")
        self.tabs.addTab(self.settings_tab, "Settings")
        self.tabs.currentChanged.connect(self._on_main_tab_changed)

        self.reload_all()
        self._initial_load = False
        self._start_update_check()
        if show_splash:
            self.splash_page.setFocus()
        else:
            self.tabs.setFocus()

    def dismiss_splash(self) -> None:
        self.root_stack.setCurrentIndex(1)
        self.status.show()
        self.tabs.setFocus()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.root_stack.currentIndex() == 0:
            self.splash_page.setFocus()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self.root_stack.currentIndex() == 0 and event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.dismiss_splash()
            event.accept()
            return
        super().keyPressEvent(event)

    # ----- Tab 1: Launch -----

    def _build_launch_tab(self) -> QWidget:
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setSpacing(10)

        cfg_box = QGroupBox("Session Configuration")
        form = QFormLayout(cfg_box)
        form.setLabelAlignment(Qt.AlignRight)

        proj_row = QHBoxLayout()
        self.launch_project = QComboBox()
        self.launch_project.setEditable(True)
        self.launch_project.setToolTip(
            "Folder containing the project or codebase you want Harness to work in."
        )
        self.launch_project.currentTextChanged.connect(self._update_launch_preview)
        btn_browse_proj = QPushButton("Browse...")
        btn_browse_proj.clicked.connect(self._browse_launch_project)
        proj_row.addWidget(self.launch_project, 1)
        proj_row.addWidget(btn_browse_proj)
        form.addRow("Project Directory:", proj_row)

        self.launch_stack = QComboBox()
        self.launch_stack.setToolTip(
            "Choose which team of AI roles works on your project (e.g., Solo assistant, Dual planner + coder, or Full Team)."
        )
        self.launch_stack.currentIndexChanged.connect(self._on_launch_stack_changed)
        stack_row = QHBoxLayout()
        btn_stacks = QPushButton("Manage Stacks...")
        btn_stacks.clicked.connect(self._manage_stacks)
        stack_row.addWidget(self.launch_stack, 1)
        stack_row.addWidget(btn_stacks)
        form.addRow("Agent Stack:", stack_row)

        self.launch_execution = QComboBox()
        for key, spec in hc.EXECUTION_MODES.items():
            self.launch_execution.addItem(f"{spec['label']} — {spec['short_desc']}", key)
        self.launch_execution.activated.connect(self._save_execution_mode)
        form.addRow("Execution Mode:", self.launch_execution)

        self.launch_stack_info = QLabel("")
        self.launch_stack_info.setWordWrap(True)
        self.launch_stack_info.setObjectName("muted")
        form.addRow("Active Roles:", self.launch_stack_info)

        self.launch_mode = QComboBox()
        self.launch_mode.addItem("Local Only (runs 100% privately on your PC)", "local")
        self.launch_mode.addItem("Hybrid (pick local or cloud API model per agent)", "api")
        self.launch_mode.setToolTip(
            "Local Only: all agents run privately and free on your PC.\n"
            "Hybrid: pick a local model or any saved Cloud API profile per agent below."
        )
        self.launch_mode.currentIndexChanged.connect(self._on_launch_mode_changed)
        form.addRow("Run Mode:", self.launch_mode)

        self.reference_images = QListWidget()
        self.reference_images.setMaximumHeight(76)
        refs = QHBoxLayout()
        add_ref = QPushButton("Import images…")
        add_ref.clicked.connect(self._pick_reference_images)
        remove_ref = QPushButton("Remove selected")
        remove_ref.clicked.connect(lambda: self.reference_images.takeItem(self.reference_images.currentRow()))
        self.reference_images.model().rowsInserted.connect(lambda *_: self._update_launch_preview())
        self.reference_images.model().rowsRemoved.connect(lambda *_: self._update_launch_preview())
        refs.addWidget(add_ref)
        refs.addWidget(remove_ref)
        form.addRow("Reference images", self.reference_images)
        form.addRow("", refs)

        layout.addWidget(cfg_box)

        self.custom_stack_box = self._build_custom_stack_builder()
        layout.addWidget(self.custom_stack_box)

        cmd_box = QGroupBox("Command Preview")
        cmd_layout = QHBoxLayout(cmd_box)
        self.launch_cmd_preview = QPlainTextEdit()
        self.launch_cmd_preview.setObjectName("cmdPreview")
        self.launch_cmd_preview.setReadOnly(True)
        self.launch_cmd_preview.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.launch_cmd_preview.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.launch_cmd_preview.setFixedHeight(52)
        btn_copy = QPushButton("Copy")
        btn_copy.clicked.connect(self._copy_launch_command)
        cmd_layout.addWidget(self.launch_cmd_preview, 1)
        cmd_layout.addWidget(btn_copy, 0, Qt.AlignTop)
        layout.addWidget(cmd_box)

        actions = QHBoxLayout()
        self.btn_launch = QPushButton("Launch Harness in Terminal")
        self.btn_launch.setObjectName("primary")
        self.btn_launch.clicked.connect(self._launch_session)
        btn_open_cli = QPushButton("Switch to Terminal Menu && Exit")
        btn_open_cli.setToolTip("Close this Desktop App and switch back to the text-based Terminal Menu.")
        btn_open_cli.clicked.connect(self._switch_to_cli)
        btn_refresh = QPushButton("Refresh")
        btn_refresh.clicked.connect(self._refresh_all_clicked)
        actions.addWidget(self.btn_launch)
        actions.addWidget(btn_open_cli)
        actions.addStretch(1)
        btn_bug = QPushButton("Copy Bug Report")
        btn_bug.clicked.connect(self._report_bug)
        actions.addWidget(btn_bug)
        actions.addWidget(btn_refresh)
        layout.addLayout(actions)

        self.launch_status_box = QGroupBox("Environment Status && Quick Guide")
        status_layout = QVBoxLayout(self.launch_status_box)
        status_layout.setSpacing(6)
        self.launch_readiness_label = QLabel("")
        self.launch_readiness_label.setWordWrap(True)
        self.launch_readiness_label.setObjectName("muted")
        status_layout.addWidget(self.launch_readiness_label)
        self.launch_tips_label = QLabel(
            "• Solo runs a single agent with all tools in Focused mode.\n"
            "• Dual / Full Team / Plugin stacks split planning, coding, and review across specialized agents.\n"
            "• Switch Run Mode between Local Only or Hybrid and choose each agent's model in the Agent Stack Builder."
        )
        self.launch_tips_label.setWordWrap(True)
        self.launch_tips_label.setObjectName("mutedSmall")
        status_layout.addWidget(self.launch_tips_label)
        status_actions = QHBoxLayout()
        self.btn_launch_get_models = QPushButton("Browse / Download Local Models...")
        self.btn_launch_get_models.clicked.connect(lambda: self._open_model_dialog(ModelCatalogDialog))
        self.btn_launch_open_models_tab = QPushButton("Open Models && Diagnostics")
        self.btn_launch_open_models_tab.clicked.connect(lambda: self.tabs.setCurrentWidget(self.models_tab))
        status_actions.addWidget(self.btn_launch_get_models)
        status_actions.addWidget(self.btn_launch_open_models_tab)
        status_actions.addStretch(1)
        status_layout.addLayout(status_actions)
        layout.addWidget(self.launch_status_box)
        layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(content)
        return scroll

    def _refresh_all_clicked(self) -> None:
        if not self._confirm_discard_all_unsaved():
            return
        self.reload_all()

    def _report_bug(self) -> None:
        description, ok = QInputDialog.getMultiLineText(self, "Copy Bug Report", "Describe the bug (optional):")
        if ok:
            QApplication.clipboard().setText(hc.build_bug_report_markdown(description))
            QMessageBox.information(
                self, "Copy Bug Report",
                f"Bug report copied. Review it before pasting it at {hc.ISSUES_URL}",
            )

    def _resolve_launch_project_path(self) -> str:
        typed = self.launch_project.currentText().strip()
        if not typed:
            return ""
        idx = self.launch_project.currentIndex()
        if idx >= 0 and typed == self.launch_project.itemText(idx).strip():
            data = self.launch_project.itemData(idx)
            if data:
                return str(data)
        return os.path.expanduser(typed)

    def _browse_launch_project(self) -> None:
        initial = self._resolve_launch_project_path() or self.launch_project.currentText().strip()
        d = QFileDialog.getExistingDirectory(self, "Select Project Directory", initial)
        if d:
            idx = self.launch_project.findData(d)
            self.launch_project.blockSignals(True)
            if idx >= 0:
                self.launch_project.setCurrentIndex(idx)
            else:
                self.launch_project.setCurrentIndex(-1)
                self.launch_project.setEditText(d)
            self.launch_project.blockSignals(False)
            self._update_launch_preview()

    def _build_custom_stack_builder(self) -> QGroupBox:
        box = QGroupBox("Agent Stack Builder")
        vbox = QVBoxLayout(box)
        vbox.setSpacing(8)

        self._cs_meta_widget = QWidget()
        top = QHBoxLayout(self._cs_meta_widget)
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(QLabel("Stack Name:"))
        self.cs_label = QLineEdit()
        self.cs_label.setPlaceholderText("My Custom Team")
        self.cs_label.textEdited.connect(self._on_cs_label_edited)
        top.addWidget(self.cs_label, 2)

        top.addWidget(QLabel("Stack ID:"))
        self.cs_id = QLineEdit()
        self.cs_id.setPlaceholderText("my-custom-team")
        self.cs_id.textEdited.connect(self._on_cs_id_edited)
        top.addWidget(self.cs_id, 1)

        self.cs_btn_delete = QPushButton("Delete Stack")
        self.cs_btn_delete.setObjectName("danger")
        self.cs_btn_delete.setEnabled(False)
        self.cs_btn_delete.clicked.connect(self._delete_custom_stack_inline)
        top.addWidget(self.cs_btn_delete)
        vbox.addWidget(self._cs_meta_widget)

        self.cs_routing_note = QLabel("")
        self.cs_routing_note.setWordWrap(True)
        self.cs_routing_note.setObjectName("mutedSmall")
        vbox.addWidget(self.cs_routing_note)



        rows_frame = QFrame()
        rows_frame.setFrameShape(QFrame.StyledPanel)
        self.cs_rows_layout = QVBoxLayout(rows_frame)
        self.cs_rows_layout.setContentsMargins(6, 6, 6, 6)
        self.cs_rows_layout.setSpacing(4)
        self.cs_rows_layout.addStretch(1)
        self.cs_primary_group = QButtonGroup(self)
        self.cs_primary_group.setExclusive(True)
        vbox.addWidget(rows_frame)

        bot = QHBoxLayout()
        self.cs_add_combo = QComboBox()
        self.cs_add_combo.setMinimumWidth(210)
        self.cs_btn_add = QPushButton("+ Add Agent")
        self.cs_btn_add.clicked.connect(self._cs_add_selected_agent)
        self.cs_btn_save = QPushButton("Save Stack")
        self.cs_btn_save.setObjectName("primary")
        self.cs_btn_save.clicked.connect(self._save_custom_stack_inline)
        bot.addWidget(self.cs_add_combo)
        bot.addWidget(self.cs_btn_add)
        bot.addStretch(1)
        bot.addWidget(self.cs_btn_save)
        vbox.addLayout(bot)
        media = QGroupBox("Generation models")
        media_layout = QVBoxLayout(media)
        self.media_list = QListWidget()
        self.media_list.setMaximumHeight(86)
        media_layout.addWidget(self.media_list)
        actions = QHBoxLayout()
        self.media_picker = QComboBox()
        actions.addWidget(self.media_picker, 1)
        add_media = QPushButton("Add model")
        add_media.clicked.connect(self._add_media_model)
        actions.addWidget(add_media)
        remove_media = QPushButton("Remove selected")
        remove_media.clicked.connect(self._remove_media_model)
        actions.addWidget(remove_media)
        media_layout.addLayout(actions)
        vbox.addWidget(media)
        return box

    def _on_cs_label_edited(self, text: str) -> None:
        if not self._cs_id_edited and not self._cs_editing_id:
            self.cs_id.blockSignals(True)
            self.cs_id.setText(_slugify(text))
            self.cs_id.blockSignals(False)
        self._update_launch_preview()

    def _on_cs_id_edited(self, _text: str) -> None:
        self._cs_id_edited = True
        self._update_launch_preview()

    @staticmethod
    def _cs_split_combo_value(raw: str) -> tuple[str, str]:
        val = str(raw or "local").strip()
        if val == "local":
            return "local", ""
        if val.startswith("local:"):
            return "local", val[6:]
        return val, ""

    def _cs_local_combo_value(self) -> str:
        return f"local:{self._launch_local_model_id}" if self._launch_local_model_id else "local"

    def _cs_is_custom_stack_id(self, sid: str) -> bool:
        if sid == CUSTOM_STACK_SENTINEL:
            return True
        if sid in hc.AGENT_STACKS:
            return False
        spec = hc.get_all_stacks().get(sid, {})
        return "plugin_id" not in spec

    def _cs_effective_agent_routes(self) -> dict[str, str]:
        return {
            r["agent"]: self._cs_split_combo_value(str(r["model_combo"].currentData() or "local"))[0]
            for r in self._cs_rows
        }

    def _cs_preferred_api_route(self) -> str:
        active = hc.get_active_api_profile()
        if active and active.get("id"):
            return f"api:{active['id']}"
        profiles = hc.get_saved_api_profiles()
        if profiles:
            pid = profiles[0].get("id") or profiles[0].get("name", "")
            if pid:
                return f"api:{pid}"
        return "api:unconfigured"

    def _launch_routes(self, *, saved_only=False) -> dict:
        sid = self.launch_stack.currentData() or "team"
        mode = self.launch_mode.currentData() or "local"
        if not saved_only and self._cs_rows:
            routes = self._cs_effective_agent_routes()
            spec = {"active_agents": list(routes), "agent_models": routes}
        else:
            spec = hc.get_agent_stack_spec(sid)
        return hc.resolve_effective_routes(
            spec, mode,
            local_model_id=self._launch_local_model_id,
        )

    def _cs_update_routing_note(self, resolution: dict) -> None:
        if resolution["conflicts"]:
            self.cs_routing_note.setText("\n".join(resolution["conflicts"]))
        elif resolution["mode"] == "local":
            self.cs_routing_note.setText(
                "Local Only mode: pick the local GGUF model below (all local agents share one active llama-server model)."
            )
        else:
            self.cs_routing_note.setText(
                "Hybrid mode: pick a local model or saved Cloud API profile per agent (local agents share one active llama-server model)."
            )

    def _cs_populate_model_combo(self, combo: QComboBox, selected_route: str = "local") -> None:
        mode = self.launch_mode.currentData() or "local"
        sid = self.launch_stack.currentData() or "team"
        route_kind, route_local_id = self._cs_split_combo_value(selected_route)
        if route_kind == "local":
            effective_mid = route_local_id or self._launch_local_model_id
            target_data = f"local:{effective_mid}" if effective_mid else "local"
        elif mode == "local" and not self._cs_is_custom_stack_id(sid):
            target_data = self._cs_local_combo_value()
        else:
            target_data = route_kind

        installed = self._installed_local_models
        installed_ids = {m["id"] for m in installed}
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(
            "Local: (auto — default local model)" if installed else "Local: (no local models installed)",
            "local",
        )
        for m in installed:
            combo.addItem(f"Local: {m['label']} ({m['size_gib']:.2f} GiB)", f"local:{m['id']}")
        if self._launch_local_model_id and self._launch_local_model_id not in installed_ids:
            combo.addItem(f"Local: {self._launch_local_model_id} (not installed)", f"local:{self._launch_local_model_id}")

        suffix = " [conflicts with Local Only mode]" if mode == "local" else ""
        for p in hc.get_saved_api_profiles():
            pid = p["id"]
            route = f"api:{pid}"
            match = route.casefold() == target_data.casefold()
            if mode != "local" or match:
                combo.addItem(
                    f"API: {p.get('name', pid)} ({p.get('model', '')}){suffix}",
                    target_data if match else route,
                )
        if combo.findData(target_data) < 0:
            if target_data.startswith("local:"):
                mid = target_data[6:]
                combo.addItem(f"Local: {mid} (not installed)", target_data)
            else:
                label = f"API: {target_data.removeprefix('api:')} [missing]{suffix}"
                if target_data == "api:active" and mode != "local":
                    label = "API: default saved profile"
                combo.addItem(label, target_data)
        combo.setCurrentIndex(max(0, combo.findData(target_data)))
        combo.blockSignals(False)

    def _cs_refresh_row_models(self) -> None:
        # Preserve each row's configured route when Run Mode changes so custom api_agents are never dropped.
        for row in self._cs_rows:
            combo = row["model_combo"]
            self._cs_populate_model_combo(combo, combo.currentData() or "local")

    def _on_cs_row_model_changed(self, changed_row: dict) -> None:
        raw = str(changed_row["model_combo"].currentData() or "local")
        route_kind, mid = self._cs_split_combo_value(raw)
        if route_kind == "local":
            self._launch_local_model_id = mid
            target_val = self._cs_local_combo_value()
            for row in self._cs_rows:
                if row is changed_row:
                    continue
                other_kind, _ = self._cs_split_combo_value(str(row["model_combo"].currentData() or "local"))
                if other_kind == "local":
                    combo = row["model_combo"]
                    combo.blockSignals(True)
                    idx = combo.findData(target_val)
                    if idx >= 0:
                        combo.setCurrentIndex(idx)
                    combo.blockSignals(False)
        self._on_cs_builder_changed()

    def _cs_clear_rows(self) -> None:
        for row in self._cs_rows:
            self.cs_primary_group.removeButton(row["radio"])
            row["widget"].setParent(None)
            row["widget"].deleteLater()
        self._cs_rows.clear()

    def _cs_add_agent_row(self, agent_name: str, route: str = "local", is_primary: bool = False) -> dict:
        slug_to_name, name_to_slug = _agent_slug_maps(self.agents)
        raw_canon = _canonical_agent_id(agent_name, name_to_slug)
        base_slug, requested_num = hc.split_agent_instance(raw_canon)
        existing_refs = [r["agent"] for r in self._cs_rows]
        if requested_num <= 1 and raw_canon.casefold() in {e.casefold() for e in existing_refs}:
            inst_ref = hc.next_agent_instance(base_slug, existing_refs)
        elif raw_canon.casefold() in {e.casefold() for e in existing_refs}:
            inst_ref = hc.next_agent_instance(base_slug, existing_refs)
        else:
            inst_ref = hc.format_agent_instance(base_slug, requested_num)
        _, inst_num = hc.split_agent_instance(inst_ref)

        row_w = QWidget()
        row_l = QHBoxLayout(row_w)
        row_l.setContentsMargins(2, 2, 2, 2)
        row_l.setSpacing(8)

        radio = QRadioButton("★")
        radio.setToolTip("Set as Primary (default) agent for this stack")
        self.cs_primary_group.addButton(radio)
        radio.toggled.connect(self._on_cs_builder_changed)

        display = slug_to_name.get(base_slug, base_slug)
        if inst_num >= 2:
            label_text = f"{display} #{inst_num} ({inst_ref})" if display != base_slug else f"{base_slug} #{inst_num}"
        else:
            label_text = f"{display} ({base_slug})" if display != base_slug else base_slug
        lbl = QLabel(label_text)
        lbl.setObjectName("strongLabel")
        lbl.setMinimumWidth(145)

        combo = QComboBox()
        self._cs_populate_model_combo(combo, route)

        btn_dup = QPushButton("+")
        btn_dup.setFixedWidth(28)
        btn_dup.setToolTip(f"Add another independent copy of {display}")

        btn_rm = QPushButton("✕")
        btn_rm.setFixedWidth(30)
        btn_rm.clicked.connect(lambda _checked=False, a=inst_ref: self._cs_remove_agent_row(a))

        row_l.addWidget(radio)
        row_l.addWidget(lbl)
        row_l.addWidget(combo, 1)
        row_l.addWidget(btn_dup)
        row_l.addWidget(btn_rm)

        self.cs_rows_layout.insertWidget(self.cs_rows_layout.count() - 1, row_w)
        row_entry = {
            "agent": inst_ref,
            "base_agent": base_slug,
            "widget": row_w,
            "radio": radio,
            "model_combo": combo,
            "dup_btn": btn_dup,
            "remove_btn": btn_rm,
        }
        btn_dup.clicked.connect(lambda _checked=False, r=row_entry: self._cs_duplicate_agent_row(r))
        combo.currentIndexChanged.connect(lambda _idx=0, r=row_entry: self._on_cs_row_model_changed(r))
        self._cs_rows.append(row_entry)
        if is_primary or len(self._cs_rows) == 1:
            radio.setChecked(True)
        self._cs_sync_row_controls()
        return row_entry

    def _cs_duplicate_agent_row(self, row_entry: dict) -> dict:
        base_slug = str(row_entry.get("base_agent") or hc.split_agent_instance(row_entry["agent"])[0])
        route = str(row_entry["model_combo"].currentData() or self._cs_default_route_for_new_agent())
        new_row = self._cs_add_agent_row(base_slug, route=route, is_primary=False)
        self._on_cs_builder_changed()
        self.status.showMessage(f"Added copy '{new_row['agent']}' to stack.", 3000)
        return new_row

    def _cs_remove_agent_row(self, agent_name: str) -> None:
        if len(self._cs_rows) <= 1:
            return
        target = next((r for r in self._cs_rows if r["agent"] == agent_name), None)
        if target is None:
            return
        was_primary = target["radio"].isChecked()
        self.cs_primary_group.removeButton(target["radio"])
        target["widget"].setParent(None)
        target["widget"].deleteLater()
        self._cs_rows.remove(target)
        for pid in ("gen3d", "genaudio"):
            generator = f"plg-{pid}-generator"
            if target["base_agent"] == generator and not any(
                r["base_agent"] in (generator, "solo") for r in self._cs_rows
            ):
                for i in reversed(range(self.media_list.count())):
                    if self.media_list.item(i).data(Qt.UserRole)[0] == pid:
                        self.media_list.takeItem(i)
        if was_primary and self._cs_rows:
            self._cs_rows[0]["radio"].setChecked(True)
        self._cs_sync_row_controls()
        self._on_cs_builder_changed()

    def _cs_sync_row_controls(self) -> None:
        can_remove = len(self._cs_rows) > 1
        for row in self._cs_rows:
            row["remove_btn"].setEnabled(can_remove)
            row["remove_btn"].setToolTip(
                "Remove agent from stack" if can_remove else "A stack must have at least 1 agent."
            )
        self._cs_refresh_add_combo()

    def _pick_reference_images(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Import reference images", "", "Images (*.png *.jpg *.jpeg *.webp)")
        for filename in files:
            if not self.reference_images.findItems(filename, Qt.MatchExactly):
                self.reference_images.addItem(filename)

    def _media_models(self):
        selected = {}
        for i in range(self.media_list.count()):
            pid, mid = self.media_list.item(i).data(Qt.UserRole)
            selected.setdefault(pid, []).append(mid)
        return selected

    def _refresh_launch_plugin_models(self):
        if not hasattr(self, "media_picker"):
            return
        self.media_picker.clear()
        enabled = set()
        models_dir = hc.get_models_dir(getattr(self, "cfg", None) or hc.load_env_vars())
        for pool in _plugin_model_pools():
            pid = pool.get("plugin_id")
            if pid in ("gen3d", "genaudio") and pool.get("plugin_enabled"):
                enabled.add(pid)
                settings = hp.get_plugin_settings(pid)
                if settings.get(pid.upper() + "_BACKEND") == "byo":
                    provider = settings.get(pid.upper() + "_BYO_PROVIDER")
                    if provider:
                        self.media_picker.addItem(f"{pool['label']} · Cloud ({provider})", (pid, f"byo-{provider}"))
                for model in pool["models"]:
                    missing = "" if _is_pool_model_installed(model, models_dir) else " (not installed)"
                    self.media_picker.addItem(f"{pool['label']} · {model['label']}{missing}", (pid, model["id"]))

        for i in reversed(range(self.media_list.count())):
            if self.media_list.item(i).data(Qt.UserRole)[0] not in enabled:
                self.media_list.takeItem(i)

    def _append_media(self, pid, mid):
        item = QListWidgetItem(f"{'3D' if pid == 'gen3d' else 'Audio'} · {mid}")
        item.setData(Qt.UserRole, (pid, mid))
        self.media_list.addItem(item)

    def _load_media(self, spec):
        self.media_list.clear()
        selected = spec.get("media_models")
        if selected is None:
            selected = {}
            for pool in _plugin_model_pools():
                pid = pool.get("plugin_id")
                if pid not in ("gen3d", "genaudio") or not pool.get("plugin_enabled"):
                    continue
                if spec.get("id") == "solo" or any(r["agent"].startswith(f"plg-{pid}-") for r in self._cs_rows):
                    settings = hp.get_plugin_settings(pid)
                    mid = settings.get(pid.upper() + "_DEFAULT_MODEL")
                    if settings.get(pid.upper() + "_BACKEND") == "byo":
                        mid = "byo-" + str(settings[pid.upper() + "_BYO_PROVIDER"])
                    if mid:
                        selected[pid] = [mid]
        for pid, mids in selected.items():
            for mid in mids:
                self._append_media(pid, mid)

    def _add_media_model(self):
        choice = self.media_picker.currentData()
        if not choice:
            return
        pid, mid = choice
        if mid not in self._media_models().get(pid, []):
            self._append_media(pid, mid)
            generator = f"plg-{pid}-generator"
            if not any(hc.split_agent_instance(r["agent"])[0] in ("solo", generator) for r in self._cs_rows):
                self._cs_add_agent_row(generator, route=self._cs_default_route_for_new_agent(), is_primary=False)
            self._on_cs_builder_changed()

    def _remove_media_model(self):
        item = self.media_list.takeItem(self.media_list.currentRow())
        if item:
            pid, _ = item.data(Qt.UserRole)
            if pid not in self._media_models():
                for row in list(self._cs_rows):
                    if row["base_agent"] == f"plg-{pid}-generator" and not row["radio"].isChecked():
                        self._cs_remove_agent_row(row["agent"])
        self._on_cs_builder_changed()

    def _cs_default_route_for_new_agent(self) -> str:
        """Inherit the active Run Mode or stack's API route for newly added agents."""
        mode = self.launch_mode.currentData() or "local"
        if mode == "local" or not self._cs_rows:
            return self._cs_local_combo_value()
        routes = [self._cs_split_combo_value(str(r["model_combo"].currentData() or "local"))[0] for r in self._cs_rows]
        if all(r.startswith("api:") for r in routes):
            primary_route = next(
                (self._cs_split_combo_value(str(r["model_combo"].currentData() or ""))[0]
                 for r in self._cs_rows if r["radio"].isChecked()),
                "",
            )
            return primary_route if primary_route.startswith("api:") else routes[0]
        return self._cs_local_combo_value()

    def _cs_current_state(self) -> dict:
        return {
            "label": self.cs_label.text().strip(),
            "media_models": self._media_models(),
            "id": self.cs_id.text().strip(),
            "rows": [
                (r["agent"], self._cs_split_combo_value(str(r["model_combo"].currentData() or "local"))[0], r["radio"].isChecked())
                for r in self._cs_rows
            ],
        }

    def _cs_dirty(self) -> bool:
        if self._cs_snapshot is None:
            return False
        sid = self.launch_stack.currentData() or "team"
        if not self._cs_is_custom_stack_id(sid):
            return False
        return self._cs_current_state() != self._cs_snapshot

    def _cs_structural_dirty(self) -> bool:
        """True when a built-in/plugin stack's agent roster or primary agent was modified."""
        if self._cs_snapshot is None:
            return False
        sid = self.launch_stack.currentData() or "team"
        if self._cs_is_custom_stack_id(sid):
            return False
        cur_roster = [(a, p) for a, _r, p in self._cs_current_state()["rows"]]
        orig_roster = [(a, p) for a, _r, p in self._cs_snapshot["rows"]]
        return cur_roster != orig_roster

    def _confirm_discard_cs(self) -> bool:
        if not self._cs_dirty():
            return True
        return (
            QMessageBox.question(
                self, "Unsaved Custom Stack", "Discard unsaved custom stack changes?"
            )
            == QMessageBox.Yes
        )

    def _cs_refresh_add_combo(self) -> None:
        slug_to_name, name_to_slug = _agent_slug_maps(self.agents)
        existing_refs = [_canonical_agent_id(r["agent"], name_to_slug) for r in self._cs_rows]
        self.cs_add_combo.blockSignals(True)
        self.cs_add_combo.clear()
        for name in _available_agent_names():
            slug = _canonical_agent_id(name, name_to_slug)
            display = slug_to_name.get(slug, slug)
            label = f"{display} ({slug})" if display != slug else slug
            next_ref = hc.next_agent_instance(slug, existing_refs)
            _, next_n = hc.split_agent_instance(next_ref)
            if next_n > 1:
                label = f"{label}  (add #{next_n})"
            self.cs_add_combo.addItem(label, slug)
        self.cs_add_combo.addItem("+ New custom agent...", NEW_AGENT_SENTINEL)
        self.cs_add_combo.blockSignals(False)

    def _cs_add_selected_agent(self) -> None:
        default_route = self._cs_default_route_for_new_agent()
        choice = self.cs_add_combo.currentData()
        if choice == NEW_AGENT_SENTINEL:
            raw, ok = QInputDialog.getText(
                self, "New Custom Agent", "Agent slug / name (lowercase letters, digits, hyphens):"
            )
            if not ok:
                return
            slug = _slugify(raw)
            if not slug or not hc.SLUG_RE.match(slug):
                QMessageBox.warning(
                    self, "Invalid Agent Name", "Agent name must use lowercase letters, digits, and hyphens."
                )
                return
            ensure_fn = getattr(hc, "ensure_agent_markdown", None)
            if callable(ensure_fn):
                try:
                    ensure_fn(slug)
                    self._reload_agents()
                except Exception as exc:
                    QMessageBox.warning(self, "Create Agent Failed", str(exc))
                    return
            added = self._cs_add_agent_row(slug, route=default_route, is_primary=False)
            self._on_cs_builder_changed()
            self.status.showMessage(f"Added agent '{added['agent']}' to custom stack.", 3000)
            return
        if choice:
            added = self._cs_add_agent_row(str(choice), route=default_route, is_primary=False)
            self._on_cs_builder_changed()
            if "#" in added["agent"]:
                self.status.showMessage(f"Added copy '{added['agent']}' to stack.", 3000)

    def _cs_load_template(self) -> None:
        self._cs_loaded_key = CUSTOM_STACK_SENTINEL
        self._cs_loaded_spec = None
        self._cs_editing_id = ""
        self._cs_id_edited = False
        self.cs_label.blockSignals(True)
        self.cs_label.clear()
        self.cs_label.blockSignals(False)
        self.cs_id.blockSignals(True)
        self.cs_id.clear()
        self.cs_id.blockSignals(False)
        self.cs_btn_delete.setEnabled(False)
        self._cs_clear_rows()
        available = _available_agent_names()
        starter = [a for a in DEFAULT_CUSTOM_TEMPLATE if a in available] or list(DEFAULT_CUSTOM_TEMPLATE)
        default_route = self._cs_local_combo_value()
        for idx, ag in enumerate(starter):
            self._cs_add_agent_row(ag, route=default_route, is_primary=(idx == 0))
        self._cs_sync_row_controls()
        self._load_media(self._cs_loaded_spec or {})
        self._cs_snapshot = self._cs_current_state()

    def _cs_load_saved_stack(self, stack_id: str) -> None:
        spec = hc.get_all_stacks().get(stack_id)
        if not spec:
            return
        _, name_to_slug = _agent_slug_maps(self.agents)
        is_custom = self._cs_is_custom_stack_id(stack_id)
        self._cs_loaded_key = stack_id
        self._cs_loaded_spec = dict(spec)
        self._cs_editing_id = stack_id if is_custom else ""
        self._cs_id_edited = is_custom
        self.cs_label.blockSignals(True)
        self.cs_label.setText(str(spec.get("label") or "") if is_custom else "")
        self.cs_label.blockSignals(False)
        self.cs_id.blockSignals(True)
        self.cs_id.setText(str(spec.get("id") or stack_id) if is_custom else "")
        self.cs_id.blockSignals(False)
        self.cs_btn_delete.setEnabled(is_custom)
        self._cs_clear_rows()

        raw_active = list(spec.get("active_agents") or ())
        active = list(dict.fromkeys(_canonical_agent_id(a, name_to_slug) for a in raw_active))
        default_agent = _canonical_agent_id(spec.get("default_agent") or "", name_to_slug)
        mode = self.launch_mode.currentData() or "local"
        if mode == "local" and not is_custom:
            routes = dict.fromkeys(active, "local")
        else:
            routes = _resolve_editor_stack_routes(spec, name_to_slug, self._cs_preferred_api_route())
        for idx, slug in enumerate(active):
            route = routes[slug]
            is_primary = (slug == default_agent) if default_agent in active else (idx == 0)
            self._cs_add_agent_row(slug, route=route, is_primary=is_primary)
        self._cs_sync_row_controls()
        self._load_media(self._cs_loaded_spec or {})
        self._cs_snapshot = self._cs_current_state()

    def _on_launch_mode_changed(self) -> None:
        sid = self.launch_stack.currentData() or "team"
        if not self._cs_is_custom_stack_id(sid):
            mode = self.launch_mode.currentData() or "local"
            spec = hc.get_all_stacks().get(sid, {})
            _, name_to_slug = _agent_slug_maps(self.agents)
            if mode == "api" and spec.get("api_agents"):
                routes = _resolve_editor_stack_routes(spec, name_to_slug, self._cs_preferred_api_route())
                for row in self._cs_rows:
                    self._cs_populate_model_combo(row["model_combo"], routes.get(row["agent"], "local"))
            else:
                self._cs_refresh_row_models()
        else:
            self._cs_refresh_row_models()
        self._on_launch_stack_changed()

    def _on_cs_builder_changed(self) -> None:
        sid = self.launch_stack.currentData() or "team"
        if sid == CUSTOM_STACK_SENTINEL:
            self._update_custom_draft_summary()
        else:
            self._update_active_roles_summary()
        self._update_launch_preview()

    def _update_active_roles_summary(self) -> None:
        sid = self.launch_stack.currentData() or "team"
        agents = [r["agent"] for r in self._cs_rows]
        if not agents:
            return
        slug_to_name, _ = _agent_slug_maps(self.agents)
        main_roles: list[str] = []
        util_roles: list[str] = []
        all_labels: list[str] = []
        for a in agents:
            base, inst_n = hc.split_agent_instance(a)
            base_display = slug_to_name.get(base, base)
            label_disp = f"{base_display} #{inst_n}" if inst_n >= 2 else base_display
            all_labels.append(label_disp)
            if base_display in UTILITY_ROLES:
                util_roles.append(label_disp)
            else:
                main_roles.append(label_disp)
        roles_text = ", ".join(main_roles) if main_roles else ", ".join(all_labels)
        if main_roles and util_roles:
            roles_text += f"  +  {', '.join(util_roles)} (utility roles)"
        run_mode = self.launch_mode.currentData() or "local"
        is_solo = len(main_roles) <= 1
        execution = "focused" if is_solo else (self.launch_execution.currentData() or hc.get_execution_mode(self.cfg, sid, run_mode))
        self.launch_execution.blockSignals(True)
        self.launch_execution.setCurrentIndex(max(0, self.launch_execution.findData(execution)))
        self.launch_execution.blockSignals(False)
        self.launch_execution.setEnabled(not is_solo)
        uses_local = self._launch_routes()["uses_local"]
        slots = 0 if not uses_local else hc.requested_slots(sid, execution)
        label = hc.EXECUTION_MODES[execution]["label"]
        detail = f"{slots} local slot{'s' if slots != 1 else ''}"
        if slots > 1:
            detail += " requested, subject to memory"
        self.launch_stack_info.setText(f"{roles_text}  ({label}, {detail})")

    def _update_custom_draft_summary(self) -> None:
        agents = [r["agent"] for r in self._cs_rows]
        slug_to_name, _ = _agent_slug_maps(self.agents)
        is_solo = len(agents) <= 1
        execution = "focused" if is_solo else hc.get_execution_mode(self.cfg, "team", self.launch_mode.currentData())
        self.launch_execution.setCurrentIndex(self.launch_execution.findData(execution))
        self.launch_execution.setEnabled(not is_solo)
        labels = []
        for a in agents:
            base, inst_n = hc.split_agent_instance(a)
            base_display = slug_to_name.get(base, base)
            labels.append(f"{base_display} #{inst_n}" if inst_n >= 2 else base_display)
        roles = ", ".join(labels) if labels else "(none)"
        self.launch_stack_info.setText(
            f"{roles}  (Unsaved custom stack — click Save Custom Stack below before launching)"
        )

    def _save_custom_stack_inline(self) -> bool:
        cur_sid = self.launch_stack.currentData() or "team"
        if not self._cs_is_custom_stack_id(cur_sid):
            spec_now = hc.get_all_stacks().get(cur_sid, {})
            suggested = f"{spec_now.get('label') or cur_sid} Custom"
            name, ok = QInputDialog.getText(
                self, "Save as Custom Stack", "Enter a name for the new custom stack:", text=suggested
            )
            if not ok or not name.strip():
                return False
            label = name.strip()
            stack_id = _slugify(label)
        else:
            label = self.cs_label.text().strip()
            if not label:
                QMessageBox.warning(self, "Save Stack", "Please enter a Stack Name.")
                self.cs_label.setFocus()
                return False
            stack_id = self.cs_id.text().strip() or _slugify(label)
        if not stack_id or not hc.SLUG_RE.match(stack_id):
            QMessageBox.warning(
                self, "Save Stack", "Stack ID must use lowercase letters, digits, and hyphens."
            )
            if self._cs_meta_widget.isVisible():
                self.cs_id.setFocus()
            return False
        if stack_id in hc.STACK_ALIASES:
            QMessageBox.warning(
                self, "Save Stack", f"'{stack_id}' is a stock stack ID. Choose a different Stack ID."
            )
            if self._cs_meta_widget.isVisible():
                self.cs_id.setFocus()
            return False
        if not self._cs_rows:
            QMessageBox.warning(self, "Save Stack", "Add at least one agent to the stack.")
            return False

        active_agents = [r["agent"] for r in self._cs_rows]
        default_agent = next(
            (r["agent"] for r in self._cs_rows if r["radio"].isChecked()),
            active_agents[0],
        )
        agent_models = self._cs_effective_agent_routes()
        api_agents = [a for a, route in agent_models.items() if route != "local"]
        unresolved = [
            a for a, route in agent_models.items()
            if route.casefold() in ("api:unconfigured", "api:active")
        ]
        if unresolved:
            QMessageBox.warning(
                self,
                "Missing API Profile",
                "These agents are marked Cloud API, but no API profile is saved:\n"
                + ", ".join(unresolved)
                + "\n\nSave an API profile in Settings or switch them to Local model before saving.",
            )
            return False
        local_count = sum(1 for route in agent_models.values() if route == "local")
        prev_spec = getattr(self, "_cs_loaded_spec", None) or {}
        if prev_spec.get("id") != stack_id:
            prev_spec = {}
        old_auto_desc = f"{len(prev_spec.get('active_agents') or ())} agent(s), default {prev_spec.get('default_agent', '')}"
        prev_desc = str(prev_spec.get("short_desc") or "").strip()
        short_desc = (
            prev_desc
            if prev_desc and prev_desc != old_auto_desc
            else f"{len(active_agents)} agent(s), default {default_agent}"
        )
        local_slots = _compute_inline_local_slots(prev_spec or None, agent_models, hc.MAX_LOCAL_SLOTS)
        stack_dict = {
            "media_models": self._media_models(),
            "id": stack_id,
            "label": label,
            "short_desc": short_desc,
            "default_agent": default_agent,
            "active_agents": active_agents,
            "agent_models": agent_models,
            "api_agents": api_agents,
            "local_slots": local_slots,
            "supports_hybrid": bool(api_agents) and local_count > 0,
        }
        try:
            spec = hc.save_custom_stack(stack_dict)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Save Custom Stack Failed", str(exc))
            return False

        self._cs_loaded_key = None
        self._cs_loaded_spec = None
        self._cs_snapshot = None
        self._populate_stack_combos(spec["id"], self.set_stack.currentData() or hc.DEFAULT_STACK)
        self.status.showMessage(f"Saved custom stack '{spec['label']}' ({spec['id']}).", 4000)
        return True

    def _delete_custom_stack_inline(self) -> None:
        stack_id = self._cs_editing_id
        if not stack_id or stack_id in hc.AGENT_STACKS:
            return
        if QMessageBox.question(self, "Delete Stack", f"Delete custom stack '{stack_id}'?") != QMessageBox.Yes:
            return
        was_default = hc.load_env_vars().get("AGENT_STACK") == stack_id
        try:
            hc.delete_custom_stack(stack_id)
            if was_default:
                hc.update_env_vars({"AGENT_STACK": hc.DEFAULT_STACK})
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Delete Failed", str(exc))
            return
        self._cs_loaded_key = None
        self._cs_editing_id = ""
        self._cs_snapshot = None
        self._populate_stack_combos(hc.DEFAULT_STACK, hc.DEFAULT_STACK if was_default else (self.set_stack.currentData() or hc.DEFAULT_STACK))
        self.status.showMessage(f"Deleted custom stack '{stack_id}'.", 4000)

    def _on_launch_stack_changed(self) -> None:
        if self._guarding_stack:
            return
        new_idx = self.launch_stack.currentIndex()
        sid = self.launch_stack.currentData() or hc.DEFAULT_STACK
        if (
            not self._initial_load
            and self._cs_loaded_key is not None
            and sid != self._cs_loaded_key
            and self._cs_dirty()
        ):
            if not self._confirm_discard_cs():
                self._guarding_stack = True
                self.launch_stack.setCurrentIndex(max(0, self._last_stack_idx))
                self._guarding_stack = False
                return
        self._last_stack_idx = new_idx
        if sid == CUSTOM_STACK_SENTINEL:
            self._cs_meta_widget.show()
            self.cs_btn_save.setText("Save Stack")
            if self._cs_loaded_key != CUSTOM_STACK_SENTINEL:
                self._cs_load_template()
            else:
                self._cs_refresh_row_models()
            self._update_custom_draft_summary()
            self._update_launch_preview()
            return

        is_custom = self._cs_is_custom_stack_id(sid)
        self._cs_meta_widget.setVisible(is_custom)
        self.cs_btn_save.setText("Save Stack" if is_custom else "Save as Custom Stack...")
        if self._cs_loaded_key != sid:
            self._cs_load_saved_stack(sid)
        else:
            self._cs_refresh_row_models()

        spec = hc.get_agent_stack_spec(sid)
        main_roles = [r for r in spec["active_agents"] if r not in UTILITY_ROLES]
        util_roles = [r for r in spec["active_agents"] if r in UTILITY_ROLES]
        roles_text = ", ".join(main_roles) if main_roles else ", ".join(spec["active_agents"])
        if main_roles and util_roles:
            roles_text += f"  +  {', '.join(util_roles)} (utility roles)"
        run_mode = self.launch_mode.currentData()
        is_solo = sid == "solo" or len(main_roles) <= 1
        execution = "focused" if is_solo else hc.get_execution_mode(self.cfg, sid, run_mode)
        self.launch_execution.setCurrentIndex(self.launch_execution.findData(execution))
        self.launch_execution.setEnabled(not is_solo)
        self.launch_execution.setToolTip(
            "Solo uses one main agent, so it always runs in Focused mode. Switch to a multi-agent stack (Dual or Full Team) for Parallel mode."
            if is_solo
            else "Focused runs one AI role at a time for maximum memory; Parallel runs multiple roles simultaneously when your hardware has room."
        )
        cloud = not self._launch_routes()["uses_local"]
        slots = 0 if cloud else hc.requested_slots(sid, execution)
        label = hc.EXECUTION_MODES[execution]["label"]
        detail = f"{slots} local slot{'s' if slots != 1 else ''}"
        if slots > 1:
            detail += " requested, subject to memory"
        self.launch_stack_info.setText(f"{roles_text}  ({label}, {detail})")
        self._refresh_launch_plugin_models()
        self._update_launch_preview()
        if not self._initial_load:
            self._start_model_check()

    def _populate_stack_combos(self, launch_id: str, default_id: str) -> None:
        stacks = hc.get_all_stacks()
        if launch_id == self._cs_loaded_key and launch_id != CUSTOM_STACK_SENTINEL:
            if self._cs_dirty() and launch_id not in stacks:
                # Keep an in-progress draft when its plugin stack disappears.
                launch_id = self._cs_loaded_key = CUSTOM_STACK_SENTINEL
                self._cs_loaded_spec = None
                self._cs_editing_id = ""
                self.cs_btn_delete.setEnabled(False)
            elif not self._cs_dirty() and stacks.get(launch_id) != self._cs_loaded_spec:
                self._cs_loaded_key = None
        order = ["solo", "dual", "team", *(s for s in stacks if s not in hc.AGENT_STACKS)]
        for combo, selected in ((self.launch_stack, launch_id), (self.set_stack, default_id)):
            combo.blockSignals(True)
            combo.clear()
            for sid in order:
                spec = stacks[sid]
                text = spec["label"]
                if combo is self.launch_stack:
                    text = f"{spec['label']} — {spec['short_desc']}"
                combo.addItem(text, sid)
            if combo is self.launch_stack:
                combo.addItem(
                    "+ New Custom Agent Stack...",
                    CUSTOM_STACK_SENTINEL,
                )
            index = combo.findData(selected)
            if index < 0:
                # The selected stack was removed: use the configured default, not the first entry.
                index = combo.findData(default_id if default_id in stacks else hc.DEFAULT_STACK)
            combo.setCurrentIndex(max(0, index))
            combo.blockSignals(False)
        self._last_stack_idx = self.launch_stack.currentIndex()
        self._on_launch_stack_changed()
        if hasattr(self, "sched_stack"):
            self._sched_refresh_option_combos()

    def _manage_stacks(self) -> None:
        launch_id = self.launch_stack.currentData() or hc.DEFAULT_STACK
        pending_default = self.set_stack.currentData() or hc.DEFAULT_STACK
        dialog_select = hc.DEFAULT_STACK if launch_id == CUSTOM_STACK_SENTINEL else launch_id
        dlg = StackManagerDialog(self, load_agents(), dialog_select)
        dlg.exec()
        self._cs_loaded_key = None
        self._populate_stack_combos(dlg.saved_id or launch_id, pending_default)

    def _save_execution_mode(self) -> None:
        try:
            self.cfg = hc.update_env_vars({"EXECUTION_MODE": self.launch_execution.currentData()})
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Save Failed", str(exc))
            return
        self._on_launch_stack_changed()

    def _build_launch_args(self) -> list[str]:
        args: list[str] = []
        proj = self._resolve_launch_project_path()
        if proj:
            args.extend(["--dir", str(proj)])
        sid = self.launch_stack.currentData() or hc.DEFAULT_STACK
        is_custom_draft = sid == CUSTOM_STACK_SENTINEL
        if is_custom_draft:
            sid = self.cs_id.text().strip() or _slugify(self.cs_label.text()) or "custom-stack"
        args.extend(["--stack", sid, "--exec-mode", self.launch_execution.currentData()])
        mode = self.launch_mode.currentData() or "local"
        routes = self._cs_effective_agent_routes()
        uses_local = "local" in routes.values() if routes else (mode == "local")
        if uses_local and self._launch_local_model_id:
            args.extend(["--local-model", self._launch_local_model_id])
        if not is_custom_draft and self._cs_rows:
            spec = hc.get_all_stacks().get(sid, {})
            _, name_to_slug = _agent_slug_maps(self.agents)
            saved_roster = list(dict.fromkeys(
                _canonical_agent_id(a, name_to_slug) for a in (spec.get("active_agents") or ())
            ))
            cur_roster = [r["agent"] for r in self._cs_rows]
            if cur_roster != saved_roster:
                args.extend(["--agents", ",".join(cur_roster)])
            saved_primary = _canonical_agent_id(spec.get("default_agent") or "", name_to_slug)
            cur_primary = next((r["agent"] for r in self._cs_rows if r["radio"].isChecked()), cur_roster[0])
            if cur_primary != saved_primary:
                args.extend(["--default-agent", cur_primary])
            if mode == "api" or self._cs_dirty() or cur_roster != saved_roster:
                for ag, rt in routes.items():
                    args.extend(["--agent-model", f"{ag}={rt}"])
        args.append("--stack-media")
        for pid, mids in self._media_models().items():
            for mid in mids:
                args.extend(["--media-model", f"{pid}={mid}"])
        for i in range(self.reference_images.count()):
            args.extend(["--reference-image", self.reference_images.item(i).text()])
        args.append(mode)
        return args

    @staticmethod
    def _set_button_role(btn: QPushButton, role: str) -> None:
        if btn.objectName() != role:
            btn.setObjectName(role)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _update_launch_readiness(self, resolution: dict) -> None:
        if not hasattr(self, "launch_readiness_label"):
            return
        proj = self._resolve_launch_project_path()
        if not proj:
            proj_status = "Project: not selected"
        elif Path(proj).is_dir():
            proj_status = f"Project: ✓ {Path(proj).name}"
        else:
            proj_status = f"Project: ⚠ directory not found ({proj})"
        models_dir = hc.get_models_dir(self.cfg)
        installed_count = sum(1 for m in hs.LOCAL_MODELS if _is_llm_installed(m, models_dir))
        profiles_count = len(hc.get_saved_api_profiles())
        hw_text = hs.hardware_summary(self.hw_profile) if self.hw_profile else "Not benchmarked yet"
        mode = self.launch_mode.currentData() or "local"
        if mode == "local":
            route_status = (
                f"Routing: Local Only ({installed_count} installed model{'s' if installed_count != 1 else ''})"
                if installed_count
                else "Routing: Local Only (⚠ 0 local models installed — download a starter model below)"
            )
        else:
            route_status = (
                f"Routing: Hybrid ({installed_count} local model{'s' if installed_count != 1 else ''}, "
                f"{profiles_count} API profile{'s' if profiles_count != 1 else ''})"
            )
        if resolution["conflicts"]:
            route_status = "Routing: " + " ".join(resolution["conflicts"])
        elif resolution["routes"]:
            route_status = "Routing: " + ", ".join(f"{a} → {r}" for a, r in resolution["routes"].items())
        self.launch_readiness_label.setText(
            f"{proj_status}   ·   {route_status}\nHardware: {hw_text}"
        )
        self.btn_launch_get_models.setVisible(installed_count == 0)

    def _update_launch_preview(self) -> None:
        sid = self.launch_stack.currentData() or "team"
        unsaved_custom = sid == CUSTOM_STACK_SENTINEL
        if unsaved_custom:
            self.btn_launch.setEnabled(False)
            self._set_button_role(self.btn_launch, "")
            self.btn_launch.setToolTip(
                "Save your new custom stack first using 'Save Stack' before launching."
            )
            self._set_button_role(self.cs_btn_save, "primary")
        else:
            self.btn_launch.setEnabled(True)
            self._set_button_role(self.btn_launch, "primary")
            self.btn_launch.setToolTip(
                "Launch Harness in a terminal window with the active agents and models shown below."
            )
            self._set_button_role(self.cs_btn_save, "")

        resolution = self._launch_routes()
        self._cs_update_routing_note(resolution)
        rendered = _format_cli_command(self._build_launch_args())
        if resolution["conflicts"]:
            self.btn_launch.setEnabled(False)
            self._set_button_role(self.btn_launch, "")
            self.btn_launch.setToolTip("\n".join(resolution["conflicts"]) +
                                       "\nChange Run Mode, edit routes, or restore missing profiles.")
            rendered += "   # resolve route conflict before launching"
        if unsaved_custom:
            rendered += "   # save stack changes first"
        self.launch_cmd_preview.setPlainText(rendered)
        self.launch_cmd_preview.moveCursor(QTextCursor.Start)
        self.launch_cmd_preview.verticalScrollBar().setValue(0)
        self.launch_cmd_preview.horizontalScrollBar().setValue(0)
        self._update_launch_readiness(resolution)

    def _copy_launch_command(self) -> None:
        cmd = _format_cli_command(self._build_launch_args())
        QApplication.clipboard().setText(cmd)
        self.status.showMessage("Launch command copied to clipboard.", 3000)

    def _lint_stack_agents_before_launch(self, stack_id: str) -> bool:
        """Lint agents in the selected stack; block hard-dangerous grants and warn on broad ones."""
        spec = hc.get_agent_stack_spec(stack_id)
        _, name_to_slug = _agent_slug_maps(self.agents)
        by_id = {a["id"]: a for a in self.agents}
        hard_errors: list[str] = []
        warnings: list[str] = []
        raw_refs = list(spec.get("active_agents") or ())
        raw_refs.extend(r["agent"] for r in self._cs_rows)
        seen_bases: set[str] = set()
        for raw in raw_refs:
            canon = _canonical_agent_id(raw, name_to_slug)
            slug, _ = hc.split_agent_instance(canon)
            if slug in seen_bases:
                continue
            seen_bases.add(slug)
            ag = by_id.get(slug)
            if ag is None:
                warnings.append(f"{slug}: no agent file (is its plugin installed and enabled?); it may be skipped")
                continue
            if ag["error"]:
                hard_errors.append(f"{ag['id']}: invalid agent file ({ag['error']})")
                continue
            try:
                md_warnings = hc.lint_markdown(ag["path"], ag["path"].read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                hard_errors.append(f"{ag['id']}: {exc}")
                continue
            if ag["hard_rules"]:
                joined = ", ".join(f"{a}:{r}" for a, r in ag["hard_rules"])
                hard_errors.append(f"{ag['id']}: blocked dangerous grant ({joined})")
            if ag["id"] not in hc.STOCK_AGENT_SLUGS and hasattr(hc, "_permission_blockers"):
                for problem in hc._permission_blockers(ag["path"]):
                    msg = f"{ag['id']}: {problem}"
                    if msg not in hard_errors:
                        hard_errors.append(msg)
            for w in md_warnings:
                warnings.append(f"{ag['id']}: {w}")
            for tool in ag["missing_env_denies"]:
                warnings.append(f"{ag['id']}: '{tool}' is allowed without *.env / *.env.* deny rules")
        if hard_errors:
            QMessageBox.warning(
                self,
                "Blocked Unsafe Agent Permissions",
                "Fix these permission errors under Agents before launching:\n\n"
                + "\n".join(f"• {e}" for e in hard_errors),
            )
            return False
        if warnings:
            reply = QMessageBox.warning(
                self,
                "Agent Permission Warnings",
                "The selected stack has permission warnings:\n\n"
                + "\n".join(f"• {w}" for w in warnings)
                + "\n\nLaunch anyway?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            return reply == QMessageBox.Yes
        return True

    def _launch_session(self) -> None:
        conflicts = self._launch_routes()["conflicts"]
        if conflicts:
            QMessageBox.warning(self, "Route Conflict", "\n".join(conflicts))
            return
        proj = self._resolve_launch_project_path()
        if proj and not Path(proj).is_dir():
            QMessageBox.warning(
                self,
                "Invalid Project Directory",
                f"Project directory does not exist:\n{proj}",
            )
            self.launch_project.setFocus()
            return

        sid = self.launch_stack.currentData() or "team"
        if sid == CUSTOM_STACK_SENTINEL:
            if not self.cs_label.text().strip():
                QMessageBox.information(
                    self,
                    "Save Stack",
                    "Enter a Stack Name and click 'Save Stack' before launching.",
                )
                self.cs_label.setFocus()
                return
            if not self._save_custom_stack_inline():
                return
            sid = self.launch_stack.currentData() or "team"

        resolution = self._launch_routes()
        if resolution["conflicts"]:
            QMessageBox.warning(self, "Route Conflict", "\n".join(resolution["conflicts"]))
            return
        needs_local = resolution["uses_local"]

        if needs_local:
            models_dir = hc.get_models_dir(self.cfg)
            installed_ids = {m["id"] for m in hs.LOCAL_MODELS if _is_llm_installed(m, models_dir)}
            selected_model = str(self._launch_local_model_id or "")
            if not installed_ids:
                QMessageBox.warning(
                    self,
                    "No Local Model Installed",
                    f"No local model is installed in:\n{models_dir}\n\n"
                    "Download one in Models & Diagnostics (or run 'harness models'), "
                    "or switch Run Mode to Hybrid and pick a Cloud API profile per agent.",
                )
                return
            if selected_model and selected_model not in installed_ids:
                QMessageBox.warning(
                    self,
                    "Local Model Not Installed",
                    f"Selected local model '{selected_model}' is not installed in:\n{models_dir}\n\n"
                    "Choose an installed model in the Agent Stack Builder or download it first.",
                )
                return

        if not self._lint_stack_agents_before_launch(sid):
            return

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
        self.agent_table.setWordWrap(True)
        self.agent_table.setTextElideMode(Qt.ElideNone)
        self.agent_table.verticalHeader().setVisible(False)
        self.agent_table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        for col in range(4):
            self.agent_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.agent_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.agent_table.itemSelectionChanged.connect(self._on_agent_selected)
        left_wrap = QWidget()
        left_wrap.setMinimumWidth(280)
        left_layout = QVBoxLayout(left_wrap)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.agent_table)
        create_row = QHBoxLayout()
        btn_new_agent = QPushButton("+ New Agent")
        btn_new_agent.clicked.connect(self._new_agent)
        btn_new_skill = QPushButton("+ Add Skill (.md)")
        btn_new_skill.clicked.connect(self._new_skill)
        create_row.addWidget(btn_new_agent)
        create_row.addWidget(btn_new_skill)
        create_row.addStretch(1)
        left_layout.addLayout(create_row)

        manage_row = QHBoxLayout()
        self.btn_delete_agent = QPushButton("Delete Agent")
        self.btn_delete_agent.setObjectName("danger")
        self.btn_delete_agent.setEnabled(False)
        self.btn_delete_agent.clicked.connect(self._delete_selected_agent)
        self.btn_revert_defaults = QPushButton("Revert Default Agents")
        self.btn_revert_defaults.setToolTip(
            "Restore all 10 default agents to stock settings without deleting or altering your custom agents."
        )
        self.btn_revert_defaults.clicked.connect(self._revert_default_agents)
        manage_row.addWidget(self.btn_delete_agent)
        manage_row.addWidget(self.btn_revert_defaults)
        manage_row.addStretch(1)
        left_layout.addLayout(manage_row)
        splitter.addWidget(left_wrap)

        editor_wrap = QWidget()
        ed_layout = QVBoxLayout(editor_wrap)
        ed_layout.setContentsMargins(6, 0, 0, 0)

        meta_box = QGroupBox("Agent Parameters")
        meta_form = QFormLayout(meta_box)
        self.ag_title = QLabel("Select an agent")
        self.ag_title.setObjectName("strongLabel")
        self.ag_desc = QLabel("")
        self.ag_desc.setWordWrap(True)
        self.ag_desc.setObjectName("muted")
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

        tools_box = QGroupBox("Tools")
        tools_layout = QVBoxLayout(tools_box)
        tools_layout.setSpacing(6)
        self.tool_checks: dict[str, QCheckBox] = {}
        tools_grid = QGridLayout()
        tools_grid.setHorizontalSpacing(10)
        tools_grid.setVerticalSpacing(5)
        grid_row = 0
        for cat_label, cat_tools in TOOL_CATEGORIES:
            hdr = QLabel(cat_label + ":")
            hdr.setFixedWidth(96)
            hdr.setObjectName("sectionMuted")
            tools_grid.addWidget(hdr, grid_row, 0, Qt.AlignLeft | Qt.AlignTop)
            if len(cat_tools) > 3 and any(len(t) > 8 for t in cat_tools):
                # Wrap long tool names (e.g. Web & MCP) into 2 rows so narrow windows never clip
                sub_grid = QGridLayout()
                sub_grid.setContentsMargins(0, 0, 0, 0)
                sub_grid.setHorizontalSpacing(12)
                sub_grid.setVerticalSpacing(4)
                for idx, tool in enumerate(cat_tools):
                    cb = QCheckBox(tool)
                    self.tool_checks[tool] = cb
                    sub_grid.addWidget(cb, idx // 2, idx % 2)
                sub_grid.setColumnStretch(0, 1)
                sub_grid.setColumnStretch(1, 1)
                tools_grid.addLayout(sub_grid, grid_row, 1)
            else:
                cat_row = QHBoxLayout()
                cat_row.setContentsMargins(0, 0, 0, 0)
                cat_row.setSpacing(10)
                for tool in cat_tools:
                    cb = QCheckBox(tool)
                    self.tool_checks[tool] = cb
                    cat_row.addWidget(cb)
                cat_row.addStretch(1)
                tools_grid.addLayout(cat_row, grid_row, 1)
            grid_row += 1
        tools_grid.setColumnStretch(1, 1)
        tools_layout.addLayout(tools_grid)
        self.ag_broad_note = QLabel("")
        self.ag_broad_note.setWordWrap(True)
        self.ag_broad_note.setObjectName("bannerWarn")
        self.ag_broad_note.hide()
        tools_layout.addWidget(self.ag_broad_note)
        tools_footer = QHBoxLayout()
        self.ag_locked_note = QLabel("")
        self.ag_locked_note.setWordWrap(True)
        self.ag_locked_note.setObjectName("mutedSmall")
        self.btn_revoke_wildcards = QPushButton("Revoke Wildcard Rules")
        self.btn_revoke_wildcards.setObjectName("danger")
        self.btn_revoke_wildcards.hide()
        self.btn_revoke_wildcards.clicked.connect(self._stage_revoke_wildcards)
        btn_revert_tools = QPushButton("Revert Tools")
        btn_revert_tools.clicked.connect(self._revert_agent_tools)
        tools_footer.addWidget(self.ag_locked_note, 1)
        tools_footer.addWidget(self.btn_revoke_wildcards)
        tools_footer.addWidget(btn_revert_tools)
        tools_layout.addLayout(tools_footer)
        ed_layout.addWidget(tools_box)

        skills_box = QGroupBox("Skills")
        skills_outer = QVBoxLayout(skills_box)
        skills_outer.setSpacing(6)
        self.skills_layout = QGridLayout()
        self.skills_layout.setHorizontalSpacing(14)
        self.skills_layout.setVerticalSpacing(4)
        skills_outer.addLayout(self.skills_layout)
        skills_footer = QHBoxLayout()
        skills_footer.addStretch(1)
        btn_revert_skills = QPushButton("Revert Skills")
        btn_revert_skills.clicked.connect(self._revert_agent_skills)
        skills_footer.addWidget(btn_revert_skills)
        skills_outer.addLayout(skills_footer)
        self.skill_checks: dict[str, QCheckBox] = {}
        ed_layout.addWidget(skills_box)
        ed_layout.addStretch(1)

        settings_scroll = QScrollArea()
        settings_scroll.setWidgetResizable(True)
        settings_scroll.setFrameShape(QFrame.NoFrame)
        settings_scroll.setWidget(editor_wrap)

        settings_page = QWidget()
        settings_page_layout = QVBoxLayout(settings_page)
        settings_page_layout.setContentsMargins(0, 0, 0, 0)
        settings_page_layout.setSpacing(6)
        settings_page_layout.addWidget(settings_scroll, 1)

        ag_btns = QHBoxLayout()
        ag_btns.setContentsMargins(6, 0, 6, 6)
        self.btn_save_agent = QPushButton("Save Agent")
        self.btn_save_agent.setObjectName("primary")
        self.btn_save_agent.clicked.connect(self._save_selected_agent)
        btn_reset = QPushButton("Agent Reset")
        btn_reset.setToolTip("Revert temperature, max tokens, tools, and skills for this agent to saved values.")
        btn_reset.clicked.connect(self._reset_selected_agent)
        ag_btns.addWidget(self.btn_save_agent)
        ag_btns.addWidget(btn_reset)
        ag_btns.addStretch(1)
        settings_page_layout.addLayout(ag_btns)
        settings_page.setMinimumWidth(360)

        self.agent_tabs = QTabWidget()
        self.agent_tabs.addTab(settings_page, "Settings")
        self.agent_tabs.addTab(self._build_markdown_panel(), "Markdown Files")
        splitter.addWidget(self.agent_tabs)
        splitter.setSizes([430, 560])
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

    def _stage_revoke_wildcards(self) -> None:
        ag = self._current_agent()
        if ag is None:
            return
        targets = set(ag.get("broad_rules") or ()) | set(ag.get("hard_rules") or ())
        if not targets:
            return
        self._revoked_rules.update(targets)
        self._refresh_broad_rule_banner(ag)
        self.status.showMessage(
            f"Staged removal of {len(targets)} wildcard/broad rule(s). Click Save Agent to apply.", 4000
        )

    def _refresh_broad_rule_banner(self, ag: dict) -> None:
        remaining_broad = [
            r for r in (ag.get("broad_rules") or ()) if r not in self._revoked_rules
        ]
        remaining_hard = [
            r for r in (ag.get("hard_rules") or ()) if r not in self._revoked_rules
        ]
        env_missing = ag.get("missing_env_denies") or []
        parts: list[str] = []
        if remaining_hard:
            parts.append(
                "Dangerous wildcard grant(s): "
                + ", ".join(f"{a}:{r}" for a, r in remaining_hard)
            )
        if remaining_broad:
            extra = [r for r in remaining_broad if r not in remaining_hard]
            if extra:
                parts.append(
                    "Broad/unmanaged allow rule(s): "
                    + ", ".join(f"{a}:{r}" for a, r in extra)
                )
        if env_missing:
            parts.append(
                "Missing *.env / *.env.* deny rules on: " + ", ".join(env_missing)
            )
        if parts:
            self.ag_broad_note.setText("⚠ " + "  |  ".join(parts))
            self.ag_broad_note.show()
            self.btn_revoke_wildcards.setVisible(bool(remaining_broad or remaining_hard))
        elif self._revoked_rules:
            self.ag_broad_note.setText(
                f"Wildcard/broad rule(s) staged for removal ({len(self._revoked_rules)}). Click Save Agent to persist."
            )
            self.ag_broad_note.show()
            self.btn_revoke_wildcards.hide()
        else:
            self.ag_broad_note.hide()
            self.btn_revoke_wildcards.hide()

    def _apply_agent_tools(self, ag: dict) -> None:
        self._revoked_rules.clear()
        scoped_res = ag.get("scoped_tool_resources") or {}
        if ag["scoped_tools"]:
            parts = []
            for t in ag["scoped_tools"]:
                summary = _format_scoped_resources(scoped_res.get(t, []))
                parts.append(f"{t} ({summary})")
            self.ag_locked_note.setText("Scoped rules preserved (locked): " + ", ".join(parts))
        else:
            self.ag_locked_note.setText("*.env / *.env.* denies are preserved automatically on save.")

        for tool, cb in self.tool_checks.items():
            if tool in ag["scoped_tools"]:
                resources = scoped_res.get(tool, [])
                summary = _format_scoped_resources(resources)
                cb.setTristate(True)
                cb.setCheckState(Qt.PartiallyChecked)
                cb.setText(f"{tool} ({summary})")
                cb.setProperty("scoped", True)
                cb.setToolTip(
                    f"Scoped rule (locked): allowed only for {', '.join(resources) or 'specific targets'}. "
                    "Edit in the Markdown Files tab to change."
                )
                cb.setEnabled(False)
            else:
                cb.setTristate(False)
                cb.setText(tool)
                cb.setProperty("scoped", False)
                cb.setToolTip("")
                cb.setChecked(tool in ag["tools"])
                cb.setEnabled(True)
            cb.style().unpolish(cb)
            cb.style().polish(cb)
        self._refresh_broad_rule_banner(ag)

    def _apply_agent_skills(self, ag: dict) -> None:
        for skill, cb in self.skill_checks.items():
            cb.setChecked(skill in ag["skills"])

    def _on_agent_selected(self) -> None:
        ag = self._current_agent()
        if ag is None:
            return
        if ag["id"] != self.shown_agent_id:
            if not (self._confirm_discard_md() and self._confirm_discard_settings()):
                self._select_agent_row(self.shown_agent_id)
                return
        self.shown_agent_id = ag["id"]
        self.btn_save_agent.setEnabled(not ag["error"])
        protected = hc.is_protected_agent(ag["id"])
        self.btn_delete_agent.setEnabled(not protected)
        self.btn_delete_agent.setToolTip(
            "Core agent cannot be deleted." if protected else f"Delete {ag['path'].name}."
        )
        self.ag_title.setText(f"{ag['name']}  ({ag['path'].name} · {ag['mode']})")
        self.ag_desc.setText(ag["description"])
        self.ag_temp.setValue(ag["temperature"])
        self.ag_tokens.setValue(ag["max_tokens"])
        self._apply_agent_tools(ag)
        self._apply_agent_skills(ag)
        self._refresh_md_list(ag)

    def _select_agent_row(self, agent_id: str) -> None:
        row = next((i for i, a in enumerate(self.agents) if a["id"] == agent_id), 0)
        self.agent_table.blockSignals(True)
        self.agent_table.selectRow(row)
        self.agent_table.blockSignals(False)

    def _settings_dirty(self) -> bool:
        ag = self._current_agent()
        if ag is None or ag["error"] or ag["id"] != self.shown_agent_id:
            return False
        return (
            bool(self._revoked_rules)
            or abs(self.ag_temp.value() - ag["temperature"]) > 0.005
            or self.ag_tokens.value() != ag["max_tokens"]
            or any(
                cb.isChecked() != (t in ag["tools"])
                for t, cb in self.tool_checks.items()
                if t not in ag["scoped_tools"]
            )
            or any(cb.isChecked() != (s in ag["skills"]) for s, cb in self.skill_checks.items())
        )

    def _confirm_discard_settings(self) -> bool:
        if not self._settings_dirty():
            return True
        reply = QMessageBox.question(
            self, "Unsaved Agent Settings", "This reloads the agent and discards unsaved settings. Continue?"
        )
        return reply == QMessageBox.Yes

    # ----- Agents tab: markdown files -----

    def _build_markdown_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.md_list = QListWidget()
        self.md_list.setMaximumHeight(110)
        self.md_list.currentItemChanged.connect(self._on_md_picked)
        layout.addWidget(self.md_list)
        self.md_status = QLabel("")
        self.md_status.setObjectName("mutedSmall")
        layout.addWidget(self.md_status)
        self.md_editor = QPlainTextEdit()
        self.md_editor.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.md_editor.setStyleSheet("font-family: monospace; font-size: 12px;")
        self.md_editor.textChanged.connect(self._update_md_buttons)
        layout.addWidget(self.md_editor, 1)
        row = QHBoxLayout()
        self.btn_md_save = QPushButton("Save")
        self.btn_md_save.setObjectName("primary")
        self.btn_md_save.clicked.connect(self._save_md)
        self.btn_md_revert = QPushButton("Revert")
        self.btn_md_revert.clicked.connect(self._revert_md)
        row.addWidget(self.btn_md_save)
        row.addWidget(self.btn_md_revert)
        row.addStretch(1)
        layout.addLayout(row)
        return panel

    def _md_dirty(self) -> bool:
        return self.md_path is not None and self.md_editor.toPlainText() != self.md_loaded

    def _update_md_buttons(self) -> None:
        dirty = self._md_dirty()
        self.btn_md_save.setEnabled(dirty)
        self.btn_md_revert.setEnabled(self.md_path is not None)
        if self.md_path is None:
            self.md_status.setText("No file loaded.")
        else:
            rel = self.md_path.relative_to(WORKSPACE).as_posix()
            self.md_status.setText(rel + ("  • unsaved changes" if dirty else ""))

    def _confirm_discard_md(self) -> bool:
        if not self._md_dirty():
            return True
        reply = QMessageBox.question(self, "Unsaved Markdown", f"Discard unsaved changes to {self.md_path.name}?")
        if reply != QMessageBox.Yes:
            return False
        self.md_editor.setPlainText(self.md_loaded)
        return True

    def _load_md(self, path: Optional[Path]) -> None:
        text = ""
        self.md_path = None
        if path is not None:
            try:
                text = path.read_bytes().decode("utf-8")
                self.md_path = path
            except (OSError, UnicodeDecodeError) as exc:
                self.status.showMessage(f"Could not read {path.name}: {exc}", 5000)
        self.md_crlf = "\r\n" in text
        self.md_editor.setPlainText(text.replace("\r\n", "\n"))
        self.md_loaded = self.md_editor.toPlainText()
        self.md_editor.setReadOnly(self.md_path is None)
        self._update_md_buttons()

    def _refresh_md_list(self, ag: dict) -> None:
        """List the agent file plus its linked skills, keeping any unsaved editor buffer."""
        entries: list[tuple[str, Optional[Path]]] = [(f"Agent: {ag['path'].name}", ag["path"])]
        for skill in ag["skills"]:
            path = hc.skill_file_path(skill)
            if hc.SLUG_RE.match(skill) and path.is_file():
                entries.append((f"Skill: {skill}/SKILL.md", path))
            else:
                entries.append((f"Skill: {skill}  (no SKILL.md)", None))

        paths = [p for _, p in entries]
        dirty = self._md_dirty()
        keep = self.md_path if self.md_path in paths or dirty else ag["path"]
        self.md_list.blockSignals(True)
        self.md_list.clear()
        for label, path in entries:
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, str(path) if path else "")
            if path is None:
                item.setFlags(Qt.NoItemFlags)
            self.md_list.addItem(item)
            if path == keep:
                self.md_list.setCurrentItem(item)
        self.md_list.blockSignals(False)
        if not dirty:
            self._load_md(keep)

    def _on_md_picked(self, item: Optional[QListWidgetItem], previous: Optional[QListWidgetItem]) -> None:
        if item is None or not item.data(Qt.UserRole):
            return
        path = Path(item.data(Qt.UserRole))
        if path == self.md_path:
            return
        if not self._confirm_discard_md():
            self.md_list.blockSignals(True)
            self.md_list.setCurrentItem(previous)
            self.md_list.blockSignals(False)
            return
        self._load_md(path)

    def _revert_md(self) -> None:
        self._load_md(self.md_path)
        self.status.showMessage("Reloaded from disk.", 3000)

    def _save_md(self) -> None:
        path = self.md_path
        if path is None:
            return
        text = self.md_editor.toPlainText()
        if self.md_crlf:
            text = text.replace("\n", "\r\n")
        try:
            warnings = hc.lint_markdown(path, text)
            on_disk = path.read_bytes().decode("utf-8").replace("\r\n", "\n") if path.is_file() else ""
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Save Failed", str(exc))
            return
        if on_disk != self.md_loaded:
            warnings.append("The file changed on disk since it was opened; saving overwrites it.")
        if warnings:
            message = "\n".join(f"• {w}" for w in warnings) + "\n\nSave anyway?"
            if QMessageBox.question(self, "Check Before Saving", message) != QMessageBox.Yes:
                return
        if not self._confirm_discard_settings():
            return
        try:
            hc.write_markdown(path, text)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Save Failed", str(exc))
            return
        self.md_loaded = self.md_editor.toPlainText()
        self._reload_agents(select_id=self.shown_agent_id)
        self.status.showMessage(f"Saved {path.name}", 3500)

    def _md_blocks_agent_write(self, ag: dict) -> bool:
        """True (with a notice) if an unsaved editor buffer would go stale by rewriting the agent file."""
        if not (self._md_dirty() and self.md_path == ag["path"]):
            return False
        QMessageBox.information(
            self, "Unsaved Markdown", f"Save or revert your edits to {ag['path'].name} first."
        )
        return True

    # ----- Agents tab: creation -----

    def _new_agent(self, *, parent: Optional[QWidget] = None) -> Optional[str]:
        if not (self._confirm_discard_md() and self._confirm_discard_settings()):
            return
        dlg = NewAgentDialog(parent or self)
        if dlg.exec() == QDialog.Accepted:
            self._reload_agents(select_id=dlg.created_id)
            self.status.showMessage(f"Created agent {dlg.created_id}.md", 4000)
            return dlg.created_id

    def _delete_selected_agent(self) -> None:
        ag = self._current_agent()
        if ag is None:
            return
        if hc.is_protected_agent(ag["id"]):
            QMessageBox.information(
                self,
                "Protected Core Agent",
                f"'{ag['name']}' ({ag['id']}.md) is a protected core agent and cannot be deleted.",
            )
            return
        if not (self._confirm_discard_md() and self._confirm_discard_settings()):
            return
        refs = hc.stacks_referencing_agent(ag["id"])
        extra = ""
        if refs:
            extra = "\n\nNote: Referenced by custom stack(s): " + ", ".join(refs)
        if ag["id"] in hc.STOCK_AGENT_SLUGS:
            extra += "\n\nYou can restore default agents anytime with 'Revert Default Agents'."
        reply = QMessageBox.question(
            self,
            "Delete Agent",
            f"Delete agent '{ag['name']}' ({ag['path'].name})?{extra}",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        try:
            hc.delete_agent(ag["id"])
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Delete Agent Failed", str(exc))
            return
        self.shown_agent_id = ""
        self._reload_agents()
        self.reload_all()
        self.status.showMessage(f"Deleted agent {ag['id']}.md", 4000)

    def _revert_default_agents(self) -> None:
        if not (self._confirm_discard_md() and self._confirm_discard_settings()):
            return
        reply = QMessageBox.question(
            self,
            "Revert Default Agents",
            "Restore all 10 default agents to their stock definitions?\n\n"
            "• Deleted default agents will be put back.\n"
            "• Edits to default agents will be overwritten.\n"
            "• Your custom agents will NOT be deleted or modified.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        try:
            restored, unchanged = hc.revert_default_agents()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Revert Default Agents Failed", str(exc))
            return
        self._reload_agents(select_id=self.shown_agent_id)
        self.reload_all()
        if restored:
            msg = f"Restored {len(restored)} default agent(s): {', '.join(restored)}.\n\nCustom agents were untouched."
            self.status.showMessage(f"Restored {len(restored)} default agent(s).", 5000)
        else:
            msg = f"All {len(unchanged)} default agents already match stock defaults."
            self.status.showMessage(msg, 4000)
        QMessageBox.information(self, "Revert Default Agents", msg)

    def _new_skill(self) -> None:
        if not (self._confirm_discard_md() and self._confirm_discard_settings()):
            return
        dlg = NewSkillDialog(self, self._current_agent())
        if dlg.exec() != QDialog.Accepted:
            return
        self._reload_agents(select_id=self.shown_agent_id)
        # Open the new file; unattached skills are not in the agent's list but are still editable.
        self.md_list.setCurrentRow(-1)
        self._load_md(dlg.created_path)
        for row in range(self.md_list.count()):
            if self.md_list.item(row).data(Qt.UserRole) == str(dlg.created_path):
                self.md_list.blockSignals(True)
                self.md_list.setCurrentRow(row)
                self.md_list.blockSignals(False)
        self.agent_tabs.setCurrentIndex(1)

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
        if ag is None or ag["error"] or self._md_blocks_agent_write(ag):
            return
        tools = [t for t, cb in self.tool_checks.items() if cb.isChecked()]
        skills = [s for s, cb in self.skill_checks.items() if cb.isChecked()]

        # Lint permissions before saving: block hard-dangerous wildcard grants, warn on broad ones.
        remaining_hard = [r for r in (ag.get("hard_rules") or ()) if r not in self._revoked_rules]
        if remaining_hard:
            QMessageBox.warning(
                self,
                "Blocked Dangerous Permissions",
                "This agent has dangerous wildcard grant(s) that must be revoked before saving:\n\n"
                + "\n".join(f"• {a}: {r}" for a, r in remaining_hard)
                + "\n\nClick 'Revoke Wildcard Rules' and save again.",
            )
            return

        newly_granted_broad = [
            t for t in tools if t in ("shell", "edit", "webfetch", "duckduckgo_*", "fetch_*") and t not in ag["tools"]
        ]
        remaining_broad = [r for r in (ag.get("broad_rules") or ()) if r not in self._revoked_rules]
        warnings: list[str] = []
        if newly_granted_broad:
            warnings.append("Newly granting broad tool(s): " + ", ".join(newly_granted_broad))
        if remaining_broad:
            warnings.append(
                "Unrevoked broad/unmanaged allow rule(s): "
                + ", ".join(f"{a}:{r}" for a, r in remaining_broad)
            )
        if warnings:
            reply = QMessageBox.warning(
                self,
                "Confirm Broad Tool Permissions",
                "\n".join(f"• {w}" for w in warnings)
                + "\n\nShell-capable agents run with your user account's authority. Save these permissions?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return

        try:
            save_agent(
                ag,
                self.ag_temp.value(),
                self.ag_tokens.value(),
                tools,
                skills,
                self.skills,
                revoke_rules=self._revoked_rules or None,
            )
        except Exception as exc:
            QMessageBox.critical(self, "Save Failed", str(exc))
            return
        self._revoked_rules.clear()
        selected_id = ag["id"]
        self._reload_agents(select_id=selected_id)
        self.status.showMessage(f"Saved {ag['path'].name}", 3500)

    # ----- Tab 3: Models & Diagnostics -----

    def _build_models_empty_panel(self) -> QFrame:
        card = QFrame()
        card.setObjectName("emptyCard")
        vbox = QVBoxLayout(card)
        vbox.setContentsMargins(14, 12, 14, 12)
        vbox.setSpacing(8)

        title = QLabel("No local GGUF models installed yet")
        title.setObjectName("strongLabel")
        vbox.addWidget(title)

        sub = QLabel(
            "Download a starter model below to run Harness privately on your PC, "
            "or use Cloud API mode on the Launch tab."
        )
        sub.setWordWrap(True)
        sub.setObjectName("muted")
        vbox.addWidget(sub)

        by_id = {m["id"]: m for m in hs.LOCAL_MODELS}
        starters = [by_id[mid] for mid in hc.STOCK_STARTER_MODEL_IDS if mid in by_id]
        if not starters:
            starters = [m for m in hs.LOCAL_MODELS if m.get("starter")][:3]

        for m in starters:
            row_frame = QFrame()
            row_frame.setObjectName("starterRow")
            row_l = QHBoxLayout(row_frame)
            row_l.setContentsMargins(10, 7, 10, 7)
            row_l.setSpacing(10)

            info_col = QVBoxLayout()
            info_col.setSpacing(2)
            vram = f"  ·  VRAM {m['vram_hint']}" if m.get("vram_hint") else ""
            size_s = f"{m['size_gib']:.2f} GiB" if m.get("size_gib") else "unknown size"
            name_lbl = QLabel(f"{m['label']}  ({size_s}{vram})")
            name_lbl.setObjectName("strongLabel")
            blurb = m.get("starter_blurb") or m.get("role") or ""
            blurb_lbl = QLabel(blurb)
            blurb_lbl.setWordWrap(True)
            blurb_lbl.setObjectName("mutedSmall")
            info_col.addWidget(name_lbl)
            info_col.addWidget(blurb_lbl)

            btn_dl = QPushButton("Download...")
            btn_dl.setToolTip(f"Open the model catalog with {m['label']} selected for download.")
            btn_dl.clicked.connect(
                lambda _checked=False, mid=m["id"]: self._open_model_catalog(mid)
            )
            row_l.addLayout(info_col, 1)
            row_l.addWidget(btn_dl, 0, Qt.AlignVCenter)
            vbox.addWidget(row_frame)

        vbox.addStretch(1)
        return card

    def _build_models_tab(self) -> QWidget:
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setSpacing(8)

        self.hw_label = QLabel("Hardware: (loading...)")
        self.hw_label.setObjectName("banner")
        self.hw_label.setStyleSheet("font-family: monospace;")
        layout.addWidget(self.hw_label)

        pool_row = QHBoxLayout()
        pool_row.addWidget(QLabel("Model Pool:"))
        self._model_pools: list[dict] = []
        self.models_pool_combo = QComboBox()
        self.models_pool_combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.models_pool_combo.addItem("LLM Models (GGUF)", "llm")
        self.models_pool_combo.currentIndexChanged.connect(self._populate_models_table)
        pool_row.addWidget(self.models_pool_combo)
        pool_row.addStretch(1)
        layout.addLayout(pool_row)
        self.models_pool_notice = _plain_label("bannerWarn")
        self.models_pool_notice.hide()
        layout.addWidget(self.models_pool_notice)

        self.models_stack = QStackedWidget()
        self.models_empty_panel = self._build_models_empty_panel()
        self.models_table = QTableWidget(0, 5)
        self.models_table.setMinimumHeight(110)
        self.models_table.setHorizontalHeaderLabels(["Model ID", "Label", "Tier", "Size", "Role"])
        self.models_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.models_table.setAlternatingRowColors(True)
        self.models_table.verticalHeader().setVisible(False)
        self.models_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.models_stack.addWidget(self.models_empty_panel)
        self.models_stack.addWidget(self.models_table)
        self.models_pool_empty = _plain_label("muted")
        self.models_pool_empty.setAlignment(Qt.AlignCenter)
        self.models_pool_empty.setText("No models from this pool are installed. Use Browse / Download Models.")
        self.models_stack.addWidget(self.models_pool_empty)
        layout.addWidget(self.models_stack, 3)

        btn_row = QHBoxLayout()
        btn_doctor = QPushButton("Run Doctor")
        btn_doctor.setObjectName("primary")
        btn_doctor.clicked.connect(lambda: self._run_cli_console(["doctor"]))
        btn_bench = QPushButton("Run Hardware Bench")
        btn_bench.clicked.connect(lambda: self._run_cli_console(["bench"]))
        btn_catalog = QPushButton("Browse / Download Models")
        btn_catalog.clicked.connect(
            lambda: self._open_model_catalog(initial_pool=self._current_model_pool()))
        btn_custom = QPushButton("Download Custom Model")
        self.btn_custom_model = btn_custom
        btn_custom.clicked.connect(self._open_custom_model)
        self.btn_verify_models = QPushButton("Verify Models")
        self.btn_verify_models.setToolTip(
            "Read every downloaded model file again and compare it with its published checksum.\n"
            "Harness does this once per file and then only if the file changes; use this if you suspect disk damage."
        )
        self.btn_verify_models.clicked.connect(self._verify_models_clicked)
        btn_clear = QPushButton("Clear Output")
        btn_clear.clicked.connect(lambda: self.console.clear())
        btn_row.addWidget(btn_doctor)
        btn_row.addWidget(btn_bench)
        btn_row.addWidget(btn_catalog)
        btn_row.addWidget(btn_custom)
        btn_row.addWidget(self.btn_verify_models)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_clear)
        layout.addLayout(btn_row)

        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setMinimumHeight(110)
        self.console.setStyleSheet("font-family: monospace; font-size: 12px;")
        self.console.setPlaceholderText(
            "Diagnostic output appears here.\n\n"
            "• Run Doctor: verifies llama.cpp, OpenCode, models directory, and saved configs.\n"
            "• Run Hardware Bench: measures CPU/GPU memory and speed to recommend optimal local models."
        )
        layout.addWidget(self.console, 2)
        return root

    def _start_model_check(self) -> None:
        """Hash files the window has not verified yet, without blocking it."""
        if not _PENDING_CHECKS or self._check_thread is not None or self._verify_thread is not None:
            return
        files = dict(_PENDING_CHECKS)
        _PENDING_CHECKS.clear()
        thread = _ModelCheckThread(files)
        thread.progress.connect(self._show_model_check)
        thread.checked.connect(self._on_models_checked)
        thread.finished.connect(self._on_model_check_finished)
        self._check_thread = thread
        _start_thread(thread)

    def _show_model_check(self, text: str) -> None:
        self.model_check_label.setText(text)
        self.model_check_label.setVisible(bool(text))

    def _on_model_check_finished(self) -> None:
        self._check_thread = None
        if self._verify_thread is None:
            self._show_model_check("")
            self._start_model_check()

    def _on_models_checked(self, failed: list) -> None:
        if failed:
            self._refresh_model_status()
            self._report_bad_models([Path(p).name for p in failed])

    def _report_bad_models(self, names: list[str]) -> None:
        self.console.appendPlainText(
            "These models do not match their published checksum and may be damaged: " + ", ".join(names)
            + "\nDownload them again from Browse / Download Models."
        )
        self.status.showMessage("⚠ Damaged model files found. See Models & Diagnostics.", 15000)

    def _refresh_model_status(self) -> None:
        """Update what depends on installed models, leaving unsaved edits alone."""
        models_dir = hc.get_models_dir(self.cfg)
        self._installed_local_models = [m for m in hs.LOCAL_MODELS if _is_llm_installed(m, models_dir)]
        self._refresh_models_pool_combo()
        self._refresh_launch_plugin_models()
        self._cs_refresh_row_models()
        self._update_launch_preview()

    def _verify_models_clicked(self) -> None:
        if self._verify_thread is not None:
            self._verify_thread.cancel()
            return
        if self._check_thread is not None:
            self._check_thread.cancel()  # Verification covers the same files.
        models = [*hs.LOCAL_MODELS, *(m for pool in _plugin_model_pools() for m in pool.get("models") or [])]
        thread = _VerifyModelsThread(models, hc.get_models_dir(self.cfg))
        thread.progress.connect(self._show_model_check)
        thread.verified.connect(self._on_models_verified)
        self._verify_thread = thread
        self.btn_verify_models.setText("Cancel Verify")
        self.console.appendPlainText("Verifying downloaded models. You can keep using Harness meanwhile.")
        _start_thread(thread)

    def _on_models_verified(self, result: dict) -> None:
        self._verify_thread = None
        self.btn_verify_models.setText("Verify Models")
        self._show_model_check("")
        if result.get("cancelled"):
            self.console.appendPlainText("Verification cancelled.")
        elif result.get("error"):
            self.console.appendPlainText(f"Verification stopped: {result['error']}")
        else:
            self.console.appendPlainText(f"Verified {len(result['checked'])} model(s) with no problems.")
            if result["failed"]:
                self._report_bad_models(result["failed"])
        self._refresh_model_status()
        self._start_model_check()

    def _current_model_pool(self) -> str:
        return self.models_pool_combo.currentData() or "llm"

    def _refresh_models_pool_combo(self) -> None:
        self._model_pools = _plugin_model_pools()
        _fill_pool_combo(self.models_pool_combo, self._model_pools, self._current_model_pool())
        self._populate_models_table()

    def _populate_models_table(self) -> None:
        key = self._current_model_pool()
        models_dir = hc.get_models_dir(getattr(self, "cfg", None) or hc.load_env_vars())
        pool = next((p for p in self._model_pools if p["pool"] == key), None)
        if key == "llm" or pool is None:
            headers = ["Model ID", "Label", "Tier", "Size", "Role"]
            rows = [(m["id"], m["label"], m.get("tier", ""), f"{m['size_gib']:.2f} GiB", m.get("role", ""))
                    for m in getattr(self, "_installed_local_models", [])]
        else:
            headers = ["Model ID", "Label", "Task", "Size", "VRAM / Role"]
            rows = [(m.get("id"), m.get("label"), m.get("task"), _pool_size_text(m),
                     " · ".join(str(v) for v in (_pool_vram_text(m), m.get("role")) if v))
                    for m in pool.get("models") or [] if _is_pool_model_installed(m, models_dir)]
        self.btn_custom_model.setEnabled(pool is None or pool.get("plugin_id") in hp.MEDIA_BACKENDS)
        notice = pool is not None and not pool.get("plugin_enabled")
        if notice:
            name = pool.get("plugin_name") or pool.get("plugin_id")
            self.models_pool_notice.setText(
                f"Enable the '{name}' plugin in Settings → Plugins to use these models in sessions.")
        self.models_pool_notice.setVisible(notice)
        self.models_table.setHorizontalHeaderLabels(headers)
        self.models_table.setRowCount(len(rows))
        for row, values in enumerate(rows):
            for col, value in enumerate(values):
                self.models_table.setItem(row, col, QTableWidgetItem(str(value or "")))
        self.models_stack.setCurrentIndex(1 if rows else 0 if pool is None else 2)
        if not self._initial_load:
            self._start_model_check()

    def _open_model_catalog(self, initial_model_id: str = "", initial_pool: str = "llm") -> None:
        dlg = ModelCatalogDialog(self, initial_model_id=initial_model_id, initial_pool=initial_pool)
        dlg.exec()
        if dlg.changed:
            self.reload_all()
            self._refresh_plugins()
            self._refresh_launch_plugin_models()
        self._start_model_check()
        dlg.deleteLater()

    def _open_custom_model(self) -> None:
        key = self._current_model_pool()
        pid = next((p.get("plugin_id") for p in self._model_pools if p["pool"] == key), None)
        if pid is None:
            self._open_model_dialog(CustomModelDialog)
            return
        dlg = AddMediaModelDialog(self, pid)
        dlg.exec()
        if dlg.changed:
            self._refresh_models_pool_combo()
            self._refresh_plugins()
            self._refresh_launch_plugin_models()
        dlg.deleteLater()

    def _open_model_dialog(self, dialog_class: type[_ModelDialog]) -> None:
        dlg = dialog_class(self)
        dlg.exec()
        if dlg.changed:
            self.reload_all()
        dlg.deleteLater()

    # ----- Tab 4: Local API -----

    def _build_local_api_tab(self) -> QWidget:
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setSpacing(10)

        config = QGroupBox("Server Configuration")
        grid = QGridLayout(config)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(0, 0)
        grid.setColumnStretch(1, 2)
        grid.setColumnStretch(2, 0)
        grid.setColumnStretch(3, 1)

        def _grid_label(text: str) -> QLabel:
            lbl = QLabel(text)
            lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            return lbl

        self.api_model = QComboBox()
        self.api_model.setPlaceholderText("No local GGUF models installed — download in Models & Diagnostics")
        self.api_model.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.api_model.currentIndexChanged.connect(self._prefill_api)
        grid.addWidget(_grid_label("Model:"), 0, 0)
        grid.addWidget(self.api_model, 0, 1, 1, 3)

        self.api_bind = QComboBox()
        self.api_bind.addItem("This PC only (127.0.0.1)", "127.0.0.1")
        self.api_bind.addItem("Local network & VMs (0.0.0.0)", "0.0.0.0")
        self.api_bind.setToolTip(
            "Choose whether only apps on this PC can reach the server, or other devices on your local network and VMs can connect too."
        )
        self.api_port = QSpinBox()
        self.api_port.setRange(1024, 65535)
        self.api_port.setValue(8080)
        self.api_port.setToolTip(
            "Network port number for the local API server (default 8080). Change only if another app is already using this port."
        )
        self.api_ctx = QSpinBox()
        self.api_ctx.setRange(0, 2147483647)
        self.api_ctx.setSingleStep(1024)
        self.api_ctx.setSpecialValueText("Auto")
        self.api_ctx.setValue(0)
        self.api_ctx.setEnabled(False)
        self.api_ctx.setToolTip(
            "How much conversation and code the model can remember at once (in tokens). "
            "Auto uses the model-derived default once a local model is selected."
        )
        self.api_compute = QComboBox()
        for label, mode in COMPUTE_MODES:
            self.api_compute.addItem(label, mode)
        self.api_compute.setToolTip(
            "Choose whether to run the model on your graphics card (GPU), system memory (CPU), or both. Auto (Optimal) is recommended."
        )
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.Password)
        self.api_key.setPlaceholderText("Optional — leave blank for no password")
        self.api_key.setToolTip(
            "Optional password required by apps connecting to this API. Leave blank if you only use it privately on this PC."
        )

        grid.addWidget(_grid_label("Bind Address:"), 1, 0)
        grid.addWidget(self.api_bind, 1, 1)
        grid.addWidget(_grid_label("Port:"), 1, 2)
        grid.addWidget(self.api_port, 1, 3)

        grid.addWidget(_grid_label("Compute Mode:"), 2, 0)
        grid.addWidget(self.api_compute, 2, 1)
        grid.addWidget(_grid_label("Context Size:"), 2, 2)
        grid.addWidget(self.api_ctx, 2, 3)

        grid.addWidget(_grid_label("API Key:"), 3, 0)
        grid.addWidget(self.api_key, 3, 1, 1, 3)

        fit_row = QHBoxLayout()
        fit_row.setContentsMargins(0, 2, 0, 0)
        self.api_fit = QLabel()
        self.api_fit.setWordWrap(True)
        self.api_fit.setObjectName("muted")
        self.btn_api_get_models = QPushButton("Browse / Download Models...")
        self.btn_api_get_models.clicked.connect(lambda: self._open_model_catalog())
        self.btn_api_get_models.hide()
        fit_row.addWidget(self.api_fit, 1)
        fit_row.addWidget(self.btn_api_get_models)
        grid.addLayout(fit_row, 4, 0, 1, 4)
        layout.addWidget(config)

        actions = QHBoxLayout()
        self.api_button = QPushButton("Go Live")
        self.api_button.setObjectName("primary")
        self.api_button.clicked.connect(self._toggle_api)
        self.api_status = QLabel("Stopped")
        self.api_status.setTextFormat(Qt.PlainText)
        self.api_status.setWordWrap(True)
        btn_refresh = QPushButton("Refresh")
        btn_refresh.clicked.connect(self.reload_all)
        actions.addWidget(self.api_button)
        actions.addWidget(btn_refresh)
        actions.addWidget(self.api_status, 1)
        layout.addLayout(actions)

        endpoints = QGroupBox("Live Endpoints")
        urls = QGridLayout(endpoints)
        urls.setHorizontalSpacing(8)
        urls.setVerticalSpacing(6)
        self.api_endpoints = {}
        for i, label in enumerate(("Local", "LAN", "QEMU VM", "Model ID")):
            row, col = divmod(i, 2)
            field = QLineEdit()
            field.setReadOnly(True)
            field.setPlaceholderText("Offline")
            copy = QPushButton("Copy")
            copy.setEnabled(False)
            copy.clicked.connect(lambda checked=False, f=field: QApplication.clipboard().setText(f.text()))
            urls.addWidget(_grid_label(f"{label}:"), row, col * 3)
            urls.addWidget(field, row, col * 3 + 1)
            urls.addWidget(copy, row, col * 3 + 2)
            self.api_endpoints[label] = (field, copy)
        ep_hint = QLabel(
            "OpenAI-compatible /v1 server: once live, point any local app, LAN device, or VM client to the URL above."
        )
        ep_hint.setWordWrap(True)
        ep_hint.setObjectName("mutedSmall")
        urls.addWidget(ep_hint, 2, 0, 1, 6)
        layout.addWidget(endpoints)

        log_box = QGroupBox("Live Server Output")
        log_layout = QVBoxLayout(log_box)
        log_layout.setSpacing(6)
        log_hdr = QHBoxLayout()
        log_note = QLabel("llama-server stdout/stderr stream")
        log_note.setObjectName("mutedSmall")
        clear = QPushButton("Clear Log")
        log_hdr.addWidget(log_note, 1)
        log_hdr.addWidget(clear)
        log_layout.addLayout(log_hdr)

        self.api_log = QPlainTextEdit()
        self.api_log.setReadOnly(True)
        self.api_log.setMinimumHeight(130)
        self.api_log.setMaximumBlockCount(5000)
        self.api_log.setStyleSheet("font-family: monospace; font-size: 12px;")
        self.api_log.setPlaceholderText(
            "Server logs will appear here once started.\n\n"
            "Tip: Download a GGUF model in Models & Diagnostics, select it above, and click Go Live."
        )
        clear.clicked.connect(self.api_log.clear)
        log_layout.addWidget(self.api_log, 1)
        layout.addWidget(log_box, 1)

        self.api_proc = QProcess(self)
        self.api_proc.setProcessChannelMode(QProcess.MergedChannels)
        self.api_proc.readyReadStandardOutput.connect(self._api_output)
        self.api_proc.finished.connect(self._api_finished)
        self.api_proc.errorOccurred.connect(self._api_error)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(content)
        return scroll

    def _live_memory(self, profile: Optional[dict]) -> dict:
        """Free memory, probed at most every few seconds: each probe runs nvidia-smi."""
        now = time.monotonic()
        if self._memory_probe is None or now - self._memory_probe[0] > MEMORY_PROBE_SECS:
            self._memory_probe = (now, hw.probe_live_memory(profile))
        return self._memory_probe[1]

    def _prefill_api(self) -> None:
        model = self.api_models.get(self.api_model.currentData())
        running = self.api_proc.state() != QProcess.NotRunning
        self.api_button.setEnabled(bool(model) or running)
        if not model:
            self.api_ctx.setValue(0)
            self.api_ctx.setEnabled(False)
            self.btn_api_get_models.setVisible(not running)
            self.api_fit.setText(
                "No local GGUF models installed. Download a model in Models & Diagnostics, then click Refresh."
            )
            return
        self.btn_api_get_models.hide()
        self.api_ctx.setEnabled(not running)
        mode = hc.get_compute_mode(self.cfg)
        self.api_compute.setCurrentIndex(self.api_compute.findData(mode))
        if self.hw_profile is None:
            self.hw_profile = hw.detect_hardware()
        memory = self._live_memory(self.hw_profile)
        path = _model_gguf(model, hc.get_models_dir(self.cfg))
        fit = hc.evaluate_server_model(model, self.hw_profile, mode, 1, path, memory)
        _, ctx = hc.resolve_server_slots(model, 1, fit)
        self.api_ctx.setValue(ctx)
        strategy = {"GPU": "GPU offload", "Combined": "Hybrid", "CPU": "CPU"}.get(fit["mode"])
        if strategy:
            note = f"Recommended: {strategy} · {ctx} ctx"
        else:
            note = f"May exceed available memory · {ctx} ctx"
        if memory["vram_total_gib"]:
            note += f" · {memory['vram_free_gib']:.1f} GiB VRAM free"
        self.api_fit.setText(note + f" · {memory['ram_avail_gib']:.1f} GiB RAM available")

    def _set_api_running(self, running: bool) -> None:
        has_model = bool(self.api_models.get(self.api_model.currentData()))
        self.api_model.setEnabled((not running) and bool(self.api_models))
        self.api_ctx.setEnabled((not running) and has_model)
        for widget in (self.api_bind, self.api_port, self.api_compute, self.api_key):
            widget.setEnabled(not running)
        self.api_button.setText("Stop Server" if running else "Go Live")
        self.api_button.setObjectName("danger" if running else "primary")
        self.api_button.setEnabled(running or has_model)
        self.api_button.style().unpolish(self.api_button)
        self.api_button.style().polish(self.api_button)

    def _set_api_endpoints(self, ready: bool, lan_url: str = "") -> None:
        port = self.api_port.value()
        values = {}
        if ready:
            values = {"Local": f"http://127.0.0.1:{port}/v1", "QEMU VM": f"http://10.0.2.2:{port}/v1",
                      "Model ID": self.api_model.currentData()}
            if lan_url and "<LAN-IP>" not in lan_url:
                values["LAN"] = lan_url
        for label, (field, copy) in self.api_endpoints.items():
            field.setText(values.get(label, ""))
            unavailable = "LAN IP unavailable" if lan_url else "This PC only"
            field.setPlaceholderText(unavailable if ready else "Offline")
            copy.setEnabled(bool(field.text()))

    def _toggle_api(self) -> None:
        if self.api_proc.state() != QProcess.NotRunning:
            self._stop_api()
            return
        model_id = self.api_model.currentData()
        if not model_id:
            self.api_status.setText("Stopped — download a model, then refresh.")
            return
        bind_host = self.api_bind.currentData()
        lan_confirmed = False
        if bind_host == "0.0.0.0" and not self.api_key.text().strip():
            reply = QMessageBox.warning(
                self,
                "Unauthenticated LAN Server",
                "You are binding the Local API server to 0.0.0.0 (all network interfaces) "
                "with NO API key.\n\n"
                "Anyone on your local network can send prompts to your model and use your hardware.\n\n"
                "Start without an API key anyway?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                self.api_status.setText("Stopped — cancelled unauthenticated LAN bind.")
                return
            lan_confirmed = True
        args = ["serve", "--model", model_id, "--host", bind_host,
                "--port", str(self.api_port.value()), "--ctx-size", str(self.api_ctx.value() or 8192),
                "--compute", self.api_compute.currentData(), "--gui-stdin"]
        if lan_confirmed:
            args.append("--yes")
        self.api_status.setText(f"Starting — {model_id}")
        self._set_api_running(True)
        self.api_proc.setProcessEnvironment(_child_qprocess_env())
        self.api_proc.start(sys.executable, ["-u", str(SCRIPT_DIR / "harness_cli.py"), *args])
        self.api_proc.write((json.dumps(self.api_key.text()) + "\n").encode())

    def _api_output(self) -> None:
        while self.api_proc.canReadLine():
            line = bytes(self.api_proc.readLine()).decode("utf-8", errors="replace").rstrip()
            if line.startswith("API_READY "):
                if self.api_button.isEnabled():
                    self.api_status.setText("Running")
                    self._set_api_endpoints(True, line.partition(" | LAN ")[2])
            else:
                self.api_log.appendPlainText(line)

    def _stop_api(self) -> None:
        self.api_status.setText("Stopping…")
        self.api_button.setEnabled(False)
        self._set_api_endpoints(False)
        self.api_proc.closeWriteChannel()

    def _api_error(self, error) -> None:
        if error == QProcess.FailedToStart:
            self.api_log.appendPlainText(self.api_proc.errorString())
            self._api_finished(1)

    def _api_finished(self, code: int) -> None:
        self.api_status.setText("Stopped — see output for details" if code else "Stopped")
        self._set_api_endpoints(False)
        self._set_api_running(False)

    def _run_cli_console(self, args: list[str], on_finished=None) -> None:
        if self.active_proc and self.active_proc.state() != QProcess.NotRunning:
            self.status.showMessage("A diagnostic command is already running.", 3000)
            return
        self.console.clear()
        self.console.appendPlainText(f"$ harness {' '.join(args)}\n")
        proc = QProcess(self)
        proc.setProcessEnvironment(_child_qprocess_env({"NO_COLOR": "1"}))
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(
            lambda: self.console.appendPlainText(bytes(proc.readAllStandardOutput()).decode("utf-8", errors="replace").rstrip("\n"))
        )

        def finished(code, status):
            self.status.showMessage(f"Command finished (exit {code}).", 4000)
            self.reload_all()
            if callable(on_finished):
                on_finished()

        proc.finished.connect(finished)
        self.active_proc = proc
        proc.start(sys.executable, [str(SCRIPT_DIR / "harness_cli.py"), *args])
        self.status.showMessage(f"Running 'harness {' '.join(args)}'...")

    def _spawn_tool_terminal(self, args: list[str]) -> None:
        ok, msg = spawn_in_terminal(args)
        if ok:
            self.status.showMessage(msg, 4000)
        else:
            QMessageBox.warning(self, "Terminal Launch Failed", msg)

    # ----- Tab 5: Schedules -----

    def _build_schedules_tab(self) -> QWidget:
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setSpacing(8)

        # Top bar: OS scheduler status banner + action buttons
        top_bar = QHBoxLayout()
        self.sched_backend_banner = QLabel("OS Scheduler: detecting...")
        self.sched_backend_banner.setObjectName("banner")
        self.sched_backend_banner.setWordWrap(True)
        self.sched_master_enabled = QCheckBox("Schedule timer active")
        self.sched_master_enabled.setChecked(True)
        self.sched_master_enabled.setToolTip(
            "Uncheck to turn off all OS timers without deleting saved schedules. Recheck to re-enable them."
        )
        self.sched_master_enabled.toggled.connect(self._on_sched_master_toggled)
        self.btn_sched_new = QPushButton("+ New Schedule")
        self.btn_sched_new.setObjectName("primary")
        self.btn_sched_new.clicked.connect(self._sched_new_clicked)
        self.btn_sched_sync = QPushButton("Sync OS Scheduler")
        self.btn_sched_sync.clicked.connect(self._sched_sync_clicked)
        self.btn_sched_refresh = QPushButton("Refresh")
        self.btn_sched_refresh.clicked.connect(self._sched_refresh_clicked)
        top_bar.addWidget(self.sched_backend_banner, 1)
        top_bar.addWidget(self.sched_master_enabled)
        top_bar.addWidget(self.btn_sched_new)
        top_bar.addWidget(self.btn_sched_sync)
        top_bar.addWidget(self.btn_sched_refresh)
        layout.addLayout(top_bar)

        splitter = QSplitter(Qt.Horizontal)

        # Left pane: schedules table
        left_wrap = QWidget()
        left_wrap.setMinimumWidth(340)
        left_layout = QVBoxLayout(left_wrap)
        left_layout.setContentsMargins(0, 0, 0, 0)
        self.sched_table = QTableWidget(0, 4)
        self.sched_table.setHorizontalHeaderLabels(["Schedule", "Status", "When", "Last Run"])
        self.sched_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.sched_table.setSelectionMode(QTableWidget.SingleSelection)
        self.sched_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.sched_table.setAlternatingRowColors(True)
        self.sched_table.setWordWrap(True)
        self.sched_table.setTextElideMode(Qt.ElideNone)
        self.sched_table.verticalHeader().setVisible(False)
        self.sched_table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.sched_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for col in (1, 2, 3):
            self.sched_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.sched_table.itemSelectionChanged.connect(self._on_sched_row_selected)
        left_layout.addWidget(self.sched_table)
        splitter.addWidget(left_wrap)

        # Right pane: scrollable schedule editor
        editor_content = QWidget()
        ed_layout = QVBoxLayout(editor_content)
        ed_layout.setContentsMargins(6, 0, 4, 4)
        ed_layout.setSpacing(8)

        # Task Identity
        id_box = QGroupBox("Task Identity")
        id_form = QFormLayout(id_box)
        id_form.setLabelAlignment(Qt.AlignRight)
        self.sched_name = QLineEdit()
        self.sched_name.setPlaceholderText("e.g. Morning Repo Check")
        self.sched_name.textEdited.connect(self._on_sched_name_edited)
        self.sched_id = QLineEdit()
        self.sched_id.setPlaceholderText("auto-generated-from-name")
        self.sched_id.textEdited.connect(self._on_sched_id_edited)
        self.sched_enabled = QCheckBox("Enabled (sync to OS scheduler)")
        self.sched_enabled.setChecked(True)
        self.sched_enabled.clicked.connect(self._mark_sched_user_modified)
        id_form.addRow("Name:", self.sched_name)
        id_form.addRow("ID:", self.sched_id)
        id_form.addRow("", self.sched_enabled)
        ed_layout.addWidget(id_box)

        # Schedule Timing
        timing_box = QGroupBox("Schedule Timing")
        timing_form = QFormLayout(timing_box)
        timing_form.setLabelAlignment(Qt.AlignRight)

        self.sched_kind = QComboBox()
        self.sched_kind.addItem("Daily", "daily")
        self.sched_kind.addItem("Weekly", "weekly")
        self.sched_kind.addItem("Every N minutes", "interval")
        self.sched_kind.addItem("One-time", "once")
        self.sched_kind.addItem("Custom Cron", "cron")
        self.sched_kind.addItem("Infinite Mode [Experimental]", "infinite")
        self.sched_kind.currentIndexChanged.connect(self._on_sched_kind_changed)
        self.sched_kind.activated.connect(self._mark_sched_user_modified)
        timing_form.addRow("Frequency:", self.sched_kind)

        self.sched_time_lbl = QLabel("Time (24h):")
        self.sched_time = QTimeEdit()
        self.sched_time.setDisplayFormat("HH:mm")
        self.sched_time.setTime(QTime(9, 0))
        self.sched_time.timeChanged.connect(self._on_sched_timing_changed)
        self.sched_time.timeChanged.connect(self._mark_sched_user_modified)
        timing_form.addRow(self.sched_time_lbl, self.sched_time)

        self.sched_days_lbl = QLabel("Days:")
        self.sched_days_widget = QWidget()
        days_row = QHBoxLayout(self.sched_days_widget)
        days_row.setContentsMargins(0, 0, 0, 0)
        days_row.setSpacing(8)
        self.sched_day_checks: dict[str, QCheckBox] = {}
        for day_key, day_label in (
            ("mon", "Mon"),
            ("tue", "Tue"),
            ("wed", "Wed"),
            ("thu", "Thu"),
            ("fri", "Fri"),
            ("sat", "Sat"),
            ("sun", "Sun"),
        ):
            cb = QCheckBox(day_label)
            cb.toggled.connect(self._on_sched_timing_changed)
            cb.clicked.connect(self._mark_sched_user_modified)
            self.sched_day_checks[day_key] = cb
            days_row.addWidget(cb)
        days_row.addStretch(1)
        timing_form.addRow(self.sched_days_lbl, self.sched_days_widget)

        self.sched_interval_lbl = QLabel("Every:")
        self.sched_interval = QSpinBox()
        self.sched_interval.setRange(1, 1440)
        self.sched_interval.setValue(60)
        self.sched_interval.setSuffix(" min")
        self.sched_interval.valueChanged.connect(self._on_sched_timing_changed)
        self.sched_interval.valueChanged.connect(self._mark_sched_user_modified)
        timing_form.addRow(self.sched_interval_lbl, self.sched_interval)

        self.sched_date_lbl = QLabel("Date:")
        self.sched_date = QDateEdit()
        self.sched_date.setCalendarPopup(True)
        self.sched_date.setDisplayFormat("yyyy-MM-dd")
        self.sched_date.setDate(QDate.currentDate())
        self.sched_date.dateChanged.connect(self._on_sched_timing_changed)
        self.sched_date.dateChanged.connect(self._mark_sched_user_modified)
        timing_form.addRow(self.sched_date_lbl, self.sched_date)

        self.sched_cron_lbl = QLabel("Cron (5-field):")
        self.sched_cron = QLineEdit()
        self.sched_cron.setPlaceholderText("e.g. 0 9 * * 1-5")
        self.sched_cron.textChanged.connect(self._on_sched_timing_changed)
        self.sched_cron.textEdited.connect(self._mark_sched_user_modified)
        timing_form.addRow(self.sched_cron_lbl, self.sched_cron)

        self.sched_cycle_pause_lbl = QLabel("Cycle Pause:")
        self.sched_cycle_pause = QSpinBox()
        self.sched_cycle_pause.setRange(hsched.MIN_CYCLE_PAUSE_SECONDS, hsched.MAX_CYCLE_PAUSE_SECONDS)
        self.sched_cycle_pause.setValue(hsched.DEFAULT_CYCLE_PAUSE_SECONDS)
        self.sched_cycle_pause.setSuffix(" sec")
        self.sched_cycle_pause.setToolTip(
            "Breather between fresh Infinite Mode cycles. Each cycle runs a new session using .opencode/infinite-mode.md."
        )
        self.sched_cycle_pause.valueChanged.connect(self._on_sched_timing_changed)
        self.sched_cycle_pause.valueChanged.connect(self._mark_sched_user_modified)
        timing_form.addRow(self.sched_cycle_pause_lbl, self.sched_cycle_pause)

        self.sched_stop_when_done = QCheckBox("Stop when the project is complete and return to chat")
        self.sched_stop_when_done.toggled.connect(self._on_sched_timing_changed)
        self.sched_stop_when_done.toggled.connect(self._mark_sched_user_modified)
        timing_form.addRow("", self.sched_stop_when_done)

        self.sched_infinite_banner = QLabel(
            "Leave unchecked to keep improving the project until you click Stop Run. "
            "Check it to work toward the goals in your prompt, notify you when the agent reports them complete, "
            "and open the final session in OpenCode chat. Stop After This Run finishes the current "
            "cycle and opens a status report in chat. Saved changes apply next cycle. "
            "Three consecutive failures stop either mode."
        )
        self.sched_infinite_banner.setWordWrap(True)
        self.sched_infinite_banner.setObjectName("bannerWarn")
        self.sched_infinite_banner.hide()
        timing_form.addRow("", self.sched_infinite_banner)

        self.sched_trigger_preview = QLabel("")
        self.sched_trigger_preview.setWordWrap(True)
        self.sched_trigger_preview.setObjectName("mutedSmall")
        timing_form.addRow("Trigger Preview:", self.sched_trigger_preview)
        ed_layout.addWidget(timing_box)

        # Project & Prompt
        proj_box = QGroupBox("Project && Prompt")
        proj_form = QFormLayout(proj_box)
        proj_form.setLabelAlignment(Qt.AlignRight)

        proj_row = QHBoxLayout()
        self.sched_project = QComboBox()
        self.sched_project.setEditable(True)
        self.sched_project.activated.connect(self._mark_sched_user_modified)
        if self.sched_project.lineEdit() is not None:
            self.sched_project.lineEdit().textEdited.connect(self._mark_sched_user_modified)
        btn_sched_browse = QPushButton("Browse...")
        btn_sched_browse.clicked.connect(self._browse_sched_project)
        proj_row.addWidget(self.sched_project, 1)
        proj_row.addWidget(btn_sched_browse)
        proj_form.addRow("Project Directory:", proj_row)

        self.sched_prompt = QPlainTextEdit()
        self.sched_prompt.setMinimumHeight(100)
        self.sched_prompt.setPlaceholderText("Describe the task the agent should execute on each scheduled run...")
        self.sched_prompt.textChanged.connect(self._mark_sched_user_modified)
        proj_form.addRow("Task Prompt:", self.sched_prompt)
        ed_layout.addWidget(proj_box)

        # Execution & Guardrails
        exec_box = QGroupBox("Execution && Guardrails")
        exec_form = QFormLayout(exec_box)
        exec_form.setLabelAlignment(Qt.AlignRight)

        self.sched_stack = QComboBox()
        self.sched_stack.currentIndexChanged.connect(self._on_sched_stack_changed)
        self.sched_stack.activated.connect(self._mark_sched_user_modified)
        exec_form.addRow("Agent Stack:", self.sched_stack)
        self._sched_agents = {}
        self.sched_agents_button = QPushButton("Choose agents and models…")
        self.sched_agents_button.clicked.connect(self._choose_schedule_agents)
        exec_form.addRow("Roles:", self.sched_agents_button)

        self.sched_mode = QComboBox()
        self.sched_mode.addItem("Local Only (runs privately on your PC)", "local")
        self.sched_mode.addItem("Hybrid (pick local or cloud API model per agent)", "api")
        self.sched_mode.currentIndexChanged.connect(self._on_sched_mode_changed)
        self.sched_mode.activated.connect(self._mark_sched_user_modified)
        exec_form.addRow("Run Mode:", self.sched_mode)

        self.sched_exec_mode = QComboBox()
        self.sched_exec_mode.addItem("Focused (1 role at a time)", "focused")
        self.sched_exec_mode.addItem("Parallel (multiple roles)", "parallel")
        self.sched_exec_mode.activated.connect(self._mark_sched_user_modified)
        exec_form.addRow("Execution Mode:", self.sched_exec_mode)

        self.sched_run_when = QComboBox()
        self.sched_run_when.addItem("Background (runs anytime via OS timer)", "background")
        self.sched_run_when.addItem("Active session only (only while a Harness session is open)", "session_only")
        self.sched_run_when.currentIndexChanged.connect(self._on_sched_run_when_changed)
        self.sched_run_when.activated.connect(self._mark_sched_user_modified)
        exec_form.addRow("Run When:", self.sched_run_when)

        self.sched_window_lbl = QLabel("Background Window:")
        self.sched_window_mode = QComboBox()
        self.sched_window_mode.addItem("OpenCode UI (interactive)", "open")
        self.sched_window_mode.addItem("Terminal (live text output)", "terminal")
        self.sched_window_mode.addItem("Hidden (no window — background log only)", "hidden")
        self.sched_window_mode.addItem("Minimized (terminal)", "minimized")
        self.sched_window_mode.activated.connect(self._mark_sched_user_modified)
        exec_form.addRow(self.sched_window_lbl, self.sched_window_mode)

        self.sched_local_model = QComboBox()
        self.sched_local_model.activated.connect(self._mark_sched_user_modified)
        exec_form.addRow("Local Model:", self.sched_local_model)

        self.sched_api_profile = QComboBox()
        self.sched_api_profile.activated.connect(self._mark_sched_user_modified)
        exec_form.addRow("API Profile:", self.sched_api_profile)

        limits_row = QHBoxLayout()
        self.sched_timeout = QSpinBox()
        self.sched_timeout.setRange(hsched.MIN_TIMEOUT_MINUTES, hsched.MAX_TIMEOUT_MINUTES)
        self.sched_timeout.setValue(hsched.DEFAULT_TIMEOUT_MINUTES)
        self.sched_timeout.setSuffix(" min")
        self.sched_timeout.valueChanged.connect(self._mark_sched_user_modified)
        self.sched_max_steps = QSpinBox()
        self.sched_max_steps.setRange(hsched.MIN_MAX_STEPS, hsched.MAX_MAX_STEPS)
        self.sched_max_steps.setValue(hsched.DEFAULT_MAX_STEPS)
        self.sched_max_steps.valueChanged.connect(self._mark_sched_user_modified)
        limits_row.addWidget(QLabel("Timeout:"))
        limits_row.addWidget(self.sched_timeout)
        limits_row.addSpacing(16)
        limits_row.addWidget(QLabel("Max Steps:"))
        limits_row.addWidget(self.sched_max_steps)
        limits_row.addStretch(1)
        exec_form.addRow("Guardrails:", limits_row)
        ed_layout.addWidget(exec_box)

        # Action row
        action_row = QHBoxLayout()
        self.btn_sched_save = QPushButton("Save && Sync to OS")
        self.btn_sched_save.setObjectName("primary")
        self.btn_sched_save.clicked.connect(self._sched_save_clicked)
        self.btn_sched_run = QPushButton("Run Now")
        self.btn_sched_run.clicked.connect(self._sched_run_clicked)
        self.btn_sched_finish = QPushButton("Stop After This Run")
        self.btn_sched_finish.setToolTip("Finish the current Infinite Mode cycle, then open normal chat with a status report.")
        self.btn_sched_finish.clicked.connect(self._sched_finish_clicked)
        self.btn_sched_stop = QPushButton("Stop Run")
        self.btn_sched_stop.setObjectName("danger")
        self.btn_sched_stop.setToolTip("Cancel this scheduled task if it is currently running.")
        self.btn_sched_stop.setEnabled(False)
        self.btn_sched_stop.clicked.connect(self._sched_stop_clicked)
        self.btn_sched_delete = QPushButton("Delete")
        self.btn_sched_delete.setObjectName("danger")
        self.btn_sched_delete.clicked.connect(self._sched_delete_clicked)
        action_row.addWidget(self.btn_sched_save)
        action_row.addWidget(self.btn_sched_run)
        action_row.addWidget(self.btn_sched_finish)
        action_row.addWidget(self.btn_sched_stop)
        action_row.addStretch(1)
        action_row.addWidget(self.btn_sched_delete)
        ed_layout.addLayout(action_row)

        self._sched_poll_timer = QTimer(self)
        self._sched_poll_timer.setInterval(2000)
        self._sched_poll_timer.timeout.connect(self._sched_poll_active)

        # Keep progress visible above both the logs and the tracker.
        self.sched_progress = QProgressBar()
        self.sched_progress.setRange(0, 100)
        self.sched_progress.setToolTip("Checked tasks divided by all tasks in the project checklist.")
        self.sched_progress.setAlignment(Qt.AlignCenter)
        ed_layout.addWidget(self.sched_progress)
        self.sched_run_tabs = QTabWidget()
        self.btn_sched_chat = QPushButton("Open Project Chat")
        self.btn_sched_chat.setToolTip("Discuss the saved scope in a fresh normal session with this schedule’s agents, models and history.")
        self.btn_sched_chat.clicked.connect(self._sched_project_chat)
        self.sched_run_tabs.setCornerWidget(self.btn_sched_chat)
        log_box = QWidget()
        log_layout = QVBoxLayout(log_box)
        log_hdr = QHBoxLayout()
        self.sched_last_run_label = QLabel("No runs recorded yet.")
        self.sched_last_run_label.setObjectName("mutedSmall")
        self.sched_last_run_label.setWordWrap(True)
        self.btn_sched_reload_log = QPushButton("Reload Log")
        self.btn_sched_reload_log.clicked.connect(self._sched_reload_log)
        log_hdr.addWidget(self.sched_last_run_label, 1)
        self.btn_sched_history = QPushButton("Work History")
        self.btn_sched_history.clicked.connect(self._sched_show_history)
        log_hdr.addWidget(self.btn_sched_history)
        log_hdr.addWidget(self.btn_sched_reload_log)
        log_layout.addLayout(log_hdr)

        self.sched_log_view = QPlainTextEdit()
        self.sched_log_view.setReadOnly(True)
        self.sched_log_view.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.sched_log_view.setMaximumBlockCount(4000)
        self.sched_log_view.setMinimumHeight(140)
        self.sched_log_view.setStyleSheet("font-family: monospace; font-size: 12px;")
        log_layout.addWidget(self.sched_log_view, 1)
        self.sched_run_tabs.addTab(log_box, "Last Run && Log")
        self.sched_tracker = QPlainTextEdit()
        self.sched_tracker.setReadOnly(True)
        self.sched_tracker.setMinimumHeight(170)
        self.sched_tracker.setStyleSheet("font-size: 14px; padding: 8px;")
        self._tracker_timer = QTimer(self)
        self._tracker_timer.setInterval(2000)
        self._tracker_timer.timeout.connect(self._sched_refresh_tracker)
        self.sched_run_tabs.currentChanged.connect(self._sched_tracker_tab_changed)
        self.sched_run_tabs.addTab(self.sched_tracker, "Project Tracker")
        ed_layout.addWidget(self.sched_run_tabs, 1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(editor_content)
        splitter.addWidget(scroll)

        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([380, 620])
        layout.addWidget(splitter, 1)

        self._on_sched_kind_changed()
        self._on_sched_run_when_changed()
        return root

    def _sched_set_combo_data(self, combo: QComboBox, value: str, fallback_idx: int = 0) -> None:
        idx = combo.findData(value)
        if idx < 0 and combo is self.sched_stack and value:
            combo.addItem(f"Missing stack '{value}' — select a replacement before saving", value)
            idx = combo.findData(value)
        if idx >= 0:
            combo.setCurrentIndex(idx)
        elif combo.count() > 0:
            combo.setCurrentIndex(min(max(0, fallback_idx), combo.count() - 1))

    def _resolve_sched_project_path(self) -> str:
        typed = self.sched_project.currentText().strip()
        if not typed:
            return ""
        idx = self.sched_project.currentIndex()
        if idx >= 0 and typed == self.sched_project.itemText(idx).strip():
            data = self.sched_project.itemData(idx)
            if data:
                return str(data)
        return os.path.expanduser(typed)

    def _browse_sched_project(self) -> None:
        initial = self._resolve_sched_project_path() or str(hc.get_projects_dir(self.cfg))
        d = QFileDialog.getExistingDirectory(self, "Select Project Directory", initial)
        if not d:
            return
        idx = self.sched_project.findData(d)
        self.sched_project.blockSignals(True)
        if idx >= 0:
            self.sched_project.setCurrentIndex(idx)
        else:
            self.sched_project.setCurrentIndex(-1)
            self.sched_project.setEditText(d)
        self.sched_project.blockSignals(False)
        self._mark_sched_user_modified()

    def _sched_timing_spec_from_form(self) -> dict:
        kind = self.sched_kind.currentData() or "daily"
        if kind == "daily":
            return {"kind": "daily", "time": self.sched_time.time().toString("HH:mm")}
        if kind == "weekly":
            days = [k for k in hsched.VALID_DAYS if self.sched_day_checks[k].isChecked()]
            return {"kind": "weekly", "days": days, "time": self.sched_time.time().toString("HH:mm")}
        if kind == "interval":
            return {"kind": "interval", "every_minutes": self.sched_interval.value()}
        if kind == "once":
            return {
                "kind": "once",
                "date": self.sched_date.date().toString("yyyy-MM-dd"),
                "time": self.sched_time.time().toString("HH:mm"),
            }
        if kind == "infinite":
            return {"kind": "infinite", "cycle_pause_seconds": self.sched_cycle_pause.value(),
                    "stop_when_done": self.sched_stop_when_done.isChecked()}
        return {"kind": "cron", "cron": self.sched_cron.text().strip()}

    def _sched_current_state(self) -> dict:
        return {
            "id": self.sched_id.text().strip(),
            "name": self.sched_name.text().strip(),
            "enabled": self.sched_enabled.isChecked(),
            "kind": self.sched_kind.currentData() or "daily",
            "time": self.sched_time.time().toString("HH:mm"),
            "days": tuple(k for k in hsched.VALID_DAYS if self.sched_day_checks[k].isChecked()),
            "interval": self.sched_interval.value(),
            "date": self.sched_date.date().toString("yyyy-MM-dd"),
            "cron": self.sched_cron.text().strip(),
            "cycle_pause": self.sched_cycle_pause.value(),
            "stop_when_done": self.sched_stop_when_done.isChecked(),
            "project": self._resolve_sched_project_path(),
            "prompt": self.sched_prompt.toPlainText().replace("\r\n", "\n").replace("\r", "\n").strip(),
            "stack": str(self.sched_stack.currentData() or hsched.DEFAULT_STACK),
            "agents": self._sched_agents,
            "mode": str(self.sched_mode.currentData() or hsched.DEFAULT_MODE),
            "exec_mode": str(self.sched_exec_mode.currentData() or hsched.DEFAULT_EXEC_MODE),
            "run_when": str(self.sched_run_when.currentData() or hsched.DEFAULT_RUN_WHEN),
            "window_mode": str(self.sched_window_mode.currentData() or hsched.DEFAULT_WINDOW_MODE),
            "local_model": str(self.sched_local_model.currentData() or ""),
            "api_profile": str(self.sched_api_profile.currentData() or ""),
            "timeout": self.sched_timeout.value(),
            "max_steps": self.sched_max_steps.value(),
        }

    def _mark_sched_user_modified(self, *_args) -> None:
        if self._sched_guarding or self._initial_load:
            return
        self._sched_user_modified = True
        self._update_sched_dirty_ui()

    def _on_sched_run_when_changed(self) -> None:
        is_bg = (self.sched_run_when.currentData() or hsched.DEFAULT_RUN_WHEN) == "background"
        self.sched_window_lbl.setVisible(is_bg)
        self.sched_window_mode.setVisible(is_bg)
        self.sched_window_mode.setEnabled(is_bg)

    def _sched_dirty(self) -> bool:
        if not self._sched_user_modified or self._sched_snapshot is None:
            return False
        return self._sched_current_state() != self._sched_snapshot

    def _confirm_discard_schedules(self) -> bool:
        if not self._sched_dirty():
            return True
        ok = (
            QMessageBox.question(
                self,
                "Unsaved Schedule",
                "Discard unsaved changes to the current schedule?",
            )
            == QMessageBox.Yes
        )
        if ok:
            self._sched_user_modified = False
            entry = next((s for s in self._sched_entries if s["id"] == self._sched_editing_id), None)
            self._load_sched_into_form(entry, reload_log=False)
        return ok

    def _update_sched_trigger_preview(self) -> None:
        spec = self._sched_timing_spec_from_form()
        if spec.get("kind") == "weekly" and not spec.get("days"):
            self.sched_trigger_preview.setText("Warning: Select at least one weekday.")
            self.sched_trigger_preview.setStyleSheet("color: #f5c98e;")
            return
        if spec.get("kind") == "cron" and not spec.get("cron"):
            self.sched_trigger_preview.setText("Enter a 5-field cron expression (minute hour day month weekday).")
            self.sched_trigger_preview.setStyleSheet("")
            return
        try:
            validated = hsched._validate_schedule_spec(spec)
        except ValueError as exc:
            self.sched_trigger_preview.setText(f"Warning: {exc}")
            self.sched_trigger_preview.setStyleSheet("color: #f5c98e;")
            return
        human = hsched.describe_schedule(validated)
        os_preview = hsched.preview_os_trigger(validated, self._sched_backend)
        if os_preview.startswith("Warning:"):
            self.sched_trigger_preview.setText(f"{human}  •  {os_preview}")
            self.sched_trigger_preview.setStyleSheet("color: #f5c98e;")
        elif os_preview and os_preview != human:
            self.sched_trigger_preview.setText(f"{human}  •  {os_preview}")
            self.sched_trigger_preview.setStyleSheet("")
        else:
            self.sched_trigger_preview.setText(human)
            self.sched_trigger_preview.setStyleSheet("")

    def _on_sched_kind_changed(self) -> None:
        kind = self.sched_kind.currentData() or "daily"
        show_time = kind in ("daily", "weekly", "once")
        show_days = kind == "weekly"
        show_interval = kind == "interval"
        show_date = kind == "once"
        show_cron = kind == "cron"
        show_infinite = kind == "infinite"

        self.sched_time_lbl.setVisible(show_time)
        self.sched_time.setVisible(show_time)
        self.sched_days_lbl.setVisible(show_days)
        self.sched_days_widget.setVisible(show_days)
        self.sched_interval_lbl.setVisible(show_interval)
        self.sched_interval.setVisible(show_interval)
        self.sched_date_lbl.setVisible(show_date)
        self.sched_date.setVisible(show_date)
        self.sched_cron_lbl.setVisible(show_cron)
        self.sched_cron.setVisible(show_cron)
        self.sched_cycle_pause_lbl.setVisible(show_infinite)
        self.sched_cycle_pause.setVisible(show_infinite)
        self.sched_stop_when_done.setVisible(show_infinite)
        self.sched_infinite_banner.setVisible(show_infinite)

        self._update_sched_trigger_preview()
        self._update_sched_dirty_ui()

    def _on_sched_timing_changed(self) -> None:
        self._update_sched_trigger_preview()
        self._update_sched_dirty_ui()

    def _on_sched_name_edited(self, text: str) -> None:
        if not self._sched_editing_id and not self._sched_id_edited:
            existing_ids = [s["id"] for s in self._sched_entries]
            self.sched_id.blockSignals(True)
            self.sched_id.setText(hsched.slugify_schedule_id(text, existing_ids) if text.strip() else "")
            self.sched_id.blockSignals(False)
        self._mark_sched_user_modified()

    def _on_sched_id_edited(self, _text: str) -> None:
        self._sched_id_edited = True
        self._mark_sched_user_modified()

    def _sched_recommended_mode(self, spec: dict) -> Optional[str]:
        if "agent_models" not in spec:
            return None
        routes = [spec["agent_models"].get(a, "local") for a in spec.get("active_agents", ())]
        uses_cloud = any(r.startswith("api:") for r in routes)
        return "api" if uses_cloud else "local"

    def _choose_schedule_agents(self) -> None:
        spec = hc.get_all_stacks().get(self.sched_stack.currentData())
        if not spec:
            QMessageBox.warning(self, "Missing stack", "Select an available stack first.")
            return
        dlg = ScheduleAgentsDialog(self, spec, self._sched_agents, self.sched_mode.currentData(),
                                   self.sched_api_profile.currentData() or "")
        if dlg.exec() == QDialog.Accepted:
            selected = dlg.selection()
            try:
                effective = hc.scheduled_stack(spec, {**self._sched_current_state(), "agents": selected})
            except hc.StackError as exc:
                QMessageBox.warning(self, "Select an API profile", str(exc))
            else:
                recommended = self._sched_recommended_mode(effective)
                if recommended and recommended != self.sched_mode.currentData():
                    # Changing modes can silently change inherited routes on stock stacks.
                    for name, choice in selected.items():
                        if choice["route"] == "inherit" and "agent_models" not in spec:
                            choice["route"] = effective["agent_models"][name]
                    self._sched_set_combo_data(self.sched_mode, recommended)
            self._sched_agents = selected
            self._on_sched_mode_changed()
            self._mark_sched_user_modified()
        dlg.deleteLater()

    def _on_sched_stack_changed(self) -> None:
        if not self._sched_guarding:
            self._sched_agents = {}
            sid = str(self.sched_stack.currentData() or hsched.DEFAULT_STACK)
            spec = hc.get_all_stacks().get(sid, {})
            recommended = self._sched_recommended_mode(spec)
            cur_mode = str(self.sched_mode.currentData() or hsched.DEFAULT_MODE)
            if recommended and recommended != cur_mode:
                res = hc.resolve_effective_routes(spec, cur_mode)
                if res["conflicts"]:
                    self.sched_mode.blockSignals(True)
                    self._sched_set_combo_data(self.sched_mode, recommended)
                    self.sched_mode.blockSignals(False)
        self._on_sched_mode_changed()

    def _on_sched_mode_changed(self) -> None:
        mode = self.sched_mode.currentData() or "local"
        sid = str(self.sched_stack.currentData() or hsched.DEFAULT_STACK)
        spec = hc.get_all_stacks().get(sid, {})
        members = self._sched_agents or spec.get("active_agents", ())
        self.sched_agents_button.setText(f"Choose agents and models… ({len(members)} selected)")
        self.sched_agents_button.setToolTip(", ".join(members))
        main_roles = [r for r in members if r not in UTILITY_ROLES]
        is_solo = bool(spec) and len(main_roles) <= 1
        options = hc.schedule_agent_options(spec) if spec and self._sched_agents else spec
        defaults = hc.resolve_effective_routes(options, mode)["routes"] if options else {}
        inherited = [name for name in members if self._sched_agents.get(name, {}).get("route", "inherit") == "inherit"]
        uses_local = any(defaults.get(name) == "local" for name in inherited) or any(
            choice["route"] == "local" for choice in self._sched_agents.values()
        )
        uses_profile = "agent_models" not in spec and any(
            defaults.get(name, "").startswith("api:") for name in inherited
        )
        self.sched_local_model.setEnabled(mode != "cloud" and uses_local)
        self.sched_local_model.setToolTip("GGUF model shared by roles set to Local.")
        self.sched_api_profile.setEnabled(mode != "local" and uses_profile)
        self.sched_api_profile.setToolTip("Default API profile for roles without a model override.")
        if is_solo:
            self.sched_exec_mode.blockSignals(True)
            self._sched_set_combo_data(self.sched_exec_mode, "focused")
            self.sched_exec_mode.blockSignals(False)
        self.sched_exec_mode.setEnabled(not is_solo)
        self.sched_exec_mode.setToolTip(
            "Solo uses one main agent, so it always runs in Focused mode."
            if is_solo
            else "Focused runs one role at a time; Parallel runs multiple roles simultaneously."
        )
        self._update_sched_dirty_ui()

    def _sched_is_active(self, schedule_id: str) -> bool:
        if not schedule_id:
            return False
        proc_running = (
            self.sched_proc is not None
            and self.sched_proc.state() != QProcess.NotRunning
            and self._sched_running_id == schedule_id
        )
        return proc_running or hsched.is_schedule_running(schedule_id)

    def _update_sched_dirty_ui(self) -> None:
        proc_running = self.sched_proc is not None and self.sched_proc.state() != QProcess.NotRunning
        has_existing = bool(self._sched_editing_id)
        sel_active = has_existing and self._sched_is_active(self._sched_editing_id)
        self.btn_sched_run.setEnabled(has_existing and not proc_running and not sel_active)
        self.btn_sched_stop.setEnabled(sel_active)
        state = self._sched_state.get(self._sched_editing_id) or {}
        finishing = sel_active and state.get("finish_requested")
        self.btn_sched_finish.setVisible(self.sched_kind.currentData() == "infinite")
        self.btn_sched_finish.setEnabled(bool(sel_active and state.get("cycle") and not finishing))
        self.btn_sched_finish.setText("Finishing…" if finishing else "Stop After This Run")
        self.btn_sched_delete.setEnabled(has_existing and not sel_active)
        self.btn_sched_reload_log.setEnabled(has_existing)
        self.btn_sched_history.setEnabled(has_existing)
        self.btn_sched_chat.setEnabled(has_existing and bool((self._sched_original or {}).get("approved")))

    def _sched_refresh_option_combos(self) -> None:
        prev_guard = self._sched_guarding
        self._sched_guarding = True
        try:
            self._sched_refresh_option_combos_inner()
        finally:
            self._sched_guarding = prev_guard

    def _sched_refresh_option_combos_inner(self) -> None:
        prev_proj = self._resolve_sched_project_path() if self._sched_snapshot is not None else ""
        self.sched_project.blockSignals(True)
        self.sched_project.clear()
        labels, paths, _ = hc.discover_projects()
        for lbl, p in zip(labels, paths):
            self.sched_project.addItem(f"{lbl}  ({p})", str(p))
        if prev_proj:
            idx = self.sched_project.findData(prev_proj)
            if idx >= 0:
                self.sched_project.setCurrentIndex(idx)
            else:
                self.sched_project.setCurrentIndex(-1)
                self.sched_project.setEditText(prev_proj)
        self.sched_project.blockSignals(False)

        prev_stack = str(self.sched_stack.currentData() or hc.get_agent_stack(self.cfg) or hsched.DEFAULT_STACK)
        stacks = hc.get_all_stacks()
        order = ["solo", "dual", "team", *(s for s in stacks if s not in hc.AGENT_STACKS)]
        self.sched_stack.blockSignals(True)
        self.sched_stack.clear()
        for sid in order:
            spec = stacks[sid]
            suffix = f"{sid} · custom" if sid not in hc.AGENT_STACKS else sid
            self.sched_stack.addItem(f"{spec.get('label', sid)}  ({suffix})", sid)
        self._sched_set_combo_data(self.sched_stack, prev_stack)
        self.sched_stack.blockSignals(False)

        prev_model = str(self.sched_local_model.currentData() or "")
        models_dir = hc.get_models_dir(self.cfg)
        installed = [m for m in hs.LOCAL_MODELS if _is_llm_installed(m, models_dir)]
        installed_ids = {m["id"] for m in installed}
        self.sched_local_model.blockSignals(True)
        self.sched_local_model.clear()
        self.sched_local_model.addItem("(auto — default local model)" if installed else "(no local models installed)", "")
        for m in installed:
            self.sched_local_model.addItem(f"{m['id']}  —  {m['label']} ({m['size_gib']:.2f} GiB)", m["id"])
        if prev_model and prev_model not in installed_ids:
            self.sched_local_model.addItem(f"{prev_model}  (not installed)", prev_model)
        self._sched_set_combo_data(self.sched_local_model, prev_model)
        self.sched_local_model.blockSignals(False)

        prev_profile = str(self.sched_api_profile.currentData() or "")
        profiles = hc.get_saved_api_profiles()
        profile_ids = {str(p.get("id") or p.get("name", "")) for p in profiles}
        self.sched_api_profile.blockSignals(True)
        self.sched_api_profile.clear()
        self.sched_api_profile.addItem("(default saved profile)" if profiles else "(no saved API profiles)", "")
        for p in profiles:
            pid = str(p.get("id") or p.get("name", ""))
            self.sched_api_profile.addItem(f"{p.get('name', pid)}  ({p.get('model', '')})", pid)
        if prev_profile and prev_profile not in profile_ids:
            self.sched_api_profile.addItem(f"{prev_profile}  (missing)", prev_profile)
        self._sched_set_combo_data(self.sched_api_profile, prev_profile)
        self.sched_api_profile.blockSignals(False)

    def _read_sched_run_state(self) -> None:
        previous = self._sched_state
        self._sched_state = hsched.load_schedule_state()
        for entry in self._sched_entries:
            sid = entry["id"]
            state = self._sched_state.get(sid) or {}
            if (state.get("status") in ("project_complete", "cycle_finished") and state.get("chat_session")
                    and state.get("chat_revision") == entry.get("revision")
                    and state["chat_session"] != (previous.get(sid) or {}).get("chat_session")):
                QTimer.singleShot(0, partial(self._sched_completion_notice, entry, state))

    def _sched_completion_notice(self, entry: dict, state: dict) -> None:
        sid = entry["id"]
        if (self._sched_state.get(sid) or {}).get("chat_session") != state["chat_session"]:
            return
        title = "Project complete" if state["status"] == "project_complete" else "Cycle finished"
        QApplication.alert(self)
        self.status.showMessage(f"{title} — {entry['name']}. Opening the status report in OpenCode.", 15000)

    @staticmethod
    def _sched_status_text(st: dict) -> str:
        if st.get("finish_requested"):
            return "Stopping after this run"
        status = str(st.get("status") or "—")
        return {"project_complete": "Project complete", "cycle_finished": "Cycle finished"}.get(status, status)

    def _sched_format_last_run_label(self, st: dict) -> str:
        if not st:
            return "No runs recorded yet."
        status = self._sched_status_text(st)
        parts = [f"Status: {status}"]
        if st.get("status") in ("launching", "queued", "running"):
            if st.get("cycle"):
                parts.append(f"Cycle #{st['cycle']}")
            return "  •  ".join(parts)
        when = st.get("last_finished_at") or st.get("last_started_at")
        if when:
            parts.append(str(when))
        if st.get("last_duration_s") is not None:
            parts.append(f"{st['last_duration_s']}s")
        if st.get("last_exit_code") is not None:
            parts.append(f"exit {st['last_exit_code']}")
        return "  •  ".join(parts)

    def _load_sched_into_form(self, entry: Optional[dict], *, reload_log: bool = True) -> None:
        self._sched_guarding = True
        widgets_to_block = (
            self.sched_name,
            self.sched_id,
            self.sched_enabled,
            self.sched_kind,
            self.sched_time,
            self.sched_interval,
            self.sched_date,
            self.sched_cron,
            self.sched_cycle_pause,
            self.sched_stop_when_done,
            self.sched_project,
            self.sched_prompt,
            self.sched_stack,
            self.sched_mode,
            self.sched_exec_mode,
            self.sched_run_when,
            self.sched_window_mode,
            self.sched_local_model,
            self.sched_api_profile,
            self.sched_timeout,
            self.sched_max_steps,
            *self.sched_day_checks.values(),
        )
        for w in widgets_to_block:
            w.blockSignals(True)

        # Keep the revision displayed in the form even if the table refreshes while dirty.
        self._sched_original = entry
        self._sched_agents = (entry or {}).get("agents", {})
        if entry is None:
            self._sched_editing_id = ""
            self._sched_id_edited = False
            self.sched_name.setText("")
            self.sched_id.setText("")
            self.sched_id.setReadOnly(False)
            self.sched_enabled.setChecked(True)
            self._sched_set_combo_data(self.sched_kind, "daily")
            self.sched_time.setTime(QTime(9, 0))
            for k, cb in self.sched_day_checks.items():
                cb.setChecked(k in hsched.VALID_DAYS[:5])
            self.sched_interval.setValue(60)
            self.sched_date.setDate(QDate.currentDate())
            self.sched_cron.setText("0 9 * * 1-5")
            self.sched_cycle_pause.setValue(hsched.DEFAULT_CYCLE_PAUSE_SECONDS)
            self.sched_stop_when_done.setChecked(False)
            if self.sched_project.count() > 0:
                self.sched_project.setCurrentIndex(0)
            else:
                self.sched_project.setEditText(str(hc.get_projects_dir(self.cfg)))
            self.sched_prompt.setPlainText("")
            self._sched_set_combo_data(self.sched_stack, hc.get_agent_stack(self.cfg) or hsched.DEFAULT_STACK)
            self._sched_set_combo_data(self.sched_mode, hsched.DEFAULT_MODE)
            self._sched_set_combo_data(self.sched_exec_mode, hsched.DEFAULT_EXEC_MODE)
            self._sched_set_combo_data(self.sched_run_when, hsched.DEFAULT_RUN_WHEN)
            self._sched_set_combo_data(self.sched_window_mode, "open")
            self._sched_set_combo_data(self.sched_local_model, "")
            self._sched_set_combo_data(self.sched_api_profile, "")
            self.sched_timeout.setValue(hsched.DEFAULT_TIMEOUT_MINUTES)
            self.sched_max_steps.setValue(hsched.DEFAULT_MAX_STEPS)
        else:
            self._sched_editing_id = entry["id"]
            self._sched_id_edited = True
            self.sched_name.setText(entry.get("name", ""))
            self.sched_id.setText(entry["id"])
            self.sched_id.setReadOnly(True)
            self.sched_enabled.setChecked(bool(entry.get("enabled", True)))
            spec = entry.get("schedule") or {}
            kind = str(spec.get("kind") or "daily")
            self._sched_set_combo_data(self.sched_kind, kind)
            t_str = str(spec.get("time") or "09:00")
            parsed_t = QTime.fromString(t_str, "HH:mm")
            self.sched_time.setTime(parsed_t if parsed_t.isValid() else QTime(9, 0))
            picked_days = set(spec.get("days") or [])
            for k, cb in self.sched_day_checks.items():
                cb.setChecked(k in picked_days)
            self.sched_interval.setValue(int(spec.get("every_minutes") or 60))
            d_str = str(spec.get("date") or "")
            parsed_d = QDate.fromString(d_str, "yyyy-MM-dd")
            self.sched_date.setDate(parsed_d if parsed_d.isValid() else QDate.currentDate())
            self.sched_cron.setText(str(spec.get("cron") or ""))
            self.sched_stop_when_done.setChecked(bool(spec.get("stop_when_done")))
            self.sched_cycle_pause.setValue(
                int(spec.get("cycle_pause_seconds") or hsched.DEFAULT_CYCLE_PAUSE_SECONDS)
            )

            proj = str(entry.get("project") or "")
            p_idx = self.sched_project.findData(proj)
            if p_idx >= 0:
                self.sched_project.setCurrentIndex(p_idx)
            else:
                self.sched_project.setCurrentIndex(-1)
                self.sched_project.setEditText(proj)

            self.sched_prompt.setPlainText(str(entry.get("prompt") or ""))
            self._sched_set_combo_data(self.sched_stack, str(entry.get("stack") or hsched.DEFAULT_STACK))
            saved_mode = str(entry.get("mode") or hsched.DEFAULT_MODE)
            self._sched_set_combo_data(self.sched_mode, "api" if saved_mode == "cloud" else saved_mode)
            self._sched_set_combo_data(self.sched_exec_mode, str(entry.get("exec_mode") or hsched.DEFAULT_EXEC_MODE))
            self._sched_set_combo_data(self.sched_run_when, str(entry.get("run_when") or hsched.DEFAULT_RUN_WHEN))
            self._sched_set_combo_data(self.sched_window_mode, str(entry.get("window_mode") or hsched.DEFAULT_WINDOW_MODE))

            local_model = str(entry.get("local_model") or "")
            if local_model and self.sched_local_model.findData(local_model) < 0:
                self.sched_local_model.addItem(f"{local_model}  (not installed)", local_model)
            self._sched_set_combo_data(self.sched_local_model, local_model)

            api_profile = str(entry.get("api_profile") or "")
            if api_profile and self.sched_api_profile.findData(api_profile) < 0:
                self.sched_api_profile.addItem(f"{api_profile}  (missing)", api_profile)
            self._sched_set_combo_data(self.sched_api_profile, api_profile)

            self.sched_timeout.setValue(int(entry.get("timeout_minutes") or hsched.DEFAULT_TIMEOUT_MINUTES))
            self.sched_max_steps.setValue(int(entry.get("max_steps") or hsched.DEFAULT_MAX_STEPS))

        for w in widgets_to_block:
            w.blockSignals(False)

        self._on_sched_kind_changed()
        self._on_sched_mode_changed()
        self._on_sched_run_when_changed()
        self._sched_snapshot = self._sched_current_state()
        self._sched_user_modified = False
        self._sched_guarding = False
        self._sched_refresh_tracker()
        if reload_log:
            self._sched_reload_log()
        self._update_sched_dirty_ui()

    def _sched_select_table_id(self, schedule_id: str) -> None:
        self.sched_table.blockSignals(True)
        matched_row = -1
        for row in range(self.sched_table.rowCount()):
            item = self.sched_table.item(row, 0)
            if item is not None and item.data(Qt.UserRole) == schedule_id:
                matched_row = row
                break
        if matched_row >= 0:
            self.sched_table.selectRow(matched_row)
        else:
            self.sched_table.clearSelection()
        self.sched_table.blockSignals(False)

    def _reload_schedules(
        self,
        select_id: Optional[str] = None,
        *,
        preserve_dirty: bool = True,
        reload_log: bool = True,
    ) -> None:
        prev_guard = self._sched_guarding
        self._sched_guarding = True
        try:
            self._reload_schedules_inner(select_id=select_id, preserve_dirty=preserve_dirty, reload_log=reload_log)
        finally:
            self._sched_guarding = prev_guard

    def _reload_schedules_inner(
        self,
        select_id: Optional[str] = None,
        *,
        preserve_dirty: bool = True,
        reload_log: bool = True,
    ) -> None:
        was_dirty = preserve_dirty and self._sched_dirty()
        target_id = select_id if select_id is not None else self._sched_editing_id

        self._sched_backend = hsched.detect_scheduler_backend()
        try:
            master_on = hsched.is_scheduler_enabled()
            self._sched_entries = hsched.load_schedules()
        except hsched.CorruptSchedulesError as exc:
            self._sched_entries = []
            self._sched_state = {}
            self._sched_next_runs = {}
            self.sched_backend_banner.setObjectName("bannerWarn")
            self.sched_backend_banner.setText(f"schedules.json is corrupt — fix or move it before saving ({exc})")
            self.sched_backend_banner.style().unpolish(self.sched_backend_banner)
            self.sched_backend_banner.style().polish(self.sched_backend_banner)
            self.sched_table.blockSignals(True)
            self.sched_table.setRowCount(0)
            self.sched_table.blockSignals(False)
            return
        self._read_sched_run_state()
        if was_dirty:
            self._sched_refresh_tracker()
        enabled_ids = [s["id"] for s in self._sched_entries if s.get("enabled")]
        self._sched_next_runs = (
            hsched.get_next_runs_systemd(enabled_ids)
            if master_on and self._sched_backend == "systemd" and enabled_ids
            else {}
        )

        self.sched_master_enabled.blockSignals(True)
        self.sched_master_enabled.setChecked(master_on)
        self.sched_master_enabled.blockSignals(False)

        label = hsched.backend_label(self._sched_backend)
        if not master_on:
            self.sched_backend_banner.setObjectName("bannerWarn")
            self.sched_backend_banner.setText(
                f"OS Scheduler: {label} — PAUSED (all OS timers off; saved schedules kept)"
            )
        elif self._sched_backend == "none":
            self.sched_backend_banner.setObjectName("bannerWarn")
            self.sched_backend_banner.setText(
                f"OS Scheduler: {label} — Schedules are saved locally in schedules.json only (no OS timer backend detected)."
            )
        else:
            self.sched_backend_banner.setObjectName("banner")
            self.sched_backend_banner.setText(
                f"OS Scheduler: {label}  •  {len(enabled_ids)} enabled / {len(self._sched_entries)} total"
            )
        self.sched_backend_banner.style().unpolish(self.sched_backend_banner)
        self.sched_backend_banner.style().polish(self.sched_backend_banner)

        self._sched_refresh_option_combos()

        self.sched_table.blockSignals(True)
        self.sched_table.setRowCount(len(self._sched_entries))
        any_active = False
        for row, entry in enumerate(self._sched_entries):
            sid = entry["id"]
            st = self._sched_state.get(sid) or {}
            is_active = self._sched_is_active(sid)
            if is_active:
                any_active = True

            name_item = QTableWidgetItem(entry["name"])
            name_item.setData(Qt.UserRole, sid)
            name_item.setToolTip(f"{entry['name']} ({sid})\nProject: {entry['project']}")
            self.sched_table.setItem(row, 0, name_item)

            if is_active:
                cycle = st.get("cycle")
                status_text = f"Running (cycle #{cycle})..." if cycle else "Running..."
                if st.get("finish_requested"):
                    status_text = "Finishing…"
            elif not entry.get("approved", True):
                status_text = "Pending approval"
            elif entry.get("enabled"):
                status_text = "On" if master_on else "Paused"
            else:
                status_text = "Off"
            self.sched_table.setItem(row, 1, QTableWidgetItem(status_text))

            when_text = hsched.describe_schedule(entry["schedule"])
            if entry.get("run_when") == "session_only":
                when_text += " (session only)"
            elif entry.get("window_mode") == "minimized":
                when_text += " (minimized)"
            elif entry.get("window_mode") == "open":
                when_text += " (OpenCode UI)"
            elif entry.get("window_mode") == "terminal":
                when_text += " (terminal)"
            when_item = QTableWidgetItem(when_text)
            nxt = self._sched_next_runs.get(sid)
            if nxt:
                when_item.setToolTip(f"{when_text}\nNext run: {nxt}")
            self.sched_table.setItem(row, 2, when_item)

            last_status = self._sched_status_text(st)
            last_ts = str(st.get("last_finished_at") or st.get("last_started_at") or "")
            last_text = f"{last_status} ({last_ts[:16].replace('T', ' ')})" if last_ts else last_status
            last_item = QTableWidgetItem(last_text)
            if st.get("last_summary"):
                last_item.setToolTip(str(st["last_summary"]))
            self.sched_table.setItem(row, 3, last_item)
        self.sched_table.resizeRowsToContents()
        self.sched_table.blockSignals(False)
        if any_active and not self._sched_poll_timer.isActive():
            self._sched_poll_timer.start()
        elif not any_active and self._sched_poll_timer.isActive():
            self._sched_poll_timer.stop()

        if was_dirty:
            self._sched_select_table_id(self._sched_editing_id)
            self._update_sched_trigger_preview()
            self._update_sched_dirty_ui()
            return

        chosen = next((s for s in self._sched_entries if s["id"] == target_id), None)
        if chosen is None and target_id == "" and select_id == "":
            self._sched_select_table_id("")
            self._load_sched_into_form(None, reload_log=reload_log)
            return
        if chosen is None and self._sched_entries:
            chosen = self._sched_entries[0]
        if chosen is not None:
            self._sched_select_table_id(chosen["id"])
            self._load_sched_into_form(chosen, reload_log=reload_log)
        else:
            self._sched_select_table_id("")
            self._load_sched_into_form(None, reload_log=reload_log)

    def _on_sched_row_selected(self) -> None:
        if self._sched_guarding:
            return
        rows = self.sched_table.selectionModel().selectedRows() if self.sched_table.selectionModel() else []
        if not rows:
            return
        item = self.sched_table.item(rows[0].row(), 0)
        if item is None:
            return
        sid = str(item.data(Qt.UserRole) or "")
        if not sid or sid == self._sched_editing_id:
            return
        if not self._confirm_discard_schedules():
            self._sched_select_table_id(self._sched_editing_id)
            return
        entry = next((s for s in self._sched_entries if s["id"] == sid), None)
        if entry is not None:
            self._load_sched_into_form(entry)

    def _sched_new_clicked(self) -> None:
        if not self._confirm_discard_schedules():
            return
        self._sched_select_table_id("")
        self._load_sched_into_form(None)
        self.sched_name.setFocus()

    def _sched_refresh_clicked(self) -> None:
        if not self._confirm_discard_schedules():
            return
        self._reload_schedules(preserve_dirty=False)
        self.status.showMessage("Refreshed scheduled tasks.", 3000)

    def _on_sched_master_toggled(self, checked: bool) -> None:
        if self._sched_guarding:
            return
        try:
            hsched.set_scheduler_enabled(bool(checked))
            res = hsched.sync_os_scheduler(harness_cli_path=SCRIPT_DIR / "harness_cli.py")
        except (ValueError, RuntimeError, OSError) as exc:
            self.sched_master_enabled.blockSignals(True)
            self.sched_master_enabled.setChecked(not checked)
            self.sched_master_enabled.blockSignals(False)
            QMessageBox.warning(self, "Schedule Timer Toggle Failed", str(exc))
            return
        self._reload_schedules(preserve_dirty=True, reload_log=False)
        label = hsched.backend_label(res["backend"])
        warnings = res.get("warnings") or []
        if checked:
            msg = f"Schedule timer resumed ({label}): {res['enabled']} enabled, {len(res['synced'])} synced."
        else:
            msg = (
                f"Schedule timer paused ({label}): OS timers turned off; "
                f"{res.get('saved_enabled', 0)} saved schedule(s) kept."
            )
        if warnings:
            QMessageBox.warning(self, "OS Scheduler Sync Warnings", msg + "\n\n" + "\n".join(warnings))
        else:
            self.status.showMessage(msg, 5000)

    def _sched_sync_clicked(self) -> None:
        try:
            res = hsched.sync_os_scheduler(harness_cli_path=SCRIPT_DIR / "harness_cli.py")
        except (ValueError, RuntimeError, OSError) as exc:
            QMessageBox.critical(self, "Sync Failed", str(exc))
            return
        self._reload_schedules(preserve_dirty=True, reload_log=False)
        label = hsched.backend_label(res["backend"])
        msg = (
            f"Synced with {label}: {res['enabled']} enabled, "
            f"{len(res['synced'])} synced, {len(res['removed'])} removed."
        )
        warnings = res.get("warnings") or []
        if warnings:
            QMessageBox.warning(self, "OS Scheduler Sync Warnings", msg + "\n\n" + "\n".join(warnings))
        else:
            self.status.showMessage(msg, 5000)

    def _sched_maybe_trust_project(self, proj_path: Path) -> bool:
        """Prompt to trust an untrusted project directory before saving a schedule.

        Returns False only if the user cancels or explicit trust fails.
        """
        get_trust_info = getattr(hc, "get_project_trust_info", None)
        trust_fn = getattr(hc, "trust_project_explicitly", None)
        if not proj_path.is_dir() or not callable(get_trust_info):
            return True
        try:
            info = get_trust_info(proj_path)
        except Exception:
            return True
        if isinstance(info, dict):
            is_trusted = bool(info.get("trusted", True))
            raw_files = info.get("files") or info.get("surfaces") or []
        elif isinstance(info, tuple) and len(info) >= 2:
            is_trusted = bool(info[0])
            raw_files = info[1] or []
        else:
            return True
        if is_trusted:
            return True

        shown = [str(f) for f in list(raw_files)[:15]]
        extra = max(0, len(raw_files) - len(shown))
        file_lines = "\n".join(f"• {f}" for f in shown) if shown else "(project config files detected)"
        if extra:
            file_lines += f"\n… and {extra} more"
        body = (
            f"The project directory:\n{proj_path}\n\n"
            "is not yet trusted for unattended scheduled runs. "
            "It supplies config/files that OpenCode may execute or obey:\n\n"
            f"{file_lines}\n\n"
            "Trust this project for scheduled runs?"
        )
        reply = QMessageBox.question(
            self,
            "Trust Project for Scheduled Runs",
            body,
            QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
            QMessageBox.No,
        )
        if reply == QMessageBox.Cancel:
            return False
        if reply == QMessageBox.Yes:
            if not callable(trust_fn):
                QMessageBox.warning(
                    self,
                    "Unavailable",
                    "Project trust helper (trust_project_explicitly) is not available in harness_cli.",
                )
                return False
            try:
                trust_fn(proj_path)
            except Exception as exc:
                QMessageBox.critical(self, "Trust Failed", str(exc))
                return False
        return True

    def _sched_save_clicked(self) -> None:
        raw_name = self.sched_name.text().strip()
        raw_id = self.sched_id.text().strip()
        auto_id = not self._sched_editing_id and (not self._sched_id_edited or not raw_id)
        if auto_id and raw_name:
            raw_id = hsched.slugify_schedule_id(raw_name)
        elif not self._sched_editing_id and any(s["id"] == raw_id for s in self._sched_entries):
            QMessageBox.warning(
                self,
                "Duplicate Schedule ID",
                f"A schedule with id '{raw_id}' already exists. Choose a different ID.",
            )
            return

        existing = self._sched_original
        approved = True
        created_by = existing.get("created_by", "owner") if existing else "owner"
        if existing is not None and not existing.get("approved", True):
            reply = QMessageBox.question(
                self,
                "Approve Agent-Created Schedule",
                f"Schedule '{existing['name']}' ({raw_id}) was created by an agent and is pending approval.\n\n"
                "Approve it so it can run when enabled?",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                QMessageBox.Yes,
            )
            if reply == QMessageBox.Cancel:
                return
            approved = reply == QMessageBox.Yes

        entry = {
            "id": raw_id,
            "name": raw_name,
            "enabled": self.sched_enabled.isChecked() if approved else False,
            "approved": approved,
            "created_by": created_by,
            "schedule": self._sched_timing_spec_from_form(),
            "project": self._resolve_sched_project_path(),
            "prompt": self.sched_prompt.toPlainText(),
            "stack": str(self.sched_stack.currentData() or hsched.DEFAULT_STACK),
            "agents": self._sched_agents,
            "mode": str(self.sched_mode.currentData() or hsched.DEFAULT_MODE),
            "exec_mode": str(self.sched_exec_mode.currentData() or hsched.DEFAULT_EXEC_MODE),
            "run_when": str(self.sched_run_when.currentData() or hsched.DEFAULT_RUN_WHEN),
            "window_mode": str(self.sched_window_mode.currentData() or hsched.DEFAULT_WINDOW_MODE),
            "local_model": str(self.sched_local_model.currentData() or "") if self.sched_local_model.isEnabled() else "",
            "api_profile": str(self.sched_api_profile.currentData() or "") if self.sched_api_profile.isEnabled() else "",
            "timeout_minutes": self.sched_timeout.value(),
            "max_steps": self.sched_max_steps.value(),
        }
        stacks = hc.get_all_stacks()
        allowed_stacks = set(stacks)
        try:
            if existing:
                entry["revision"] = existing["revision"]
            validated = hsched.validate_schedule(entry, allowed_stacks=allowed_stacks)
            spec = hc.scheduled_stack(stacks[validated["stack"]], validated)
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid Schedule", str(exc))
            return

        if "agent_models" in spec:
            route_info = hc.resolve_effective_routes(
                spec,
                validated["mode"],
                local_model_id=validated.get("local_model", ""),
                api_profile_id=validated.get("api_profile", ""),
            )
            if route_info["conflicts"]:
                QMessageBox.warning(
                    self,
                    "Stack / Run Mode Conflict",
                    "Check the selected agents and their model settings:\n\n"
                    + "\n".join(f"• {c}" for c in route_info["conflicts"])
                    + "\n\nAdjust Run Mode (Local Only / Hybrid) or update the API profiles in Choose agents and models.",
                )
                return

        proj_path = Path(validated["project"])
        if not self._sched_maybe_trust_project(proj_path):
            return

        try:
            if auto_id:
                validated["id"] = ""  # The displayed slug is a preview until the store lock is held.
            saved, sync_res = hsched.save_and_sync(
                validated, allowed_stacks=allowed_stacks, harness_cli_path=SCRIPT_DIR / "harness_cli.py"
            )
        except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
            QMessageBox.critical(self, "Save / Sync Failed", str(exc))
            return

        self._sched_snapshot = None
        self._reload_schedules(select_id=saved["id"], preserve_dirty=False)
        warnings = sync_res.get("warnings") or []
        if saved["schedule"]["kind"] == "infinite":
            if self._sched_is_active(saved["id"]):
                if existing and existing["enabled"] and not saved["enabled"]:
                    msg = "Schedule disabled. Infinite Mode will stop after the current cycle."
                else:
                    msg = "Saved. The current cycle will finish with its original settings. Changes apply next cycle."
            else:
                msg = f"Saved '{saved['name']}'. Click Run Now to start Infinite Mode."
        else:
            label = hsched.backend_label(sync_res["backend"])
            msg = f"Saved '{saved['name']}' and synced to {label}."
        if warnings:
            QMessageBox.warning(self, "Saved with OS Sync Warnings", msg + "\n\n" + "\n".join(warnings))
        else:
            self.status.showMessage(msg, 5000)

    def _sched_delete_clicked(self) -> None:
        sid = self._sched_editing_id
        if not sid:
            return
        reply = QMessageBox.question(
            self,
            "Delete Schedule",
            f"Delete schedule '{sid}' ({self.sched_name.text().strip() or sid}) and remove it from the OS scheduler?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        try:
            hsched.delete_schedule(sid, revision=self._sched_original["revision"])
            sync_res = hsched.sync_os_scheduler(harness_cli_path=SCRIPT_DIR / "harness_cli.py")
        except (ValueError, RuntimeError, OSError) as exc:
            QMessageBox.critical(self, "Delete Failed", str(exc))
            return
        self._sched_snapshot = None
        self._sched_editing_id = ""
        self._reload_schedules(preserve_dirty=False)
        warnings = sync_res.get("warnings") or []
        if warnings:
            QMessageBox.warning(self, "Deleted with OS Sync Warnings", "\n".join(warnings))
        else:
            self.status.showMessage(f"Deleted schedule '{sid}'.", 4000)

    def _sched_show_history(self) -> None:
        try:
            schedule = hsched.get_schedule(self._sched_editing_id)
            if not schedule:
                raise ValueError("Save a schedule first.")
            history = hsched.schedule_history(schedule)
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "Work History", str(exc))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(f"Work History — {schedule['name']}")
        dialog.resize(760, 540)
        layout = QVBoxLayout(dialog)
        note = QLabel("Newest first. Future runs use recent reports from this schedule and project, "
                      "including after Stop Run or a restart.")
        note.setWordWrap(True)
        layout.addWidget(note)
        reports = QPlainTextEdit()
        reports.setReadOnly(True)
        reports.setPlainText(history or "No work history yet. Reports appear after each session ends.")
        layout.addWidget(reports)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(dialog.reject)
        layout.addWidget(close)
        dialog.exec()
        dialog.deleteLater()

    def _sched_project_chat(self) -> None:
        sid = self._sched_editing_id
        if not sid:
            return
        if self._sched_dirty() and QMessageBox.question(
            self, "Open Project Chat", "Open chat using the last saved settings? Your edits will stay in the form.",
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel,
        ) != QMessageBox.Yes:
            return
        ok, msg = spawn_in_terminal(["schedule", "chat", sid, "--project"])
        if not ok:
            QMessageBox.warning(self, "Open Project Chat", msg)

    def _sched_tracker_tab_changed(self, index: int) -> None:
        if self.sched_run_tabs.widget(index) == self.sched_tracker:
            self._sched_refresh_tracker()
            self._tracker_timer.start()
        else:
            self._tracker_timer.stop()

    def _sched_refresh_tracker(self) -> None:
        sid = self._sched_editing_id
        entry = next((s for s in self._sched_entries if s["id"] == sid), None)
        done = total = 0
        text = "Save a schedule to start tracking its project."
        if entry:
            filename = hsched.tracker_filename(sid)
            try:
                checklist, done, total = hsched.project_tracker(entry)
                text = f"{filename}\n\n"
                if total:
                    text += checklist.replace("- [x] ", "☑  ").replace("- [ ] ", "☐  ")
                else:
                    text += ("Draft from saved scope · Unverified\n"
                             "The developer can refine this plan in the project checklist.\n\n"
                             + hsched.tracker_draft(entry["prompt"]))
            except (OSError, ValueError) as exc:
                text = f"Cannot read project checklist: {exc}"
        self.sched_progress.setFormat(f"{done} of {total} tasks complete  ·  %p%" if total else "No tasks yet")
        percent = round(100 * done / total) if total else 0
        self.sched_progress.setValue(min(percent, 99) if done < total else percent)
        if self.sched_tracker.toPlainText() != text:
            scroll = self.sched_tracker.verticalScrollBar()
            position = scroll.value()
            self.sched_tracker.setPlainText(text)
            scroll.setValue(position)

    def _sched_reload_log(self) -> None:
        sid = self._sched_editing_id
        if not sid:
            self.sched_last_run_label.setText("Save a schedule to view run logs.")
            self.sched_log_view.clear()
            return
        self.sched_last_run_label.setText(self._sched_format_last_run_label(self._sched_state.get(sid) or {}))
        log_path, text = hsched.read_schedule_log(sid, lines=200)
        if log_path is None:
            self.sched_log_view.setPlainText("(no log file yet)")
        else:
            self.sched_log_view.setPlainText(text or "(log file is empty)")
            cursor = self.sched_log_view.textCursor()
            cursor.movePosition(QTextCursor.End)
            self.sched_log_view.setTextCursor(cursor)

    def _sched_append_log_text(self, chunk: str) -> None:
        if not chunk:
            return
        cursor = self.sched_log_view.textCursor()
        cursor.movePosition(QTextCursor.End)
        cursor.insertText(chunk)
        self.sched_log_view.setTextCursor(cursor)
        self.sched_log_view.ensureCursorVisible()

    def _sched_run_clicked(self) -> None:
        sid = self._sched_editing_id
        if not sid:
            return
        if self.sched_proc is not None and self.sched_proc.state() != QProcess.NotRunning:
            self.status.showMessage("A scheduled task is already running.", 3000)
            return
        if self._sched_dirty():
            reply = QMessageBox.question(
                self,
                "Unsaved Changes",
                "This schedule has unsaved changes. Save & Sync first, then run now?",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                QMessageBox.Yes,
            )
            if reply == QMessageBox.Cancel:
                return
            if reply == QMessageBox.Yes:
                self._sched_save_clicked()
                if self._sched_dirty():
                    return
                sid = self._sched_editing_id
                if not sid:
                    return

        saved_entry = hsched.get_schedule(sid) or {}
        run_when = str(saved_entry.get("run_when") or hsched.DEFAULT_RUN_WHEN)
        window_mode = str(saved_entry.get("window_mode") or hsched.DEFAULT_WINDOW_MODE)
        use_visible_window = run_when == "background" and window_mode in hsched.VISIBLE_WINDOW_MODES

        run_args = ["schedule", "run", sid, "--force"]
        if not use_visible_window:
            run_args.append("--in-window")
        argv = _harness_argv(run_args)
        self.sched_log_view.clear()
        self._sched_append_log_text(f"$ harness schedule run {sid}\n")
        if use_visible_window:
            window_label = {"open": "OpenCode UI", "terminal": "terminal", "minimized": "minimized terminal"}[window_mode]
            self._sched_append_log_text(
                f"Opening {window_label} for '{sid}'...\n"
                "Click 'Stop Run' anytime to cancel.\n\n"
            )
        self.sched_last_run_label.setText(f"Status: running ({sid})...")
        proc = QProcess(self)
        proc.setProcessEnvironment(_child_qprocess_env({} if use_visible_window else {"NO_COLOR": "1"}))
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(
            lambda p=proc: self._sched_append_log_text(
                hsched.redact_output(bytes(p.readAllStandardOutput()).decode("utf-8", errors="replace"))
            )
        )

        def _on_error(err) -> None:
            if err == QProcess.FailedToStart:
                self._sched_append_log_text(f"\nERROR: Failed to start process: {proc.errorString()}\n")
                self._sched_running_id = ""
                self._update_sched_dirty_ui()

        def _on_finished(code: int, _status) -> None:
            self._sched_running_id = ""
            if use_visible_window and code == 0 and hsched.is_schedule_running(sid):
                self._sched_append_log_text(
                    "Agent window launched. Watch progress in the terminal window or click 'Stop Run' to cancel.\n"
                )
                self.status.showMessage(f"Schedule '{sid}' is running in its agent window.", 5000)
                if not self._sched_poll_timer.isActive():
                    self._sched_poll_timer.start()
                self._reload_schedules(preserve_dirty=True, reload_log=True)
                return
            self._sched_append_log_text(f"\n[finished with exit code {code}]\n")
            self.status.showMessage(f"Schedule '{sid}' finished (exit {code}).", 5000)
            self._reload_schedules(preserve_dirty=True, reload_log=False)
            if self._sched_editing_id == sid:
                self.sched_last_run_label.setText(
                    self._sched_format_last_run_label(self._sched_state.get(sid) or {})
                )

        proc.errorOccurred.connect(_on_error)
        proc.finished.connect(_on_finished)
        self.sched_proc = proc
        self._sched_running_id = sid
        self._update_sched_dirty_ui()
        proc.start(argv[0], argv[1:])
        if not self._sched_poll_timer.isActive():
            self._sched_poll_timer.start()
        self.status.showMessage(
            f"Opening agent window for '{sid}'..." if use_visible_window else f"Running scheduled task '{sid}'..."
        )

    def _sched_finish_clicked(self) -> None:
        try:
            hsched.request_cycle_finish(self._sched_editing_id)
        except (OSError, ValueError) as exc:
            self.status.showMessage(str(exc), 5000)
        else:
            self.status.showMessage("Finishing this cycle, then opening the status report in chat.", 8000)
        self._sched_poll_active()

    def _sched_stop_clicked(self) -> None:
        sid = self._sched_editing_id
        if not sid:
            return
        if not self._sched_is_active(sid):
            self.status.showMessage(f"Schedule '{sid}' is not running.", 3000)
            self._update_sched_dirty_ui()
            return
        reply = QMessageBox.question(
            self,
            "Stop Running Schedule",
            f"Cancel the active run of '{sid}' now?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if reply != QMessageBox.Yes:
            return

        ok, msg = hsched.stop_scheduled_task(sid)
        if (
            self.sched_proc is not None
            and self.sched_proc.state() != QProcess.NotRunning
            and self._sched_running_id == sid
        ):
            self.sched_proc.terminate()
            if not self.sched_proc.waitForFinished(1500):
                self.sched_proc.kill()
                self.sched_proc.waitForFinished(1000)
            self._sched_running_id = ""
            if not ok:
                ok = True
                msg = f"Stopped running schedule '{sid}'."

        self._sched_append_log_text(f"\n[{msg}]\n")
        self.status.showMessage(msg, 5000)
        self._reload_schedules(preserve_dirty=True, reload_log=True)

    def _sched_poll_active(self) -> None:
        proc_running = self.sched_proc is not None and self.sched_proc.state() != QProcess.NotRunning
        self._read_sched_run_state()
        if not self._tracker_timer.isActive():
            self._sched_refresh_tracker()
        any_active = False
        for row, entry in enumerate(self._sched_entries):
            sid = entry["id"]
            active = self._sched_is_active(sid)
            if active:
                any_active = True
            item = self.sched_table.item(row, 1)
            if item is not None:
                if active:
                    current = self._sched_state.get(sid) or {}
                    cycle = current.get("cycle")
                    label = f"Running (cycle #{cycle})..." if cycle else "Running..."
                    item.setText("Finishing…" if current.get("finish_requested") else label)
                elif not entry.get("approved", True):
                    item.setText("Pending approval")
                elif entry.get("enabled"):
                    item.setText("On" if hsched.is_scheduler_enabled() else "Paused")
                else:
                    item.setText("Off")
            st = self._sched_state.get(sid) or {}
            last_item = self.sched_table.item(row, 3)
            if last_item is not None:
                last_status = self._sched_status_text(st)
                last_ts = str(st.get("last_finished_at") or st.get("last_started_at") or "")
                last_item.setText(f"{last_status} ({last_ts[:16].replace('T', ' ')})" if last_ts else last_status)

        if self._sched_editing_id:
            self.sched_last_run_label.setText(
                self._sched_format_last_run_label(self._sched_state.get(self._sched_editing_id) or {})
            )
            if not (proc_running and self._sched_running_id == self._sched_editing_id):
                self._sched_reload_log()
        self._update_sched_dirty_ui()
        if not any_active and not proc_running:
            self._sched_poll_timer.stop()

    # ----- Tab 6: Settings -----

    def _build_settings_tab(self) -> QWidget:
        self.settings_tabs = QTabWidget()
        self.settings_tabs.addTab(self._build_general_settings_subtab(), "General")
        self.settings_tabs.addTab(self._build_llama_settings_subtab(), "Advanced llama.cpp")
        self.settings_tabs.addTab(self._build_plugins_subtab(), "Plugins")
        return self.settings_tabs

    def _build_plugins_subtab(self) -> QWidget:
        self._plugin_thread = None
        self._visible_plugins = []
        page = QWidget()
        layout = QVBoxLayout(page)
        header = QHBoxLayout()
        title = QLabel("Plugins")
        title.setObjectName("strongLabel")
        header.addWidget(title, 1)
        self.plugin_external = QPushButton("Install from GitHub…")
        self.plugin_external.clicked.connect(self._install_plugin_source)
        header.addWidget(self.plugin_external)
        self.plugin_refresh = QPushButton("Refresh")
        self.plugin_refresh.clicked.connect(self._on_plugins_changed)
        header.addWidget(self.plugin_refresh)
        layout.addLayout(header)

        filters = QHBoxLayout()
        self.plugin_search = QLineEdit()
        self.plugin_search.setPlaceholderText("Search plugins…")
        self.plugin_search.textChanged.connect(self._filter_plugins)
        filters.addWidget(self.plugin_search, 1)
        self.plugin_filter = QComboBox()
        self.plugin_filter.addItems(["All", "Installed", "Available", "Enabled", "Disabled"])
        self.plugin_filter.currentIndexChanged.connect(self._filter_plugins)
        filters.addWidget(self.plugin_filter)
        layout.addLayout(filters)

        split = QSplitter(Qt.Horizontal)
        self.plugin_table = QTableWidget(0, 4)
        self.plugin_table.setHorizontalHeaderLabels(["Plugin", "Status", "Version", "MCP"])
        self.plugin_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.plugin_table.setSelectionMode(QTableWidget.SingleSelection)
        self.plugin_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.plugin_table.verticalHeader().hide()
        columns = self.plugin_table.horizontalHeader()
        columns.setSectionResizeMode(QHeaderView.ResizeToContents)
        columns.setSectionResizeMode(0, QHeaderView.Stretch)
        self.plugin_table.itemSelectionChanged.connect(self._show_plugin_details)
        split.addWidget(self.plugin_table)

        box = QGroupBox("Plugin details")
        details = QVBoxLayout(box)
        heading = QHBoxLayout()
        self.plugin_name = QLabel()
        self.plugin_name.setTextFormat(Qt.PlainText)
        self.plugin_name.setWordWrap(True)
        self.plugin_name.setObjectName("strongLabel")
        heading.addWidget(self.plugin_name, 1)
        self.plugin_badge = QLabel()
        self.plugin_badge.setObjectName("banner")
        heading.addWidget(self.plugin_badge)
        details.addLayout(heading)
        self.plugin_details = QPlainTextEdit()
        self.plugin_details.setReadOnly(True)
        details.addWidget(self.plugin_details)
        actions = QGridLayout()
        self.plugin_actions = {}
        for op, label, row, col in (
            ("install", "Install", 0, 0), ("toggle", "Enable", 0, 0),
            ("update", "Update", 0, 1), ("doctor", "Check MCP", 1, 0),
            ("uninstall", "Uninstall", 1, 1), ("configure", "Configure…", 2, 0),
        ):
            button = QPushButton(label)
            if op in ("install", "uninstall"):
                button.setObjectName("primary" if op == "install" else "danger")
            button.clicked.connect(lambda checked=False, action=op: self._plugin_action(action))
            actions.addWidget(button, row, col)
            self.plugin_actions[op] = button
        details.addLayout(actions)
        split.addWidget(box)
        split.setSizes([460, 500])
        layout.addWidget(split, 3)

        log_row = QHBoxLayout()
        log_row.addWidget(QLabel("Live Installation Log"))
        self.plugin_progress = QProgressBar()
        self.plugin_progress.hide()
        log_row.addWidget(self.plugin_progress, 1)
        self.plugin_cancel = QPushButton("Cancel")
        self.plugin_cancel.clicked.connect(self._cancel_plugin)
        self.plugin_cancel.hide()
        log_row.addWidget(self.plugin_cancel)
        clear = QPushButton("Clear")
        log_row.addWidget(clear)
        layout.addLayout(log_row)
        self.plugin_log = QPlainTextEdit()
        self.plugin_log.setReadOnly(True)
        self.plugin_log.setMaximumBlockCount(3000)
        self.plugin_log.setStyleSheet("font-family: monospace; font-size: 12px;")
        clear.clicked.connect(self.plugin_log.clear)
        layout.addWidget(self.plugin_log, 1)
        self._refresh_plugins()
        return page

    def _refresh_plugins(self) -> None:
        try:
            self._plugins = hp.list_plugins()
        except (OSError, hp.PluginError) as exc:
            self._plugins = []
            self.plugin_log.appendPlainText(f"Could not load plugins: {exc}")
        self._filter_plugins()

    def _selected_plugin(self) -> Optional[dict]:
        rows = self.plugin_table.selectionModel().selectedRows()
        return self._visible_plugins[rows[0].row()] if rows else None

    def _filter_plugins(self) -> None:
        selected = self._selected_plugin()
        query = self.plugin_search.text().strip().casefold()
        status = self.plugin_filter.currentText()
        visible = []
        for plugin in self._plugins:
            if query not in " ".join(plugin[k] for k in ("id", "name", "description")).casefold():
                continue
            states = ("Available",)
            if plugin["installed"]:
                states = ("Installed", "Enabled" if plugin["enabled"] else "Disabled")
            if status == "All" or status in states:
                visible.append(plugin)

        table = self.plugin_table
        table.blockSignals(True)
        self._visible_plugins = visible
        table.setRowCount(len(visible))
        colors = {"Enabled": "#46b982", "Ready": "#46b982", "Available": "#649ce8",
                  "Disabled": "#9099ac", "Unchecked": "#9099ac", "Missing dependency": "#dd983e",
                  "Error": "#ed6868", "Failed": "#ed6868"}
        current = 0
        for row, plugin in enumerate(visible):
            if selected and plugin["id"] == selected["id"]:
                current = row
            for col, key in enumerate(("name", "status", "version", "mcp_status")):
                value = plugin[key] or "—"
                item = QTableWidgetItem(value)
                item.setToolTip(plugin["id"] if col == 0 else value)
                if col in (1, 3) and value in colors:
                    item.setForeground(QColor(colors[value]))
                table.setItem(row, col, item)
        if visible:
            table.selectRow(current)
        table.blockSignals(False)
        self._show_plugin_details()

    def _show_plugin_details(self) -> None:
        plugin = self._selected_plugin()
        self.plugin_badge.setVisible(bool(plugin))
        for op, button in self.plugin_actions.items():
            button.setVisible(bool(plugin) and plugin["installed"] == (op != "install"))
            button.setEnabled(self._plugin_thread is None)
        if plugin and not (plugin.get("settings") or plugin.get("secrets") or plugin.get("runtime_installer")):
            self.plugin_actions["configure"].hide()
        if not plugin:
            self.plugin_name.setText("No plugins to display")
            self.plugin_details.clear()
            return
        self.plugin_name.setText(plugin["name"])
        curated = plugin["curated"] and plugin["source"].get("type") == "catalog"
        self.plugin_badge.setText("Curated" if curated else "Custom")
        self.plugin_actions["toggle"].setText("Disable" if plugin["enabled"] else "Enable")
        lines = [plugin["description"], "", f"Source: {_plugin_source_text(plugin)}", _plugin_contents(plugin)]
        if plugin["error"]:
            lines.append(f"Error: {plugin['error']}")
        if not plugin["mcp"]:
            lines.append("MCP: —")
        for server in plugin["mcp"]:
            lines.append(f"MCP: {server['server_key']} ({server['status']})")
            lines.append("Discovered tools: " + (", ".join(server["discovered_tools"]) or "—"))
            if server["error"]:
                lines.append(server["error"])
        self.plugin_details.setPlainText("\n".join(lines))

    def _install_plugin_source(self) -> None:
        dialog = PluginSourceDialog(self)
        if dialog.exec() == QDialog.Accepted:
            self._start_plugin_operation("install", dialog.source, dialog.local)
        dialog.deleteLater()

    def _plugin_action(self, op: str) -> None:
        plugin = self._selected_plugin()
        if not plugin or self._plugin_thread is not None:
            return
        pid = plugin["id"]
        if op in ("install", "update", "doctor"):
            self._start_plugin_operation(op, pid)
            return
        if op == "configure":
            dialog = PluginSettingsDialog(self, plugin)
            dialog.exec()
            changed = dialog.changed
            dialog.deleteLater()
            if changed:
                self.plugin_log.appendPlainText(f"Configuration updated: {pid}")
                self._on_plugins_changed()
            return
        if op == "toggle":
            op = "disable" if plugin["enabled"] else "enable"
        if op == "uninstall":
            prompt = QMessageBox(QMessageBox.Question, "Uninstall Plugin", "", QMessageBox.Yes | QMessageBox.No, self)
            prompt.setTextFormat(Qt.PlainText)
            prompt.setText(f"Uninstall {plugin['name']} ({pid})? This removes the following:\n\n{_plugin_contents(plugin)}")
            prompt.setDefaultButton(QMessageBox.No)
            if prompt.exec() != QMessageBox.Yes:
                return
        try:
            result = {"enable": hp.enable, "disable": hp.disable, "uninstall": hp.uninstall}[op](pid)
        except (hp.PluginError, OSError) as exc:
            self.plugin_log.appendPlainText(f"{op.title()} failed: {exc}")
            return
        self.plugin_log.appendPlainText(f"{op.title()} complete: {pid}")
        if result.get("backup_dir"):
            self.plugin_log.appendPlainText(f"Modified files backed up to {result['backup_dir']}")
        self._on_plugins_changed()

    def _start_plugin_operation(self, op: str, source: str, local: bool = False) -> None:
        if self._plugin_thread is not None:
            return
        worker = _PluginOperationThread(op, source, local)
        self._plugin_thread = worker
        self.plugin_refresh.setEnabled(False)
        self.plugin_external.setEnabled(False)
        self._show_plugin_details()
        self.plugin_log.appendPlainText(f"{op.title()}: {source}")
        self.plugin_progress.setRange(0, 0 if op == "doctor" else 100)
        self.plugin_progress.setFormat("%p%")
        self.plugin_progress.setValue(0)
        self.plugin_progress.show()
        self.plugin_cancel.setEnabled(op != "doctor")
        self.plugin_cancel.setVisible(op != "doctor")
        worker.progress.connect(self._plugin_progress_changed)
        worker.log_line.connect(self.plugin_log.appendPlainText)
        worker.finished_result.connect(self._plugin_result)
        worker.finished.connect(self._plugin_finished)
        worker.start()

    def _plugin_progress_changed(self, percent: int, message: str) -> None:
        self.plugin_progress.setValue(percent)
        if self.plugin_progress.format() != message + " — %p%":
            self.plugin_log.appendPlainText(message)
            self.plugin_progress.setFormat(message + " — %p%")

    def _cancel_plugin(self) -> None:
        if self._plugin_thread is not None:
            self._plugin_thread.cancel()
            self.plugin_cancel.setEnabled(False)
            self.plugin_log.appendPlainText("Cancellation requested…")

    def _plugin_result(self, ok: bool, message: str, result: dict) -> None:
        self.plugin_log.appendPlainText(message)
        if not ok:
            self.status.showMessage(message, 6000)

    def _plugin_finished(self) -> None:
        self._plugin_thread.deleteLater()
        self._plugin_thread = None
        self.plugin_refresh.setEnabled(True)
        self.plugin_external.setEnabled(True)
        self.plugin_progress.hide()
        self.plugin_cancel.hide()
        self._on_plugins_changed()

    def _on_plugins_changed(self) -> None:
        launch_id = self.launch_stack.currentData() or hc.DEFAULT_STACK
        default_id = self.set_stack.currentData() or hc.DEFAULT_STACK
        pending_agent = self.cs_add_combo.currentData()
        self._reload_agents(preserve_edits=True)
        self._cs_refresh_add_combo()
        self._populate_stack_combos(launch_id, default_id)
        index = self.cs_add_combo.findData(pending_agent)
        if index >= 0:
            self.cs_add_combo.setCurrentIndex(index)
        self._refresh_plugins()
        self._refresh_models_pool_combo()
        self._refresh_launch_plugin_models()

    def _build_general_settings_subtab(self) -> QWidget:
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setSpacing(10)

        box = QGroupBox("Harness Preferences (~/.config/opencode/cloud-coder.env)")
        form = QFormLayout(box)
        form.setLabelAlignment(Qt.AlignRight)

        self.set_interface = QComboBox()
        self.set_interface.addItem("Desktop App (windowed, default)", "frontend")
        self.set_interface.addItem("Terminal Menu (text)", "cli")
        self.set_interface.setToolTip(
            "Choose which interface opens when you launch Harness: the text-based Terminal Menu or this windowed Desktop App."
        )
        form.addRow("Interface Mode:", self.set_interface)

        self.set_theme = QComboBox()
        self.set_theme.addItem("Harness (Midnight Alpine)", "harness")
        self.set_theme.addItem("Industrial (Classic)", "industrial")
        self.set_theme.setToolTip("Select the Desktop App visual theme. Changes preview live; click Save Settings to persist.")
        self.set_theme.currentIndexChanged.connect(self._on_theme_changed)
        form.addRow("Theme:", self.set_theme)

        self.set_stack = QComboBox()
        for sid in ("solo", "dual", "team"):
            self.set_stack.addItem(hc.AGENT_STACKS[sid]["label"], sid)
        self.set_stack.setToolTip("Default AI agent team pre-selected when launching Harness.")
        form.addRow("Default Agent Stack:", self.set_stack)

        self.set_local_model = QComboBox()
        self.set_local_model.setToolTip("Default local AI model used in Local and Hybrid API modes.")
        form.addRow("Default Local Model:", self.set_local_model)

        self.set_compute = QComboBox()
        for label, mode in COMPUTE_MODES:
            self.set_compute.addItem(label, mode)
        self.set_compute.setToolTip(
            "Hardware preference for local models (GPU, CPU, or both). Auto (Optimal) is recommended."
        )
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

        update_row = QHBoxLayout()
        self.set_update_source = QLineEdit()
        origin = hc._run_git(WORKSPACE, "remote", "get-url", "origin")
        self.set_update_source.setPlaceholderText(origin.stdout.strip() or "git origin")
        self.set_update_source.setToolTip("Point to a local Harness Git folder to update offline without GitHub.")
        browse_update = QPushButton("Browse…")
        browse_update.clicked.connect(lambda: self._browse_dir_into(self.set_update_source))
        update_row.addWidget(self.set_update_source, 1)
        update_row.addWidget(browse_update)
        form.addRow("Update Source (local folder, optional):", update_row)
        self.set_update_working_tree = QCheckBox("Sync uncommitted working-tree edits from local source")
        self.set_update_working_tree.setChecked(True)
        form.addRow("Local Updates:", self.set_update_working_tree)

        self.set_auto_update = QCheckBox(
            "Check for updates on startup (once every 24 hours; no personal data sent)"
        )
        self.set_auto_update.setToolTip(
            "Checks for newer Harness versions at most once every 24 hours with no personal data sent. "
            "Set HARNESS_NO_UPDATE_CHECK=1 in your environment to disable it globally."
        )
        form.addRow("Startup Updates:", self.set_auto_update)

        self.set_show_splash = QCheckBox("Show launch splash art on startup")
        self.set_show_splash.setToolTip(
            "Uncheck to skip the startup splash screen and open straight into Harness (applies to both CLI and Desktop App)."
        )
        form.addRow("Launch Splash:", self.set_show_splash)

        layout.addWidget(box)

        api_box = QGroupBox("Saved API Profiles (private in ~/.config/opencode/api-profiles.json)")
        api_layout = QVBoxLayout(api_box)
        self.api_summary_label = QLabel("")
        self.api_summary_label.setWordWrap(True)
        self.api_summary_label.setObjectName("muted")
        self.api_summary_label.setStyleSheet("font-family: monospace;")
        btn_api_mgr = QPushButton("Manage / Add API Profiles...")
        btn_api_mgr.clicked.connect(self._open_api_profile_manager)
        api_layout.addWidget(self.api_summary_label)
        api_layout.addWidget(btn_api_mgr, 0, Qt.AlignLeft)
        layout.addWidget(api_box)

        btn_row = QHBoxLayout()
        btn_save = QPushButton("Save Settings")
        btn_save.setObjectName("primary")
        btn_save.clicked.connect(self._save_settings)
        btn_cli = QPushButton("Switch to Terminal Menu && Exit")
        btn_cli.setToolTip("Close this Desktop App and switch back to the text-based Terminal Menu.")
        btn_cli.clicked.connect(self._switch_to_cli)
        btn_update_local = QPushButton("Update Local")
        btn_update_local.setToolTip(
            "Pull updates from your local dev Harness repo (auto-detected if Update Source is blank)."
        )
        btn_update_local.clicked.connect(self._update_local_gui)
        btn_update = QPushButton("Update Harness")
        btn_update.setToolTip(
            "Update from GitHub origin, or restore the GitHub version if a local update breaks."
        )
        btn_update.clicked.connect(self._update_github_gui)
        btn_wipe = QPushButton("Wipe Session Traces")
        btn_wipe.setObjectName("danger")
        btn_wipe.clicked.connect(self._wipe_traces_gui)
        btn_factory = QPushButton("Factory Reset...")
        btn_factory.setObjectName("danger")
        btn_factory.setToolTip(
            "Reset Harness settings, agents, skills, custom stacks, API profiles, and schedules back to stock defaults. "
            "Downloaded local models and your project folders are NOT deleted."
        )
        btn_factory.clicked.connect(self._factory_reset_gui)
        btn_row.addWidget(btn_save)
        btn_row.addWidget(btn_cli)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_update_local)
        btn_row.addWidget(btn_update)
        btn_row.addWidget(btn_wipe)
        btn_row.addWidget(btn_factory)
        layout.addLayout(btn_row)
        layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(content)
        return scroll

    def _build_llama_settings_subtab(self) -> QWidget:
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setSpacing(10)

        model_row = QHBoxLayout()
        model_row.addWidget(QLabel("Model:"))
        self.llama_model = QComboBox()
        self.llama_model.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.llama_model.currentIndexChanged.connect(self._load_llama_override_fields)
        model_row.addWidget(self.llama_model, 1)
        layout.addLayout(model_row)

        self.llama_auto_note = QLabel("")
        self.llama_auto_note.setWordWrap(True)
        self.llama_auto_note.setObjectName("banner")
        layout.addWidget(self.llama_auto_note)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)

        form_box = QGroupBox("Per-Model llama-server Settings")
        box_layout = QVBoxLayout(form_box)
        box_layout.setSpacing(10)

        cols = QHBoxLayout()
        cols.setSpacing(18)

        left_form = QFormLayout()
        left_form.setLabelAlignment(Qt.AlignRight)

        self.llama_ctx = QSpinBox()
        self.llama_ctx.setRange(0, 262144)
        self.llama_ctx.setSingleStep(1024)
        self.llama_ctx.setSpecialValueText("Auto")
        self.llama_ctx.setToolTip(
            "How much text the model can keep in memory at once (in tokens); higher uses more RAM/VRAM — leave at Auto for the safest fit."
        )
        left_form.addRow("Context Size:", self.llama_ctx)

        self.llama_ngl = QSpinBox()
        self.llama_ngl.setRange(-1, 999)
        self.llama_ngl.setSpecialValueText("Auto (--fit)")
        self.llama_ngl.setToolTip(
            "How many model layers to load onto your graphics card for speed (0 = CPU only); leave at Auto (--fit) for the best automatic balance."
        )
        left_form.addRow("GPU Layers:", self.llama_ngl)

        self.llama_threads = QSpinBox()
        self.llama_threads.setRange(0, 256)
        self.llama_threads.setSpecialValueText("Auto")
        self.llama_threads.setToolTip(
            "Number of CPU threads used for text generation; leave at Auto to match your processor automatically."
        )
        left_form.addRow("CPU Threads:", self.llama_threads)

        self.llama_batch = QSpinBox()
        self.llama_batch.setRange(0, 8192)
        self.llama_batch.setSingleStep(64)
        self.llama_batch.setSpecialValueText("Auto")
        self.llama_batch.setToolTip(
            "How many prompt tokens are processed together at once; leave at Auto unless you are tuning speed vs. memory."
        )
        left_form.addRow("Batch Size:", self.llama_batch)

        self.llama_ubatch = QSpinBox()
        self.llama_ubatch.setRange(0, 4096)
        self.llama_ubatch.setSingleStep(64)
        self.llama_ubatch.setSpecialValueText("Auto")
        self.llama_ubatch.setToolTip(
            "Smaller internal chunk size inside each batch to control peak memory use; leave at Auto for the safest results."
        )
        left_form.addRow("Micro-Batch (ubatch):", self.llama_ubatch)

        self.llama_flash_attn = QComboBox()
        self.llama_flash_attn.addItem("Auto", "")
        self.llama_flash_attn.addItem("on", "on")
        self.llama_flash_attn.addItem("off", "off")
        self.llama_flash_attn.setToolTip(
            "Speeds up long conversations and reduces memory use on supported GPUs; leave at Auto to enable only when safe."
        )
        left_form.addRow("Flash Attention:", self.llama_flash_attn)

        right_form = QFormLayout()
        right_form.setLabelAlignment(Qt.AlignRight)

        self.llama_cache_k = QComboBox()
        for label, val in (("Auto", ""), ("f16", "f16"), ("q8_0", "q8_0"), ("q4_0", "q4_0")):
            self.llama_cache_k.addItem(label, val)
        self.llama_cache_k.setToolTip(
            "Compresses the model's short-term memory (keys) to save VRAM at larger context sizes; leave at Auto for best quality."
        )
        right_form.addRow("KV Cache K:", self.llama_cache_k)

        self.llama_cache_v = QComboBox()
        for label, val in (("Auto", ""), ("f16", "f16"), ("q8_0", "q8_0"), ("q4_0", "q4_0")):
            self.llama_cache_v.addItem(label, val)
        self.llama_cache_v.setToolTip(
            "Compresses the model's short-term memory (values) to save VRAM at larger context sizes; leave at Auto for best quality."
        )
        right_form.addRow("KV Cache V:", self.llama_cache_v)

        self.llama_temp = QDoubleSpinBox()
        self.llama_temp.setDecimals(2)
        self.llama_temp.setRange(-0.01, 2.0)
        self.llama_temp.setSingleStep(0.05)
        self.llama_temp.setSpecialValueText("Auto")
        self.llama_temp.setToolTip(
            "Controls how creative vs. predictable replies are (lower = focused, higher = varied); leave at Auto to use each agent's setting."
        )
        right_form.addRow("Temperature:", self.llama_temp)

        self.llama_top_p = QDoubleSpinBox()
        self.llama_top_p.setDecimals(2)
        self.llama_top_p.setRange(0.0, 1.0)
        self.llama_top_p.setSingleStep(0.05)
        self.llama_top_p.setSpecialValueText("Auto")
        self.llama_top_p.setToolTip(
            "Limits word choices to the most likely options (nucleus sampling); leave at Auto for balanced, natural output."
        )
        right_form.addRow("Top-P:", self.llama_top_p)

        self.llama_min_p = QDoubleSpinBox()
        self.llama_min_p.setDecimals(2)
        self.llama_min_p.setRange(-0.01, 1.0)
        self.llama_min_p.setSingleStep(0.01)
        self.llama_min_p.setSpecialValueText("Auto")
        self.llama_min_p.setToolTip(
            "Filters out very unlikely words relative to the top choice to reduce off-topic output; leave at Auto for the model's default."
        )
        right_form.addRow("Min-P:", self.llama_min_p)

        cols.addLayout(left_form, 1)
        cols.addLayout(right_form, 1)
        box_layout.addLayout(cols)

        extra_form = QFormLayout()
        extra_form.setLabelAlignment(Qt.AlignRight)
        self.llama_extra_args = QLineEdit()
        self.llama_extra_args.setPlaceholderText("--reasoning-budget 0 --repeat-penalty 1.1")
        self.llama_extra_args.setToolTip(
            "Optional raw command-line flags passed directly to llama-server for power users; leave blank unless you need a specific flag."
        )
        extra_form.addRow("Extra llama-server Flags:", self.llama_extra_args)
        box_layout.addLayout(extra_form)

        self._llama_form_widgets = (
            self.llama_ctx,
            self.llama_ngl,
            self.llama_threads,
            self.llama_batch,
            self.llama_ubatch,
            self.llama_flash_attn,
            self.llama_cache_k,
            self.llama_cache_v,
            self.llama_temp,
            self.llama_top_p,
            self.llama_min_p,
            self.llama_extra_args,
        )

        scroll.setWidget(form_box)
        layout.addWidget(scroll, 1)

        btn_row = QHBoxLayout()
        self.btn_llama_save = QPushButton("Save Model Overrides")
        self.btn_llama_save.setObjectName("primary")
        self.btn_llama_save.clicked.connect(self._save_llama_overrides)
        self.btn_llama_reset = QPushButton("Reset Model to Auto")
        self.btn_llama_reset.setObjectName("danger")
        self.btn_llama_reset.clicked.connect(self._reset_llama_overrides)
        btn_row.addWidget(self.btn_llama_save)
        btn_row.addWidget(self.btn_llama_reset)
        btn_row.addStretch(1)
        layout.addLayout(btn_row)
        return root

    def _reload_llama_models(self, select_id: Optional[str] = None) -> None:
        models_dir = hc.get_models_dir(self.cfg)
        self.llama_models = _local_api_models(models_dir)
        load_overrides = getattr(hc, "load_llama_overrides", None)
        overrides = load_overrides() if callable(load_overrides) else {}
        if not isinstance(overrides, dict):
            overrides = {}
        selected = (
            select_id
            if select_id is not None
            else (self.llama_model.currentData() or self.cfg.get("LOCAL_MODEL_ID", ""))
        )

        self.llama_model.blockSignals(True)
        self.llama_model.clear()
        if not self.llama_models:
            self.llama_model.addItem("(no local models installed)", "")
        else:
            for mid, model in self.llama_models.items():
                badge = " [Custom]" if overrides.get(mid) else ""
                self.llama_model.addItem(
                    f"{model['label']} — {mid} ({model['size_gib']:.2f} GiB){badge}", mid
                )
            idx = self.llama_model.findData(selected)
            self.llama_model.setCurrentIndex(idx if idx >= 0 else 0)
        self.llama_model.blockSignals(False)
        self._load_llama_override_fields()

    def _reset_llama_form_to_auto(self) -> None:
        self.llama_ctx.setValue(0)
        self.llama_ngl.setValue(-1)
        self.llama_threads.setValue(0)
        self.llama_batch.setValue(0)
        self.llama_ubatch.setValue(0)
        self.llama_flash_attn.setCurrentIndex(0)
        self.llama_cache_k.setCurrentIndex(0)
        self.llama_cache_v.setCurrentIndex(0)
        self.llama_temp.setValue(-0.01)
        self.llama_top_p.setValue(0.0)
        self.llama_min_p.setValue(-0.01)
        self.llama_extra_args.setText("")

    def _load_llama_override_fields(self) -> None:
        model_id = self.llama_model.currentData() or ""
        model = self.llama_models.get(model_id)
        has_model = bool(model)
        self.btn_llama_save.setEnabled(has_model)
        self.btn_llama_reset.setEnabled(has_model)
        for widget in self._llama_form_widgets:
            widget.setEnabled(has_model)

        self._reset_llama_form_to_auto()
        if not has_model:
            self.llama_auto_note.setText(
                "No local models installed. Download a GGUF model in Models & Diagnostics, then refresh."
            )
            return

        auto_parts: list[str] = []
        try:
            mode = hc.get_compute_mode(self.cfg)
            hw_prof = self.hw_profile or hw.load_hardware_profile()
            if hw_prof is None:
                hw_prof = hw.detect_hardware()
                self.hw_profile = hw_prof
            memory = self._live_memory(hw_prof)
            path = _model_gguf(model, hc.get_models_dir(self.cfg))
            fit = hc.evaluate_server_model(model, hw_prof, mode, 1, path, memory)
            _, ctx = hc.resolve_server_slots(model, 1, fit)
            strategy = {
                "GPU": "GPU offload (--fit on)",
                "Combined": "Hybrid GPU+RAM (--fit on)",
                "CPU": "CPU only (-ngl 0)",
            }.get(fit.get("mode"), "Auto (--fit on)")
            auto_parts.append(f"Auto optimal for {model_id}: {strategy} · {ctx} ctx")
            if memory.get("vram_total_gib"):
                auto_parts.append(f"{memory['vram_free_gib']:.1f} GiB VRAM free")
            auto_parts.append(f"{memory['ram_avail_gib']:.1f} GiB RAM available")
        except Exception:
            auto_parts.append(f"Auto optimal defaults active for {model_id}")
        self.llama_auto_note.setText(
            " · ".join(auto_parts)
            + "\nLeave any field at Auto / blank for Harness's safest default. Hover over any field to see what it does."
        )

        get_override = getattr(hc, "get_model_llama_override", None)
        ov = get_override(model_id) if callable(get_override) else {}
        if not isinstance(ov, dict):
            return

        def _set_int(spin: QSpinBox, key: str, default: int) -> None:
            val = ov.get(key)
            if val is None or val == "auto":
                spin.setValue(default)
                return
            try:
                spin.setValue(int(val))
            except (TypeError, ValueError):
                spin.setValue(default)

        def _set_float(spin: QDoubleSpinBox, key: str, default: float) -> None:
            val = ov.get(key)
            if val is None or val == "auto":
                spin.setValue(default)
                return
            try:
                spin.setValue(float(val))
            except (TypeError, ValueError):
                spin.setValue(default)

        _set_int(self.llama_ctx, "ctx_size", 0)
        _set_int(self.llama_ngl, "n_gpu_layers", -1)
        _set_int(self.llama_threads, "threads", 0)
        _set_int(self.llama_batch, "batch_size", 0)
        _set_int(self.llama_ubatch, "ubatch_size", 0)
        for key, combo in (
            ("flash_attn", self.llama_flash_attn),
            ("cache_type_k", self.llama_cache_k),
            ("cache_type_v", self.llama_cache_v),
        ):
            val = ov.get(key)
            val_str = "" if val in (None, "", "auto") else str(val)
            idx = combo.findData(val_str)
            combo.setCurrentIndex(idx if idx >= 0 else 0)
        _set_float(self.llama_temp, "temp", -0.01)
        _set_float(self.llama_top_p, "top_p", 0.0)
        _set_float(self.llama_min_p, "min_p", -0.01)
        self.llama_extra_args.setText(str(ov.get("extra_args") or ""))
        self._llama_snapshot = self._current_llama_state()

    def _current_settings_state(self) -> dict:
        return {
            "interface": self.set_interface.currentData() or "frontend",
            "theme": self.set_theme.currentData() or "harness",
            "stack": self.set_stack.currentData() or hc.DEFAULT_STACK,
            "local_model": self.set_local_model.currentData() or "",
            "compute": self.set_compute.currentData() or "auto",
            "projects_dir": self.set_projects_dir.text().strip(),
            "models_dir": self.set_models_dir.text().strip(),
            "auto_update": self.set_auto_update.isChecked(),
            "update_source": self.set_update_source.text().strip(),
            "update_working_tree": self.set_update_working_tree.isChecked(),
            "show_splash": self.set_show_splash.isChecked(),
        }

    def _current_llama_state(self) -> dict:
        return {
            "model_id": self.llama_model.currentData() or "",
            "ctx": self.llama_ctx.value(),
            "ngl": self.llama_ngl.value(),
            "threads": self.llama_threads.value(),
            "batch": self.llama_batch.value(),
            "ubatch": self.llama_ubatch.value(),
            "flash_attn": self.llama_flash_attn.currentData() or "",
            "cache_k": self.llama_cache_k.currentData() or "",
            "cache_v": self.llama_cache_v.currentData() or "",
            "temp": round(self.llama_temp.value(), 2),
            "top_p": round(self.llama_top_p.value(), 2),
            "min_p": round(self.llama_min_p.value(), 2),
            "extra": self.llama_extra_args.text().strip(),
        }

    def _settings_tab_dirty(self) -> bool:
        if self._settings_snapshot is None:
            return False
        return self._current_settings_state() != self._settings_snapshot

    def _llama_dirty(self) -> bool:
        if self._llama_snapshot is None or not (self.llama_model.currentData() or ""):
            return False
        return self._current_llama_state() != self._llama_snapshot

    def _confirm_discard_general_settings(self) -> bool:
        if not self._settings_tab_dirty():
            return True
        return (
            QMessageBox.question(self, "Unsaved Settings", "Discard unsaved General settings changes?")
            == QMessageBox.Yes
        )

    def _confirm_discard_llama(self) -> bool:
        if not self._llama_dirty():
            return True
        return (
            QMessageBox.question(
                self, "Unsaved Model Overrides", "Discard unsaved llama.cpp override changes?"
            )
            == QMessageBox.Yes
        )

    def _confirm_discard_all_unsaved(self) -> bool:
        return (
            self._confirm_discard_md()
            and self._confirm_discard_settings()
            and self._confirm_discard_cs()
            and self._confirm_discard_schedules()
            and self._confirm_discard_general_settings()
            and self._confirm_discard_llama()
        )

    def _on_main_tab_changed(self, new_idx: int) -> None:
        if self._guarding_tab or self._initial_load:
            self._last_tab_idx = new_idx
        if self.tabs.widget(new_idx) is self.schedules_tab:
            self._sched_refresh_option_combos()
            self._on_sched_mode_changed()
            self._sched_poll_active()
            if any(self._sched_is_active(e["id"]) for e in self._sched_entries) and not self._sched_poll_timer.isActive():
                self._sched_poll_timer.start()
            return
        prev = self._last_tab_idx
        prev_widget = self.tabs.widget(prev)
        ok = True
        if prev_widget is self.launch_tab:
            ok = self._confirm_discard_cs()
        elif prev_widget is self.agents_tab:
            ok = self._confirm_discard_md() and self._confirm_discard_settings()
        elif prev_widget is self.schedules_tab:
            ok = self._confirm_discard_schedules()
        elif prev_widget is self.settings_tab:
            ok = self._confirm_discard_general_settings() and self._confirm_discard_llama()
        if not ok:
            self._guarding_tab = True
            self.tabs.setCurrentIndex(prev)
            self._guarding_tab = False
            return
        self._last_tab_idx = new_idx
        if self.tabs.widget(new_idx) is self.schedules_tab:
            self._sched_refresh_option_combos()
            self._on_sched_mode_changed()
            self._sched_poll_active()
            if any(self._sched_is_active(e["id"]) for e in self._sched_entries) and not self._sched_poll_timer.isActive():
                self._sched_poll_timer.start()

    def _save_llama_overrides(self) -> None:
        model_id = self.llama_model.currentData() or ""
        if not model_id:
            return
        set_override = getattr(hc, "set_model_llama_override", None)
        if not callable(set_override):
            QMessageBox.warning(
                self, "Unavailable", "Per-model llama.cpp override helpers are not available in harness_cli."
            )
            return
        cfg: dict = {}
        if self.llama_ctx.value() > 0:
            cfg["ctx_size"] = self.llama_ctx.value()
        if self.llama_ngl.value() >= 0:
            cfg["n_gpu_layers"] = self.llama_ngl.value()
        if self.llama_threads.value() > 0:
            cfg["threads"] = self.llama_threads.value()
        if self.llama_batch.value() > 0:
            cfg["batch_size"] = self.llama_batch.value()
        if self.llama_ubatch.value() > 0:
            cfg["ubatch_size"] = self.llama_ubatch.value()
        if self.llama_flash_attn.currentData():
            cfg["flash_attn"] = self.llama_flash_attn.currentData()
        if self.llama_cache_k.currentData():
            cfg["cache_type_k"] = self.llama_cache_k.currentData()
        if self.llama_cache_v.currentData():
            cfg["cache_type_v"] = self.llama_cache_v.currentData()
        if self.llama_temp.value() >= 0.0:
            cfg["temp"] = round(self.llama_temp.value(), 2)
        if self.llama_top_p.value() > 0.0:
            cfg["top_p"] = round(self.llama_top_p.value(), 2)
        if self.llama_min_p.value() >= 0.0:
            cfg["min_p"] = round(self.llama_min_p.value(), 2)
        extra = self.llama_extra_args.text().strip()
        if extra:
            cfg["extra_args"] = extra
        try:
            set_override(model_id, cfg)
        except Exception as exc:
            QMessageBox.critical(self, "Save Failed", str(exc))
            return
        self._reload_llama_models(select_id=model_id)
        if cfg:
            self.status.showMessage(f"Saved llama.cpp overrides for {model_id}.", 4000)
        else:
            self.status.showMessage(f"Saved {model_id} with all Auto defaults.", 4000)

    def _reset_llama_overrides(self) -> None:
        model_id = self.llama_model.currentData() or ""
        if not model_id:
            return
        clear_override = getattr(hc, "clear_model_llama_override", None)
        if not callable(clear_override):
            QMessageBox.warning(
                self, "Unavailable", "Per-model llama.cpp override helpers are not available in harness_cli."
            )
            return
        try:
            clear_override(model_id)
        except Exception as exc:
            QMessageBox.critical(self, "Reset Failed", str(exc))
            return
        self._reload_llama_models(select_id=model_id)
        self.status.showMessage(f"Reset llama.cpp overrides for {model_id} to Auto.", 4000)

    def _browse_dir_into(self, field: QLineEdit) -> None:
        d = QFileDialog.getExistingDirectory(self, "Select Directory", field.text())
        if d:
            field.setText(d)

    def _on_theme_changed(self) -> None:
        apply_theme(self.set_theme.currentData() or "harness")

    def _open_api_profile_manager(self) -> None:
        dlg = ApiProfileManagerDialog(self)
        dlg.exec()
        dlg.deleteLater()
        self.reload_all()

    def _save_settings(self) -> None:
        # Write only fields edited here, so changes made elsewhere since the last reload survive.
        state = self._current_settings_state()
        before = self._settings_snapshot or {}
        env_keys = {
            "interface": "INTERFACE",
            "theme": "GUI_THEME",
            "stack": "AGENT_STACK",
            "local_model": "LOCAL_MODEL_ID",
            "compute": "COMPUTE_MODE",
            "projects_dir": "PROJECTS_DIR",
            "models_dir": "MODELS_DIR",
            "auto_update": "AUTO_UPDATE_CHECK",
            "update_source": "UPDATE_SOURCE",
            "update_working_tree": "UPDATE_LOCAL_WORKING_TREE",
            "show_splash": "SHOW_SPLASH",
        }
        updates = {}
        for field, key in env_keys.items():
            value = state[field]
            if field not in before or before[field] != value:
                updates[key] = ("true" if value else "false") if isinstance(value, bool) else str(value)
        try:
            cfg = hc.update_env_vars(updates) if updates else hc.load_env_vars()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Save Failed", str(exc))
            return
        self.cfg = cfg
        apply_theme(cfg.get("GUI_THEME", "harness"))
        self.reload_all()
        if not self.set_auto_update.isChecked():
            self._apply_update_status({"status": "disabled"})
        else:
            self._start_update_check()
        self.status.showMessage("Settings saved to ~/.config/opencode/cloud-coder.env", 4000)

    def _apply_update_status(self, result: dict) -> None:
        status = str(result.get("status", "") or "")
        if status == "up_to_date":
            self.update_badge.setText("● Up to date")
            self.update_badge.setStyleSheet("color: #3fb950; padding: 0 6px;")
            self.update_badge.show()
        elif status == "update_available":
            self.update_badge.setText("● Update available (Settings → Update Harness)")
            self.update_badge.setStyleSheet("color: #f85149; font-weight: bold; padding: 0 6px;")
            self.update_badge.show()
        elif status == "offline":
            self.update_badge.setText("● Offline")
            self.update_badge.setStyleSheet("color: #3fb950; padding: 0 6px;")
            self.update_badge.show()
        else:
            self.update_badge.setText("")
            self.update_badge.hide()

    def _clear_update_thread(self, thread: _UpdateCheckThread) -> None:
        if self._update_thread is thread:
            self._update_thread = None

    def _start_update_check(self, force: bool = False) -> None:
        checker = getattr(hc, "check_for_updates", None)
        if not callable(checker):
            self._apply_update_status({"status": "disabled"})
            return
        enabled_fn = getattr(hc, "is_update_check_enabled", None)
        if callable(enabled_fn) and not enabled_fn(self.cfg):
            self._apply_update_status({"status": "disabled"})
            return
        if self._update_thread is not None and self._update_thread.isRunning():
            return
        thread = _UpdateCheckThread(force=force, parent=self)
        thread.checked.connect(self._apply_update_status)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(lambda: self._clear_update_thread(thread))
        self._update_thread = thread
        thread.start()

    def closeEvent(self, event) -> None:
        if self._plugin_thread is not None:
            self.switch_to_cli_requested = False
            event.ignore()
            QMessageBox.warning(self, "Plugin operation in progress",
                                "Please wait for the plugin operation to finish before closing Harness.")
            return
        if self._confirm_discard_all_unsaved():
            if self.api_proc.state() != QProcess.NotRunning:
                self._stop_api()
                if not self.api_proc.waitForFinished(20000) and self.api_proc.state() != QProcess.NotRunning:
                    self.status.showMessage("Waiting for the API server to stop. Close again once stopped.")
                    self.switch_to_cli_requested = False
                    event.ignore()
                    return
            if self.sched_proc is not None and self.sched_proc.state() != QProcess.NotRunning:
                self.sched_proc.terminate()
                if not self.sched_proc.waitForFinished(3000):
                    self.sched_proc.kill()
                    self.sched_proc.waitForFinished(1000)
            if self._update_thread is not None and self._update_thread.isRunning():
                if not self._update_thread.wait(3000):
                    self._update_thread.terminate()
                    self._update_thread.wait(500)
            super().closeEvent(event)
        else:
            self.switch_to_cli_requested = False
            event.ignore()

    def _switch_to_cli(self) -> None:
        if self._plugin_thread is not None:
            self.status.showMessage("Wait for the plugin operation to finish before switching to CLI.", 5000)
            return
        if not self._confirm_discard_all_unsaved():
            return
        try:
            self.cfg = hc.update_env_vars({"INTERFACE": "cli"})
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Save Failed", str(exc))
            return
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

    def _factory_reset_gui(self) -> None:
        text, ok = QInputDialog.getText(
            self,
            "Factory Reset Harness",
            "Reset Harness back to clean out-of-the-box defaults?\n\n"
            "WILL BE RESET / REMOVED:\n"
            "• All 10 default agents & 11 stock skills restored to stock defaults\n"
            "• Custom agents and custom skills removed\n"
            "• Settings, custom stacks, saved API profiles, hardware profile,\n"
            "  trusted projects, custom model entries, and OS schedules cleared\n\n"
            "WILL BE KEPT SAFE:\n"
            "• Downloaded local GGUF models (~/AI/models)\n"
            "• Your coding project folders\n"
            "• OpenCode session traces\n\n"
            "Type RESET to confirm:",
        )
        if not ok:
            return
        if text.strip() != "RESET":
            QMessageBox.information(self, "Factory Reset Cancelled", "You must type RESET to confirm.")
            return
        try:
            summary = hc.factory_reset()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Factory Reset Failed", str(exc))
            return
        self.shown_agent_id = ""
        self._reload_agents()
        self.reload_all()
        if hasattr(self, "_reload_schedules"):
            self._reload_schedules()
        details = (
            f"Restored default agents: {len(summary['restored_agents'])}\n"
            f"Removed custom agents: {len(summary['removed_custom_agents'])}\n"
            f"Restored default skills: {len(summary['restored_skills'])}\n"
            f"Removed custom skills: {len(summary['removed_custom_skills'])}\n"
            f"Cleared config files: {len(summary['cleared_files'])}\n"
            f"Cleared schedules: {summary['schedules_cleared']}"
        )
        if summary["warnings"]:
            details += "\n\nWarnings:\n• " + "\n• ".join(summary["warnings"])
        self.status.showMessage("Factory reset complete.", 5000)
        QMessageBox.information(
            self,
            "Factory Reset Complete",
            "Harness has been restored to factory defaults.\n\n" + details,
        )

    def _update_harness_gui(self) -> None:
        try:
            source, local, sync = hc._update_source(WORKSPACE)
        except ValueError as exc:
            QMessageBox.warning(self, "Update Source", str(exc))
            return
        reply = QMessageBox.question(
            self,
            "Update Harness",
            f"Apply Harness updates from {'local folder' if local else 'git origin/URL'}:\n{source}\n\n"
            f"Sync uncommitted working-tree edits: {'enabled' if sync else 'disabled'}\n"
            "Target edits and custom agents are protected by conflict checks.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        self.tabs.setCurrentWidget(self.models_tab)
        def finished():
            self.reload_all()
            self._start_update_check(force=True)
        self._run_cli_console(["update", "--yes"], on_finished=finished)

    def _detect_local_update_source(self) -> str:
        """Find the user's local dev Harness repo without requiring manual browsing."""
        candidates: list[str] = [
            self.set_update_source.text().strip(),
            self.cfg.get("UPDATE_SOURCE", "").strip(),
        ]
        try:
            sync_state = hc._read_sync_state(WORKSPACE)
            if sync_state.get("source"):
                candidates.append(str(sync_state["source"]).strip())
        except Exception:
            pass
        harness_dev = Path.home() / ".local" / "bin" / "harness-dev"
        if harness_dev.exists():
            try:
                candidates.append(str(harness_dev.resolve().parent.parent))
            except OSError:
                pass
        candidates.append(str(Path.home() / "Desktop" / "projects" / "Agent Harness" / "harness"))
        for raw in candidates:
            if not raw:
                continue
            try:
                source, local, _ = hc._update_source(WORKSPACE, source=raw)
                if local and local.resolve() != WORKSPACE.resolve():
                    return source
            except ValueError:
                continue
        return ""

    def _update_local_gui(self) -> None:
        source_text = self._detect_local_update_source()
        if not source_text:
            QMessageBox.warning(
                self,
                "Local Update Source Not Found",
                "Could not find a separate local Harness Git repo automatically.\n"
                "Select one in 'Update Source' using Browse….",
            )
            return
        if not self.set_update_source.text().strip():
            self.set_update_source.setText(source_text)
        sync = self.set_update_working_tree.isChecked()
        try:
            source, local, sync = hc._update_source(WORKSPACE, source=source_text, include_working_tree=sync)
        except ValueError as exc:
            QMessageBox.warning(self, "Local Update Source", str(exc))
            return
        if not local:
            QMessageBox.warning(
                self,
                "Local Update Source",
                f"'{source}' is not a local Git folder.\nUse 'Update Harness' for GitHub updates.",
            )
            return
        reply = QMessageBox.question(
            self,
            "Update Local",
            f"Apply Harness updates from local folder:\n{source}\n\n"
            f"Sync uncommitted working-tree edits: {'enabled' if sync else 'disabled'}\n"
            "Target edits and custom agents are protected by conflict checks.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        sync_flag = "--working-tree" if sync else "--committed-only"
        self.tabs.setCurrentWidget(self.models_tab)
        def finished():
            self.reload_all()
            self._start_update_check(force=True)
        self._run_cli_console(["update", "--yes", "--source", source, sync_flag], on_finished=finished)

    def _update_github_gui(self) -> None:
        origin = hc._run_git(WORKSPACE, "remote", "get-url", "origin")
        if origin.returncode or not origin.stdout.strip():
            QMessageBox.warning(self, "Update Harness", "No 'origin' git remote is configured.")
            return
        origin_url = origin.stdout.strip()
        box = QMessageBox(self)
        box.setWindowTitle("Update Harness (GitHub)")
        box.setIcon(QMessageBox.Question)
        box.setText(f"GitHub origin:\n{origin_url}")
        box.setInformativeText(
            "Choose 'Update' for a normal merge from GitHub, or 'Restore GitHub Version' "
            "to clear any local update overlay and reset tracked files back to GitHub origin "
            "(if a local update broke something). Custom untracked agents and settings are kept."
        )
        btn_update = box.addButton("Update (Normal)", QMessageBox.AcceptRole)
        btn_restore = box.addButton("Restore GitHub Version", QMessageBox.DestructiveRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(btn_update)
        box.exec()
        clicked = box.clickedButton()
        if clicked == btn_update:
            argv = ["update", "--yes", "--source", origin_url, "--committed-only"]
        elif clicked == btn_restore:
            argv = ["update", "--yes", "--restore-origin"]
        else:
            return
        self.tabs.setCurrentWidget(self.models_tab)
        def finished():
            self.reload_all()
            self._start_update_check(force=True)
        self._run_cli_console(argv, on_finished=finished)

    # ----- Data reload -----

    def _reload_agents(self, select_id: Optional[str] = None, *, preserve_edits: bool = False) -> None:
        select_id = select_id or self.shown_agent_id
        keep_form = preserve_edits and self._settings_dirty()
        agents = load_agents()
        if keep_form and not any(a["id"] == select_id for a in agents):
            self.plugin_log.appendPlainText("Agent removed while editing. Resolve your edits before refreshing agents.")
            return
        pending_skills = {s: cb.isChecked() for s, cb in self.skill_checks.items()} if keep_form else {}
        self.skills = load_skills()
        self.agents = agents

        # Rebuild skill checkboxes cleanly in a 2-column grid
        while self.skills_layout.count():
            item = self.skills_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.skill_checks.clear()
        for idx, skill in enumerate(self.skills):
            cb = QCheckBox(skill)
            self.skill_checks[skill] = cb
            self.skills_layout.addWidget(cb, idx // 2, idx % 2)
        self.skills_layout.setColumnStretch(0, 1)
        self.skills_layout.setColumnStretch(1, 1)

        self.agent_table.blockSignals(True)
        self.agent_table.setRowCount(len(self.agents))
        for row, ag in enumerate(self.agents):
            name_item = QTableWidgetItem(ag["name"])
            name_item.setToolTip(f"{ag['name']} ({ag['path'].name})")
            self.agent_table.setItem(row, 0, name_item)
            self.agent_table.setItem(row, 1, QTableWidgetItem(ag["mode"]))
            self.agent_table.setItem(row, 2, QTableWidgetItem(f"{ag['temperature']:.2f}"))
            self.agent_table.setItem(row, 3, QTableWidgetItem(str(ag["max_tokens"])))
            skills_text = ", ".join(ag["skills"])
            skills_item = QTableWidgetItem(skills_text)
            skills_item.setToolTip(skills_text or "(no skills attached)")
            self.agent_table.setItem(row, 4, skills_item)
        self.agent_table.resizeRowsToContents()
        self.agent_table.clearSelection()
        self.agent_table.blockSignals(False)
        if self.agents:
            self._select_agent_row(select_id or "")
            # Keep any unsaved editor buffer when the selection did not actually move.
            agent = self._current_agent()
            self.shown_agent_id = agent["id"]
            if keep_form:
                for skill, cb in self.skill_checks.items():
                    cb.setChecked(pending_skills.get(skill, skill in agent["skills"]))
                self._refresh_md_list(agent)
            else:
                self._on_agent_selected()

    def reload_all(self) -> None:
        self._memory_probe = None
        self.cfg = hc.load_env_vars()
        models_dir = hc.get_models_dir(self.cfg)
        installed = [m for m in hs.LOCAL_MODELS if _is_llm_installed(m, models_dir)]

        # Projects (preserve custom browsed/typed path across refreshes)
        prev_proj = self._resolve_launch_project_path() if not self._initial_load else ""
        self.launch_project.blockSignals(True)
        self.launch_project.clear()
        labels, paths, _ = hc.discover_projects()
        for lbl, p in zip(labels, paths):
            self.launch_project.addItem(f"{lbl}  ({p})", str(p))
        if prev_proj:
            idx = self.launch_project.findData(prev_proj)
            if idx >= 0:
                self.launch_project.setCurrentIndex(idx)
            else:
                self.launch_project.setCurrentIndex(-1)
                self.launch_project.setEditText(prev_proj)
        self.launch_project.blockSignals(False)

        # Stack
        active_stack = hc.get_agent_stack(self.cfg)
        launch_sel = self.launch_stack.currentData() or active_stack
        if launch_sel != CUSTOM_STACK_SENTINEL and launch_sel not in hc.get_all_stacks():
            launch_sel = active_stack
        self._populate_stack_combos(launch_sel, active_stack)

        # Models dropdowns + table (preserve saved LOCAL_MODEL_ID even if currently missing)
        saved_model = self.cfg.get("LOCAL_MODEL_ID", "")
        self._installed_local_models = list(installed)
        if not self._launch_local_model_id:
            self._launch_local_model_id = saved_model
        installed_ids = {m["id"] for m in installed}
        for combo in (self.set_local_model,):
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("(auto — default local model)" if installed else "(no local models installed)", "")
            for m in installed:
                combo.addItem(f"{m['id']}  —  {m['label']} ({m['size_gib']:.2f} GiB)", m["id"])
            if saved_model and saved_model not in installed_ids:
                combo.addItem(f"{saved_model}  (not installed)", saved_model)
            idx = combo.findData(saved_model)
            combo.setCurrentIndex(idx if idx >= 0 else 0)
            combo.blockSignals(False)

        self._refresh_models_pool_combo()
        self._refresh_launch_plugin_models()

        # Hardware
        hw_prof = hw.load_hardware_profile()
        if self.api_proc.state() == QProcess.NotRunning:
            self.hw_profile = hw_prof
            self.api_models = _local_api_models(models_dir)
            selected = self.api_model.currentData() or saved_model
            self.api_model.blockSignals(True)
            self.api_model.clear()
            if self.api_models:
                for mid, model in self.api_models.items():
                    self.api_model.addItem(f"{model['label']} — {mid} ({model['size_gib']:.2f} GiB)", mid)
                self.api_model.setCurrentIndex(max(0, self.api_model.findData(selected)))
                self.api_model.setEnabled(True)
            else:
                self.api_model.addItem("(no local GGUF models installed — download in Models & Diagnostics)", "")
                self.api_model.setCurrentIndex(0)
                self.api_model.setEnabled(False)
            self.api_model.blockSignals(False)
            self._prefill_api()
        self.hw_label.setText(
            f"Hardware: {hs.hardware_summary(hw_prof)}" if hw_prof else "Hardware: not benchmarked yet (click Run Hardware Bench)"
        )

        # API Profiles
        profiles = hc.get_saved_api_profiles()
        summary_lines: list[str] = []
        for p in profiles:
            pid = p.get("id") or p.get("name", "")
            summary_lines.append(
                f"• {p.get('name', pid)} — {p.get('model', '')} @ {_short_endpoint_url(p.get('base_url', ''))}"
            )
        self.api_summary_label.setText("\n".join(summary_lines) if summary_lines else "No saved API profiles yet.")

        # Settings fields
        iface_idx = self.set_interface.findData(hc.get_interface(self.cfg))
        if iface_idx >= 0:
            self.set_interface.setCurrentIndex(iface_idx)
        theme_id = "industrial" if (self.cfg.get("GUI_THEME", "harness") or "").strip().lower() == "industrial" else "harness"
        self.set_theme.blockSignals(True)
        theme_idx = self.set_theme.findData(theme_id)
        if theme_idx >= 0:
            self.set_theme.setCurrentIndex(theme_idx)
        self.set_theme.blockSignals(False)
        apply_theme(theme_id)
        comp_idx = self.set_compute.findData(hc.get_compute_mode(self.cfg))
        if comp_idx >= 0:
            self.set_compute.setCurrentIndex(comp_idx)
        self.set_projects_dir.setText(str(hc.get_projects_dir(self.cfg)))
        self.set_models_dir.setText(str(models_dir))
        self.set_update_source.setText(self.cfg.get("UPDATE_SOURCE", ""))
        self.set_update_working_tree.setChecked(self.cfg.get("UPDATE_LOCAL_WORKING_TREE", "true").lower() == "true")
        self.set_auto_update.setChecked(
            self.cfg.get("AUTO_UPDATE_CHECK", "true").strip().lower() not in ("false", "0", "no")
        )
        self.set_show_splash.setChecked(hc.is_splash_enabled(self.cfg))
        self._settings_snapshot = self._current_settings_state()

        self._reload_llama_models()
        self._reload_agents()
        self._reload_schedules()
        self._cs_refresh_row_models()
        self._cs_refresh_add_combo()
        self._update_launch_preview()
        self.status.showMessage(f"Loaded {len(self.agents)} agents, {len(self.skills)} skills, {len(installed)} installed models.", 3000)
        self._start_model_check()


def main() -> int:
    if _QT_ERROR:
        if any(tok in _QT_ERROR.lower() for tok in ("libegl", "libgl", "libxkbcommon", "libxcb", ".so")):
            print(f"ERROR: Harness Desktop GUI failed to load a required system library ({_QT_ERROR}).\n"
                  "On Debian/Ubuntu, install missing Qt dependencies (e.g. 'sudo apt install libegl1 libgl1 libxkbcommon-x11-0').",
                  file=sys.stderr)
            return 1
        print(f"ERROR: Harness Desktop requires PySide6 and its system libraries ({_QT_ERROR}).\n"
              "Install with 'pip install PySide6' or run with "
              "'uv run --with PySide6-Essentials python bin/harness_gui.py'.", file=sys.stderr)
        return 1
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    theme_id = hc.load_env_vars().get("GUI_THEME", "harness")
    app.setStyleSheet(get_theme_qss(theme_id))
    win = HarnessMainWindow()
    win.show()
    rc = app.exec()
    _stop_live_threads()
    return 42 if win.switch_to_cli_requested else rc


if __name__ == "__main__":
    raise SystemExit(main())
