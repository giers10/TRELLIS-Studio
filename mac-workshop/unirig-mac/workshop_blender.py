"""Blender-side geometry bridge between UniRig and TRELLIS Studio."""
import json
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Matrix

STUDIO = Path(__file__).resolve().parents[1] / 'studio'
sys.path.insert(0, str(STUDIO))


def geometry(source):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if 'FINISHED' not in bpy.ops.import_scene.gltf(filepath=str(source)):
        raise ValueError('Could not read the textured glTF model.')
    bpy.context.view_layer.update()
    meshes, vertices, faces = [], [], []
    offset = 0
    for obj in bpy.context.scene.objects:
        if obj.type != 'MESH' or not len(obj.data.polygons):
            continue
        mesh = obj.data
        mesh.calc_loop_triangles()
        points = np.empty((len(mesh.vertices), 3), dtype=np.float32)
        triangles = np.empty((len(mesh.loop_triangles), 3), dtype=np.int32)
        mesh.vertices.foreach_get('co', points.ravel())
        mesh.loop_triangles.foreach_get('vertices', triangles.ravel())
        world = np.asarray(obj.matrix_world)
        vertices.append(points @ world[:3, :3].T + world[:3, 3])
        if np.linalg.det(world[:3, :3]) < 0:
            triangles = triangles[:, ::-1]
        faces.append(triangles + offset)
        meshes.append(obj)
        offset += len(points)
    if not meshes:
        raise ValueError('The source has no triangles to rig.')
    return meshes, np.vstack(vertices).astype(np.float32), np.vstack(faces)


def make_proxy(vertices, faces, target_triangles=14000):
    """Weld UV seams then decimate only the private skin-inference proxy."""
    import bmesh

    mesh = bpy.data.meshes.new('UniRig proxy')
    mesh.from_pydata(vertices.tolist(), [], faces.tolist())
    mesh.update()
    obj = bpy.data.objects.new('UniRig proxy', mesh)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    bm = bmesh.new()
    bm.from_mesh(mesh)
    tolerance = float(np.ptp(vertices, axis=0).max()) * 1e-6
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=tolerance)
    bm.to_mesh(mesh)
    bm.free()
    if len(mesh.polygons) > target_triangles:
        mod = obj.modifiers.new('UniRig simplification', 'DECIMATE')
        mod.ratio = target_triangles / len(mesh.polygons)
        mod.use_collapse_triangulate = True
        bpy.ops.object.modifier_apply(modifier=mod.name)
    mesh.calc_loop_triangles()
    points = np.empty((len(mesh.vertices), 3), dtype=np.float32)
    normals = np.empty_like(points)
    triangles = np.empty((len(mesh.loop_triangles), 3), dtype=np.int32)
    mesh.vertices.foreach_get('co', points.ravel())
    mesh.vertices.foreach_get('normal', normals.ravel())
    mesh.loop_triangles.foreach_get('vertices', triangles.ravel())
    if not len(triangles):
        raise ValueError('The source has no usable triangle faces.')
    print('Skinning proxy:', len(points), 'vertices,', len(triangles), 'triangles', flush=True)
    return dict(vertices=points, normals=normals, faces=triangles)


def make_armature(rig):
    data = bpy.data.armatures.new('UniRig')
    arm = bpy.data.objects.new('UniRig', data)
    bpy.context.scene.collection.objects.link(arm)
    bpy.ops.object.select_all(action='DESELECT')
    bpy.context.view_layer.objects.active = arm
    arm.select_set(True)
    arm.show_in_front = True
    bpy.ops.object.mode_set(mode='EDIT')
    names = rig['names'].tolist()
    for name, head, tail, parent in zip(names, rig['joints'], rig['tails'], rig['parents']):
        bone = data.edit_bones.new(name)
        if bone.name != name:
            raise ValueError(f'Could not preserve predicted bone name {name}.')
        bone.head, bone.tail = head, tail
        if parent >= 0:
            bone.parent = data.edit_bones[names[parent]]
        bone.use_deform = True
    bpy.ops.object.mode_set(mode='OBJECT')
    if len(data.bones) != len(names):
        raise ValueError('A predicted bone is too short to represent in Blender.')
    bpy.context.view_layer.update()
    return arm


def preview(job, work, options, phase):
    """Keep joints in world coordinates through landmark adjustment and FBX export."""
    from mathutils import Vector
    from humanoid_mapping import infer
    from rig_joint_placement import place_joints

    bpy.ops.wm.read_factory_settings(use_empty=True)
    with np.load(work / 'bones.npz') as data:
        rig = dict(data)
    with np.load(work / 'geometry.npz') as data:
        points = data['vertices']
    with np.load(work / 'proxy.npz') as data:
        mesh = bpy.data.meshes.new('Proxy')
        mesh.from_pydata(data['vertices'].tolist(), [], data['faces'].tolist())
    obj = bpy.data.objects.new('Proxy', mesh)
    bpy.context.scene.collection.objects.link(obj)
    arm = make_armature(rig)
    def export(name):
        if 'FINISHED' not in bpy.ops.export_scene.fbx(
                filepath=str(work / name), add_leaf_bones=False, bake_anim=False,
                object_types={'ARMATURE', 'MESH'}):
            raise ValueError('Could not write the predicted skeleton.')
    if phase == 'final':
        export('skeleton-creature.fbx')
        return
    export('skeleton.fbx')
    if options.get('landmarks'):
        mapping = infer(arm, Vector(points.min(0)), Vector(points.max(0)))
        positions = np.hstack([rig['joints'], rig['tails']])
        parents = [None if p < 0 else int(p) for p in rig['parents']]
        adjusted, report = place_joints(positions, parents, rig['names'].tolist(), mapping, options)
        report.update(version=1, applied=True, skin_input='skeleton-landmarks.fbx',
                      mapping=mapping, landmarks=options['landmarks'],
                      normalization_to_model=np.eye(4).tolist(),
                      height_m=options['height_m'], offset_m=options['offset_m'])
        (work / 'landmarks-report.json').write_text(json.dumps(report, indent=2))
        rig.update(joints=adjusted[:, :3], tails=adjusted[:, 3:])
        np.savez(work / 'bones.npz', **rig)
        bpy.data.objects.remove(arm, do_unlink=True)
        make_armature(rig)
        export('skeleton-landmarks.fbx')


