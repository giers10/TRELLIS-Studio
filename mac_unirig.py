"""Read-only status and process boundary for the optional macOS UniRig runtime."""
from pathlib import Path
import hashlib
import os
import platform
import sys

ROOT = Path(__file__).resolve().parent
ENTRY = ROOT / 'UniRig' / 'run-model-mac.py'
PATCH = ROOT / 'installer' / 'unirig-mac.patch'
REQUIREMENTS = ROOT / 'installer' / 'requirements-unirig-mac.txt'
REVISION = '69ee59dc459d2da7cb0291930c1f944886c31d7c'
WEIGHTS_REVISION = 'd0ba4ef9784eee71dd88b47d207f0c2c8f9dd623'
WEIGHTS = {
    'skeleton.safetensors': (1440598432, '013bc852dec0ab9d5a89ce4be68d0993046f4a61f90ab1e94bdd944cb3ed6003'),
    'skin.safetensors': (1458123556, 'e1fafb94b26acb0b6e096e165c650448ea1cd4b04d2e1f23e05611e3998060c9'),
}


def supported():
    return sys.platform == 'darwin' and platform.machine() == 'arm64'


def paths():
    home = Path(os.environ.get('TRELLIS_UNIRIG_HOME') or
                Path.home() / 'Library/Application Support/TRELLIS Studio/UniRig').expanduser()
    weights = Path(os.environ.get('TRELLIS_UNIRIG_WEIGHTS') or home / 'weights').expanduser()
    if not home.is_absolute() or not weights.is_absolute():
        raise ValueError('Configure absolute UniRig runtime and weight directories.')
    key = hashlib.sha256(REVISION.encode() + PATCH.read_bytes() + REQUIREMENTS.read_bytes())
    return home / ('cpu-' + key.hexdigest()[:16]), weights


def availability():
    """Never import inference code, contact a network or read model contents here."""
    if not supported():
        return dict(ready=False, message='UniRig on macOS requires native Apple silicon Python.')
    try:
        runtime, weights = paths()
        python = runtime / '.venv/bin/python'
        required = (python, runtime / 'unirig/direct.py', runtime / 'ready', ENTRY)
        if not all(p.is_file() for p in required) or not os.access(python, os.X_OK):
            return dict(ready=False, message='Install the optional macOS CPU runtime. See docs/UNIRIG_MAC.md.')
        for name, (size, _) in WEIGHTS.items():
            path = weights / name
            if not path.is_file() or path.stat().st_size != size or not os.access(path, os.R_OK):
                return dict(ready=False, message=f'UniRig cannot read a complete {name}. Check the weights directory.')
    except ValueError as exc:
        return dict(ready=False, message=str(exc))
    except OSError:
        return dict(ready=False, message='Check the macOS UniRig installation and storage permissions.')
    return dict(ready=True, message='UniRig · Apple silicon CPU')


def command_for_job(job):
    state = availability()
    if not state['ready']:
        raise RuntimeError(state['message'])
    runtime, weights = paths()
    return [str(runtime / '.venv/bin/python'), '-I', '-u', str(ENTRY), str(job.resolve()), str(weights)]
