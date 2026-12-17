"""macOS bridge for TRELLIS Studio's UniRig/run-model.py job protocol.

The Studio worker owns job lifecycle, user-facing files, orientation setup
and animation exports. This process predicts a rig for its private GLB.
"""
from pathlib import Path
import hashlib
import json
import logging
import os
import subprocess
import sys
import time

import numpy as np

HERE = Path(__file__).resolve().parent
# The parent launches this script with Python isolated mode. The CPU
# adapter is imported only here, from the dedicated external installation.
sys.path[:0] = [str(HERE.parent), str(HERE), str(Path(sys.prefix).parent)]
os.environ.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
                  TOKENIZERS_PARALLELISM='false', OMP_NUM_THREADS='6',
                  OPENBLAS_NUM_THREADS='1', VECLIB_MAXIMUM_THREADS='6')
from creature_rig import validate_creature_edit
from mac_skin_proxy import exterior_proxy
from rig_joint_placement import skin_normalization_frame
from rig_landmarks import validate_rig_options
from studio_import import find_blender

SEED = 12345


def atomic_json(path, data):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    temporary.replace(path)


def creature_edit(job, vertices):
    """Apply Studio's edit in the original GLB frame, avoiding FBX re-alignment."""
    edit = validate_creature_edit(json.loads((job / 'creature-edit.json').read_text()))
    if edit['revision'] != hashlib.sha256((job / 'rig-preview.json').read_bytes()).hexdigest():
        raise ValueError('The edited skeleton does not match the current prediction.')
    if not (job / 'rig-work' / 'skeleton.fbx').is_file():
        raise ValueError('The creature draft skeleton is unavailable.')
    bones = edit['bones']
    if len(bones) < 2:
        raise ValueError('UniRig needs at least two connected bones for skin prediction.')
    names = [bone['name'] for bone in bones]
    lookup = {name: index for index, name in enumerate(names)}
    parents = [lookup.get(bone['parent'], -1) for bone in bones]
    # Convert glTF Y-up to Blender Z-up (x, -z, y).
    coords = np.array([[bone['head'], bone['tail']] for bone in bones], dtype=float)
    coords = coords[:, :, [0, 2, 1]] * [1, -1, 1]
    low, high = vertices.min(0), vertices.max(0)
    size = float(np.max(high - low))
    for name, points in zip(names, coords):
        if np.any(points < low - size * .5) or np.any(points > high + size * .5):
            raise ValueError(f'Bone {name} is too far from the source mesh.')
        if np.linalg.norm(points[1] - points[0]) < size * 1e-5:
            raise ValueError(f'Bone {name} is too short for this mesh.')
    return dict(names=names, parents=parents, joints=coords[:, 0], tails=coords[:, 1])


def publish_preview(job, rig, landmarks):
    def gltf(point):
        x, y, z = map(float, point)
        return [x, z, -y]
    names = rig['names'].tolist()
    bones = [dict(name=name, parent=names[parent] if parent >= 0 else None,
                  head=gltf(head), tail=gltf(tail))
             for name, parent, head, tail in zip(names, rig['parents'], rig['joints'], rig['tails'])]
    atomic_json(job / 'rig-preview.json', dict(predicted=True, aligned_to_model=True,
                                              landmarks_applied=bool(landmarks), bones=bones))


def run(job, weights_dir):
    started = time.monotonic()
    work = job / 'rig-work'
    work.mkdir(exist_ok=True)
    settings = json.loads((job / 'settings.json').read_text(encoding='utf-8'))
    options = validate_rig_options(settings.get('rig_options') or {})
    creature = options.get('mode') == 'creature'
    phase = settings.get('creature_phase') if creature else None
    if creature and phase not in ('draft', 'final'):
        raise ValueError('Invalid creature rig phase.')
    landmarks = options.get('landmarks')
    source = job / 'source.glb'
    if not creature and settings.get('rig_options') and (work / 'input.glb').is_file():
        source = work / 'input.glb'
    blender = find_blender()
    if not blender:
        raise RuntimeError('Configure Blender in TRELLIS Studio before using UniRig.')

    def stage(message, percent):
        atomic_json(job / 'status.json', dict(state='running', stage=message, progress=percent,
                                               elapsed=round(time.monotonic() - started, 1)))
        print(message, flush=True)

    def geometry(action):
        command = [blender, '--background', '--factory-startup', '--disable-autoexec',
                   '--python-exit-code', '1', '--python', HERE / 'mac_blender.py',
                   '--', action, job, source]
        subprocess.run(command, check=True, timeout=360)

    stage('Analysing character', 8)
    geometry('extract')
    with np.load(work / 'geometry.npz') as data:
        vertices, faces = data['vertices'], data['faces']
    with np.load(work / 'proxy.npz') as data:
        proxy = dict(data)
    if not np.isfinite(vertices).all() or np.ptp(vertices, axis=0).max() <= 0:
        raise ValueError('The source has no usable bounds.')

    import torch
    torch.set_num_threads(min(5, os.cpu_count() or 1))
    from unirig import direct

    if phase == 'final':
        stage('Applying your creature skeleton', 42)
        try:
            rig = creature_edit(job, vertices)
        except (ValueError, KeyError, OSError) as exc:
            atomic_json(work / 'creature-error.json', {'message': str(exc)})
            raise
    else:
        stage('UniRig · predicting skeleton', 22)
        result, transform = direct.predict_skeleton_from_mesh(
            vertices, faces, str(weights_dir / 'skeleton.safetensors'), num_samples=32768,
            cls='articulationxl', seed=SEED)
        rig = dict(names=result['names'], parents=result['parents'])
        for field in ('joints', 'tails'):
            rig[field] = result[field] * transform['scale'] + transform['center']
        if landmarks:
            stage('Applying your joint landmarks', 42)
    np.savez(work / 'bones.npz', **rig)
    geometry('preview')
    with np.load(work / 'bones.npz') as data:
        rig = dict(data)
    if phase != 'final':
        publish_preview(job, rig, landmarks)
    if phase == 'draft':
        (work / 'geometry.npz').unlink()
        return

    stage('Preparing skinning surface', 45)
    proxy, surface = exterior_proxy(vertices, faces, proxy)
    if surface['applied']:
        np.savez(work / 'proxy.npz', **proxy)
    atomic_json(work / 'surface.json', surface)
    logging.info('Skinning surface: %s', surface)
    center, scale = skin_normalization_frame(vertices, rig['joints'])
    def normalize(points):
        return ((points - center) / scale).astype(np.float32)
    stage('UniRig · calculating skin weights', 58)
    weights = direct.predict_skinning(
        vertices=normalize(proxy['vertices']), normals=proxy['normals'],
        joints=normalize(rig['joints']), parents=rig['parents'], tails=normalize(rig['tails']),
        checkpoint_path=str(weights_dir / 'skin.safetensors'), faces=proxy['faces'],
        # On reconstructed shells, distance to the new surface is less
        # reliable than the learned weights, especially for held objects.
        voxel_grid_size=128, seed=SEED, voxel_mask=.25 if surface['applied'] else None)
    np.save(work / 'skin.npy', weights)
    stage('Transferring rig to the textured model', 80)
    geometry('export')
    (work / 'geometry.npz').unlink()
    (work / 'skin.npy').unlink()


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(name)s %(message)s')
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
