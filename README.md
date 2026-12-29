# Harness (Beta)

Local-first multi-agent coding team built on **OpenCode v2** and **llama.cpp**, packaged as a single cross-platform codebase for **Linux** and **Windows**.

Harness ships with **zero API keys and zero private endpoints**. It runs 100% locally out of the box, with optional support for plugging in your own OpenAI-compatible API (BYO-API) for the `developer` agent.

---

## Quick Start

### Linux
```bash
./start-linux.sh
```
Or run directly from the CLI:
```bash
./bin/harness
```

### Windows
Double-click **`Harness.bat`** (automatically detects Python 3 or offers to install Python 3.12 via `winget`, then launches Harness).

Or from PowerShell:
```powershell
.\bin\harness.ps1
```

---

## First-Run Installer (Automatic)

When you launch Harness on a fresh laptop with nothing installed, it runs a guided setup wizard **outside of the agents**:

1. **Hardware Test (Automatic)**
   - Detects CPU, RAM, GPU/VRAM (integrated vs. discrete) and runs a fast micro-benchmark (plus live `llama-bench` comparison when a GGUF model and `llama-bench` are present)
   - Determines whether each model should run on **GPU**, **Combined** (GPU + RAM split), or **CPU**
   - Saves the profile to `~/.config/opencode/hardware.json` and projects speed ratings (`tok/s`) and model recommendations directly on the main menu
2. **Environment Setup**
   - Detects and installs **OpenCode v2** (agent runtime)
   - Detects and installs **llama.cpp** (local model server with automatic GPU/CPU backend detection)
   - Detects and optionally installs **uv / uvx** (for keyless web research MCP tools)
3. **OS Shortcuts & Icon**
   - Linux: installs `~/.local/bin/harness` symlink and desktop menu entry (`harness.desktop`)
   - Windows: automatically creates Desktop (`Harness.lnk`, supporting OneDrive-redirected Desktops) and Start Menu shortcuts with `assets/harness.ico`, notifies Explorer to refresh icons, enables UTF-8 console output, and sets the console window icon/title
4. **Model Download (Hugging Face — 40 Models)**
   - Shows hardware-recommended picks first, with tabs for **Tiny (1B–2B)**, **Small (3B–4B)**, **Medium (7B–8B)**, **Mid (9B–16B)**, **Large (20B–35B)**, and **All**
   - Streams directly from Hugging Face with **resume support** (`.part` files), disk-space checks, and Hugging Face Tree API filename fallback
   - Once finished, the downloaded model is immediately ready to launch

You can re-run the hardware test anytime with `harness bench`, setup with `harness setup`, or check your environment with `harness doctor`.

---

## Downloadable Local Models (Hugging Face)

All 40 models are downloaded **on demand** from Hugging Face (none are pre-packaged with Harness) and automatically ranked/sized by the hardware tester:

- **Tiny (1B–2B — fastest on CPU laptops):** `llama-3.2-1b`, `lfm2-1.2b`, `qwen3-1.7b`, `aion-1.0-instruct` *(2.3B)*
- **Small (3B–4B — best CPU / small-GPU balance):** `qwen2.5-coder-3b`, `gemma-4-e2b`, `phi-4-mini`, `qwen3-4b`, `gemma-4-e4b`
- **Medium (7B–8B):** `qwen2.5-coder-7b`, `deepseek-r1-qwen-7b`, `deepseek-r1-0528-qwen3-8b`, `deepseek-r1-llama-8b`, `llama-3.1-8b`, `qwen3-8b`
- **Mid (9B–16B):** `qwen3.5-9b`, `ornith-1.5-9b`, `mimo-v2.6-9b`, `gemma-4-12b`, `gemma-3-12b`, `mistral-nemo-12b`, `ministral-3-14b`, `qwen2.5-coder-14b`, `qwen3-14b`, `phi-4-14b`, `deepseek-r1-qwen-14b`, `deepseek-coder-v2-lite`
- **Large (20B–35B):** `gpt-oss-20b`, `codestral-22b`, `devstral-small-2-24b`, `mistral-small-3.1-24b`, `gemma-4-26b-a4b`, `inkling-2-mini`, `qwen3.8-27b-iq3`, `qwen3.8-27b-q4`, `qwen3-coder-30b-a3b`, `muse-glimmer-1.5-30b`, `gemma-4-31b`, `deepseek-r1-qwen-32b`, `qwen4-35b`

Browse and install any model from the main menu or via `harness models` (models download to `~/AI/models` by default, configurable in Settings).

> **Note:** On a machine with `HF_TOKEN` or `HUGGING_FACE_HUB_TOKEN` set, Harness automatically attaches it to Hugging Face downloads.

---

## Agent Stacks

Pick the agent stack that fits the task from the interactive menu (**Switch agent stack**), `harness settings`, or `--stack <solo|dual|team>`:

