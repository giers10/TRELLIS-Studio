"""Stage the Apple silicon Workshop source in a fresh runtime directory."""
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import hashlib
import json
import shutil
import subprocess
import tarfile
import zipfile

MAC = Path(__file__).resolve().parent
REPO = MAC.parent
COMFY = '69ee59dc459d2da7cb0291930c1f944886c31d7c'
COMFY_SHA = '2a173ebaadf93928647182156b7fbb105993fdd78186b5f5e87a91bf77af365e'
REQUAD = 'requad-0.11.3-macos_arm64.zip'
REQUAD_SHA = 'e5002ff8ad69649a792386c91aab43d2ecf36224b9955896cd645f30d55dc4c7'
MODULES = (
    'configs.py', 'data_order.py', 'data_spec.py', 'data_vertex_group.py',
    'michelangelo_encoder.py', 'model_parse.py', 'model_spec.py', 'opt_350m_config.json',
    'parse_encoder.py', 'ptv3_encoder.py', 'serialization.py', 'tokenizer_parse.py',
    'tokenizer_part.py', 'tokenizer_spec.py', 'unirig_ar.py', 'unirig_skin.py',
)


def verify(path, expected):
    with path.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
            raise ValueError(f'Checksum failed for {path.name}')


def dependency(local, tmp, name, url, digest):
    path = local or tmp / name
    if local is None:
        subprocess.run(['curl', '--fail', '--location', '--retry', '3', '--proto', '=https',
                        '--proto-redir', '=https', '--output', path, url], check=True)
    verify(path, digest)
    return path


def sources(dest):
    # Copy only versioned files, including the Tauri lock file and the two
    # source patches. Never copy a local target, venv or model library.
    files = subprocess.check_output(['git', 'ls-files', '-z'], cwd=REPO).decode().split('\0')
    for name in filter(None, files):
        src = REPO / name
        if not src.is_file() or src.is_symlink():
            raise ValueError(f'Expected a regular source file at {name}')
        if src.is_relative_to(MAC):
            rel = src.relative_to(MAC)
            if rel.parts[0] not in ('desktop', 'metal', 'unirig-mac', 'USER-GUIDE.md'):
                continue
            target = dest / rel
        else:
            target = dest / 'studio' / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)


def cpu_modules(home, archive):
    package = home / 'unirig'
    package.mkdir()
    with tarfile.open(archive, 'r:gz') as bundle:
        for name in MODULES:
            member = bundle.getmember(f'ComfyUI-UniRig-{COMFY}/nodes/unirig/{name}')
            if not member.isfile():
                raise ValueError(f'Unexpected module in source archive: {name}')
            (package / name).write_bytes(bundle.extractfile(member).read())
    shutil.copyfile(REPO / 'licenses/ComfyUI-UniRig-GPL-3.0.txt', package / 'LICENSE')
    shutil.copyfile(REPO / 'licenses/UniRig-MIT.txt', package / 'LICENSE-UniRig')
    subprocess.run(['git', 'apply', '--no-index', '--unidiff-zero',
                    REPO / 'installer/unirig-mac.patch'], cwd=home, check=True)


def check_models(models):
    weights = json.loads((MAC / 'unirig-mac/weights.json').read_text())
    for item in weights['weights']:
        verify(models / 'unirig' / item['name'], item['sha256'])
    for name in ('ss_flow', 'ss_dec', 'dinov3', 'shape_dec', 'tex_dec',
                 'shape_flow_512', 'tex_flow_512'):
        if not (models / 'trellis-studio' / (name + '.gguf')).is_file():
            raise ValueError(f'Missing TRELLIS.2 file {name}.gguf')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--models', type=Path, required=True, help='Existing parent of trellis-studio/ and unirig/')
    parser.add_argument('--runtime', type=Path, default=Path.home()/'.local/share/trellis-workshop')
    parser.add_argument('--unirig-archive', type=Path)
    parser.add_argument('--requad-archive', type=Path)
    args = parser.parse_args()
    dest = args.runtime.expanduser().absolute()
    if dest.exists() or dest.is_symlink() or dest.resolve().is_relative_to(REPO):
        parser.error('Choose an unused runtime path outside the source checkout.')
    models = args.models.expanduser().resolve(strict=True)
    check_models(models)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as temp:
        tmp = Path(temp)
        archive = dependency(args.unirig_archive, tmp, 'unirig.tar.gz',
            f'https://codeload.github.com/PozzettiAndrea/ComfyUI-UniRig/tar.gz/{COMFY}', COMFY_SHA)
        extension = dependency(args.requad_archive, tmp, REQUAD,
            f'https://github.com/mlstr0m/requad/releases/download/v0.11.3/{REQUAD}', REQUAD_SHA)
        stage = tmp / 'runtime'
        sources(stage)
        cpu_modules(stage / 'unirig-mac', archive)
        with zipfile.ZipFile(extension) as bundle:
            bundle.extractall(stage / 'requad')
        for engine in ('quadwild', 'quad_from_patches'):
            executable = stage / 'requad/engine/macos-arm64' / engine
            executable.chmod(0o755)
        (stage / 'models').symlink_to(models, target_is_directory=True)
        (stage / 'macos').mkdir()
        stage.rename(dest)
    print(f'Staged {dest}. Follow mac-workshop/README.md to build the runtimes and app.')


if __name__ == '__main__':
    main()
