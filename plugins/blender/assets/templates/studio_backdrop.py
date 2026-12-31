"""Studio cyclorama backdrop and 3-point area light rig. Blender 4.x / 5.x. CC0 1.0."""
import math

import bpy
from mathutils import Vector

# Marks studio objects so framing helpers can skip them.
STUDIO_TAG = "harness_studio"


def _link(obj, collection):
    obj[STUDIO_TAG] = True
    (collection or bpy.context.scene.collection).objects.link(obj)
    return obj


def create_backdrop(target=(0.0, 0.0, 0.0), size=2.0, floor_z=None,
                    color=(0.6, 0.6, 0.62), segments=24, collection=None):
    """Curved sweep: floor toward -Y, wall at +Y. `size` is the subject's largest dimension."""
    target = Vector(target)
    floor_z = target.z - size / 2 if floor_z is None else floor_z
    half_width, front, back = size * 6, size * 6, size * 3
    radius, height = size * 1.5, size * 6

    profile = [(-front, 0.0)]
    for i in range(segments + 1):
        angle = math.pi / 2 * i / segments
        profile.append((back - radius + radius * math.sin(angle), radius - radius * math.cos(angle)))
    profile.append((back, height))

    verts = []
    for y, z in profile:
        verts.append((target.x - half_width, target.y + y, floor_z + z))
        verts.append((target.x + half_width, target.y + y, floor_z + z))
    faces = [(i * 2, i * 2 + 1, i * 2 + 3, i * 2 + 2) for i in range(len(profile) - 1)]

    mesh = bpy.data.meshes.new("Studio_Backdrop")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    for polygon in mesh.polygons:
        polygon.use_smooth = True

    material = bpy.data.materials.new("Studio_Backdrop")
    if not material.node_tree:
        material.use_nodes = True
    for node in material.node_tree.nodes:
        if node.type == "BSDF_PRINCIPLED":
            node.inputs["Base Color"].default_value = (*color, 1.0)
            node.inputs["Roughness"].default_value = 0.9
    mesh.materials.append(material)

    return _link(bpy.data.objects.new("Studio_Backdrop", mesh), collection)


def create_area_light(name, location, target, energy, size, color=(1.0, 1.0, 1.0), collection=None):
    """Disk area light aimed at `target`."""
    data = bpy.data.lights.new(name, type="AREA")
    data.shape = "DISK"
    data.size = size
    data.energy = energy
    data.color = color
    light = _link(bpy.data.objects.new(name, data), collection)
    light.location = location
    light.rotation_euler = (Vector(target) - Vector(location)).to_track_quat("-Z", "Y").to_euler()
    return light


def create_three_point_rig(target=(0.0, 0.0, 0.0), size=2.0, strength=1.0, collection=None):
    """Key, fill, and rim lights for a camera on the -Y side."""
    target = Vector(target)
    # name: (offset in subject sizes, watts per size squared, light size in subject sizes, color)
    lights = {
        "Studio_Key": ((-1.6, -1.8, 1.6), 75.0, 1.2, (1.0, 0.96, 0.92)),
        "Studio_Fill": ((2.0, -1.4, 0.6), 28.0, 2.0, (0.92, 0.95, 1.0)),
        "Studio_Rim": ((1.0, 1.8, 1.8), 90.0, 0.8, (1.0, 1.0, 1.0)),
    }
    return [
        create_area_light(name, target + Vector(offset) * size, target,
                          watts * size * size * strength, light_size * size, color, collection)
        for name, (offset, watts, light_size, color) in lights.items()
    ]


def create_studio_setup(target=(0.0, 0.0, 0.0), size=2.0, floor_z=None, strength=1.0, collection=None):
    """Backdrop plus 3-point rig. Returns (backdrop, [key, fill, rim])."""
    backdrop = create_backdrop(target, size, floor_z, collection=collection)
    lights = create_three_point_rig(target, size, strength, collection)
    return backdrop, lights
