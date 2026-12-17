"""Rebind a local, native ReQuad mesh to its animated glTF companion in Blender."""
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix
from mathutils.kdtree import KDTree
from requad_runtime import trusted_native


def _source_world(obj):
    # Appended, unlinked objects have no evaluated matrix_world.
    if obj.parent is None:
        return obj.matrix_basis.copy()
    return _source_world(obj.parent) @ obj.matrix_parent_inverse @ obj.matrix_basis


def _imported_triangles(mesh, triangles, ids):
    """Mirror Blender's glTF duplicate-face removal for correspondence only.

    Adjacent polygons can tessellate to the same triangle. Blender keeps
    one copy when it validates the imported mesh. A UV, normal or material
    seam gives the exporter distinct corners, which must still match in full.
    """
    keys = np.column_stack((ids, np.sort(triangles, axis=1)))
    _, groups, counts = np.unique(keys, axis=0, return_inverse=True, return_counts=True)
    keep = np.ones(len(triangles), dtype=bool)
    seen = set()
    normals = mesh.corner_normals
    layers = [layer.uv for layer in mesh.uv_layers]
    for i in np.flatnonzero(counts[groups.ravel()] > 1):
        loops = mesh.loop_triangles[int(i)].loops
        corners = tuple(sorted((vertex, tuple(normals[loop].vector),
                                tuple(tuple(layer[loop].vector) for layer in layers))
                               for vertex, loop in zip(triangles[i], loops)))
        key = (ids[i], corners)
        if key in seen:
            keep[i] = False
        seen.add(key)
    return keep


def _geometry(obj, matrix, names=None, *, companion_count=None):
    mesh = obj.data
    if mesh.shape_keys:
        raise ValueError(f'ReQuad cannot replace shape keys on {obj.name}.')
    points = np.empty((len(mesh.vertices), 3), dtype=np.float32)
    mesh.vertices.foreach_get('co', points.ravel())
    world = np.asarray(matrix, dtype=np.float64)
    points = points @ world[:3, :3].T + world[:3, 3]
    if not len(points) or not np.isfinite(points).all():
        raise ValueError(f'ReQuad found invalid vertex positions on {obj.name}.')
    mesh.calc_loop_triangles()
    triangles = np.empty((len(mesh.loop_triangles), 3), dtype=np.int32)
    ids = np.empty(len(triangles), dtype=np.int32)
    mesh.loop_triangles.foreach_get('vertices', triangles.ravel())
    mesh.loop_triangles.foreach_get('material_index', ids)
    if companion_count is not None and companion_count < len(triangles):
        keep = _imported_triangles(mesh, triangles, ids)
        if np.count_nonzero(keep) == companion_count:
            triangles, ids = triangles[keep], ids[keep]
    slots = []
    for slot in obj.material_slots:
        if slot.link != 'DATA' or slot.material is None:
            raise ValueError(f'ReQuad requires assigned mesh material slots on {obj.name}.')
        slots.append(names[slot.material] if names is not None else slot.material.name)
    if not slots:
        slots.append('')
    # The glTF exporter splits primitives by material, and UV seams and
    # flat normals duplicate vertices. Compare triangle corners per material.
    labels, inverse = np.unique(slots, return_inverse=True)
    ids = inverse.ravel()[ids]
    counts = dict(zip(labels.tolist(), np.bincount(ids).tolist()))
    order = np.argsort(ids, kind='stable')
    return points, triangles[order], ids[order], counts


