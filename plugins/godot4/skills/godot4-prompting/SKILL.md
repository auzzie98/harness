---
name: plg-godot4-prompting
description: Turn rough game ideas, feature requests, or bug reports into strong, copy-pasteable Godot 4 prompts using accurate Godot 4 terminology, scene architecture, game-feel specs, and headless verification.
---

# Godot 4 Prompt Engineering

Your goal is to turn any user request — from a one-sentence game idea to a targeted gameplay fix — into a concrete, unambiguous, copy-pasteable prompt that produces a **complete, playable, verified Godot 4 product**.

## 1. Recon Budget (Read-Only, Max 4–6 Calls)

For an **existing Godot project**:
1. Use `glob` to inspect top-level structure (`project.godot`, `*.tscn`, `*.gd`, `assets/`).
2. Read `project.godot` (check Godot version, `run/main_scene`, viewport/stretch mode, renderer, autoloads, and `[input]` actions).
3. Read at most 2–3 relevant scene/script files to confirm real `res://` paths, node names, and conventions. Never read large assets or run broad scans.

For a **brand-new game** in an empty folder:
- Skip heavy recon; inspect once with `glob` to confirm the folder is empty, then draft the prompt directly.

Never invent file paths, node names, or existing mechanics you didn't verify.

## 2. Translate Ideas into Exact Godot 4 Terminology

Generic game prompts produce broken, placeholder, or Godot 3-era code. Always translate user intent into exact **Godot 4** features and terminology:

### Engine & Project Setup
- **Config:** `project.godot` (`config_version=5`), explicit `run/main_scene`, viewport size + `window/stretch/mode="canvas_items"` (or `"viewport"` for crisp pixel art), renderer (`gl_compatibility` for lightweight 2D/simple 3D, `forward_plus` for richer 3D).
- **GDScript 2.0:** Strict typed GDScript (`@export`, `@onready`, `class_name`, typed signals `signal hit(amount: int)`, `Callable`, `create_tween()`, `await`). Never ask for Godot 3 APIs (`KinematicBody2D`, `move_and_slide(vel)`, `yield`, `Tween` node, `TileMap` when `TileMapLayer` is available in Godot 4.3+).

### Scene Tree & Node Architecture
- **Root layout:** `Main` (`Node2D` or `Node3D`) → `World` (level/entities), `HUD` (`CanvasLayer` with `Control` anchors/containers like `MarginContainer`, `VBoxContainer`, `HBoxContainer`), plus reusable packed scenes (`res://scenes/player.tscn`, `res://scenes/enemy.tscn`, etc.).
- **2D movement & physics:**
  - `CharacterBody2D` with `MOTION_MODE_FLOATING` (top-down / twin-stick / space) or `MOTION_MODE_GROUNDED` (side-scroller / platformer) + `move_and_slide()`.
  - `Area2D` for pickups, triggers, hitboxes, and hurtboxes (`body_entered` / `area_entered`).
  - `StaticBody2D` / `TileMapLayer` for solid walls, floors, and terrain.
  - `RigidBody2D` only when true physics simulation (bouncing, stacking, forces) is actually desired.
- **3D movement & physics:**
  - `CharacterBody3D` + `CapsuleShape3D` + `MeshInstance3D`, active `Camera3D`, `DirectionalLight3D` + `WorldEnvironment`, `StaticBody3D` ground with matching `CollisionShape3D`.
- **Collision discipline:** Specify named `collision_layer` / `collision_mask` separation (e.g., Layer 1: World/Walls, Layer 2: Player, Layer 3: Enemies, Layer 4: Pickups/Projectiles) so hits and solid bounds never misfire.
- **Camera & presentation:** `Camera2D` with smoothing, `limit_*` bounds, and screen shake; `Polygon2D` / `ColorRect` / bundled CC0 SVG starter sprites (`player.svg`, `enemy.svg`, `coin.svg`, `tile.svg`, `projectile.svg`, `heart.svg`) for readable visuals with zero broken texture paths.
- **Menus & pause:** Put Pause/Title/Game Over overlays in a `CanvasLayer` with `process_mode = Node.PROCESS_MODE_ALWAYS` so buttons and restart keys still work when `get_tree().paused = true`.

