# Blender 3D

Prebuilt Harness agent stacks for modeling, shading, lighting, rendering, validating, and exporting 3D assets and scenes with Blender and Python (`bpy`/`bmesh`). Supports Linux, Windows, and macOS.

## Install

> **Currently disabled.** Harness does not offer this plugin for install, because its agents can run any Python code with your user account's access. If you already installed it, turn it off with `harness plugins disable blender`.

Use Node.js 18 or newer. Set `BLENDER_PATH` to your Blender executable if needed. The manifest specifies 4.5.0 as the fallback, and the templates target Blender 4.x and 5.x. The approved shell commands also need `blender` on PATH. No API keys are required.

Blender scripts and the `plg-blender_execute_blender_code` tool run Python with your user account's authority. Agent permission rules are guardrails, not a sandbox.

## What you get

- **Blender 3D** stack (`1` local slot): runs `Blender Artist` (with the [modeling](skills/blender-modeling/SKILL.md) and [lookdev](skills/blender-lookdev/SKILL.md) skills), **Blender Prompter** (with the [prompting skill](skills/blender-prompting/SKILL.md) to turn rough ideas into strong Blender prompts), and **Session Trace**.
- **Blender 3D Team** stack (`2` local slots): runs **Blender Lead** (with the [direction skill](skills/blender-direction/SKILL.md) to scope specs and coordinate stages), `Blender Artist`, `Blender Lookdev`, `reviewer`, **Blender Prompter**, and **Session Trace**.
- Ten tools from the bundled Blender MCP server cover scene discovery, creation, code execution, preview rendering, export, validation, and launching Blender.
- Three [CC0 Python templates](assets/LICENSES.md) provide a studio backdrop with 3-point lighting, PBR materials, and a turntable camera.

Open Harness in your project folder, select **Blender 3D** (or **Blender 3D Team**), Tab to **Blender Prompter** to turn a rough idea into a complete Blender prompt, or ask `Blender Artist` directly: “Model a ceramic mug on a studio backdrop, render a preview, and export it as GLB.”

## Live watch mode (optional)

Headless background mode is the default. To watch Blender build and shade your scene in real time:

- **In chat:** ask the agent to open Blender in live watch mode (`plg-blender_open_in_blender` with `live: true`).
- **At launch:** start Harness with `BLENDER_LIVE_WATCH=1` to auto-open a live Blender window on the first scene edit.

While active, `create_blend_file`, `execute_blender_code` (`code` or `script_path`), `get_scene_info`, and `validate_scene` run live in the visible window (with auto-reload for external `.blend` saves), while `render_preview` and `export_model` stay headless so rendering never freezes the UI. Close the window or call `plg-blender_stop_blender` to return to headless mode.

The plugin is [MIT licensed](LICENSE). The bundled templates are [CC0](assets/LICENSES.md).
