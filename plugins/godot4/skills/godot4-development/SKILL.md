---
name: plg-godot4-development
description: Build, inspect, run, and troubleshoot Godot 4 games using GDScript, scenes, approved Godot MCP tools, and headless execution.
---

# Godot 4 development

Start in the folder containing `project.godot`. Read the existing configuration, main scene, attached scripts, and input bindings before changing anything. Preserve the project's renderer, file layout, and working mechanics. Keep the first playable version small enough to finish and verify.

## Start a project

For a new project, use this minimal `project.godot`. Replace the title and keep the main scene path in sync with the file on disk. The compatibility renderer suits lightweight 2D games and simple 3D scenes.

```ini
config_version=5

[application]
config/name="Star Scout"
run/main_scene="res://main.tscn"

[display]
window/size/viewport_width=960
window/size/viewport_height=540
window/stretch/mode="canvas_items"

[rendering]
renderer/rendering_method="gl_compatibility"
renderer/rendering_method.mobile="gl_compatibility"
```

Start `main.tscn` with this hierarchy. Attach the game loop to Main and keep actors in separate reusable scenes as they grow.

```ini
[gd_scene format=3]

[node name="Main" type="Node2D"]

[node name="World" type="Node2D" parent="."]

[node name="HUD" type="CanvasLayer" parent="."]

[node name="Score" type="Label" parent="HUD"]
offset_left = 16.0
offset_top = 12.0
text = "Stars 0 / 5"
```

Place the player near the center of the visible playfield. Add solid boundaries and reachable pickups. For 3D, change Main and World to Node3D, add a current Camera3D looking toward the spawn, a DirectionalLight3D, and a StaticBody3D floor with a visible mesh and matching collision. Keep HUD as a CanvasLayer.

Use exact case for `res://` paths. In text scenes, declare external scripts and textures with `[ext_resource]` before referencing their IDs with `ExtResource("...")`. Use `[sub_resource]` and `SubResource("...")` for local shapes. Leave generated import data and `.godot/` to the engine.

## Input and movement

Use Project Settings → Input Map for persistent actions. Reuse existing bindings. For a fresh desktop prototype the built-in `ui_left`, `ui_right`, `ui_up`, and `ui_down` support arrow keys. For a game with menus, define separate gameplay actions so UI navigation cannot move the player.

**Never hand-write JSON dicts (such as `{"type": "Key", "physical_keycode": 65}`) under `[input]` in `project.godot`** — Godot 4 ignores plain dicts there and requires serialized `Object(InputEventKey,...)` syntax. Instead, always register custom actions at runtime in Main's `_ready()` using `InputMap.add_action()` / `InputMap.action_add_event()`.

To add default bindings at runtime, call these helpers from Main's `_ready()`, for example `bind_key(&"move_left", KEY_A)`, `bind_key(&"move_left", KEY_LEFT)`, `bind_mouse(&"shoot", MOUSE_BUTTON_LEFT)`, or `bind_key(&"restart", KEY_R)`. Runtime bindings last for the session and preserve player remaps.

```gdscript
func bind_key(action: StringName, key: Key) -> void:
    if not InputMap.has_action(action):
        InputMap.add_action(action)
    var event := InputEventKey.new()
    event.physical_keycode = key
    if not InputMap.action_has_event(action, event):
        InputMap.action_add_event(action, event)

func bind_mouse(action: StringName, button: MouseButton) -> void:
    if not InputMap.has_action(action):
        InputMap.add_action(action)
    var event := InputEventMouseButton.new()
    event.button_index = button
    if not InputMap.action_has_event(action, event):
        InputMap.action_add_event(action, event)
```

**Collision layers & masks are bitmasks, not layer numbers:** setting `collision_layer = 3` enables Layers 1 AND 2 (`0b11`), NOT Layer 3 (`4`). Always clear to `0` and use `set_collision_layer_value(layer_num, true)` and `set_collision_mask_value(layer_num, true)` so physics and hitbox layers never collide with the wrong actors.

Use `Input.is_action_just_pressed()` for one-shot actions. Read continuous movement in `_physics_process()`. Both character classes use velocity in units per second. Godot applies the physics timestep inside `move_and_slide()`. Multiply acceleration by delta when integrating velocity.

### Top-down 2D

Give Player a CharacterBody2D root, a Sprite2D or Polygon2D, and a CollisionShape2D with a fitted shape. Use floating motion for top-down play. Place walls on a collision layer covered by the player's mask.

```gdscript
extends CharacterBody2D

@export var speed: float = 240.0

func _ready() -> void:
    motion_mode = MOTION_MODE_FLOATING

func _physics_process(_delta: float) -> void:
    var direction := Input.get_vector("ui_left", "ui_right", "ui_up", "ui_down")
    velocity = direction * speed
    move_and_slide()
```

For a platformer, keep grounded motion, set horizontal speed with `Input.get_axis()`, accelerate toward positive Y in the air, and apply negative Y jump speed only while grounded. Add a Camera2D with limits for levels larger than the viewport.

### Grounded 3D

Use a CharacterBody3D with a CapsuleShape3D inside CollisionShape3D and a MeshInstance3D child. Define `jump` before play. This example assumes a fixed camera looking down the negative Z axis. For a rotating camera, transform input by its yaw before assigning horizontal velocity.

```gdscript
extends CharacterBody3D

@export var speed: float = 6.0
@export var jump_speed: float = 6.5
var gravity: float = ProjectSettings.get_setting("physics/3d/default_gravity")

func _physics_process(delta: float) -> void:
    var direction := Input.get_vector("ui_left", "ui_right", "ui_up", "ui_down")
    velocity.x = direction.x * speed
    velocity.z = direction.y * speed
    if not is_on_floor():
        velocity.y -= gravity * delta
    elif Input.is_action_just_pressed("jump"):
        velocity.y = jump_speed
    move_and_slide()
```

