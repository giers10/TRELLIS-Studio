"""Blender-only, deterministic material transfer for Workshop ReQuad jobs.

Run on the unrigged ReQuad copy after projection and before UniRig. Work on
copies so unsupported materials and failed bakes retain their projected UVs.
"""

import math
import traceback

import bpy
import numpy as np


def compatible(doc):
    """Only unwrap simple opaque PBR with no extra channels or transforms."""
    materials = doc.get("materials", [])
    if len(materials) != 1 or len(doc.get("images", [])) != 2:
        return False
    material = materials[0]
    if (
        material.get("alphaMode", "OPAQUE") != "OPAQUE"
        or material.get("extensions")
        or any(key in material for key in ("normalTexture", "occlusionTexture", "emissiveTexture"))
        or any(material.get("emissiveFactor", []))
    ):
        return False
    pbr = material.get("pbrMetallicRoughness", {})
    if (
        pbr.get("baseColorFactor", [1] * 4) != [1] * 4
        or pbr.get("roughnessFactor", 1) != 1
        or pbr.get("metallicFactor", 1) != 1
    ):
        return False
    refs = [pbr.get(name, {}) for name in ("baseColorTexture", "metallicRoughnessTexture")]
    if not all(
        "index" in ref and not ref.get("texCoord", 0) and not ref.get("extensions") for ref in refs
    ):
        return False
    return all(
        p.get("material") == 0 and "TEXCOORD_0" in p["attributes"] and "COLOR_0" not in p["attributes"]
        for mesh in doc["meshes"]
        for p in mesh["primitives"]
    )


def select(active, *others):
    bpy.ops.object.select_all(action="DESELECT")
    for obj in (active, *others):
        obj.select_set(True)
    bpy.context.view_layer.objects.active = active


def bake_maps(scene, source, target, span, size):
    # Metal's default PBR export stores colour and a separate packed data map.
    graph = source.data.materials[0].node_tree
    inputs = [node for node in graph.nodes if node.type == "TEX_IMAGE" and node.image]
    color = [node for node in inputs if node.image.colorspace_settings.name == "sRGB"]
    maps = [node for node in inputs if node.image.colorspace_settings.name == "Non-Color"]
    if len(color) != 1 or len(maps) != 1:
        raise ValueError("This transfer expects a Metal colour map and metallic-roughness map.")
    emission = graph.nodes.new("ShaderNodeEmission")
    output = next(n for n in graph.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output)
    graph.links.new(emission.outputs[0], output.inputs["Surface"])
    material = bpy.data.materials.new("Workshop PBR")
    if material.node_tree is None:
        material.use_nodes = True
    material.use_backface_culling = source.data.materials[0].use_backface_culling
    target.data.materials[0] = material
    nodes, links = material.node_tree.nodes, material.node_tree.links
    bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 1
    scene.cycles.seed = 0
    scene.cycles.use_animated_seed = False
    scene.render.threads_mode = "FIXED"
    scene.render.threads = 4
    select(target, source)
    baked = []
    for label, texture in [("Base Color", color[0]), ("Metallic Roughness", maps[0])]:
        graph.links.new(texture.outputs["Color"], emission.inputs["Color"])
        image = bpy.data.images.new(label, width=size, height=size, alpha=False)
        image.colorspace_settings.name = texture.image.colorspace_settings.name
        image.file_format = "PNG"
        node = nodes.new("ShaderNodeTexImage")
        node.location = (-750, 250 - 350 * len(baked))
        node.image = image
        nodes.active = node
        result = bpy.ops.object.bake(
            type="EMIT",
            use_selected_to_active=True,
            use_clear=True,
            cage_extrusion=span * 0.010,
            max_ray_distance=span * 0.035,
            margin=max(4, size // 256),
            margin_type="EXTEND",
        )
        if "FINISHED" not in result:
            raise RuntimeError("Blender did not finish baking " + label)
        image.pack()
        if not image.packed_file:
            raise RuntimeError("Blender did not pack the new map.")
        baked.append(node)
    links.new(baked[0].outputs["Color"], bsdf.inputs["Base Color"])
    split = nodes.new("ShaderNodeSeparateColor")
    split.location = (-425, -100)
    links.new(baked[1].outputs["Color"], split.inputs["Color"])
    links.new(split.outputs["Green"], bsdf.inputs["Roughness"])
    links.new(split.outputs["Blue"], bsdf.inputs["Metallic"])


def unwrap_and_bake(scene, source, target, span, size):
    select(target)
    mesh = target.data
    while mesh.uv_layers:
        mesh.uv_layers.remove(mesh.uv_layers[0])
    mesh.uv_layers.new(name="UVMap")
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.mark_seam(clear=True)
    status = bpy.ops.uv.smart_project(
        angle_limit=math.radians(66),
        island_margin=0.006,
        area_weight=0.5,
        correct_aspect=True,
        scale_to_bounds=False,
        margin_method="ADD",
    )
    bpy.ops.object.mode_set(mode="OBJECT")
    uv = np.empty((len(mesh.loops), 2), dtype=np.float32)
    mesh.uv_layers.active.uv.foreach_get("vector", uv.ravel())
    if "FINISHED" not in status or not np.isfinite(uv).all() or min(np.ptp(uv, axis=0)) < 0.01:
        raise ValueError("Blender did not produce usable UVs.")
    bake_maps(scene, source, target, span, size)


def transfer(doc, source, target, span, progress):
    if not source.data.uv_layers:
        return {"method": "none"}
    if not compatible(doc) or len(source.data.materials) != 1 or len(target.data.materials) != 1:
        return {"method": "projected"}
    material = source.data.materials[0]
    if material is None or material.node_tree is None:
        return {"method": "projected"}
    textures = [
        node.image for node in material.node_tree.nodes if node.type == "TEX_IMAGE" and node.image
    ]
    if (
        len(textures) != 2
        or not all(0 < min(i.size) <= max(i.size) <= 8192 for i in textures)
        or len(source.data.uv_layers) != 1
    ):
        return {"method": "projected"}
    size = max(max(i.size) for i in textures)
    original = target.data
    progress()
    try:
        # Keep the projected mesh and unmodified donor material until both maps succeed.
        target.data = original.copy()
        source.data.materials[0] = material.copy()
        unwrap_and_bake(bpy.context.scene, source, target, span, size)
        if len(target.data.vertices) != len(original.vertices) or len(target.data.polygons) != len(
            original.polygons
        ):
            raise ValueError("Unwrapping changed the topology.")
        return {
            "method": "baked",
            "engine": "Blender Cycles CPU",
            "size": size,
            "channels": ["base_color", "roughness", "metallic"],
        }
    except (RuntimeError, ValueError, TypeError, KeyError, OSError, AttributeError, StopIteration):
        traceback.print_exc()
        if bpy.context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        target.data = original
        return {"method": "fallback", "warning": "Material baking failed. Inspect the projected UVs."}
    finally:
        source.data.materials[0] = material
        select(target)
