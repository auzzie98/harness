# Security Policy

## Early Public Release Status

Harness is an **early public beta** and is **not security-hardened yet**.

- **Do not run Harness on untrusted repositories.**
- **Do not expose production credentials, live API keys, or sensitive secret stores** on machines where shell-capable agents run.
- **Role permissions are guardrails, not an OS sandbox.** Shell-capable agents (`Solo`, `worker`, `developer`) execute with your OS user account's authority.
- **Plugins run as you.** Local plugin MCP servers and runtime installers are ordinary subprocesses under your account, even when the agents using them have no shell access. Install only plugins you trust.
- **The Blender plugin is disabled.** Its agents can run any Python code as you, so Harness no longer offers it for install. If you installed it earlier, it stays on until you run `harness plugins disable blender`.

Open hardening work and known limitations are tracked publicly on [GitHub Issues](https://github.com/auzzie98/harness/issues) under the `hardening`, `known-limitation`, and `awaiting-retest` labels.

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for an unpatched security vulnerability, credential leak, or bypass that could affect other users.

1. Use GitHub's **Private Vulnerability Reporting** under the repository's **Security -> Advisories -> Report a vulnerability** page:
   https://github.com/auzzie98/harness/security/advisories/new
2. Include:
   - Steps to reproduce (use fake/synthetic tokens, never real keys)
   - Affected commit SHA or `harness bug` redacted diagnostics
   - Platform (Linux distro / Windows version) and stack/mode used

If you are reporting a general bug or UX issue (not a security exploit), run `harness bug "short description"` (or **Copy Bug Report** in the Desktop GUI) and open a regular GitHub issue after reviewing the redacted output.

## Supported Versions

During the early beta, only the latest commit on `master` receives fixes. Update with `harness update` (git installs) before reporting issues.
