"""Reusable Principled BSDF materials using Blender 4.x / 5.x socket names. CC0 1.0."""
import bpy


def _set(bsdf, name, value):
    if name in bsdf.inputs:
        bsdf.inputs[name].default_value = value


def _material(name, color, **inputs):
    """Get or rebuild material `name`. Returns (material, bsdf)."""
    material = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    if not material.node_tree:
        material.use_nodes = True
    nodes = material.node_tree.nodes
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    output.location = (300, 0)
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    material.node_tree.links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    _set(bsdf, "Base Color", (*color, 1.0))
    for key, value in inputs.items():
        _set(bsdf, key.replace("_", " "), value)
    material.diffuse_color = (*color, 1.0)
    return material, bsdf


def brushed_metal(name="HX_BrushedMetal", color=(0.56, 0.57, 0.58), roughness=0.38):
    return _material(name, color, Metallic=1.0, Roughness=roughness, Anisotropic=0.7)[0]


def matte_ceramic(name="HX_MatteCeramic", color=(0.8, 0.76, 0.7), roughness=0.7):
    return _material(name, color, Roughness=roughness, Coat_Weight=0.15, Coat_Roughness=0.3)[0]


def frosted_glass(name="HX_FrostedGlass", color=(0.82, 0.9, 0.92), roughness=0.35):
    material = _material(name, color, Roughness=roughness, IOR=1.45, Transmission_Weight=1.0)[0]
    # EEVEE needs this for see-through refraction; Cycles ignores it.
    for attribute in ("use_raytrace_refraction", "use_screen_refraction"):
        if hasattr(material, attribute):
            setattr(material, attribute, True)
    return material


def stylized_wood(name="HX_StylizedWood", light=(0.42, 0.2, 0.07), dark=(0.16, 0.065, 0.02),
                  grain_scale=6.0):
    """Procedural grain along local X. Bake to an image before GLB/FBX export."""
    material, bsdf = _material(name, light, Roughness=0.55)
    nodes, links = material.node_tree.nodes, material.node_tree.links

    coordinates = nodes.new("ShaderNodeTexCoord")
    mapping = nodes.new("ShaderNodeMapping")
    noise = nodes.new("ShaderNodeTexNoise")
    ramp = nodes.new("ShaderNodeValToRGB")
    for x, node in ((-900, coordinates), (-700, mapping), (-500, noise), (-300, ramp)):
        node.location = (x, 0)

    mapping.inputs["Scale"].default_value = (0.15, 1.0, 1.0)
    noise.inputs["Scale"].default_value = grain_scale
    noise.inputs["Detail"].default_value = 3.0
    ramp.color_ramp.elements[0].position = 0.4
    ramp.color_ramp.elements[0].color = (*dark, 1.0)
    ramp.color_ramp.elements[1].position = 0.6
    ramp.color_ramp.elements[1].color = (*light, 1.0)

    links.new(coordinates.outputs["Object"], mapping.inputs["Vector"])
    links.new(mapping.outputs["Vector"], noise.inputs["Vector"])
    # Index 0: the factor socket's name differs between Blender versions.
    links.new(noise.outputs[0], ramp.inputs[0])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    return material


def rubber(name="HX_Rubber", color=(0.025, 0.025, 0.028)):
    return _material(name, color, Roughness=0.85, Specular_IOR_Level=0.3)[0]


def emissive_accent(name="HX_EmissiveAccent", color=(0.05, 0.6, 1.0), strength=4.0):
    return _material(name, color, Roughness=0.5, Emission_Color=(*color, 1.0),
                     Emission_Strength=strength)[0]


def assign(obj, material):
    """Make `material` the only material on a mesh, curve, or text object."""
    obj.data.materials.clear()
    obj.data.materials.append(material)
    return material
