# Godot 4 Game Dev

Prebuilt Harness agent stacks for designing, building, reviewing, and debugging playable 2D and 3D games with Godot 4 and GDScript. Supports Linux, Windows, and macOS.

## Install

In **Harness Settings → Plugins**, select **Godot 4 Game Dev** and install it. Or run the following command from a terminal.

```sh
harness plugins install godot4
```

Use Node.js 18 or newer with `npx`. Set `GODOT_PATH` to your Godot 4 executable if needed. The manifest specifies 4.5.1 as the fallback. The approved shell commands also need `godot4` on PATH. No API keys are required. The first MCP launch may download the pinned npm package.

## What you get

- **Godot 4** stack (`1` local slot): runs `plg-godot4-dev` (with the [development skill](skills/godot4-development/SKILL.md)), **Godot Prompter** (with the [prompting skill](skills/godot4-prompting/SKILL.md) to turn rough game ideas into strong Godot 4 prompts), and **Session Trace**.
- **Godot 4 Team** stack (`2` local slots): runs `Chief`, `plg-godot4-dev`, `reviewer`, **Godot Prompter**, and **Session Trace** — an optimal multi-agent Godot build team without a redundant generic `developer`.
- Ten tools from `@coding-solo/godot-mcp@0.1.1` cover project discovery, scene editing, running, and debug output. Headless commands check engine version, import, and startup.
- Six [CC0 SVG sprites](assets/LICENSES.md) provide a player, enemy, coin, terrain tile, projectile, and heart.

Open Harness in your game folder, select **Godot 4** (or **Godot 4 Team**), Tab to **Godot Prompter** to turn a rough game idea into a complete Godot 4 prompt, or ask `plg-godot4-dev` directly: “Build a one-screen coin hunt with arrow keys, a patrolling enemy, three lives, and instant restart. Verify startup and tell me how to play.”

The plugin is [MIT licensed](LICENSE). The bundled sprites are [CC0](assets/LICENSES.md).
