<div align="center">

<img src="assets/harness-header.jpg" alt="Harness — Local-First Multi-Agent Coding Team" width="100%" />

<br />
<br />

# Harness

**Local-first multi-agent coding team built on [OpenCode v2](https://opencode.ai) and [llama.cpp](https://github.com/ggml-org/llama.cpp)**<br />
*One codebase for Linux and Windows · Desktop GUI & Terminal CLI · Zero telemetry · No silent cloud fallback*

<br />

[![Platform](https://img.shields.io/badge/Platform-Linux%20%7C%20Windows-5ff5d0?style=flat-square&labelColor=131126)](https://github.com/auzzie98/harness)
[![Python](https://img.shields.io/badge/Python-3.10%2B-7c5cff?style=flat-square&labelColor=131126)](#prerequisites)
[![Local Models](https://img.shields.io/badge/Local%20Models-53%20%287%20Tiers%29-5ff5d0?style=flat-square&labelColor=131126)](#local-model-catalog)
[![License](https://img.shields.io/badge/License-MIT-7c5cff?style=flat-square&labelColor=131126)](LICENSE)

<p>
  <a href="#download--quick-start"><strong>Quick Start</strong></a> &nbsp;·&nbsp;
  <a href="#walkthrough--screenshots"><strong>Showcase</strong></a> &nbsp;·&nbsp;
  <a href="#agent-stacks"><strong>Agent Stacks</strong></a> &nbsp;·&nbsp;
  <a href="#local-model-catalog"><strong>53 Local Models</strong></a> &nbsp;·&nbsp;
  <a href="#bring-your-own-api-optional"><strong>BYO API</strong></a> &nbsp;·&nbsp;
  <a href="#cli-reference"><strong>CLI Reference</strong></a> &nbsp;·&nbsp;
  <a href="#privacy--security"><strong>Privacy</strong></a>
</p>

</div>

---

## Why Harness?

Harness turns your machine into a structured, least-privilege AI engineering team—without locking you into a cloud subscription or sending background telemetry.

- **100% Local by Default** — Runs on a single shared `llama.cpp` server with hardware-benchmarked GPU, Combined (GPU + RAM), or CPU routing. Ships with **no API keys and no private endpoints**.
- **Desktop GUI + Terminal CLI** — Switch seamlessly between the native Qt 6 desktop app (`PySide6`) and the keyboard-driven terminal menu. Both manage projects, custom stacks, models, and settings.
- **Role-Based Multi-Agent Teams** — Start fast with **Solo**, use a builder/verifier **Dual** loop, run the **Full Team** (`Chief`, `developer`, `reviewer`, `researcher`, `writer`), or build **Custom Stacks** with per-agent model routing.
- **Deny-by-Default Guardrails** — Every agent starts with `* -> deny` and only whitelists the exact tools and skills its role needs. Edit roles and permissions visually or directly in Markdown.
- **53 On-Demand GGUF Models (Up to 671B)** — Ranked for your hardware across 7 tiers—from 1B CPU-friendly models to 120B+ Frontier models with multi-shard GGUF download support.
- **Optional BYO-API (Hybrid or Cloud)** — Plug in any OpenAI-compatible endpoint to offload just the coder (**Hybrid**) or run every agent remotely (**Cloud**) with zero local model required.

---

## Walkthrough & Screenshots

### Full Desktop & CLI Walkthrough (2m 30s)

https://github.com/user-attachments/assets/6d3b4b2e-2824-4bab-ae10-8f231816c017

<sub>Configuring a custom coding team in the Desktop GUI, inspecting agent permissions, browsing the model catalog, and handing off to the Terminal CLI.</sub>

<br />

### Interface Highlights

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="assets/showcase/ui-01-launch.png" alt="Harness Desktop GUI Launchpad" width="100%" />
      <p align="center"><strong>Desktop GUI Launchpad</strong><br /><sub>Pick your project, stack, execution mode, and local model or API profile with a live CLI command preview.</sub></p>
    </td>
    <td width="50%" valign="top">
      <img src="assets/showcase/cli-01-menu.png" alt="Harness Terminal Main Menu" width="100%" />
      <p align="center"><strong>Fast Terminal Menu</strong><br /><sub>Auto-detected hardware profile, saved projects, and one-key shortcuts for models, benchmarks, Local API, and custom stacks.</sub></p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="assets/showcase/ui-02-custom-stack-cloud.png" alt="Custom Agent Stack Builder in Desktop GUI" width="100%" />
      <p align="center"><strong>Custom Agent Stack Builder</strong><br /><sub>Compose your own team and assign local models or saved API profiles per agent, with live CLI command preview.</sub></p>
    </td>
    <td width="50%" valign="top">
      <img src="assets/showcase/cli-02-cloud-session.png" alt="Live Harness Agent Session in Terminal" width="100%" />
      <p align="center"><strong>Live OpenCode v2 Session</strong><br /><sub>Real-time agent replies with latency, tokens/sec, context usage, and keyless <code>duckduckgo</code> &amp; <code>fetch</code> MCP tools.</sub></p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="assets/showcase/ui-04-agents.png" alt="Agent Permissions and Skills Editor" width="100%" />
      <p align="center"><strong>Scoped Agents &amp; Skills Editor</strong><br /><sub>Tune temperature, max tokens, deny-by-default tool permissions, and attached skills—or edit the <code>.md</code> files directly.</sub></p>
    </td>
    <td width="50%" valign="top">
      <img src="assets/showcase/cli-03-models.png" alt="Hardware-Ranked Offline Model Catalog" width="100%" />
      <p align="center"><strong>Hardware-Ranked Model Catalog (53 Models)</strong><br /><sub>Filter by hardware fit or tier (<code>t1</code> Tiny through <code>t7</code> Frontier 120B+) with download size, compute mode, and estimated speed.</sub></p>
    </td>
  </tr>
</table>

---

## Download & Quick Start

### Option 1 — Clone with Git *(recommended for easy updates)*

#### Linux

```bash
git clone https://github.com/auzzie98/harness.git
cd harness
./start-linux.sh
```

> [!TIP]
> After first-run setup creates the `~/.local/bin/harness` symlink, you can run `harness` from any directory. Before setup, run `./bin/harness <command>`.

#### Windows

```powershell
git clone https://github.com/auzzie98/harness.git
cd harness
.\Harness.bat
```

You can also double-click **`Harness.bat`** in File Explorer (if Python 3.10+ is missing, `Harness.bat` offers to install Python 3.12 automatically).

To use the PowerShell launcher directly:

```powershell
powershell -ExecutionPolicy Bypass -File bin\harness.ps1
```

### Option 2 — Download ZIP *(no Git required)*

1. Download the latest archive: **[harness-master.zip](https://github.com/auzzie98/harness/archive/refs/heads/master.zip)**
2. Extract the folder anywhere on your machine.
3. Run **`./start-linux.sh`** (Linux) or double-click **`Harness.bat`** (Windows).

> [!NOTE]
> `git` is only required if you want to pull updates automatically with `harness update`.

### Prerequisites

| Requirement | Details |
| :--- | :--- |
| **Python 3.10+** | Pre-installed on most Linux distros; `Harness.bat` offers to install Python 3.12 on Windows. |
| **git** *(optional)* | Recommended for cloning and one-command updates (`harness update`). |
| **curl** *(Linux)* | Used by the built-in tool installers during first-run setup. |
| **Internet** | Needed for initial tool setup and on-demand model downloads (offline thereafter for local mode). |
| **RAM / VRAM** | Depends on the model: **8 GB** suits Tiny/Small models, **16 GB** suits Medium/Mid, **32 GB+** or a capable GPU suits Large/XL/Frontier. **A GPU is optional**, and **API-only mode needs no local model**. |

### First-Run Setup Wizard

On a fresh machine, Harness walks through a 5-step setup **outside of the agents**:

1. **Hardware Test** — Detects CPU, RAM, and GPU/VRAM, runs a micro-benchmark (plus `llama-bench` when available), and recommends **GPU**, **Combined** (GPU + RAM split), or **CPU**. Saved to `~/.config/opencode/hardware.json`.
2. **Environment Check** — Checks for **OpenCode v2**, **llama.cpp**, **uv / uvx**, **pandoc**, and **typst**, and offers to install anything missing.
3. **OS Shortcuts** — Linux: `~/.local/bin/harness` symlink + desktop menu entry. Windows: Desktop and Start Menu shortcuts with the Harness icon.
4. **Desktop GUI *(optional)*** — Offers to install the Qt 6 desktop app (`PySide6`) and optionally set it as your default interface.
5. **Local Model *(optional)*** — Offers to download a starter GGUF model from Hugging Face. **Skip this if you only want to use your own API.**

Re-run setup anytime with `harness setup`, repeat benchmarks with `harness bench`, or inspect your environment with `harness doctor`.

---

## Agent Stacks

Pick a built-in stack from the GUI, terminal menu, `harness settings`, or `--stack <id>`:

```text
Solo:       Owner ──▶ Solo

Dual:       Owner ──▶ Dual Chief (verifies) ──▶ worker (executes)

Full Team:  Owner ──▶ Chief ──▶ developer | reviewer | researcher | writer
```

| Stack | Flag | Active Agents | Best For |
| :--- | :--- | :--- | :--- |
| **Solo** | `--stack solo` | `Solo` (read, edit, shell, web) | Fast end-to-end tasks with the largest context window |
| **Dual** | `--stack dual` | `Dual Chief` (read-only scope & verify) + `worker` (edits, shell, web) | Lightweight builder/verifier loop |
| **Full Team** *(default)* | `--stack team` | `Chief` + `developer` + `reviewer` + `researcher` + `writer` | Separated planning, coding, diff review, web research, and Word/PDF generation |

The **`Prompter`** (delegation prompt drafting) and **`Session Trace`** (read-only run audits) utility agents are available across all three stock stacks.

- **Execution Modes (`--exec-mode focused|parallel`)**:
  - **Focused**: Uses 1 local inference slot for maximum context window and runs agents sequentially.
  - **Parallel**: Requests 2+ llama.cpp slots (when memory allows) so agents can run concurrently.
- **Custom Stacks (GUI & CLI)**: Build your own team with per-agent model or API routing via **Manage Stacks...** in the Desktop GUI or pressing **`c`** in the terminal menu. Custom stacks are saved privately to `~/.config/opencode/custom-stacks.json` and launched with `--stack <custom-id>`.

> For full agent roles, temperatures, token budgets, and permission matrices, see [PROJECT.md](PROJECT.md).

---

## Local Model Catalog

Harness includes **53 curated GGUF models across 7 tiers**, downloaded **on demand** from Hugging Face (none are bundled with the repo) to `~/AI/models` by default. Multi-shard GGUF downloads are handled automatically for large models.

| Tier | Parameters | Download Size | Typical Fit | Models |
| :--- | :---: | :---: | :--- | :---: |
| **Tier 1 — Tiny** | 1B – 2.3B | 0.7 – 3.0 GiB | Any CPU laptop (8 GB RAM) | 5 |
| **Tier 2 — Small** | 3B – 4.5B | 1.8 – 7.0 GiB | Fast CPU / small GPU (8–16 GB) | 4 |
| **Tier 3 — Medium** | 7B – 8.2B | 4.4 – 4.8 GiB | 8 GB GPU or 16 GB RAM | 6 |
| **Tier 4 — Mid** | 9B – 16B | 5.4 – 9.7 GiB | 12–16 GB GPU or 16–32 GB RAM | 12 |
| **Tier 5 — Large** | 20B – 35B | 8.8 – 34.8 GiB | 16–24 GB+ GPU or 32–64 GB RAM | 14 |
| **Tier 6 — XL** | 36B – 119B | 28.1 – 46.2 GiB | High-VRAM / multi-GPU / 64 GB+ | 5 |
| **Tier 7 — Frontier** | 120B – 671B | 58.7 – 357.6 GiB | Workstation / multi-GPU / high-RAM *(multi-shard GGUF)* | 7 |

<details>
<summary><strong>Browse all 53 built-in model IDs</strong></summary>

- **Tier 1 — Tiny (1B–2.3B):** `llama-3.2-1b`, `lfm2-1.2b`, `qwen3-1.7b`, `aion-1.0-instruct`, `gemma-4-e2b`
- **Tier 2 — Small (3B–4.5B):** `qwen2.5-coder-3b`, `phi-4-mini`, `qwen3-4b`, `gemma-4-e4b`
- **Tier 3 — Medium (7B–8.2B):** `qwen2.5-coder-7b`, `deepseek-r1-qwen-7b`, `deepseek-r1-0528-qwen3-8b`, `deepseek-r1-llama-8b`, `llama-3.1-8b`, `qwen3-8b`
- **Tier 4 — Mid (9B–16B):** `qwen3.5-9b`, `ornith-1.5-9b`, `mimo-v2.6-9b`, `gemma-4-12b`, `gemma-3-12b`, `mistral-nemo-12b`, `ministral-3-14b`, `qwen2.5-coder-14b`, `qwen3-14b`, `phi-4-14b`, `deepseek-r1-qwen-14b`, `deepseek-coder-v2-lite`
- **Tier 5 — Large (20B–35B):** `gpt-oss-20b`, `codestral-22b`, `devstral-small-2-24b`, `mistral-small-3.1-24b`, `gemma-4-26b-a4b`, `inkling-2-mini`, `qwen3.8-27b-iq3`, `qwen3.8-27b-q4`, `qwen3-coder-30b-a3b`, `muse-glimmer-1.5-30b`, `gemma-4-31b`, `deepseek-r1-qwen-32b`, `qwen4-35b`, `qwen3.5-35b-a3b`
- **Tier 6 — XL (36B–119B):** `nemotron-super-49b`, `llama-3.3-70b`, `deepseek-r1-llama-70b`, `qwen2.5-72b`, `qwen3-coder-next-80b`
- **Tier 7 — Frontier (120B+):** `gpt-oss-120b`, `qwen3.5-122b-a10b`, `mistral-large-123b`, `minimax-m2.5`, `qwen3-235b-a22b`, `qwen3-coder-480b`, `deepseek-r1-0528-671b`

</details>

Browse and install models from the GUI (**Models & Diagnostics**), the main menu, or `harness models`. Add private or custom GGUF entries in `~/.config/opencode/custom-models.json`. Each model carries its own upstream license on Hugging Face.

> [!NOTE]
> If `HF_TOKEN` or `HUGGING_FACE_HUB_TOKEN` is set in your environment, Harness automatically attaches it to Hugging Face downloads.

---

## Bring Your Own API *(optional)*

Save one or more OpenAI-compatible endpoints (Base URL, API key, model ID, and friendly name) in **Settings** (`harness settings` or the Desktop GUI). Use them in two modes:

- **Hybrid (`harness api`)** — Offloads `developer` (Full Team) or `worker` (Dual) to your saved API while keeping all other agents local. *(In Solo mode, runs fully on the API.)*
- **Cloud (`harness cloud`)** — Routes **all** active agents to your saved API profile with no local model or `llama.cpp` server required.

Credentials are stored **outside the repo** in `~/.config/opencode/api-profiles.json` (mode `600` on Linux), with the default profile mirrored to `~/.config/opencode/cloud-coder.env`.

---

## Desktop GUI & Local API Server

### Desktop App Tabs

Enable the Qt 6 desktop app during first-run setup or anytime via `harness settings` → **Interface**:

| Tab | What It Does |
| :--- | :--- |
| **Launch** | Pick project, agent stack, execution/run mode, local model or API profile; build custom stacks; copy CLI commands or **Copy Bug Report** |
| **Agents** | Inspect and edit agents, create new ones (deny-by-default), manage skills, and edit `.md` definitions directly |
| **Schedules** | Create, edit, enable/disable, delete, inspect logs, and sync OS-scheduled Harness tasks |
| **Models & Diagnostics** | Browse & download all 53 models (plus custom Hugging Face GGUFs), run `harness doctor` and hardware benchmarks |
| **Local API** | Host any installed local model as an OpenAI-compatible HTTP endpoint |
| **Settings** | Manage defaults, saved API profiles, compute mode, and folders |

### Hosting a Local API Server (`harness serve`)

Serve any installed local GGUF model to external tools (IDEs, scripts, LAN machines):

```bash
harness serve --model <id> --host 127.0.0.1 --port 8080
```

| Flag | Description |
| :--- | :--- |
| `--model <id>` | Installed model to serve *(defaults to your default local model)* |
| `--host` | `127.0.0.1` *(default, local machine only)* or `0.0.0.0` *(LAN / VMs)* |
| `--port` | Port to listen on *(default: `8080`)* |
| `--api-key <key>` | Optional bearer token *(strongly recommended when binding `0.0.0.0`)* |
| `--ctx-size <tokens>` | Context window override *(default: hardware recommendation)* |
| `--compute auto\|gpu\|combined\|cpu` | Override saved compute mode for this server |

---

## Scheduled Tasks (OS Timers)

Run recurring or one-shot Harness prompts unattended using native OS timers—no background Harness daemon required:

- **Desktop GUI:** Open the **Schedules** tab to create, edit, enable/disable, delete, sync, and inspect logs for scheduled tasks. Use the **Schedule timer active** checkbox to pause all OS timers without deleting saved schedules.
- **CLI (`harness schedule`):** Manage tasks from the terminal with `harness schedule list`, `show <id>`, `add`, `edit <id>`, `enable <id>`, `disable <id>`, `delete <id> --yes`, `logs <id>`, `sync`, `pause`, `resume`, or `run <id>`.
- **Natural-Language Scheduling:** Ask `Chief`, `Dual Chief`, or `Solo` to schedule a task; they load the `schedule-management` skill and invoke the scoped `harness-schedule` wrapper (which intentionally forbids `run` to prevent recursive agent loops).
- **OS Backends:** Uses `systemd --user` timers with a `crontab` fallback on Linux, and Windows Task Scheduler on Windows.
- **Unattended Guardrails:** Choose per schedule between **Background** (`hidden`, `minimized`, or `open` agent window) and **Active session only** (skips cleanly unless a Harness session is open). Also includes project trust gate, `question` tool denied, per-schedule step (`--max-steps`, default `30`) and timeout (`--timeout`, default `20` min) caps, per-schedule lock to prevent overlapping runs, redacted log output, and single shared `llama.cpp` server reuse.

---

## CLI Reference

On Windows, replace `harness` with `Harness.bat` (e.g., `Harness.bat serve`, `Harness.bat update`).

| Command | Description |
| :--- | :--- |
| `harness` | Open interactive menu *(auto-runs setup on first launch)* |
| `harness local` | Launch 100% local mode *(API disabled)* |
| `harness api` | Launch hybrid mode *(saved API coder + local team)* |
| `harness cloud` | Launch full API mode *(no local server)* |
| `harness serve` | Host an OpenAI-compatible Local API server |
| `harness schedule` | Create, manage, inspect logs, and sync OS-scheduled Harness tasks |
| `harness setup` | Run or re-run the first-run setup wizard |
| `harness models` | Browse and download local models from Hugging Face |
| `harness test` / `bench` | Hardware check and local model speed benchmarks |
| `harness doctor` | Environment, hardware profile, and model diagnostics |
| `harness settings` | Manage API profiles, stack, execution/compute mode, interface, and folders |
| `harness bug [message]` | Generate and copy a redacted diagnostic report for GitHub Issues |
| `harness update` | Check for and apply updates from git `origin` |
| `harness wipe-traces` | Permanently delete saved OpenCode session traces *(all, or `--dir <path>`)* |

<details>
<summary><strong>Common CLI Flags</strong></summary>

| Flag | Purpose |
| :--- | :--- |
| `--dir <path>` / `--project <path>` | Target project directory |
| `--stack <solo\|dual\|team\|custom-id>` | Select agent stack |
| `--exec-mode <focused\|parallel>` | Sequential (max context) or concurrent agents |
| `--local-model <id>` | Override active local model for this run |
| `--api-profile <name>` | Choose saved API profile for `api` / `cloud` |
| `--api-model <id>` | Override that profile's model ID |
| `--cli` | Open terminal menu even if Desktop GUI is default |
| `-y` / `--yes` | Skip confirmation prompts for `serve`, `update`, `wipe-traces` |
| `--pause-on-error` | Wait for Enter on non-zero exit (TTY only) |

*Note: Custom per-agent routes override `local`/`api`/`cloud` modes and API flags.*

</details>

---

## Privacy & Security

- **Zero background telemetry.** Harness never phones home with usage analytics.
- **No silent cloud fallback.** Inference stays local unless you explicitly choose `api`, `cloud`, or a custom per-agent API route.
- **Optional 24-hour update check.** On startup, Harness checks `origin` via `git ls-remote` at most once every 24 hours to show update status (no personal data sent). Disable in **Settings** or set `HARNESS_NO_UPDATE_CHECK=1`.
- **Keyless web research MCPs.** Web-capable agents use pinned `duckduckgo` and `fetch` MCP servers via `uvx` (plus built-in `webfetch`). Third-party sites follow their own policies.
- **Local redacted bug reports.** `harness bug "what went wrong"` (or **Copy Bug Report** in the GUI) generates diagnostics locally with no network calls and redacts keys, paths, URLs, and emails—review before pasting into a [GitHub Issue](https://github.com/auzzie98/harness/issues/new).
- **User-account authority.** Agents with shell access (`Solo`, `worker`, `developer`) can do anything your OS user account can. Permission rules are role guardrails, not an OS sandbox.

---

## Standalone Windows `Harness.exe` *(optional)*

Build a single-file Windows launcher with the Harness icon via PyInstaller:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build-windows-exe.ps1
```

Keep `Harness.exe` in the root Harness directory alongside `.opencode/`, `opencode.jsonc`, `AGENTS.md`, `brain/`, `assets/`, and `bin/`.

---

## Documentation & License

- **Architecture & Agent Matrix:** [PROJECT.md](PROJECT.md)
- **Bug Reports & Feedback:** [Open a GitHub Issue](https://github.com/auzzie98/harness/issues/new)
- **License:** [MIT](LICENSE)
