"""Produce a matched pair of transparent, rest-pose Collection images in Blender."""
import math
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Matrix, Vector


def load_model(source):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.filepaths.use_scripts_auto_execute = False
    options = dict(filepath=str(source), import_anim=False)
    supported = bpy.ops.import_scene.gltf.get_rna_type().properties.keys()
    options['disable_bone_shape'] = True
    if 'FINISHED' not in bpy.ops.import_scene.gltf(**{k: v for k, v in options.items() if k in supported}):
        raise ValueError('Blender could not import the collection mesh.')
    scene = bpy.context.scene
    helpers = {bone.custom_shape for obj in scene.objects if obj.type == 'ARMATURE'
               for bone in obj.pose.bones if bone.custom_shape}
    for obj in list(scene.objects):
        if obj in helpers or obj.type in ('LIGHT', 'CAMERA'):
            obj.hide_render = True
            continue
        if obj.animation_data:
            obj.animation_data_clear()
        if obj.type == 'ARMATURE':
            obj.data.pose_position = 'REST'
        if obj.type == 'MESH' and obj.data.shape_keys:
            obj.data.shape_keys.animation_data_clear()
    # Limit large maps in this throwaway scene only.
    for image in bpy.data.images:
        if image.type != 'IMAGE' or not image.users:
            continue
        width, height = image.size
        if max(width, height) > 1024:
            ratio = 1024 / max(width, height)
            image.scale(max(1, round(width * ratio)), max(1, round(height * ratio)))
    bpy.context.view_layer.update()
    meshes = [obj for obj in scene.objects if obj.type == 'MESH' and obj.data.polygons and not obj.hide_render]
    if not meshes:
        raise ValueError('No mesh to render.')
    depsgraph = bpy.context.evaluated_depsgraph_get()
    bounds = []
    for obj in meshes:
        evaluated = obj.evaluated_get(depsgraph)
        bounds.extend(evaluated.matrix_world @ Vector(corner) for corner in evaluated.bound_box)
    points = np.asarray(bounds)
    low, high = points.min(0), points.max(0)
    span = float(np.linalg.norm(high - low))
    if not math.isfinite(span) or span <= 0:
        raise ValueError('Invalid mesh bounds.')
    return scene, meshes, Vector((low + high) / 2), Vector(high - low), span


def studio(scene, center, span):
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.max_bounces = 3
    scene.cycles.diffuse_bounces = 1
    scene.cycles.glossy_bounces = 1
    scene.cycles.sample_clamp_indirect = 3
    scene.render.threads_mode = 'FIXED'
    scene.render.threads = 4
    scene.render.use_persistent_data = True
    scene.render.film_transparent = True
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGBA'
    scene.render.image_settings.color_depth = '8'
    scene.render.image_settings.compression = 12
    scene.view_settings.view_transform = 'AgX'
    scene.view_settings.look = 'AgX - Medium High Contrast'
    scene.world = bpy.data.worlds.new('Soft studio')
    scene.world.use_nodes = True
    background = scene.world.node_tree.nodes.get('Background')
    background.inputs['Color'].default_value = (.77, .83, .95, 1)
    background.inputs['Strength'].default_value = .28
    cam = bpy.data.objects.new('Card', bpy.data.cameras.new('Card'))
    cam.data.type = 'ORTHO'
    cam.data.clip_start = max(.00001, span * .01)
    cam.data.clip_end = span * 6
    scene.collection.objects.link(cam)
    scene.camera = cam
    for name, offset, power, width, tint in (
        ('Key', (-1.75, -1.35, 1.95), 78, 1.05, (1, .9, .8)),
        ('Fill', (1.7, -1.2, .5), 8, 1.85, (.74, .84, 1)),
        ('Rim', (.75, 1.35, 1.25), 59, 1.05, (.74, .88, 1)),
    ):
        light = bpy.data.lights.new(name, 'AREA')
        light.energy = power * span * span
        light.shape = 'DISK'
        light.size = width * span
        light.color = tint
        lamp = bpy.data.objects.new(name, light)
        scene.collection.objects.link(lamp)
        lamp.location = center + Vector(offset) * span
        lamp.rotation_euler = (center - lamp.location).to_track_quat('-Z', 'Y').to_euler()


def fit_surface(scene, rotation, center, aspect):
    # Tighten the final frame on the actual evaluated mesh. A long rotated
    # part can otherwise leave large empty corners in the world-space box.
    depsgraph = bpy.context.evaluated_depsgraph_get()
    lo = np.full(2, np.inf)
    hi = np.full(2, -np.inf)
    axes = np.array(rotation.to_matrix())[:, :2]
    for obj in scene.objects:
        if obj.type != 'MESH' or obj.hide_render:
            continue
        ev = obj.evaluated_get(depsgraph)
        mesh = ev.data
        matrix = np.asarray(ev.matrix_world)
        vertices = np.empty((len(mesh.vertices), 3), dtype=np.float32)
        mesh.vertices.foreach_get('co', vertices.ravel())
        project = matrix[:3, :3].T @ axes
        offset = (matrix[:3, 3] - np.array(center)) @ axes
        for start in range(0, len(vertices), 131072):
            points = vertices[start:start + 131072] @ project + offset
            lo = np.minimum(lo, points.min(0))
            hi = np.maximum(hi, points.max(0))
    width, height = hi - lo
    return center + Vector(axes @ ((hi + lo) / 2)), max(width, height * aspect)