## Signals, feedback, and replay

For a coin, use an Area2D with monitoring enabled, a sprite, and a circle collision shape. Set its mask to detect the player layer. Add Player to the `player` group. Attach this script to the area and connect the built-in signal once.

```gdscript
extends Area2D

signal collected
var taken := false

func _ready() -> void:
    body_entered.connect(_on_body_entered)

func _on_body_entered(body: Node2D) -> void:
    if taken or not body.is_in_group(&"player"):
        return
    taken = true
    collected.emit()
    queue_free()
```

For five coins under `World/Coins`, attach the following to Main and include the earlier `bind_key` helper in the same script. Keep the HUD outside World so it stays responsive when gameplay stops.

```gdscript
extends Node2D

@onready var score_label: Label = $HUD/Score
var score := 0
var goal := 0

func _ready() -> void:
    bind_key(&"restart", KEY_R)
    for coin in $World/Coins.get_children():
        coin.connect(&"collected", _on_collected)
        goal += 1
    refresh_hud()

func _on_collected() -> void:
    score += 1
    refresh_hud()
    if score == goal:
        $World.process_mode = Node.PROCESS_MODE_DISABLED
        score_label.text = "All stars collected!  R to replay"

func refresh_hud() -> void:
    score_label.text = "Stars %d / %d   •   Arrows to move   •   R to restart" % [score, goal]

func _unhandled_input(event: InputEvent) -> void:
    if event.is_action_pressed(&"restart"):
        get_tree().reload_current_scene()
```

Use a full-rect Control with margins and containers for a larger HUD. Keep goals, health, and restart instructions readable at small window sizes. For hazards, gate damage with a short Timer, show a hit flash, and handle defeat once. Stop spawning and movement on victory or defeat. Reset timers, health, score, and any persistent autoload state on restart.

## Art and collision

Use the plugin's bundled CC0 SVG starter sprites in `${ASSETS_DIR}/cc0/` (read-only access is granted). Read the chosen SVG and create a project-local copy through permitted edits, for example `res://art/player.svg`. Wait for import before assigning it to a Sprite2D. Keep the project portable by using only project-local resource paths.

| Sprite | Suggested use |
| --- | --- |
| `player.svg`, `enemy.svg` | 64 px actors with forgiving collision shapes |
| `coin.svg`, `heart.svg` | 32 px pickups or TextureRect HUD icons |
| `tile.svg` | 64 px platform top repeated horizontally over StaticBody2D |
| `projectile.svg` | 48 × 24 bolt facing right, rotate with direction.angle() |

All six are CC0. For custom shapes, use Polygon2D or `_draw()` with `queue_redraw()` when visuals change. For 3D, combine BoxMesh, SphereMesh, and CapsuleMesh with StandardMaterial3D. Distinguish hazards and rewards by silhouette as well as color. Size collision resources directly and keep physics node scale uniform.

## Approved Godot MCP workflow

Use the session's argument schemas and the intended project root. Distinguish filesystem paths from Godot resource paths as each tool requires.

1. Check `plg-godot4_get_godot_version`. If the root is unclear, use `plg-godot4_list_projects` within the authorized workspace. Inspect the chosen project with `plg-godot4_get_project_info`.
2. For a new scene use `plg-godot4_create_scene`. Add children under the correct parent with `plg-godot4_add_node`. Assign an imported texture with `plg-godot4_load_sprite`. Persist changes with `plg-godot4_save_scene` and inspect the saved scene before further edits.
3. Launch with `plg-godot4_run_project`, inspect `plg-godot4_get_debug_output`, and stop the instance you started with `plg-godot4_stop_project` before relaunching or handing off.

If MCP cannot start, check reported Node, npx, and GODOT_PATH errors. Continue with allowed file edits and shell checks. Never expand permissions or substitute unapproved commands.

## Verification

Run these as **separate, bare `godot4` shell commands** (do NOT wrap them in `cd ... &&`, pipes `|`, `2>&1`, or full binary paths — `godot4` is already on `PATH` in your session, and shell wrappers will be rejected by the allowlist):

```sh
godot4 --version
godot4 --headless --path . --import
godot4 --headless --path . --quit-after 120
```

Run these from the project root; only these exact forms are permitted. For a project in a subdirectory, use the MCP `run_project` and `get_debug_output` tools instead.

Confirm a 4.x version. Inspect exit status and output for parse errors, missing resources, invalid node paths, and script errors even after a successful exit. Fix the first underlying error and repeat affected steps. For invisible actors check camera, transforms, and visibility. For missed contacts check shape resources, layers, masks, monitoring, and signal connections.

The bounded run checks startup for 120 iterations. When interactive access is available, play through movement, contacts, scoring, win or loss, and restart. Check HUD readability and debug output. Use direct observation and file review only. Do not create test suites, test harnesses, or benchmarks.

## Launching for the user

Godot 4 is already installed by the Harness plugin at `${GODOT_PATH}`. Never tell the user to download or install Godot 4 (even if their system `godot` command is Godot 3).

- To launch the game directly during the session, use `plg-godot4_run_project` (and `plg-godot4_stop_project` when done).
- In your handoff report, always give the user the exact copy-pasteable terminal command using the installed binary so it works outside Harness's `PATH`:

```sh
"${GODOT_PATH}" --path <project_dir>
```

Report launch instructions, controls, goal, changed files, verification results, and any unresolved issues. Clearly identify gameplay or platform checks that could not be performed.
