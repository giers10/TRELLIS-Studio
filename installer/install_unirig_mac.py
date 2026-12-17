"""Install a separate, versioned UniRig CPU runtime for Apple silicon."""
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mac_unirig import PATCH, REQUIREMENTS, REVISION, WEIGHTS, WEIGHTS_REVISION, paths, supported

ARCHIVE = f'https://codeload.github.com/PozzettiAndrea/ComfyUI-UniRig/tar.gz/{REVISION}'
ARCHIVE_HASH = '2a173ebaadf93928647182156b7fbb105993fdd78186b5f5e87a91bf77af365e'
MODEL_URL = f'https://huggingface.co/apozz/UniRig-safetensors/resolve/{WEIGHTS_REVISION}'
MODULES = (
    'configs.py', 'data_order.py', 'data_spec.py', 'data_vertex_group.py',
    'michelangelo_encoder.py', 'model_parse.py', 'model_spec.py', 'opt_350m_config.json',
    'parse_encoder.py', 'ptv3_encoder.py', 'serialization.py', 'tokenizer_parse.py',
    'tokenizer_part.py', 'tokenizer_spec.py', 'unirig_ar.py', 'unirig_skin.py',
)


def verify(path, expected, size=None):
    if not path.is_file() or (size and path.stat().st_size != size):
        raise ValueError(f'Missing or incomplete file: {path.name}.')
    with path.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
            raise ValueError(f'Checksum failed for {path.name}. Supply the pinned file and retry.')


def download(url, destination):
    subprocess.run(['curl', '--fail', '--location', '--retry', '3', '--proto', '=https',
                    '--proto-redir', '=https', '--output', str(destination), url], check=True)


def check_weights(folder, fetch):
    if fetch:
        folder.mkdir(parents=True, exist_ok=True)
    for name, (size, digest) in WEIGHTS.items():
        path = folder / name
        if not path.exists():
            if not fetch:
                raise ValueError(f'Missing {name}. Provide the weights or pass --download-weights.')
            with TemporaryDirectory(dir=folder) as temp:
                candidate = Path(temp) / name
                download(f'{MODEL_URL}/{name}', candidate)
                verify(candidate, digest, size)
                candidate.rename(path)
        else:
            verify(path, digest, size)
        print(f'Verified {name}', flush=True)


def prepare_package(stage, archive):
    verify(archive, ARCHIVE_HASH)
    package = stage / 'unirig'
    package.mkdir()
    with tarfile.open(archive, 'r:gz') as bundle:
        # Never extract arbitrary paths, links, ComfyUI installers or startup scripts.
        for filename in MODULES:
            member = bundle.getmember(f'ComfyUI-UniRig-{REVISION}/nodes/unirig/{filename}')
            if not member.isfile():
                raise ValueError(f'Unexpected module in source archive: {filename}')
            (package / filename).write_bytes(bundle.extractfile(member).read())
    shutil.copyfile(ROOT / 'licenses/ComfyUI-UniRig-GPL-3.0.txt', package / 'LICENSE')
    shutil.copyfile(ROOT / 'licenses/UniRig-MIT.txt', package / 'LICENSE-UniRig')
    subprocess.run(['git', 'apply', '--no-index', '--unidiff-zero', str(PATCH)], cwd=stage, check=True)


def probe(runtime):
    # Isolated Python deliberately ignores PYTHONPATH and user site packages.
    subprocess.run([str(runtime / '.venv/bin/python'), '-I', '-c',
                    'import sys; sys.path.insert(0, sys.argv[1]); '
                    'from unirig import direct, point_ops; import fast_simplification, scipy, trimesh',
                    str(runtime)], check=True,
                   env=dict(os.environ, HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1'))


def install(args):
    if not supported():
        raise ValueError('Use native arm64 Python on an Apple silicon Mac.')
    runtime, weights = paths()
    if runtime.resolve().is_relative_to(ROOT) or weights.resolve().is_relative_to(ROOT):
        raise ValueError('Select external directories outside the Studio source tree.')
    check_weights(weights, args.download_weights)
    if runtime.exists() or args.check:
        if not (runtime / 'ready').is_file():
            raise ValueError('No complete CPU runtime here. Choose a clean TRELLIS_UNIRIG_HOME and run setup.')
        probe(runtime)
        return
    runtime.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=runtime.parent) as temp:
        stage = Path(temp)
        archive = args.source_archive
        if archive is None:
            archive = stage / 'source.tar.gz'
            download(ARCHIVE, archive)
        prepare_package(stage, archive)
        py = stage / '.venv/bin/python'
        uv = ['uv', '--offline'] if args.offline else ['uv']
        subprocess.run([*uv, 'venv', '--relocatable', '--python', '3.11', str(stage / '.venv')], check=True)
        subprocess.run([*uv, 'pip', 'install', '--python', str(py), '--only-binary=:all:',
                        '-r', str(REQUIREMENTS)], check=True)
        probe(stage)
        if not args.source_archive:
            archive.unlink()
        (stage / 'ready').write_text(REVISION + '\n', encoding='utf-8')
        stage.rename(runtime)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--download-weights', action='store_true', help='Fetch missing model files (about 2.9 GB).')
    mode.add_argument('--check', action='store_true', help='Recheck the installed runtime and both weight digests.')
    mode.add_argument('--offline', action='store_true', help='Use a local source archive and cached uv wheels.')
    parser.add_argument('--source-archive', type=Path, help='Pinned ComfyUI-UniRig source tarball.')
    args = parser.parse_args()
    if args.offline and not args.source_archive:
        parser.error('--offline requires --source-archive')
    try:
        install(args)
    except (OSError, ValueError, tarfile.TarError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f'UniRig setup failed: {exc}') from exc
    print('Apple silicon CPU UniRig is ready.')
