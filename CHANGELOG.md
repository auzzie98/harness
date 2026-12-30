# Changelog

All notable changes to Harness will be documented in this file.

## [0.1.0-beta.1] - 2026-12-30

### Highlights
- Early public beta for **Linux and Windows** (Desktop Qt 6 GUI + Terminal CLI).
- Local-first multi-agent teams (`Solo`, `Dual`, `Full Team`, plus custom stacks with per-agent local/API routing).
- 53-model hardware-ranked GGUF catalog across 7 tiers (including multi-shard Tier 7 Frontier downloads).
- Native OS-scheduled tasks (`systemd --user` / `crontab` on Linux, Task Scheduler on Windows) with owner approval for agent-created schedules.
- Local redacted diagnostics (`harness doctor`, `harness bug`) and `-V` / `--version` reporting.

### Pre-Beta Hardening & Reliability
- Replaced unversioned `llama.app` shell-script download with direct, SHA-256-pinned `ggml-org/llama.cpp` GitHub release installation (`b13833`).
- Added pinned SHA-256/size release manifests for OpenCode, `uv`, Pandoc, Typst, and `llama.cpp` to avoid unauthenticated `api.github.com` rate-limit failures during first-run setup.
- Added Windows `bin/harness-doc.cmd` wrapper and Windows `.cmd` impostor trust checks.
- Added agent deletion (protecting the 7 core agents: `chief-of-staff`, `developer`, `dual-chief`, `researcher`, `session-trace`, `solo`, `writer`), non-destructive **Revert Default Agents** (restores stock defaults without touching custom agents), and **Factory Reset** (CLI + Desktop GUI recovery back to out-of-the-box defaults while keeping downloaded models and project folders safe).
- Added GitHub Actions CI across Linux and Windows (including Qt GUI tests), `SECURITY.md`, issue templates, and early-beta Known Limitations documentation.
