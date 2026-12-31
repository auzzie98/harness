"""Auto-framed camera with a 360 degree turntable. Blender 4.x / 5.x. CC0 1.0."""
import math

import bpy
from mathutils import Vector

GEOMETRY = {"MESH", "CURVE", "SURFACE", "META", "FONT"}


def _subjects(target):
    if target is None:
        objects = bpy.context.scene.objects
    elif isinstance(target, bpy.types.Collection):
        objects = target.all_objects
    elif isinstance(target, bpy.types.Object):
        objects = [target, *target.children_recursive]
    else:
        objects = target
    # "harness_studio" is set by studio_backdrop.py.
    return [o for o in objects if o.type in GEOMETRY and not o.get("harness_studio")]


def bounds(objects):
    """World-space (center, bounding-sphere radius) of the objects' bounding boxes."""
    bpy.context.view_layer.update()
    points = [o.matrix_world @ Vector(corner) for o in objects for corner in o.bound_box]
    if not points:
        raise ValueError("No geometry to frame")
    low = Vector([min(p[i] for p in points) for i in range(3)])
    high = Vector([max(p[i] for p in points) for i in range(3)])
    return (low + high) / 2, max((high - low).length / 2, 1e-4)


def _new_object(name, data, location=(0.0, 0.0, 0.0)):
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    obj.location = location
    return obj


def create_turntable(target=None, frames=120, lens=65.0, elevation=18.0, margin=1.1,
                     track_to=True, orbit="camera"):
    """Frame `target` (Object, Collection, list, or None for all geometry) and animate one turn.

    orbit="camera" circles the camera around the subject.
    orbit="subject" keeps the camera still and spins the subject by parenting its
    root objects to a pivot, so backdrops and lights stay put.
    Set the render resolution first. Returns (camera, pivot).
    """
    if orbit not in {"camera", "subject"}:
        raise ValueError('orbit must be "camera" or "subject"')
    scene = bpy.context.scene
    subjects = _subjects(target)
    center, radius = bounds(subjects)

    data = bpy.data.cameras.new("Turntable_Camera")
    data.lens = lens
    # data.angle spans the longer image side; fit the sphere to the shorter one.
    width = scene.render.resolution_x * scene.render.pixel_aspect_x
    height = scene.render.resolution_y * scene.render.pixel_aspect_y
    half_angle = math.atan(math.tan(data.angle / 2) * min(width, height) / max(width, height))
    distance = radius / math.sin(half_angle) * margin
    data.clip_start = max(distance - radius * 2, radius * 0.01)
    data.clip_end = max(distance * 20, 100.0)

    tilt = math.radians(elevation)
    offset = Vector((0.0, -math.cos(tilt), math.sin(tilt))) * distance

    pivot = _new_object("Turntable_Pivot", None, center)
    camera = _new_object("Turntable_Camera", data)
    camera.rotation_euler = (math.pi / 2 - tilt, 0.0, 0.0)
    bpy.context.view_layer.update()

    if orbit == "camera":
        camera.parent = pivot
        camera.location = offset
    else:
        camera.location = center + offset
        # Parent only the topmost ancestors so empties and armature rigs stay intact.
        roots = set()
        for obj in subjects:
            while obj.parent:
                obj = obj.parent
            roots.add(obj)
        for obj in roots:
            world = obj.matrix_world.copy()
            obj.parent = pivot
            obj.matrix_parent_inverse = pivot.matrix_world.inverted()
            obj.matrix_world = world

    if track_to:
        aim = _new_object("Turntable_Target", None, center)
        constraint = camera.constraints.new("TRACK_TO")
        constraint.target = aim
        constraint.track_axis = "TRACK_NEGATIVE_Z"
        constraint.up_axis = "UP_Y"

    # One key per frame gives constant speed without touching version-specific F-curve APIs.
    for frame in range(1, frames + 1):
        pivot.rotation_euler.z = math.tau * (frame - 1) / frames
        pivot.keyframe_insert("rotation_euler", index=2, frame=frame)

    scene.frame_start, scene.frame_end = 1, frames
    scene.frame_set(1)
    scene.camera = camera
    return camera, pivot
