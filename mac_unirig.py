"""Apple Silicon adapter for the Studio job protocol. No model loads during polling."""
from pathlib import Path
import os

HOME = Path(__file__).resolve().parents[1] / 'unirig-mac'
PYTHON = HOME/'.venv/bin/python'
ENTRYPOINT = HOME/'run_workshop.py'
WEIGHTS = HOME.parent / 'models' / 'unirig'
FILES = {'skeleton.safetensors':1440598432, 'skin.safetensors':1458123556}

def availability():
    if not WEIGHTS.is_dir():
        return dict(ready=False, message='Connect the SD SSD to use UniRig.')
    try:
        for name, size in FILES.items():
            f = WEIGHTS/name
            if not f.is_file() or f.stat().st_size != size:
                return dict(ready=False, message=f'UniRig needs the complete {name} file on SD.')
    except OSError:
        return dict(ready=False, message='Check permission to read UniRig models on SD.')
    if not all(p.is_file() for p in (PYTHON, ENTRYPOINT, HOME/'unirig/direct.py', HOME/'requirements-mac.lock')):
        return dict(ready=False, message='The local UniRig installation is incomplete.')
    return dict(ready=True, message='UniRig · Apple Silicon CPU · models on SD')

def command_for_job(job):
    state = availability()
    if not state['ready']:
        raise RuntimeError(state['message'])
    os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',TOKENIZERS_PARALLELISM='false',
                      OMP_NUM_THREADS='6',OPENBLAS_NUM_THREADS='1',VECLIB_MAXIMUM_THREADS='6',
                      PYTHONNOUSERSITE='1')
    return [str(PYTHON),'-u',str(ENTRYPOINT),str(job.resolve())]