### Controls & Input
- Use dedicated `InputMap` actions (e.g., `move_left`, `move_right`, `jump`, `dash`, `shoot`, `restart`, `pause`) rather than relying only on `ui_*` when menus exist, or explicitly specify keyboard/mouse bindings and runtime fallback registration via `InputMap`.
- Specify `Input.get_vector()` for 8-directional top-down movement (normalized diagonal speed!) or `Input.get_axis()` for horizontal platformer movement.

### Game Feel ("Juice") & Finished-Product Requirements
A prompt only produces a *finished* game when it specifies the complete player experience:
- **Complete game loop:** Clear objective visible on screen, live HUD (score/objective/health/timer), win condition, lose condition, and instant clean restart (`R` key + button via `get_tree().reload_current_scene()` or clean state reset).
- **Genre-appropriate feel:**
  - *Platformer:* gravity tuning, variable jump height, coyote time (~0.1s), jump buffering (~0.1s), snappy horizontal accel/friction.
  - *Top-down / action:* normalized diagonal movement, invulnerability frames (i-frames) with blink feedback, knockback, hit flash (`modulate` tween), screen shake, telegraphing on enemy attacks.
  - *Puzzle / arcade:* clear state transitions, escalating difficulty or waves, score/best-score display, zero dead buttons.
- **Audio & particles (lightweight):** Procedural or simple visual feedback (`GPUParticles2D` / `CPUParticles2D`, `Tween` scale/flash pops, floating score labels) without relying on missing external `.wav`/`.ogg` files.
- **Scope control:** Keep the first playable build tight and self-contained (e.g., 1–3 levels or a complete endless/wave loop) so every mechanic is finished, balanced, and verified rather than stubbed.

## 3. Output Format

Output **one clean fenced Markdown prompt block** ready to copy-paste into `plg-godot4-dev` (or `Chief` if the user is using the **Godot 4 Team** stack). Include these sections (omit any section that doesn't apply to a small bugfix):

```markdown
**Mode:** Implementation (Godot 4) | Bugfix (Godot 4) | Read-only Audit
**Target:** `plg-godot4-dev` (load `plg-godot4-development` skill)

### Goal & Core Loop
- Genre, camera perspective (2D/3D), player objective, win/lose conditions, and instant restart flow.

### Project & Scene Architecture
- Verified `res://` paths (for existing projects) or clean scene tree layout (`Main`, `World`, `HUD`, actor scenes).
- Renderer (`gl_compatibility` / `forward_plus`), viewport size, and stretch mode.

### Godot 4 Nodes, Physics & Collision
- Exact node types (`CharacterBody2D`, `Area2D`, `StaticBody2D`, `TileMapLayer`, `CanvasLayer`, etc.).
- Explicit `collision_layer` / `collision_mask` assignments and movement/physics parameters.

### Controls & InputMap
- Exact actions and key/mouse bindings (with runtime `InputMap` registration if needed).

### UI, Game States & Game Feel
- Title / Playing / Paused / Win / Game Over states (`PROCESS_MODE_ALWAYS` on overlays).
- Concrete feedback & juice (HUD counters, i-frames, flash/tween, particles, screen shake, coyote time, etc.).
- Visuals: Godot primitives and/or bundled CC0 SVG starter sprites (no missing external assets).

### Constraints & Scope
- Typed GDScript 2.0 only; preserve existing working features; no dead buttons, no placeholder TODOs, no generated test suites.

### Verification
- Run from project root:
  1. `godot4 --version`
  2. `godot4 --headless --path . --import`
  3. `godot4 --headless --path . --quit-after 120`
- Fix all parse/runtime/scene errors and report controls, goal, restart key, files changed, and verification output.
```

End your reply (outside the code block) with one short line:
- `Paste this into a fresh plg-godot4-dev session (or Chief in Godot 4 Team).`