def _fit(pairs):
    """Recover one shared rotation, translation and uniform scale from prepare_rig."""
    source = np.vstack([a[0][a[1].ravel()] for _, _, a, _ in pairs])
    target = np.vstack([b[0][b[1].ravel()] for _, _, _, b in pairs])
    scale = np.ptp(target, axis=0).max()
    # Blender's GLB importer evaluates float32 inverse bind matrices.
    # Allow up to 20 micrometres per metre, while still requiring the
    # same full triangle connectivity and per-material correspondence.
    tolerance = max(scale * 2e-5, 1e-7)
    if scale <= tolerance:
        raise ValueError('ReQuad found zero-size target geometry.')
    transform = np.eye(4)
    if np.max(np.abs(source - target)) <= tolerance:
        return transform, tolerance
    p, q = source.mean(0), target.mean(0)
    source -= p
    target -= q
    u, _, vt = np.linalg.svd(source.T @ target)
    if np.linalg.det(u @ vt) < 0:
        u[:, -1] *= -1
    rotation = u @ vt
    factor = np.sum((source @ rotation) * target) / max(np.sum(source * source), 1e-30)
    if factor > 0 and np.max(np.abs((source @ rotation) * factor - target)) <= tolerance:
        transform[:3, :3] = (rotation * factor).T
        transform[:3, 3] = q - transform[:3, :3] @ p
    # Different face ordering can break the fit. In that case the original
    # frame still has to pass the same exact geometry and material checks.
    return transform, tolerance


def _correspondence(a, b, transform, tolerance, name, source_mesh):
    points, src, ids, _ = a
    target, dst, _, _ = b
    points = points @ transform[:3, :3].T + transform[:3, 3]
    if np.max(np.abs(points[src] - target[dst])) <= tolerance:
        # Fast path, also unambiguous at coincident vertices on separate UV islands.
        source_idx, target_idx = src.ravel(), dst.ravel()
    else:
        surface = np.unique(src)
        tree = KDTree(len(surface))
        for index in surface:
            tree.insert(points[index], int(index))
        tree.balance()
        target_idx = np.arange(len(target), dtype=np.int32)
        source_idx = np.empty(len(target), dtype=np.int32)
        for i, co in enumerate(target):
            _, index, distance = tree.find(co)
            if distance > tolerance:
                raise ValueError(f'ReQuad geometry or per-face material mismatch on {name}: '
                                 f'cannot align vertex {i} within {tolerance:.3g} m.')
            source_idx[i] = index

        def signatures(triangles):
            rows = np.column_stack((ids, np.sort(triangles, axis=1)))
            return rows[np.lexsort(rows.T)]
        if not np.array_equal(signatures(src), signatures(source_idx[dst])):
            raise ValueError(f'ReQuad topology or per-face material mismatch on {name}.')
    mapping = np.full(len(points), -1, dtype=np.int32)
    mapping[source_idx] = target_idx
    if np.any(mapping[src] < 0) or len(np.unique(target_idx)) != len(target):
        raise ValueError(f'ReQuad cannot match all vertices of {name} to the original mesh.')
    # glTF omits wire edges. Preserve a native dangling edge by giving its
    # tip the skin of its sole attached surface vertex. Never infer weights
    # for surface vertices, disconnected islands or ambiguous wire bridges.
    missing = np.flatnonzero(mapping < 0)
    if len(missing):
        anchors = {int(i): [] for i in missing}
        for edge in source_mesh.edges:
            left, right = edge.vertices
            if left in anchors:
                anchors[left].append(right)
            if right in anchors:
                anchors[right].append(left)
        for i, neighbours in anchors.items():
            if len(neighbours) != 1 or neighbours[0] in anchors:
                raise ValueError(f'ReQuad cannot bind an unattached wire vertex on {name}.')
            mapping[i] = mapping[neighbours[0]]
    # glTF seam splits must not disagree about the skin of a shared vertex.
    parents = np.full(len(target), -1, dtype=np.int32)
    parents[target_idx] = source_idx
    return mapping, parents


def _transfer(source, target, mapping, parents):
    source.vertex_groups.clear()
    groups = [source.vertex_groups.new(name=group.name) for group in target.vertex_groups]
    vertices = target.data.vertices

    def weights(i):
        return {entry.group: entry.weight for entry in vertices[int(i)].groups if entry.weight > 0}

    for i, parent in enumerate(parents):
        j = mapping[parent]
        if i != j:
            left, right = weights(i), weights(j)
            if any(abs(left.get(k, 0) - right.get(k, 0)) > 2e-5 for k in left.keys() | right.keys()):
                raise ValueError(f'ReQuad found conflicting skin weights at a seam on {target.name}.')
    for index, vertex in enumerate(mapping):
        for group, value in weights(vertex).items():
            groups[group].add([index], value, 'REPLACE')


