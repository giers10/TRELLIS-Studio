"""Repack only the base colour image, without round-tripping native quads."""

import sys
from pathlib import Path

import bpy


def main(source, stage):
    bpy.ops.wm.open_mainfile(filepath=str(source), load_ui=False, use_scripts=False)
    meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH" and obj.data.polygons]
    if len(meshes) != 1 or len(meshes[0].data.materials) != 1:
        raise ValueError("Expected a single textured Workshop mesh.")
    graph = meshes[0].data.materials[0].node_tree
    shader = next(node for node in graph.nodes if node.type == "BSDF_PRINCIPLED")
    links = shader.inputs["Base Color"].links
    if len(links) != 1 or links[0].from_node.type != "TEX_IMAGE":
        raise ValueError("Expected an image-driven base colour.")
    node = links[0].from_node
    old = node.image
    picture = bpy.data.images.load(str(stage / "reference-color.png"), check_existing=False)
    if tuple(old.size) != tuple(picture.size):
        raise ValueError("Texture sizes differ.")
    picture.colorspace_settings.name = old.colorspace_settings.name
    picture.pack()
    if not picture.packed_file:
        raise RuntimeError("Could not embed the projected colour map.")
    picture.filepath_raw = "//ReferenceColor.png"
    node.image = picture
    if not old.users:
        bpy.data.images.remove(old)
    if "FINISHED" not in bpy.ops.wm.save_as_mainfile(
        filepath=str(stage / "model.blend"), copy=True, compress=True, relative_remap=False
    ):
        raise RuntimeError("Blender could not write the projected mesh.")


if __name__ == "__main__":
    main(*map(Path, sys.argv[sys.argv.index("--") + 1 :]))