def skin_weights(points, proxy, weights):
    """Project onto the closest face. Blend the three learned weight vectors there."""
    from mathutils.bvhtree import BVHTree
    from mathutils import Vector

    vertices = proxy['vertices'].astype(np.float64)
    faces = proxy['faces']
    tree = BVHTree.FromPolygons(vertices.tolist(), faces.tolist(), all_triangles=True)
    # Chunk the weight calculation for high resolution TRELLIS models.
    for start in range(0, len(points), 4096):
        chunk = points[start:start + 4096]
        xyz = np.empty((len(chunk), 3))
        indices = np.empty(len(chunk), dtype=np.int32)
        for i, point in enumerate(chunk):
            xyz[i], _, indices[i], _ = tree.find_nearest(Vector(point))
        corners = faces[indices]
        a, b, c = np.moveaxis(vertices[corners], 1, 0)
        ab, ac, ap = b - a, c - a, xyz - a
        normal = np.cross(ab, ac)
        def dot(u, v):
            return np.einsum('ij,ij->i', u, v)
        denominator = np.maximum(dot(normal, normal), 1e-40)
        u = dot(np.cross(ap, ac), normal) / denominator
        v = dot(np.cross(ab, ap), normal) / denominator
        blend = np.clip(np.column_stack([1 - u - v, u, v]), 0, 1)
        full = np.einsum('ij,ijk->ik', blend, weights[corners])
        count = min(4, full.shape[1])
        ids = np.argpartition(full, -count, axis=1)[:, -count:]
        values = np.take_along_axis(full, ids, axis=1)
        if not np.isfinite(values).all() or np.any(values.sum(1) <= 0):
            raise ValueError('UniRig produced an invalid skin weight on the target.')
        values /= values.sum(1, keepdims=True)
        yield from zip(ids.tolist(), values.tolist())


def export_rig(source, work, options):
    meshes, points, _ = geometry(source)
    with np.load(work / 'bones.npz') as data:
        rig = dict(data)
    with np.load(work / 'proxy.npz') as data:
        proxy = dict(data)
    weights = np.load(work / 'skin.npy')
    if weights.shape != (len(proxy['vertices']), len(rig['names'])):
        raise ValueError('The skin weights do not match the skeleton and proxy.')
    arm = make_armature(rig)
    transfer = skin_weights(points, proxy, weights)
    # Bake each mesh's world transform once so every bind matrix uses the same
    # frame as UniRig, including scaled/rotated ancestors and shared meshes.
    transforms = [mesh.matrix_world.copy() for mesh in meshes]
    for obj, world in zip(meshes, transforms):
        if obj.data.users > 1:
            obj.data = obj.data.copy()
        obj.data.transform(world, shape_keys=True)
        if world.to_3x3().determinant() < 0:
            obj.data.flip_normals()
        obj.parent = arm
        obj.matrix_parent_inverse = Matrix.Identity(4)
        obj.matrix_world = Matrix.Identity(4)
        obj.vertex_groups.clear()
        groups = [obj.vertex_groups.new(name=name) for name in rig['names'].tolist()]
        for i in range(len(obj.data.vertices)):
            indices, values = next(transfer)
            for index, value in zip(indices, values):
                if value > 0:
                    groups[index].add([i], value, 'REPLACE')
        obj.modifiers.new('UniRig', 'ARMATURE').object = arm
        obj.select_set(True)
    bpy.context.view_layer.update()
    if 'FINISHED' not in bpy.ops.export_scene.gltf(
            filepath=str(work / 'rigged.glb'), export_format='GLB', use_selection=True,
            export_skins=True, export_animations=False, export_yup=True):
        raise ValueError('Could not export the textured rig.')
    if options.get('landmarks'):
        from runpy import run_path
        verify = run_path(str(STUDIO / 'UniRig' / 'verify-landmarks.py'))['verify']
        if verify(work):
            raise ValueError('Final rig did not preserve the requested joint landmarks.')


def main(action, job, source):
    from rig_landmarks import validate_rig_options
    work = job / 'rig-work'
    settings = json.loads((job / 'settings.json').read_text())
    options = validate_rig_options(settings.get('rig_options') or {})
    if action == 'extract':
        _, vertices, faces = geometry(source)
        np.savez(work / 'geometry.npz', vertices=vertices, faces=faces)
        np.savez(work / 'proxy.npz', **make_proxy(vertices, faces))
    elif action == 'preview':
        preview(job, work, options, settings.get('creature_phase'))
    elif action == 'export':
        export_rig(source, work, options)
    else:
        raise ValueError(f'Unknown geometry step {action}.')


if __name__ == '__main__':
    step, folder, model = sys.argv[sys.argv.index('--') + 1:]
    main(step, Path(folder), Path(model))
