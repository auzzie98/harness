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

1. **Environment Setup**
   - Detects and installs **OpenCode v2** (agent runtime)
   - Detects and installs **llama.cpp** (local model server with automatic GPU/CPU backend detection)
   - Detects and optionally installs **uv / uvx** (for keyless web research MCP tools)
2. **OS Shortcuts**
   - Linux: installs `~/.local/bin/harness` symlink and desktop menu entry (`harness.desktop`)
   - Windows: creates Desktop (`Harness.lnk`) and Start Menu app shortcuts using `assets/harness.ico` (pointing to `Harness.exe` if built, otherwise `Harness.bat`)
3. **Starter Model Download (Hugging Face)**
   - Lets you pick from 3 lightweight, pre-tuned Qwen & Gemma GGUF models
   - Streams directly from Hugging Face with **resume support** (`.part` files) and disk-space checks
   - Once finished, the downloaded model is immediately ready to launch

You can re-run setup anytime with `harness setup` or check your environment with `harness doctor`.

---

## Beta Starter Models (Hugging Face)

| Model ID | Name | Download | Approx. VRAM | Context | Hugging Face Source |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `gemma-4-e4b` | Gemma-4-E4B Q6 | ~6.95 GiB | ~6.2 GiB | 128K | `unsloth/gemma-4-E4B-it-GGUF` (`gemma-4-E4B-it-UD-Q6_K_XL.gguf`) |
| `qwen3.5-9b` | Qwen3.5-9B Q4 | ~5.56 GiB | ~8.2 GiB | 128K | `unsloth/Qwen3.5-9B-GGUF` (`Qwen3.5-9B-UD-Q4_K_XL.gguf`) |
| `gemma-4-12b` | Gemma-4-12B QAT Q4 *(recommended)* | ~6.26 GiB | ~8.4 GiB | 128K | `unsloth/gemma-4-12B-it-qat-GGUF` (`gemma-4-12B-it-qat-UD-Q4_K_XL.gguf`) |

Other compatible models listed in `bin/harness_setup.py` are automatically detected and shown in the menu if they already exist in your models directory (default: `~/AI/models`, configurable in Settings).

> **Note:** On a machine with `HF_TOKEN` or `HUGGING_FACE_HUB_TOKEN` set, Harness automatically attaches it to Hugging Face downloads.

---

## Optional: Bring Your Own API (BYO-API)

Harness does **not** ship any API keys, vendor endpoints, or cloud model IDs.

If you want to route the `developer` subagent to your own OpenAI-compatible API while keeping `chief-of-staff`, `prompter`, `reviewer`, and `researcher` local:

1. Run `harness settings` (or choose **API coder harness** from the menu).
2. Select **Guided BYO-API setup**.
3. Enter your **API Base URL** (e.g. `https://api.openai.com/v1`, `https://openrouter.ai/api/v1`, or any OpenAI-compatible `/v1` server).
4. Enter your **API Key** (input is hidden).
5. Test the connection (`GET /models`) and pick a model ID (or enter a custom one).

Credentials are stored privately outside the repo in `~/.config/opencode/cloud-coder.env` (`chmod 600` on Linux/macOS).

---

## CLI Commands

| Command | Description |
| :--- | :--- |
| `harness` | Interactive menu (auto-runs first-run setup if needed) |
| `harness local` | Launch 100% local mode (parallel slots, API disabled) |
| `harness api [--api-model <id>]` | Launch hybrid mode (your BYO-API for Developer + local team) |
| `harness setup` | Run/re-run environment installer and starter model wizard |
| `harness models` | Browse and download starter models from Hugging Face |
| `harness doctor` | Print OS, Python, OpenCode, llama.cpp, uvx, disk space, and model status |
| `harness settings` | Manage BYO-API credentials, default local model, projects & models folders |

Common flags:
- `--dir <path>` / `--project <path>`: launch directly in a target project directory
- `--local-model <id>`: override the active local model for one run
- `--api-model <id>`: override the Developer API model for `harness api`
- `--pause-on-error`: wait for Enter before closing on non-zero exit (TTY only)

---

## Optional: Building a Standalone Windows `Harness.exe`

If you want to distribute a single `.exe` entry point on Windows (using PyInstaller):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build-windows-exe.ps1
```

This creates `.\Harness.exe` in the Harness folder and embeds `assets\harness.ico` automatically (no Pillow needed when `assets\harness.ico` is present). Keep `Harness.exe` in the Harness folder alongside `.opencode/`, `opencode.jsonc`, `AGENTS.md`, `brain/`, `assets/`, and `bin/`.