| Stack | Flag | Active Agents | Best For |
| :--- | :--- | :--- | :--- |
| **Solo** | `--stack solo` | `Solo` (all tools: read, edit, shell, web) | Fast end-to-end tasks; uses 1 local slot for maximum context window |
| **Dual** | `--stack dual` | `Dual Chief` (scopes & verifies read-only) + `worker` (edits, shell, web) | Lightweight builder/verifier loop; hybrid API puts `worker` on your API and `Dual Chief` local |
| **Full Team** *(default)* | `--stack team` | `Chief` + `developer` + `reviewer` + `researcher` + `writer` | Strict separation of coordination, implementation, read-only review, web research, and Word/PDF generation |

Utility primaries (`Prompter` and `Session Trace`) stay available across all stacks; inactive stack agents are automatically disabled in OpenCode.

**Custom stacks and agents (desktop app):** use **Manage Stacks...** on the Launch tab to build your own stack (saved privately in `~/.config/opencode/custom-stacks.json`), then launch it from the app, the CLI menu, or `--stack <id>`. The three stock stacks are read-only. The Agents tab can create agents (`+ New Agent`, deny-by-default) and skills (`+ Add Skill (.md)`), and edit their `.md` files directly.

---

## Optional: Bring Your Own API (BYO-API) — Saved API Agents

Harness does **not** ship any API keys, vendor endpoints, or cloud model IDs.

You can store **multiple** OpenAI-compatible API endpoints (Base URL + API Key + Model ID + friendly name) privately on your machine. Whenever you log back into Harness, all of your saved APIs appear automatically as **pre-loaded API agents** right on the model menu and launch menu — ready to run either in **hybrid mode** (`developer` on your API + local team) or **full API mode** (all agents on your API, no local server required):

1. Open **Add / manage saved API agents** from the model menu or run `harness settings`.
2. Enter your **API Base URL** (e.g. `https://api.openai.com/v1`, `https://openrouter.ai/api/v1`, or pick an already-saved endpoint to reuse its Base URL + key for another model).
3. Enter your **API Key** (input is hidden).
4. Test the connection (`GET /models`) and pick a model ID (or enter a custom one).
5. Give the saved API agent a friendly display name.

Credentials are stored privately **outside the repo** in `~/.config/opencode/api-profiles.json` (`chmod 600` on Linux/macOS), with legacy `~/.config/opencode/cloud-coder.env` automatically migrated and kept in sync with your default API agent.

---

## CLI Commands

| Command | Description |
| :--- | :--- |
| `harness` | Interactive menu (auto-runs first-run setup if needed) |
| `harness local` | Launch 100% local mode (parallel slots, API disabled) |
| `harness api [--api-profile <name>] [--api-model <id>]` | Launch hybrid mode (saved API agent for Developer + local team) |
| `harness cloud [--api-profile <name>] [--api-model <id>]` | Launch 100% API mode (all agents on a saved API profile, no local server) |
| `harness setup` | Run/re-run hardware test, standard tool installer (`OpenCode v2`, `llama.cpp`, `uv`/`uvx`, `pandoc`, `typst`), shortcuts, and model wizard |
| `harness models` | Browse and download any of the 40 local models from Hugging Face |
| `harness test` | Open **Tests & Benchmarks** menu (hardware test + speed test downloaded models) |
| `harness bench` | Run hardware tester (`--local-model <id>` to speed-test a downloaded model) |
| `harness doctor` | Print OS, Python, OpenCode, llama.cpp, llama-bench, uv/uvx, pandoc, typst, hardware profile, and model status |
| `harness settings` | Manage BYO-API credentials, compute mode (`auto`/`gpu`/`combined`/`cpu`), interface (`cli` / standalone Qt `frontend`), default local model, and folders |

Common flags:
- `--dir <path>` / `--project <path>`: launch directly in a target project directory
- `--stack <solo|dual|team>`: choose the agent stack (`solo`, `dual`, or `team`)
- `--local-model <id>`: override the active local model for one run
- `--api-profile <name>`: select a saved API agent by ID or display name for `harness api` / `harness cloud`
- `--api-model <id>`: override the API model ID for `harness api` / `harness cloud`
- `--pause-on-error`: wait for Enter before closing on non-zero exit (TTY only)

---

## Optional: Building a Standalone Windows `Harness.exe`

If you want to distribute a single `.exe` entry point on Windows (using PyInstaller):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build-windows-exe.ps1
```

This creates `.\Harness.exe` in the Harness folder and embeds `assets\harness.ico` automatically (no Pillow needed when `assets\harness.ico` is present). Keep `Harness.exe` in the Harness folder alongside `.opencode/`, `opencode.jsonc`, `AGENTS.md`, `brain/`, `assets/`, and `bin/`.
