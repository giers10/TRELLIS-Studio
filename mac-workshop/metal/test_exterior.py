"""Geometry regression test for the patched trellis.cpp post-replay target."""
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import os
import subprocess

import numpy as np
import trimesh


def run(executable, root, name, mesh, exterior):
    source, result = root / (name+'.obj'), root / (name+'-result.obj')
    with source.open('w') as stream:
        np.savetxt(stream, mesh.vertices, fmt='v %.10g %.10g %.10g')
        np.savetxt(stream, mesh.faces + 1, fmt='f %d %d %d')
    env = dict(os.environ, TRELLIS_QEM_PRESERVE_TOPOLOGY='1')
    env.pop('TRELLIS_WORKSHOP_EXTERIOR', None)
    env.pop('TRELLIS_WORKSHOP_SEAL_RADIUS', None)
    if exterior:
        env['TRELLIS_WORKSHOP_EXTERIOR'] = '1'
    subprocess.run([executable, source, root/'unused.glb', '--no-bake', '--geometry-res', '512',
                    '--faces', '26000', '--dump-geometry', result], cwd=root, env=env, check=True)
    out = trimesh.load_mesh(result)
    if exterior:
        assert out.is_volume and out.body_count == 1
        assert out.euler_number == mesh.euler_number
        assert abs(out.volume / mesh.volume - 1) < .20
    else:
        assert out.volume < .20 * mesh.volume and out.body_count == 2
    print(name, 'passed', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('post_replay', type=Path)
    exe = parser.parse_args().post_replay.resolve(strict=True)
    sphere = trimesh.creation.icosphere(subdivisions=4, radius=.205)
    ring = trimesh.creation.torus(major_radius=.14, minor_radius=.041, major_sections=60, minor_sections=28)
    bowl = trimesh.creation.revolve(np.array([[0,0],[.16,0],[.16,.22],[.13,.22],[.13,.03],[0,.03],[0,0]]), sections=64)
    with TemporaryDirectory() as folder:
        run(exe, Path(folder), 'baseline', sphere, False)
        for label, surface in [('sphere', sphere), ('ring', ring), ('bowl', bowl)]:
            run(exe, Path(folder), label, surface, True)
