"""Opt-in real Mac worker test with a local, unrigged GLB. No model downloads."""
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import hashlib
import json
import shutil
import subprocess
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from glb_data import accessor, read
from mac_unirig import availability
from studio_import import validate_glb


def exercise(source, job, creature):
    assert availability()['ready'], availability()['message']
    original = validate_glb(source)
    assert not original.get('skins'), 'Choose an unrigged input'
    shutil.copyfile(source, job / 'source.glb')
    settings = dict(name='UniRig fixture', asset_type='rigged', source_kind='unirig',
                    animation_clips=[], rig_options=dict(height_m=1.75, rotation=[0, 0, 0], offset_m=0))

    def run():
        (job / 'settings.json').write_text(json.dumps(settings))
        subprocess.run([sys.executable, str(ROOT / 'rig_worker.py'), str(job)], check=True, timeout=2600)
        status = json.loads((job / 'status.json').read_text())
        assert status['state'] == 'done', status
        return status['result']

    if creature:
        settings.update(rig_options={'mode': 'creature'}, creature_phase='draft',
                        rig_source_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
        assert run()['rig_phase'] == 'draft'
        preview = (job / 'rig-preview.json').read_bytes()
        bones = json.loads(preview)['bones']
        edit = dict(bones=bones, motion='none', revision=hashlib.sha256(preview).hexdigest())
        (job / 'creature-edit.json').write_text(json.dumps(edit))
        settings.update(creature_phase='final')
    result = run()
    assert result['rig_engine'] == 'UniRig'
    data, binary = read(job / 'model.glb')
    assert len(data['skins']) == 1
    joints = len(data['skins'][0]['joints'])
    assert joints >= 2 and (job / 'model.blend').stat().st_size > 0
    assert len(data.get('materials', [])) == len(original.get('materials', []))
    vertices = 0
    for mesh in data['meshes']:
        for primitive in mesh['primitives']:
            attrs = primitive['attributes']
            weights = accessor(data, binary, attrs['WEIGHTS_0'])
            indices = accessor(data, binary, attrs['JOINTS_0'])
            assert len(weights) == data['accessors'][attrs['POSITION']]['count']
            assert np.isfinite(weights).all() and (weights >= 0).all()
            assert np.allclose(weights.sum(1), 1, atol=1e-4)
            assert indices.min() >= 0 and indices.max() < joints
            vertices += len(weights)
    assert vertices and source.read_bytes() == (job / 'source.glb').read_bytes()
    print(f'UniRig CPU passed: {joints} joints, {vertices} weighted vertices.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--creature', action='store_true', help='Exercise draft and final skinning separately.')
    args = parser.parse_args()
    with TemporaryDirectory() as directory:
        exercise(args.source, Path(directory), args.creature)
