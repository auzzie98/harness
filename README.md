<div align="center">

<img src="assets/harness-header.jpg" alt="Harness — Local-First Multi-Agent Coding Team" width="100%" />

<br />
<br />

# Harness

**Local-first multi-agent coding team built on [OpenCode v2](https://opencode.ai) and [llama.cpp](https://github.com/ggml-org/llama.cpp)**<br />
*One codebase for Linux and Windows · Desktop GUI & Terminal CLI · No usage analytics · No silent cloud fallback*

<br />

[![Status](https://img.shields.io/badge/Status-Early%20Beta-f5a623?style=flat-square&labelColor=131126)](https://github.com/auzzie98/harness/issues/52)
[![Platform](https://img.shields.io/badge/Platform-Linux%20%7C%20Windows-5ff5d0?style=flat-square&labelColor=131126)](https://github.com/auzzie98/harness)
[![Python](https://img.shields.io/badge/Python-3.10%2B-7c5cff?style=flat-square&labelColor=131126)](#prerequisites)
[![Local Models](https://img.shields.io/badge/Local%20Models-53%20%287%20Tiers%29-5ff5d0?style=flat-square&labelColor=131126)](#local-model-catalog)
[![License](https://img.shields.io/badge/License-MIT-7c5cff?style=flat-square&labelColor=131126)](LICENSE)

<p>
  <a href="#download--quick-start"><strong>Quick Start</strong></a> &nbsp;·&nbsp;
  <a href="#known-limitations"><strong>Known Limitations</strong></a> &nbsp;·&nbsp;
  <a href="#walkthrough--screenshots"><strong>Showcase</strong></a> &nbsp;·&nbsp;
  <a href="#agent-stacks"><strong>Agent Stacks</strong></a> &nbsp;·&nbsp;
  <a href="#local-model-catalog"><strong>53 Models</strong></a> &nbsp;·&nbsp;
  <a href="#troubleshooting"><strong>Troubleshooting</strong></a> &nbsp;·&nbsp;
  <a href="#privacy--security"><strong>Privacy &amp; Security</strong></a>
</p>

</div>

> [!WARNING]
> **Early public release.** Harness is usable and actively tested, **but not security-hardened yet**. Do not run it on untrusted repositories or with production keys. [Known limitations](#known-limitations) and open hardening issues are tracked publicly (see pinned issue [#52](https://github.com/auzzie98/harness/issues/52)).

---

## Why Harness?

Harness turns your machine into a structured, role-scoped AI engineering team without locking you into a cloud subscription or collecting usage analytics.

- **Local-First by Default** — Runs on a single shared `llama.cpp` server with hardware-benchmarked GPU, Combined (GPU + RAM), or CPU routing. Ships with **no API keys and no private endpoints** (network is used only for initial setup/downloads, an optional disableable 24-hour update check, keyless web research MCPs, or opt-in BYO-API modes).
- **Desktop GUI + Terminal CLI** — Switch seamlessly between the native Qt 6 desktop app (`PySide6`) and the keyboard-driven terminal menu. Both manage projects, custom stacks, schedules, models, and settings.
- **Role-Based Multi-Agent Teams** — Start fast with **Solo**, use a builder/verifier **Dual** loop, run the **Full Team** (`Chief`, `developer`, `reviewer`, `researcher`, `writer`), or build **Custom Stacks** with per-agent model routing.
- **Role-Scoped Guardrails** — Every agent starts with `* -> deny` and whitelists only the tools and skills its role needs, backed by project-trust prompts and best-effort secret guards. *(Guardrails are not an OS sandbox — see [Known Limitations](#known-limitations).)*
- **53 On-Demand GGUF Models (Up to 671B)** — Ranked for your hardware across 7 tiers—from 1B CPU-friendly models to 120B+ Frontier models with multi-shard GGUF download support.
- **Optional BYO-API (Hybrid or Cloud)** — Plug in any OpenAI-compatible endpoint to offload just the coder (**Hybrid**) or run every agent remotely (**Cloud**) with zero local model required.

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
> `git` is required if you want one-command updates via `harness update` and commit SHA reporting in `harness bug`.

### Prerequisites

| Requirement | Details |
| :--- | :--- |
| **Python 3.10+** | Pre-installed on most Linux distros; `Harness.bat` offers to install Python 3.12 on Windows. |
| **git** *(optional)* | Recommended for cloning and one-command updates (`harness update`). |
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

## Walkthrough & Screenshots

### Full Desktop & CLI Walkthrough (2m 30s)

https://github.com/user-attachments/assets/6aed2304-5e5d-4354-acc6-e38dad8a364c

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
      <p align="center"><strong>Scoped Agents &amp; Skills Editor</strong><br /><sub>Tune temperature, max tokens, role tool permissions, and attached skills—or edit the <code>.md</code> files directly.</sub></p>
    </td>
    <td width="50%" valign="top">
      <img src="assets/showcase/cli-03-models.png" alt="Hardware-Ranked Offline Model Catalog" width="100%" />
      <p align="center"><strong>Hardware-Ranked Model Catalog (53 Models)</strong><br /><sub>Filter by hardware fit or tier (<code>t1</code> Tiny through <code>t7</code> Frontier 120B+) with download size, compute mode, and estimated speed.</sub></p>
    </td>
  </tr>
</table>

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
| **Solo** *(default)* | `--stack solo` | `Solo` (read, edit, shell, web) | Fast end-to-end tasks with the largest context window |
| **Dual** | `--stack dual` | `Dual Chief` (read-only scope & verify) + `worker` (edits, shell, web) | Lightweight builder/verifier loop |
| **Full Team** | `--stack team` | `Chief` + `developer` + `reviewer` + `researcher` + `writer` | Separated planning, coding, diff review, web research, and Word/PDF generation |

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

**Where generation runs:** with the backend set to `auto` (the default), `gen3d` and `genaudio` can send your prompt or input files to a configured cloud provider when no local model is ready. Set the backend to `local` in the plugin settings to prevent that. Local Only mode also blocks cloud providers unless you set the backend to `byo`. Uninstalling a plugin removes its saved keys but keeps its other settings.

**Your own 3D and audio models** (with the `gen3d` / `genaudio` plugins): in **Models & Diagnostics**, pick the 3D or Audio pool and click **Download Custom Model**, or run:

```bash
harness plugins add-model gen3d --id my-props --backend hunyuan3d --task image-to-3d --from ~/models/my-props
harness plugins add-model genaudio --id my-music --backend musicgen --task text-to-music --repo owner/name
```

A model must be a checkpoint or fine-tune of a supported family (3D: Hunyuan3D, TRELLIS, TripoSR, SF3D, SPAR3D; audio: Stable Audio, AudioLDM2, MusicGen, Bark, Kokoro), in the same file layout as the original. `harness plugins add-model -h` lists the required files. Entries are saved privately to `~/.config/opencode/custom-media-models.json`.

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
| **Agents** | Inspect and edit agents, create new ones (deny-by-default), delete custom/optional agents, revert default agents without touching custom ones, manage skills, and edit `.md` definitions directly |
| **Schedules** | Create, edit, approve, enable/disable, delete, inspect logs, and sync OS-scheduled Harness tasks |
| **Models & Diagnostics** | Browse & download all 53 models (plus custom Hugging Face GGUFs), run `harness doctor` and hardware benchmarks, re-check downloaded files with **Verify Models** |
| **Local API** | Host any installed local model as an OpenAI-compatible HTTP endpoint |
| **Settings** | Manage defaults, saved API profiles, compute mode, folders, wipe traces, or run a **Factory Reset** |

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

- **Desktop GUI:** Open the **Schedules** tab to create, edit, approve, enable/disable, delete, sync, and inspect logs for scheduled tasks. Use the **Schedule timer active** checkbox to pause all OS timers without deleting saved schedules.
- **CLI (`harness schedule`):** Manage tasks from the terminal with `harness schedule list`, `show <id>`, `add`, `edit <id>`, `approve <id>`, `enable <id>`, `disable <id>`, `delete <id> --yes`, `logs <id>`, `sync`, `pause`, `resume`, `run <id>`, or `stop <id>`.
- **Infinite Mode (Experimental)** — Choose this owner-only schedule and click **Run Now** to start. Each cycle uses a fresh session. Leave **Stop when the project is complete and return to chat** unchecked (default) to keep improving the project until you click **Stop Run** or run `harness schedule stop <id>`. Both modes halt after three consecutive failed cycles.
- **Stop when complete** — Check the box and describe what counts as done in the task. Harness stops when the lead agent explicitly reports that it verified all requested outcomes. A successful cycle alone does not end the project. Review the agent’s evidence in the final chat. To switch modes from the CLI, use `harness schedule edit <id> --stop-when-done` or `--no-stop-when-done`.
- **Stop After This Run** — Finish the current Infinite Mode cycle without starting another. During the pause this ends the loop immediately. **Stop Run** still cancels immediately.
- **Project Tracker** — Open the tab beside **Last Run & Log**. It shows one Markdown checklist, `HARNESS-<schedule-id>.md`, in the project root. Before the file has tasks, you see an unverified draft from the saved prompt. For development work the agent is asked to create the file, group tasks under headings, and change `- [ ]` to `- [x]` as it verifies each task. The bar counts checked tasks and refreshes every two seconds. Checking every item does not stop a run by itself. The file stays with the project when you delete a schedule.
- **Open Project Chat** — Start a fresh interactive session anytime with the saved scope, project directory, agents, models, checklist and recent work history. You can also use `harness schedule chat <id> --project`. Chat waits for your message and leaves the schedule running as before. Ask the agent to record agreed changes in the checklist. To change the saved prompt, edit the schedule and save it.
- **Final chat** — After a successful graceful stop or verified completion, Harness starts normal OpenCode on the last conversation and requests a status report in one additional model turn. The agent then waits for your reply. Background runs try to open a terminal. If none is available, use `harness schedule chat <id> --report` before editing or rerunning the schedule. Omit `--report` to resume without requesting a new report. Cancelled and failed cycles keep their logs without starting chat.
- **Owner Approval for Agent-Created Schedules:** When you ask `Chief`, `Dual Chief`, or `Solo` to schedule a task via the scoped `harness-schedule` wrapper, agent-created or edited schedules are **staged as pending and require explicit owner approval** (`harness schedule approve <id>` or the GUI **Schedules** tab) before they can run unattended. Agents are also blocked from invoking `run` (preventing recursive loops) and cannot edit, delete, or pause existing owner-approved schedules.
- **OS Backends:** Uses `systemd --user` timers with a `crontab` fallback on Linux, and Windows Task Scheduler on Windows.
- **Work history** — Select a saved schedule and open **Work History**, or run `harness schedule history <id>`. Harness keeps up to 100 redacted reports per schedule under `~/.config/opencode/schedule-logs/`. Every run and Infinite Mode cycle receives recent reports for the same project, up to 6,000 characters. Stop, update, and use **Run Now** on the same schedule to resume from those notes. A cancelled session can leave partial work. Agents are told to verify the workspace first. Deleting the schedule removes its history.
- **Editing a running schedule** — In Infinite Mode, save your changes while the current session finishes. The next cycle loads the latest saved agents, models, prompt, and limits after the pause. You don't need to click **Run Now** again. **Stop Run** still cancels immediately.
- **Agents and models** — In **Schedules**, select a stack and click **Choose agents and models**. Keep the primary agent and check the roles you need. Each role can inherit its default, use the shared local model, or use a saved API profile. Click **Fetch models** to query that provider or type a model ID. Roles can share a profile while using different models. These choices apply only to this schedule.
- **Visible runs** — New desktop schedules and existing `--window open` schedules use the OpenCode terminal UI. Scheduled runs disable OpenCode tabs so cycles do not accumulate in your tab strip. Regular chat, including the return to chat after completion, uses your usual tab settings. Infinite Mode reuses one terminal window, starts a fresh session each cycle, and logs the final response. Harness reads the session's completion status from OpenCode v2's local database. Use **Stop Run** to end a run. Choose `--window terminal` for streaming text logs. The CLI defaults to `hidden`, and visible runs fall back to background execution when a terminal cannot be opened.
- **Unattended Guardrails:** Choose per schedule between **Background** (`hidden`, `minimized`, `terminal`, or `open`) and **Active session only** (skips cleanly unless a Harness session is open). Also includes project trust gate, `question` tool denied, per-schedule step (`--max-steps`, default `30`) and timeout (`--timeout`, default `20` min) caps, per-schedule lock to prevent overlapping runs, capped/redacted log output, and single shared `llama.cpp` server reuse.

---

## CLI Reference

On Windows, replace `harness` with `Harness.bat` (e.g., `Harness.bat serve`, `Harness.bat update`).

| Command | Description |
| :--- | :--- |
| `harness` | Open interactive menu *(auto-runs setup on first launch)* |
| `harness local` | Launch local mode *(API disabled)* |
| `harness api` | Launch hybrid mode *(saved API coder + local team)* |
| `harness cloud` | Launch full API mode *(no local server)* |
| `harness serve` | Host an OpenAI-compatible Local API server |
| `harness schedule` | Create, approve, manage, inspect logs, and sync OS-scheduled Harness tasks |
| `harness agents` | List, delete custom/optional agents, or revert all default agents (`list`, `delete <id>`, `revert-defaults`) |
| `harness setup` | Run or re-run the first-run setup wizard |
| `harness models` | Browse and download local models from Hugging Face |
| `harness test` / `bench` | Hardware check and local model speed benchmarks |
| `harness doctor` | Environment, hardware profile, and model diagnostics |
| `harness settings` | Manage API profiles, stack, execution/compute mode, interface, and folders |
| `harness bug [message]` | Generate and copy a redacted diagnostic report for GitHub Issues |
| `harness update` | Check for and apply updates from git `origin` |
| `harness wipe-traces` | Permanently delete saved OpenCode session traces *(all, or `--dir <path>`)* |
| `harness factory-reset` | Reset Harness settings, agents, skills, custom stacks, API profiles, and schedules back to stock defaults *(also removes installed plugins with their settings and saved keys; keeps downloaded models and project folders)* |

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
| `--compute <auto\|gpu\|combined\|cpu>` | Override compute mode (`serve`) |
| `-y` / `--yes` | Skip confirmation prompts, including destructive ones (`factory-reset`, `wipe-traces`, agent/plugin/schedule removal) |
| `--pause-on-error` | Wait for Enter on non-zero exit (TTY only) |

*Note: Custom per-agent routes override `local`/`api`/`cloud` modes and API flags.*

</details>

---

## Known Limitations

Harness is an **early public beta** and is **not security-hardened yet**. Do **not** run it on untrusted repositories or expose production keys/credentials on machines running shell-capable agents.

Current known limitations and residuals (tracked publicly in pinned issue [#52](https://github.com/auzzie98/harness/issues/52)):

- **Guardrails, not an OS sandbox ([#11](https://github.com/auzzie98/harness/issues/11)):** Shell-capable agents (`Solo`, `worker`, `developer`) execute with your OS user account's full authority. Permission rules reduce accidental access, not a determined sandbox escape. Local plugin MCP servers and installers also run under your account, so install only plugins you trust.
- **Best-effort secret guards and redaction:** Secret-file denies, symlink/hardlink checks, write-target checks, and output redaction are actively being hardened and verified, but cannot guarantee protection against renamed/obfuscated secret files or arbitrary host-level commands.
- **Hardening patches awaiting independent VM retest:** Several hardening fixes are already merged on `master` and labeled `hardening` + `awaiting-retest` in [GitHub Issues](https://github.com/auzzie98/harness/issues) pending full VM verification.
- **Supply-chain residuals ([#12](https://github.com/auzzie98/harness/issues/12)):** Built-in Hugging Face catalog entries currently default to `main` without per-file SHA-256 hashes (custom entries support optional revision/SHA-256 pins). Core tool installers (`OpenCode`, `llama.cpp`, `uv`, `Pandoc`, `Typst`) download pinned GitHub releases with verified SHA-256 checksums.
- **Platform & GUI coverage:** Linux and Windows only (macOS is untested). The Qt 6 Desktop GUI (`PySide6`) has lighter automated test coverage than the CLI.
- **No tagged releases yet:** `harness update` currently tracks `origin/master`. ZIP downloads do not include `.git` metadata, so `harness update` is unavailable for ZIP installs.

---

## Privacy & Security

- **No usage analytics.** Harness never collects or sends background usage telemetry.
- **No silent cloud fallback.** Inference stays local unless you explicitly choose `api`, `cloud`, or a custom per-agent API route.
- **Expected network activity:**
  - **Optional 24-hour update check:** Checks `origin` via `git ls-remote` at most once every 24 hours on startup (no personal data sent). Disable in **Settings** or set `HARNESS_NO_UPDATE_CHECK=1`.
  - **Tool & model downloads:** Initial tool installers (`anomalyco/opencode`, `ggml-org/llama.cpp`, `astral-sh/uv`, `jgm/pandoc`, `typst/typst` via pinned GitHub releases) and on-demand Hugging Face GGUF downloads.
  - **Keyless web research MCPs:** Web-capable agents use pinned `duckduckgo` and `fetch` MCP servers via `uvx` (plus built-in `webfetch`). Third-party sites follow their own policies.
- **Local redacted bug reports:** `harness bug "what went wrong"` (or **Copy Bug Report** in the GUI) gathers diagnostics locally with no network calls and redacts keys, paths, URLs, and emails—review before pasting into a [GitHub Issue](https://github.com/auzzie98/harness/issues/new).
- **Vulnerability reporting:** Do not post unpatched exploits or credential bypasses in public issues—see [SECURITY.md](SECURITY.md) for Private Vulnerability Reporting.

---

## Troubleshooting

- **Python 3.10+ missing:**
  - **Linux:** Install with your distro package manager (e.g., `sudo apt install python3`).
  - **Windows:** Double-click `Harness.bat` to use the built-in Python 3.12 installer, or install from [python.org](https://www.python.org/downloads/) with *"Add Python to PATH"* checked.
- **Linux Desktop GUI fails to start (`libEGL.so`, `libGL.so`, `libxkbcommon`, `libxcb`):**
  Install the missing Qt/X11 system libraries on Debian/Ubuntu:
  ```bash
  sudo apt install libegl1 libgl1 libxkbcommon0 libxcb1
  ```
  You can always bypass the GUI and open the terminal menu with `harness --cli`.
- **Model download fails or stalls:**
  Re-run `harness models` to retry (partial downloads are verified before finalizing). If Hugging Face rate-limits you or a model is gated, export `HF_TOKEN=<your_token>` before launching. Check free disk space—Tier 6/7 models require 30–360+ GiB.
- **OpenCode or `llama-server` missing after setup:**
  Run `harness doctor` to inspect detected binary paths, or re-run `harness setup`. If a pinned `llama.cpp` release tag ages out upstream, run `harness update` or install a release manually from [ggml-org/llama.cpp releases](https://github.com/ggml-org/llama.cpp/releases) and place `llama-server` on your `PATH`.
- **Windows PowerShell execution policy blocks `bin\harness.ps1`:**
  Use `.\Harness.bat` instead, or run:
  ```powershell
  powershell -ExecutionPolicy Bypass -File bin\harness.ps1
  ```
- **Broke your settings, agents, or stacks and want a clean slate?**
  - To restore only the 10 stock default agents while keeping your custom agents: click **Revert Default Agents** in the GUI **Agents** tab, or run `harness agents revert-defaults`.
  - To reset everything back to out-of-the-box defaults (restoring default agents & skills, clearing broken settings, custom stacks, API profiles, and schedules—while keeping your downloaded models in `~/AI/models` and your project folders safe): click **Factory Reset...** in GUI **Settings**, choose `r` in `harness settings`, or run `harness factory-reset`.
- **Diagnosing & reporting a bug:**
  1. Run `harness doctor` to check tools, hardware profile, and installed models.
  2. Run `harness bug "short summary of what happened"` (or click **Copy Bug Report** in the Desktop GUI).
  3. Review the redacted report, then paste it into a [GitHub Issue](https://github.com/auzzie98/harness/issues/new/choose).

---

## Uninstall & Cleanup

1. **Stop any OS-scheduled tasks** (if you created schedules):
   ```bash
   harness schedule pause
   # or remove individual schedules with: harness schedule delete <id> --yes && harness schedule sync
   ```
2. **Remove OS shortcuts:**
   - **Linux:** Delete `~/.local/bin/harness` and `~/.local/share/applications/harness.desktop`.
   - **Windows:** Delete the Desktop and Start Menu `Harness` shortcuts.
3. **Delete the Harness folder** (`rm -rf harness` or delete the extracted folder).
4. **Optional — remove config, traces, and downloaded models:**
   - Session traces: run `harness wipe-traces --yes` before deleting the repo.
   - Harness config & saved API profiles: remove `~/.config/opencode/api-profiles.json`, `cloud-coder.env`, `hardware.json`, `custom-stacks.json`, `custom-models.json`, `custom-projects.json`, `trusted-projects.json`, and `schedules.json`.
   - Downloaded GGUF models: delete `~/AI/models` (or your custom models folder from Settings).

---

## Standalone Windows `Harness.exe` *(optional)*

Build a single-file Windows launcher with the Harness icon via PyInstaller:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build-windows-exe.ps1
```

Keep `Harness.exe` in the root Harness directory alongside `.opencode/`, `opencode.jsonc`, `AGENTS.md`, `brain/`, `assets/`, and `bin/`.

---

## Support, Roadmap, Contributing & Security

- **Support expectations:** Early public beta—support is best-effort via [GitHub Issues](https://github.com/auzzie98/harness/issues). Fixes land on `master`; run `harness update` before reporting bugs.
- **Near-term roadmap:**
  - Complete independent VM retests on open `hardening` / `awaiting-retest` issues
  - Expand automated Qt Desktop GUI test coverage alongside Linux & Windows CI
  - Cut tagged beta releases (`v0.1.0-beta.x`) alongside [CHANGELOG.md](CHANGELOG.md)
  - Tighten per-file SHA-256 pinning for built-in Hugging Face catalog models
- **Contributing:** Small, focused PRs are welcome. Run the unit suite before opening a PR (`python3 -m unittest discover -s tests`) and read [PROJECT.md](PROJECT.md) for architecture and least-privilege rules.
- **Security policy:** See [SECURITY.md](SECURITY.md) — please report vulnerabilities privately via [GitHub Security Advisories](https://github.com/auzzie98/harness/security/advisories/new).
- **License:** [MIT](LICENSE)
