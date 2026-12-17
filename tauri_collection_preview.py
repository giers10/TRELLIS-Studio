"""One private offline Blender process per uncached Desktop collection card."""
from io import BytesIO
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time

from PIL import Image

from native_process import owned_process
from studio_import import find_blender, validate_glb

WORKER = Path(__file__).with_name('tauri_collection_blender.py').resolve()


def renderer_path():
    blender = find_blender()
    if not blender and not os.environ.get('TRELLIS_BLENDER'):
        blender = Path('/Applications/Blender.app/Contents/MacOS/Blender')
    if blender and blender.is_file() and os.access(blender, os.X_OK) and WORKER.is_file():
        return blender.resolve()
    return None


def _webp(path, dimensions):
    with Image.open(path, formats=('PNG',)) as image:
        if image.size != dimensions or image.mode != 'RGBA' or not image.getchannel('A').getbbox():
            raise ValueError('Blender returned an empty or invalid collection thumbnail.')
        output = BytesIO()
        image.save(output, 'WEBP', quality=91, method=4)
        return output.getvalue()


def render_card(source, *, cancel, size, timeout, reference_thumbnail):
    blender = renderer_path()
    if not blender:
        raise RuntimeError('Install Blender or configure TRELLIS_BLENDER to render collection previews.')
    if cancel is not None and cancel.is_set():
        raise RuntimeError('Collection preview cancelled.')
    source = source.resolve(strict=True)
    validate_glb(source)  # Reject external resources before invoking the importer.
    deadline = time.monotonic() + timeout
    with TemporaryDirectory(prefix='trellis-card-') as name:
        work = Path(name)
        reference = reference_thumbnail(source)
        if reference:
            (work / 'reference.png').write_bytes(reference)
        command = [str(blender), '--background', '--factory-startup', '--disable-autoexec',
                   '--offline-mode', '--threads', '4', '--python-exit-code', '1',
                   '--python', str(WORKER), '--', str(source), str(work), *map(str, size)]
        env = dict(os.environ, BLENDER_USER_CONFIG=str(work / 'config'), TMPDIR=str(work),
                   PYTHONNOUSERSITE='1', OMP_NUM_THREADS='4', OPENBLAS_NUM_THREADS='1')
        with (work / 'render.log').open('w+b') as log:
            # The collection service signals cancellation when a foreground job
            # starts or the server closes. Stop only the group created here.
            with owned_process(command, cwd=work, env=env, stdin=subprocess.DEVNULL,
                               stdout=log, stderr=subprocess.STDOUT) as owner:
                child = owner.process
                while child.poll() is None:
                    if cancel is not None and cancel.is_set():
                        raise RuntimeError('Collection preview cancelled.')
                    if time.monotonic() >= deadline:
                        raise RuntimeError('The Collection preview render timed out.')
                    try:
                        child.wait(timeout=.1)
                    except subprocess.TimeoutExpired:
                        pass
                if child.returncode:
                    log.seek(max(0, log.tell() - 1500))
                    raise RuntimeError(f'Blender thumbnail failed ({child.returncode}). '
                                       + log.read().decode('utf-8', 'replace').strip())
        if cancel is not None and cancel.is_set():
            raise RuntimeError('Collection preview cancelled.')
        images = tuple(_webp(work / f'{mode}.png', size) for mode in ('textured', 'clay'))
        yaw_file = work / 'front-yaw.txt'
        yaw = int(yaw_file.read_text()) if yaw_file.is_file() else None
        return images, yaw if yaw in (0, 90, 180, -90) else None
