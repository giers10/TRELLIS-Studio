"""Transfer a textured Metal original to a ReQuad rig in a fresh Blender session."""

import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector


def bounds(obj):
    points = np.asarray([obj.matrix_world @ Vector(p) for p in obj.bound_box])
    return np.asarray([points.min(axis=0), points.max(axis=0)])


def main(folder, original, out, studio):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(studio))
    from mac_requad_bake import select, transfer
    from studio_import import validate_glb

    doc = validate_glb(original)
    bpy.ops.wm.open_mainfile(filepath=str(folder / "model.blend"), load_ui=False, use_scripts=False)
    scene = bpy.context.scene
    targets = [o for o in scene.objects if o.type == "MESH"]
    if len(targets) != 1 or len(targets[0].data.materials) != 1:
        raise ValueError("Expected one textured ReQuad mesh.")
    target = targets[0]
    arm = target.find_armature()
    if arm is None or bpy.data.actions:
        raise ValueError("Use the original automatic rig before adding animation.")
    old_objects = set(scene.objects)
    bpy.ops.import_scene.gltf(filepath=str(original))
    imported = set(scene.objects) - old_objects
    sources = [o for o in imported if o.type == "MESH"]
    if len(sources) != 1 or len(sources[0].data.materials) != 1 or sources[0].find_armature():
        raise ValueError("Expected one unrigged Metal source.")
    source = sources[0]
    bpy.context.view_layer.update()
    box = bounds(target)
    span = float((box[1] - box[0]).max())
    if span <= 0 or np.abs(box - bounds(source)).max() > span * 0.05:
        raise ValueError("Source and rig do not share the same scale and position.")
    result = transfer(doc, source, target, span, lambda: None)
    if result["method"] != "baked":
        raise ValueError("This asset could not be rebaked. Keep its original materials.")
    for obj in imported:
        bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.orphans_purge(do_recursive=True)
    select(arm, target)
    if "FINISHED" not in bpy.ops.export_scene.gltf(
        filepath=str(out / "model.glb"),
        export_format="GLB",
        use_selection=True,
        export_animations=False,
        export_all_influences=True,
        export_skins=True,
        export_materials="EXPORT",
        export_image_format="AUTO",
    ):
        raise ValueError("GLB export failed.")
    select(arm)
    bpy.ops.wm.save_as_mainfile(filepath=str(out / "model.blend"), compress=True, copy=True)


if __name__ == "__main__":
    main(*map(Path, sys.argv[sys.argv.index("--") + 1 :]))
