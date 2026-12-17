"""Rejoin exact GLB vertex splits in Workshop's editable Metal companions."""
import bmesh
import numpy as np


def join_seams(objects):
    # Blender's GLB merge option leaves duplicates wherever vertex normals
    # differ. The editable mesh can carry UVs and shading on face corners.
    for obj in objects:
        mesh = obj.data
        if mesh.shape_keys or not mesh.vertices:
            continue
        xyz = np.empty((len(mesh.vertices), 3), dtype=np.float32)
        mesh.vertices.foreach_get('co', xyz.ravel())
        _, first, indices = np.unique(xyz, axis=0, return_index=True, return_inverse=True)
        owner = first[indices.ravel()]
        duplicates = np.flatnonzero(owner != np.arange(len(owner)))
        if not len(duplicates):
            continue
        if obj.vertex_groups:
            def weights(i):
                return {g.group:g.weight for g in mesh.vertices[int(i)].groups if g.weight > 0}
            if any(weights(i) != weights(owner[i]) for i in duplicates):
                continue
        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            bm.verts.ensure_lookup_table()
            targets = {bm.verts[int(i)]:bm.verts[int(owner[i])] for i in duplicates}
            bmesh.ops.weld_verts(bm, targetmap=targets)
            if len(bm.faces) != len(mesh.polygons) or not all(e.is_manifold and e.is_contiguous for e in bm.edges):
                continue
            if not all(v.is_manifold for v in bm.verts):
                continue
            bm.to_mesh(mesh)
            mesh.update()
        finally:
            bm.free()
