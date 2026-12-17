"""Publish a trellis.cpp GLB and its packed Blender companion in a Workshop job."""
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from native_process import owned_process
from studio_import import MAX_BYTES, find_blender, validate_glb
from studio_workspace import read, write


def finish(folder: Path) -> dict:
    """Keep the original GLB and reference images. The caller owns job status."""
    folder = folder.resolve()
    source = folder / 'original.glb'
    if source.is_symlink() or not source.is_file() or source.stat().st_size > MAX_BYTES:
        raise ValueError('Expected a local generated GLB of at most 500 MB.')
    data = validate_glb(source)
    if data.get('skins') or data.get('animations'):
        raise ValueError('Expected a static mesh from the Metal generator.')
    blender = find_blender()
    if not blender:
        raise ValueError('Blender is required to prepare the generated model.')

    # Use the same GLB import as Workshop. Its preview step would replace the
    # reference image, so run just the geometry and packed-materials step here.
    with TemporaryDirectory(prefix='.metal-import-', dir=folder) as temp:
        stage = Path(temp)
        # A GLB has to split vertex indices across UV islands. In the editable
        # Blender mesh the same UVs can be stored on face corners instead.
        write(stage / 'settings.json', dict(original_file=str(source), metal_uv_seams=True))
        command = [str(blender), '--background', '--factory-startup', '--disable-autoexec',
                   '--offline-mode', '--threads', '4', '--python-exit-code', '1',
                   '--python', str(Path(__file__).with_name('import_blender.py').resolve()),
                   '--', str(stage)]
        env = dict(os.environ, BLENDER_USER_CONFIG=str(stage / 'config'), TMPDIR=temp)
        try:
            with owned_process(command, cwd=stage, env=env, stdin=subprocess.DEVNULL,
                               stderr=subprocess.STDOUT) as owner:
                code = owner.process.wait(timeout=240)
        except subprocess.TimeoutExpired as error:
            raise ValueError('Blender timed out preparing the generated mesh.') from error
        if code or not (stage / 'model.blend').is_file():
            raise ValueError('Blender could not prepare the generated mesh. Check the generation log.')
        result = read(stage / 'result.json')
        validate_glb(stage / 'model.glb')
        if data.get('images') and not result['texture_size']:
            raise ValueError('Blender could not read the generated textures.')

        settings = read(folder / 'settings.json')
        settings.update(original_file=source.name, animation_clips=[], height_m=result['height_m'],
                        texture_size=result['texture_size'], triangles=result['triangles'])
        for name in ('model.glb', 'model.blend', 'result.json'):
            (stage / name).replace(folder / name)
        write(folder / 'settings.json', settings)
        return result
