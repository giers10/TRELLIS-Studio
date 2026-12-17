"""Verify an exported Workshop scene inside disposable background Blender."""

import json
import math
import runpy
import sys
from collections import Counter
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix


def points(obj):
    bpy.context.view_layer.update()
    mesh = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    xyz = np.empty(len(mesh.vertices) * 3, np.float32)
    mesh.vertices.foreach_get("co", xyz)
    if not np.isfinite(xyz).all():
        raise ValueError("Non-finite vertex coordinates in Blender.")
    return xyz.reshape(-1, 3)


def probes(obj, arm, influences):
    """Test a few non-root joints without saving any changes."""
    bpy.context.scene.animation_data_clear()
    arm.animation_data_clear()
    arm.data.pose_position = "POSE"
    base = points(obj)
    threshold = max(float(np.ptp(base, axis=0).max()) * 1e-5, 1e-9)
    results = []
    for name, _ in influences.most_common():
        bone = arm.pose.bones[name]
        if not bone.parent:
            continue
        original = bone.matrix_basis.copy()
        try:
            bone.matrix_basis = original @ Matrix.Rotation(math.radians(12), 4, "X")
            delta = np.linalg.norm(points(obj) - base, axis=1)
            results.append({"bone": name, "vertices_moved": int((delta > threshold).sum())})
        finally:
            bone.matrix_basis = original
        if len(results) >= 3:
            break
    return results


def inspect_mesh(obj):
    mesh = obj.data
    faces = Counter(len(p.vertices) for p in mesh.polygons)
    edges = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("edge_index", edges)
    uses = np.bincount(edges, minlength=len(mesh.edges))
    result = {
        "name": obj.name,
        "vertices": len(mesh.vertices),
        "faces": len(mesh.polygons),
        "triangles": faces[3],
        "quads": faces[4],
        "boundary_edges": int((uses == 1).sum()),
        "edges_with_over_two_faces": int((uses > 2).sum()),
        "loose_edges": int((uses == 0).sum()),
        "uv_maps": len(mesh.uv_layers),
    }
    if faces[4] and len(mesh.polygons) <= 150000:
        from mac_requad_repair import crossing_faces
        result["overlapping_faces"] = len(crossing_faces(mesh))
    arm = obj.find_armature()
    if arm is None:
        return result
    groups = {
        g.index: g.name
        for g in obj.vertex_groups
        if g.name in arm.data.bones and arm.data.bones[g.name].use_deform
    }
    influences = Counter()
    unweighted = 0
    max_error = 0.0
    for vertex in mesh.vertices:
        total = 0.0
        for g in vertex.groups:
            if g.group in groups and g.weight > 0:
                total += g.weight
                influences[groups[g.group]] += g.weight
        unweighted += int(total == 0)
        max_error = max(max_error, abs(total - 1))
    result.update(
        bones=len(arm.data.bones),
        unweighted_vertices=unweighted,
        max_weight_sum_error=max_error,
        joint_tests=probes(obj, arm, influences),
    )
    return result


def main(source, out, renderer):
    sys.path.insert(0, str(renderer.parent))
    bpy.ops.wm.open_mainfile(filepath=str(source / "model.blend"), load_ui=False, use_scripts=False)
    meshes = [
        inspect_mesh(obj)
        for obj in bpy.context.scene.objects
        if obj.type == "MESH" and obj.data.polygons and not obj.hide_render
    ]
    if not meshes:
        raise ValueError("No visible mesh in the Blender file.")
    images = [im for im in bpy.data.images if im.users and im.type == "IMAGE"]
    report = {
        "meshes": meshes,
        "packed_images": sum(bool(im.packed_file) for im in images),
        "external_images": [im.name for im in images if not im.packed_file and im.source == "FILE"],
    }
    (out / "inspection.json").write_text(json.dumps(report, indent=2))
    # This resets the scene and imports the original GLB in its rest pose.
    render = runpy.run_path(str(renderer))
    render["main"](source / "model.glb", out, 800, 800)


if __name__ == "__main__":
    main(*map(Path, sys.argv[sys.argv.index("--") + 1 :]))