def render(scene, center, size, span, path, width, height, yaw, *, probe=False):
    # glTF uses +Y up, +Z front. Blender maps these to +Z up and -Y front.
    direction = Vector((0, -1, 0) if probe else (.22, -1, .13)).normalized()
    direction = Matrix.Rotation(math.radians(yaw), 3, 'Z') @ direction
    rotation = (-direction).to_track_quat('-Z', 'Y')
    cam = scene.camera
    cam.rotation_euler = rotation.to_euler()

    def extent(index):
        return sum(abs(component) * dim for component, dim in zip(rotation.to_matrix().col[index], size))

    if probe:
        scale = max(extent(0), extent(1) * width / height)
    else:
        center, scale = fit_surface(scene, rotation, center, width / height)
    cam.location = center + direction * span * 2.5
    cam.data.ortho_scale = scale * 1.10
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.cycles.samples = 1 if probe else 8
    scene.cycles.use_denoising = not probe
    scene.render.filepath = str(path)
    if 'FINISHED' not in bpy.ops.render.render(write_still=True):
        raise RuntimeError('Collection rendering failed.')


def descriptor(path):
    """Normalize reference cutouts on the same 80 x 80 grid as the web renderer."""
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        width, height = image.size
        pixels = np.empty((height, width, 4), dtype=np.float32)
        image.pixels.foreach_get(pixels.ravel())
    finally:
        bpy.data.images.remove(image)
    y, x = np.where(pixels[:, :, 3] > 64 / 255)
    if len(x) < 16 or width * height - len(x) < max(8, width * height * .01):
        return None
    if min(np.ptp(x), np.ptp(y)) < 2:
        return None
    scale = (max(np.ptp(x), np.ptp(y)) + 1) / 76
    sx = (x.max() + x.min()) / 2 + (np.arange(80) - 39.5) * scale
    sy = (y.max() + y.min()) / 2 + (np.arange(80) - 39.5) * scale
    coverage = np.zeros((80, 80, 4))
    pixels[:, :, :3] = np.maximum(0, pixels[:, :, :3]) ** (1 / 2.2) * pixels[:, :, 3:]
    for dy in (0, 1):
        for dx in (0, 1):
            ix, iy = np.floor(sx).astype(int) + dx, np.floor(sy).astype(int) + dy
            wx = (1 - np.abs(sx - ix)) * (ix >= 0) * (ix < width)
            wy = (1 - np.abs(sy - iy)) * (iy >= 0) * (iy < height)
            coverage += pixels[np.ix_(iy.clip(0, height - 1), ix.clip(0, width - 1))] * np.outer(wy, wx)[:, :, None]
    r, g, b, a = np.moveaxis(coverage, 2, 0)
    denominator = r + g + b + (60 / 255) * a + 1e-8
    return ((a - .15) / .7).clip(0, 1), ((r - g) / denominator, (2 * b - r - g) / denominator)


def estimate_yaw(work, scene, center, size, span):
    """Use the silhouette confidence and ambiguity limits of inferFrontYaw."""
    reference = work / 'reference.png'
    if not reference.is_file():
        return None
    source = descriptor(reference)
    if source is None:
        return None
    a, colors = source
    scores = []
    for yaw in (0, 90, 180, -90):
        probe = work / 'probe.png'
        render(scene, center, size, span, probe, 128, 128, yaw, probe=True)
        signature = descriptor(probe)
        if signature is None:
            return None
        b, channels = signature
        union = np.maximum(a, b).sum()
        if not union:
            return None
        match = np.minimum(a, b).sum() / union
        mask = (a >= .95) & (b >= .95)
        similarities = [np.corrcoef(u[mask], v[mask])[0, 1] for u, v in zip(colors, channels)
                        if mask.sum() >= 64 and min(u[mask].std(), v[mask].std()) >= .035]
        score = match * (1 + .045 * (np.mean(similarities) if similarities else 0)) / 1.045
        scores.append((score, match, yaw))
    first, second = sorted(scores, reverse=True)[:2]
    return first[2] if first[1] >= .63 and first[0] - second[0] >= .022 else None


def main(work, width, height):
    scene, meshes, center, size, span = load_model(work / 'model.glb')
    studio(scene, center, span)
    yaw = estimate_yaw(work, scene, center, size, span)
    if yaw is not None:
        (work / 'front-yaw.txt').write_text(str(yaw))
    render(scene, center, size, span, work / 'textured.png', width, height, yaw or 0)
    clay = bpy.data.materials.new('Matte porcelain')
    clay.use_nodes = True
    surface = clay.node_tree.nodes.get('Principled BSDF')
    surface.inputs['Base Color'].default_value = (.49, .515, .55, 1)
    surface.inputs['Roughness'].default_value = .85
    for obj in meshes:
        if not obj.material_slots:
            obj.data.materials.append(clay)
        for slot in obj.material_slots:
            slot.material = clay
    render(scene, center, size, span, work / 'clay.png', width, height, yaw or 0)


if __name__ == '__main__':
    work_arg, w, h = sys.argv[sys.argv.index('--') + 1:]
    main(Path(work_arg), int(w), int(h))
