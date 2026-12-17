"""Generate and inspect a disposable ReQuad fixture in background Blender."""
import json
from pathlib import Path
import sys

import bmesh
import bpy
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from requad_shell import strip_inner_shell


def shell_tests():
    for scale, reversed_inner, expected in ((.995, True, True), (.7, True, False), (.995, False, False)):
        mesh = bmesh.new()
        try:
            bmesh.ops.create_icosphere(mesh, subdivisions=3, radius=1)
            inner = bmesh.ops.create_icosphere(mesh, subdivisions=3, radius=scale)['verts']
            if reversed_inner:
                faces = {f for v in inner for f in v.link_faces}
                bmesh.ops.reverse_faces(mesh, faces=list(faces))
            before = len(mesh.faces)
            count = strip_inner_shell(mesh)
            assert bool(count) == expected
            assert len(mesh.faces) == before - count
        finally:
            mesh.free()


def fixture(folder):
    shell_tests()
    bpy.ops.mesh.primitive_uv_sphere_add(segments=48, ring_count=32, radius=.65, location=(.89, -.75, 1.08))
    mesh = bpy.context.object
    mesh.rotation_euler = (.3, .5, .75)
    mesh.scale = (.7, .8, 1.2)
    material = bpy.data.materials.new('Checker')
    material.use_nodes = True
    tex = material.node_tree.nodes.new('ShaderNodeTexImage')
    image = bpy.data.images.new('Checker', width=64, height=64)
    image.generated_type = 'UV_GRID'
    image.pack()
    tex.image = image
    shader = material.node_tree.nodes.get('Principled BSDF')
    material.node_tree.links.new(tex.outputs['Color'], shader.inputs['Base Color'])
    mesh.data.materials.append(material)
    mesh.data.materials.append(bpy.data.materials.new('Cap'))
    for face in mesh.data.polygons:
        if face.center.z < -.3:
            face.material_index = 1
    bpy.ops.export_scene.gltf(filepath=str(folder / 'source.glb'), export_format='GLB', export_animations=False)


def correspondence_tests(folder):
    """Reproduce Blender dropping a duplicate loop triangle and a wire tip."""
    from requad_restore import restore_quads
    from requad_runtime import record_native
    native = folder / 'overlap.blend'
    preview = folder / 'overlap.glb'
    points = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1)]
    bpy.ops.wm.read_factory_settings(use_empty=True)

    def save(wires, *, seam=False, flipped=False):
        mesh = bpy.data.meshes.new('Overlap')
        mesh.from_pydata(points, wires, [(0, 1, 2, 3), (0, 2, 1) if flipped else (0, 1, 2)])
        if seam:
            mesh.uv_layers.new().uv[-1].vector = (.25, .75)
        obj = bpy.data.objects.new('Overlap', mesh)
        bpy.data.libraries.write(str(native), {obj})
        record_native(native)
        return obj

    wire = [(0, 4)]
    src = save(wire)
    bpy.context.scene.collection.objects.link(src)
    bpy.ops.export_scene.gltf(filepath=str(preview), export_format='GLB', export_animations=False)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(preview))
    target, = bpy.context.scene.objects
    original = target.data
    assert len(original.vertices) == 4 and len(original.polygons) == 2
    group = target.vertex_groups.new(name='Anchor')
    root, = [v.index for v in original.vertices if v.co.length < 1e-6]
    group.add([root], .75, 'REPLACE')
    for edges, kwargs in [(wire, dict(seam=True)), (wire, dict(flipped=True)),
                          ([], {}), (wire + [(1, 4)], {})]:
        save(edges, **kwargs)
        try:
            restore_quads(bpy.context.scene, native)
        except ValueError:
            assert target.data == original
        else:
            raise AssertionError('A distinct face or ambiguous wire must not match.')
    save(wire)
    assert restore_quads(bpy.context.scene, native) == 1
    assert len(target.data.vertices) == 5 and len(target.data.polygons) == 2
    assert target.vertex_groups['Anchor'].weight(4) == .75
    with native.open('ab') as stream:
        stream.write(b'modified')
    try:
        restore_quads(bpy.context.scene, native)
    except ValueError as exc:
        assert 'locally generated' in str(exc)
    else:
        raise AssertionError('Modified Blender sources must still be rejected.')


def verify(folder):
    result = json.loads((folder / 'result.json').read_text())
    bpy.ops.wm.open_mainfile(filepath=str(folder / 'model.blend'), load_ui=False, use_scripts=False)
    obj, = bpy.context.scene.objects
    mesh = obj.data
    assert len(mesh.vertices) == result['vertices']
    assert sum(len(face.vertices) == 4 for face in mesh.polygons) == result['quads'] > 0
    assert len(mesh.edges) == result['quad_edges']
    assert len(mesh.uv_layers) and len(set(p.material_index for p in mesh.polygons)) == 2
    assert any(image.packed_file for image in bpy.data.images)
    vertices = np.array([obj.matrix_world @ v.co for v in mesh.vertices])
    ends = np.array([e.vertices[:] for e in mesh.edges])
    edges = np.fromfile(folder / 'requad-edges.bin', dtype='<f4').reshape(-1, 2, 3)
    np.testing.assert_allclose(edges, (vertices[:, [0, 2, 1]] * [1, 1, -1])[ends])
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(folder / 'model.glb'))
    obj, = bpy.context.scene.objects
    assert len(obj.data.polygons) == result['triangles']
    assert all(len(p.vertices) == 3 for p in obj.data.polygons)
    assert set(map(tuple, vertices)) == {tuple(obj.matrix_world @ v.co) for v in obj.data.vertices}
    # A single bone with a weight on every vertex exercises transfer across
    # the duplicated GLB seam vertices without AI weights or a rig runtime.
    bpy.ops.object.armature_add()
    arm = bpy.context.object
    obj.modifiers.new('Skin', 'ARMATURE').object = arm
    obj.vertex_groups.new(name=arm.data.bones[0].name).add(list(range(len(obj.data.vertices))), 1., 'REPLACE')
    from requad_restore import restore_quads
    assert restore_quads(bpy.context.scene, folder / 'model.blend') == result['quads']
    assert all(len(v.groups) == 1 and v.groups[0].weight == 1 for v in obj.data.vertices)
    obj.data.vertices[0].co.x += .2
    try:
        restore_quads(bpy.context.scene, folder / 'model.blend')
    except ValueError:
        pass
    else:
        raise AssertionError('Changed geometry must not receive the old quad mesh.')
    correspondence_tests(folder)


mode, directory = sys.argv[sys.argv.index('--') + 1:]
bpy.ops.wm.read_factory_settings(use_empty=True)
{'fixture': fixture, 'verify': verify}[mode](Path(directory))
