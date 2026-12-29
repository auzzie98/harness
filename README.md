# Harness (Beta)

Local-first multi-agent coding team built on **OpenCode v2** and **llama.cpp**, in one codebase for **Linux** and **Windows**.

Harness ships with **no API keys and no private endpoints**. Inference runs **locally by default** (no silent cloud fallback), and you can optionally plug in your own OpenAI-compatible API (BYO-API). See [Privacy](#privacy) for the specific optional features that use the network.

---

## Quick Start / Install

### Prerequisites

- **Python 3.10+** (on Windows, `Harness.bat` offers to install Python 3.12 if it is missing)
- **git** (to clone and to update Harness)
- **curl** (Linux, used by the tool installers)
- **Internet** for the initial tool setup and any model downloads
- **RAM / disk:** depends on the model. Built-in models are about 0.8–20 GiB on disk and need at least that much free RAM + VRAM, plus room for context. As a rough guide, 8 GB RAM suits Tiny/Small models, 16 GB suits Medium/Mid, and Large models want 32 GB or a capable GPU. A GPU is optional. API-only use needs no local model.

### Linux

```bash
git clone https://github.com/auzzie98/harness.git
cd harness
./start-linux.sh      # or: ./bin/harness
```

### Windows

```powershell
git clone https://github.com/auzzie98/harness.git
cd harness
.\Harness.bat
```

You can also double-click **`Harness.bat`**. To use the PowerShell launcher, run it with a bypass flag, because the default execution policy blocks `.ps1` scripts:

```powershell
powershell -ExecutionPolicy Bypass -File bin\harness.ps1
```

**Running commands:** this README writes commands as `harness <command>`. On Linux that works after setup creates the `~/.local/bin/harness` link (before that, use `./bin/harness <command>`). On Windows use `Harness.bat <command>`, for example `Harness.bat serve`, `Harness.bat bug`, or `Harness.bat update`.

---

## First-Run Setup

On a fresh machine Harness runs a 5-step wizard **outside of the agents**:

1. **Hardware Test.** Detects CPU, RAM and GPU/VRAM, runs a short micro-benchmark (plus a live `llama-bench` comparison when a model and `llama-bench` are present), and recommends **GPU**, **Combined** (GPU + RAM split) or **CPU**. The profile is saved to `~/.config/opencode/hardware.json`.
2. **Environment Check.** Looks for **OpenCode v2**, **llama.cpp**, **uv / uvx**, **pandoc** and **typst**, and offers to install whatever is missing.
3. **OS Shortcuts.** Linux: offers a `~/.local/bin/harness` symlink and a desktop menu entry. Windows: creates Desktop and Start Menu shortcuts with the Harness icon.
4. **Desktop GUI (optional).** Offers to install the Qt app (`PySide6`), then asks whether it should be your default interface.
5. **Local model (optional).** Offers to download a GGUF model from Hugging Face. **Skip this if you only want to use your own API**; you can download models later.

Run it again with `harness setup`. Use `harness bench` to repeat the hardware test and `harness doctor` to check your environment.

---

## Desktop GUI

The optional desktop app (enable it in first-run setup, or `harness settings` → change interface) has five tabs:

| Tab | What it does |
| :--- | :--- |
| **Launch** | Pick project, stack, execution mode, run mode, model or saved API profile; manage custom stacks; **Copy Bug Report** |
| **Agents** | View and edit agents, create new ones (deny-by-default), add skills, edit their `.md` files |
| **Models & Diagnostics** | Local models and environment diagnostics |
| **Local API** | Host an installed model as an OpenAI-compatible server |
| **Settings** | Defaults, saved API profiles and other preferences |

**Copy Bug Report** puts a diagnostic report on your clipboard. Review it, then paste it into a [GitHub issue](https://github.com/auzzie98/harness/issues/new).

---

## Privacy

- **Harness sends no background telemetry.**
- **Optional 24-hour update check:** on startup, Harness checks `origin` via `git ls-remote` at most once every 24 hours to display update status (no personal data sent). Disable it in **Settings** or with `HARNESS_NO_UPDATE_CHECK=1`.
- **On-demand model downloads:** models are downloaded from Hugging Face only when you choose to install them. If `HF_TOKEN` or `HUGGING_FACE_HUB_TOKEN` is set, Harness attaches it to Hugging Face downloads.
- **Keyless web MCPs:** when an agent with web access runs research, OpenCode invokes the pinned `duckduckgo` and `fetch` MCP servers via `uvx` (plus built-in `webfetch`). Third-party tools and sites follow their own policies.
- **Opt-in API/cloud modes:** in `api` (hybrid) and `cloud` modes, prompts and files read by API-routed agents are sent to the OpenAI-compatible endpoint you configured.
- **User-account authority:** agents with shell access (`Solo`, `worker`, `developer`) can do anything your user account can. Agent permission rules are guardrails, not a sandbox.

---

## Downloadable Local Models (Hugging Face)

The 40 built-in models are downloaded **on demand** from Hugging Face (none are bundled with Harness), about 0.8–20 GiB each, and are ranked for your machine by the hardware tester. Each model has its own license; check its Hugging Face page before use.

- **Tiny (1B–2B — fastest on CPU laptops):** `llama-3.2-1b`, `lfm2-1.2b`, `qwen3-1.7b`, `aion-1.0-instruct` *(2.3B)*
- **Small (3B–4B — best CPU / small-GPU balance):** `qwen2.5-coder-3b`, `gemma-4-e2b`, `phi-4-mini`, `qwen3-4b`, `gemma-4-e4b`
- **Medium (7B–8B):** `qwen2.5-coder-7b`, `deepseek-r1-qwen-7b`, `deepseek-r1-0528-qwen3-8b`, `deepseek-r1-llama-8b`, `llama-3.1-8b`, `qwen3-8b`
- **Mid (9B–16B):** `qwen3.5-9b`, `ornith-1.5-9b`, `mimo-v2.6-9b`, `gemma-4-12b`, `gemma-3-12b`, `mistral-nemo-12b`, `ministral-3-14b`, `qwen2.5-coder-14b`, `qwen3-14b`, `phi-4-14b`, `deepseek-r1-qwen-14b`, `deepseek-coder-v2-lite`
- **Large (20B–35B):** `gpt-oss-20b`, `codestral-22b`, `devstral-small-2-24b`, `mistral-small-3.1-24b`, `gemma-4-26b-a4b`, `inkling-2-mini`, `qwen3.8-27b-iq3`, `qwen3.8-27b-q4`, `qwen3-coder-30b-a3b`, `muse-glimmer-1.5-30b`, `gemma-4-31b`, `deepseek-r1-qwen-32b`, `qwen4-35b`

Browse and install any model from the main menu or via `harness models` (models download to `~/AI/models` by default, configurable in Settings). You can add private model entries in `~/.config/opencode/custom-models.json`.

> **Note:** On a machine with `HF_TOKEN` or `HUGGING_FACE_HUB_TOKEN` set, Harness automatically attaches it to Hugging Face downloads.

---

## Agent Stacks

Pick a stack from the interactive menu, `harness settings`, or `--stack <id>`:

| Stack | Flag | Active Agents | Best For |
| :--- | :--- | :--- | :--- |
| **Solo** | `--stack solo` | `Solo` (read, edit, shell, web) | Fast end-to-end tasks with the largest context window |
| **Dual** | `--stack dual` | `Dual Chief` (scopes and verifies read-only) + `worker` (edits, shell, web) | Lightweight builder/verifier loop |
| **Full Team** *(default)* | `--stack team` | `Chief` + `developer` + `reviewer` + `researcher` + `writer` | Separate coordination, implementation, review, research and Word/PDF generation |

The `Prompter` and `Session Trace` utility agents are available in the three stock stacks.

**Execution mode** (`--exec-mode focused|parallel`): **Focused** uses one local slot with maximum context and runs agents one at a time. **Parallel** uses two or more slots, when memory allows, so agents can run concurrently.

**Custom stacks (desktop app):** use **Manage Stacks...** on the Launch tab. Stacks are saved privately in `~/.config/opencode/custom-stacks.json` and can then be launched from the app, the menu, or `--stack <custom-id>`. The three stock stacks are read-only.

---

## Bring Your Own API (optional)

You can save multiple OpenAI-compatible endpoints (Base URL, API key, model ID and a friendly name). They then appear on the model and launch menus, in one of two ways:

- **Hybrid** (`harness api`): in Full Team, `developer` runs on your API; in Dual, `worker` does. The other agents stay local. Solo has no hybrid split, so it runs fully on the API.
- **Full API** (`harness cloud`): **all** active agents run on your API, with no local server or model required.

To add one, run `harness settings` (or **Add / manage saved API agents** on the model menu), enter the Base URL and API key (input is hidden), test the connection, pick a model ID and name the profile.

Credentials are stored **outside the repo** in `~/.config/opencode/api-profiles.json` (mode `600` on Linux), with the default profile mirrored to `~/.config/opencode/cloud-coder.env`.

---

## CLI Commands

On Windows, replace `harness` with `Harness.bat`.

| Command | Description |
| :--- | :--- |
| `harness` | Interactive menu (runs first-run setup if needed) |
| `harness local` | 100% local mode (API disabled) |
| `harness api` | Hybrid mode (saved API + local team) |
| `harness cloud` | Full API mode (no local server) |
| `harness serve` | Host a Local API server for an installed model (see below) |
| `harness setup` | Run or re-run first-run setup |
| `harness models` | Browse and download local models |
| `harness test` | Tests & Benchmarks menu (hardware test + model speed tests) |
| `harness bench` | Hardware test (`--local-model <id>` speed-tests one installed model) |
| `harness doctor` | Environment, hardware and model diagnostics |
| `harness settings` | API profiles, stack, execution mode, compute mode, interface, default model, folders |
| `harness bug [message]` | Print and copy a diagnostic report for GitHub Issues (see below) |
| `harness update` | Check for and apply updates from git `origin` |
| `harness wipe-traces` | Permanently delete saved OpenCode session traces (all, or for `--dir <path>`) |

### Common flags

- `--dir <path>` / `--project <path>`: open a specific project directory
- `--stack <solo|dual|team|custom-id>`: choose the agent stack
- `--exec-mode <focused|parallel>`: sequential or concurrent agents
- `--local-model <id>`: override the local model for one run
- `--api-profile <name>`: choose a saved API profile for `api` / `cloud`
- `--api-model <id>`: override that profile's model ID
- `--cli`: use the terminal interface even if the desktop GUI is your default
- `--pause-on-error`: wait for Enter after a failed run

### Local API server

```bash
harness serve --model <id> --host 127.0.0.1 --port 8080
```

| Flag | Meaning |
| :--- | :--- |
| `--model <id>` | Installed model to serve (default: your default local model) |
| `--host` | `127.0.0.1` (default, this machine only) or `0.0.0.0` (LAN and VMs) |
| `--port` | Port (default `8080`) |
| `--api-key <key>` | Optional bearer token |
| `--ctx-size <tokens>` | Context size (default: hardware recommendation) |
| `--compute auto\|gpu\|combined\|cpu` | Override the saved compute mode |

If you bind to `0.0.0.0`, set an API key: without one, anyone who can reach the port can use your model. Press Ctrl+C to stop.

### Bug reports

`harness bug "what went wrong"` builds the report locally with **no network requests**: version, OS, hardware, tool status, settings counts and the tail of the local server log. Keys, paths, URLs and email-like strings are redacted automatically, but **review it before posting**.

---

## Standalone Windows `Harness.exe` (optional)

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build-windows-exe.ps1
```

This uses PyInstaller to create `Harness.exe` with the Harness icon. Keep it in the Harness folder alongside `.opencode/`, `opencode.jsonc`, `AGENTS.md`, `brain/`, `assets/` and `bin/`.

---

## License

[MIT](LICENSE)