def _replace(pairs):
    # Drop only the superseded glTF data that no other object uses. Leaving
    # its materials alive would pack a second set of textures on save.
    meshes = {target.data for _, target, _, _ in pairs}
    materials = {mat for mesh in meshes for mat in mesh.materials if mat}
    images = {node.image for mat in materials if mat.node_tree for node in mat.node_tree.nodes
              if node.type == 'TEX_IMAGE' and node.image}
    for source, target, _, _ in pairs:
        target.data = source.data
    for collection, items in ((bpy.data.meshes, meshes), (bpy.data.materials, materials),
                              (bpy.data.images, images)):
        for item in items:
            if not item.users:
                collection.remove(item)


def restore_quads(scene, source_blend: Path, *, export_materials=None) -> int:
    """Replace only mesh data in a staged scene. Return the native quad face count."""
    source_blend = Path(source_blend)
    if not trusted_native(source_blend):
        raise ValueError('This Blender mesh is not a locally generated ReQuad source. Remesh the original again.')
    bpy.context.view_layer.update()
    helpers = {bone.custom_shape for obj in scene.objects if obj.type == 'ARMATURE'
               for bone in obj.pose.bones if bone.custom_shape}
    targets = {obj.name: obj for obj in scene.objects if obj.type == 'MESH'
               and obj not in helpers and len(obj.data.polygons)}
    with bpy.data.libraries.load(str(source_blend), link=False) as (library, loaded):
        names = list(library.objects)
        materials = list(library.materials)
        images = list(library.images)
        loaded.objects = names.copy()
        loaded.materials = materials.copy()
        loaded.images = images.copy()
    try:
        sources = {name: obj for name, obj in zip(names, loaded.objects)
                   if obj and obj.type == 'MESH' and len(obj.data.polygons)}
        if not sources or len(sources) != len(targets):
            raise ValueError(f'ReQuad mesh count mismatch: {len(sources)} native, {len(targets)} glTF.')
        if len(sources) == 1:
            targets = dict(zip(sources, targets.values()))
        if targets.keys() != sources.keys():
            raise ValueError('ReQuad cannot match the original mesh object names to the rig.')
        names_by_material = dict(zip(loaded.materials, materials))
        pairs = []
        quads = 0
        for name, source in sources.items():
            target = targets[name]
            rigged = _geometry(target, target.matrix_world)
            native = _geometry(source, _source_world(source), names_by_material,
                               companion_count=len(rigged[1]))
            if native[3] != rigged[3]:
                raise ValueError(f'ReQuad material or triangle count mismatch on {name}: '
                                 f'native {native[3]}, glTF {rigged[3]}.')
            quads += sum(p.loop_total == 4 for p in source.data.polygons)
            pairs.append((source, target, native, rigged))
        if not quads:
            raise ValueError('The supplied native ReQuad source has no quad faces.')
        transform, tolerance = _fit(pairs)
        # Prepare every replacement on unlinked objects before touching the rig.
        for source, target, native, rigged in pairs:
            mapping, parents = _correspondence(native, rigged, transform, tolerance, target.name, source.data)
            if source.data.users > 1:
                source.data = source.data.copy()
            local = target.matrix_world.inverted() @ Matrix(transform.tolist()) @ _source_world(source)
            source.data.transform(local)
            if local.to_3x3().determinant() < 0:
                source.data.flip_normals()
            if export_materials:
                for index, material in enumerate(source.data.materials):
                    original_name = names_by_material.get(material)
                    if original_name in export_materials:
                        source.data.materials[index] = export_materials[original_name]
            _transfer(source, target, mapping, parents)
            source.data.update()
        _replace(pairs)
        for material, name in names_by_material.items():
            if material and name not in bpy.data.materials:
                material.name = name
        for image, name in zip(loaded.images, images):
            if image and name not in bpy.data.images:
                image.name = name
        return quads
    finally:
        for obj in loaded.objects:
            if obj:
                bpy.data.objects.remove(obj, do_unlink=True)
