"""Conservative local repairs on a copy of ReQuad's output, before UV baking."""
from collections import defaultdict

import bmesh
import bpy
from mathutils.bvhtree import BVHTree


def _closed(bm):
    return (bool(bm.faces) and all(e.is_manifold and e.is_contiguous for e in bm.edges)
            and all(v.is_manifold for v in bm.verts))


def _components(bm):
    remaining = set(bm.verts)
    count = 0
    while remaining:
        stack = [remaining.pop()]
        count += 1
        while stack:
            v = stack.pop()
            for edge in v.link_edges:
                other = edge.other_vert(v)
                if other in remaining:
                    remaining.remove(other)
                    stack.append(other)
    return count


def crossing_faces(mesh):
    # Test the actual triangles Blender will export. A diagonal of a concave
    # quad can collide with an existing mesh edge even on a closed BMesh.
    mesh.calc_loop_triangles()
    faces = mesh.loop_triangles
    triangles = [tuple(t.vertices) for t in faces]
    tree = BVHTree.FromPolygons([v.co for v in mesh.vertices], triangles, all_triangles=True)
    bad = set()
    for a, b in tree.overlap(tree):
        if a < b and set(triangles[a]).isdisjoint(triangles[b]):
            bad.update((faces[a].polygon_index, faces[b].polygon_index))
    edges = defaultdict(list)
    for i, (a, b, c) in enumerate(triangles):
        for u, v in ((a, b), (b, c), (c, a)):
            edges[(min(u,v), max(u,v))].append(i)
    for owners in edges.values():
        if len(owners) > 2:
            bad.update(faces[i].polygon_index for i in owners)
    return bad


def _size(bm):
    return max(max(v.co[i] for v in bm.verts) - min(v.co[i] for v in bm.verts)
               for i in range(3))


def _patch(bm, bad, scale, area, budget):
    bm.faces.ensure_lookup_table()
    before = len(bm.faces)
    if bad:
        bmesh.ops.delete(bm, geom=[bm.faces[i] for i in sorted(bad)], context='FACES')
    # Snip pinches and single-face spikes at the cuts until simple loops
    # remain. Bound both the amount removed and the number of passes.
    for _ in range(12):
        if before - len(bm.faces) > budget or not bm.faces:
            return None
        loose = [v for v in bm.verts if not v.is_manifold or len(v.link_faces) < 2]
        if not loose:
            break
        bmesh.ops.delete(bm, geom=loose, context='VERTS')
    else:
        return None
    removed = before - len(bm.faces)
    edges = [e for e in bm.edges if e.is_boundary]
    added = bmesh.ops.holes_fill(bm, edges=edges, sides=32)['faces']
    for f in added:
        if max((v.co-u.co).length for v in f.verts for u in f.verts) > .06 * scale:
            return None
    if sum(f.calc_area() for f in added) > .01 * area:
        return None
    # Preserve all untouched quads. Limit triangulation to larger patches.
    ngons = [f for f in added if len(f.verts) > 4]
    if ngons:
        bmesh.ops.triangulate(bm, faces=ngons)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    return removed, len(added)


def repair(out, src):
    """Apply edits only if a closed, same-component surface passes final checks."""
    source = bmesh.new()
    try:
        source.from_mesh(src.data)
        if not _closed(source):
            return dict(method='skipped', reason='Open or non-manifold input')
    finally:
        source.free()

    original = out.data
    candidate = original.copy()
    detail = dict(method='review')
    try:
        removed = patches = 0
        for attempt in range(6):
            bad = crossing_faces(candidate)
            bm = bmesh.new()
            try:
                bm.from_mesh(candidate)
                if attempt == 0:
                    boundary = sum(e.is_boundary for e in bm.edges)
                    detail.update(boundary_edges_before=boundary, overlapping_faces_before=len(bad))
                    if not bad and _closed(bm):
                        return dict(detail, method='clean')
                    area = sum(f.calc_area() for f in bm.faces)
                    volume = bm.calc_volume()
                    scale = _size(bm)
                    components = _components(bm)
                    budget = int(.04 * len(bm.faces))
                    if not area or not volume or boundary > max(32, budget):
                        break
                elif not bad and _closed(bm):
                    if (abs(sum(f.calc_area() for f in bm.faces) - area) > .01 * area
                            or abs(bm.calc_volume() - volume) > .01 * volume
                            or _components(bm) != components
                            or any(f.calc_area() <= 0 for f in bm.faces)
                            or sum(len(f.verts) == 4 for f in bm.faces) < .8 * len(bm.faces)
                            or candidate.validate(clean_customdata=False)):
                        break
                    out.data = candidate
                    return dict(detail, method='repaired', removed_faces=removed,
                                filled_loops=patches)
                if attempt == 5 or len(bad) > budget - removed:
                    break
                change = _patch(bm, bad, scale, area, budget - removed)
                if change is None:
                    break
                removed += change[0]
                patches += change[1]
                bm.to_mesh(candidate)
                candidate.update()
            finally:
                bm.free()
        return dict(detail, reason='Repair exceeded local limits or the result still needs review.')
    finally:
        if candidate.users == 0:
            bpy.data.meshes.remove(candidate)
