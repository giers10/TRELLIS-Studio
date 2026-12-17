"""One cancellable Workshop job with a saved version at each successful stage."""
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import traceback
import uuid

from mac_metal import projection_choice, stage_views
from native_process import owned_process
from studio_import import validate_glb
from studio_workspace import read, write

ROOT = Path(__file__).resolve().parent
STAGES = (('Generate', 'mac_metal_worker.py', 0, 60),
          ('ReQuad', 'mac_requad.py', 60, 75),
          ('UniRig', 'rig_worker.py', 75, 100))


def validate_recipe(value):
    from mac_requad import MAX_QUADS, MIN_QUADS
    if value is False:
        return None
    if value is True:
        value = {}
    if not isinstance(value, dict) or set(value) - {'target_quads', 'clean_shells'}:
        raise ValueError('Choose automatic rigging or leave it off.')
    target, clean = value.get('target_quads', 5000), value.get('clean_shells', True)
    if type(target) is not int or not MIN_QUADS <= target <= MAX_QUADS:
        raise ValueError(f'Choose a ReQuad target between {MIN_QUADS:,} and {MAX_QUADS:,}.')
    if type(clean) is not bool:
        raise ValueError('Choose whether to remove duplicate inner shells.')
    return dict(target_quads=target, clean_shells=clean)


def check_installation():
    from mac_requad import EXTENSION
    from mac_unirig import availability
    if not (EXTENSION/'__init__.py').is_file() or not (ROOT/'mac_requad_blender.py').is_file():
        raise ValueError('ReQuad is unavailable. Check the installation or turn off automatic rigging.')
    unirig = availability()
    if not unirig['ready']:
        raise ValueError(unirig['message']+' Turn off automatic rigging to generate just the model.')


def inputs(folder, settings, label, tags):
    folder.mkdir()
    write(folder/'settings.json', settings)
    write(folder/'metadata.json', dict(display_name=label, review_state='review', favorite=False, tags=tags))


def execute(folder, index, report):
    name, script, low, high = STAGES[index]
    print(f'[{index+1}/3] {name}', flush=True)
    command = [sys.executable, '-B', '-u', str(ROOT/script), str(folder)]
    with (folder/'generation.log').open('wb') as log:
        with owned_process(command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log,
                           stderr=subprocess.STDOUT) as child:
            while child.process.poll() is None:
                stage = read(folder/'status.json', {})
                fraction = max(0, min(100, stage.get('progress', 0)))
                percent = min(high-1, low + int(fraction*(high-low)/100))
                detail = stage.get('stage') or 'Starting…'
                if not detail.startswith(name+' · '):
                    detail = f'{name} · {detail}'
                report('running', f'{index+1}/3 · {detail}', max(1, percent))
                time.sleep(.6)
            code = child.process.returncode
    result = read(folder/'status.json', {})
    with (folder/'generation.log').open('rb') as log:
        shutil.copyfileobj(log, sys.stdout.buffer)
    if code or result.get('state') != 'done':
        raise ValueError(result.get('error') or result.get('stage') or f'{name} stopped unexpectedly.')
    model = validate_glb(folder/'model.glb')
    if not (folder/'model.blend').is_file():
        raise ValueError(f'{name} did not produce the Blender companion.')
    if index == 1 and not result['result'].get('quads'):
        raise ValueError('ReQuad did not produce a quad mesh.')
    if index == 2 and (not model.get('skins') or not result['result'].get('bones')):
        raise ValueError('UniRig did not produce a skinned model.')
    return result['result']


def run(job):
    started = time.monotonic()
    completed = []
    phase = 0

    def report(state, stage, progress, **details):
        write(job/'status.json', dict(state=state, stage=stage, progress=progress,
              operation='metal' if state != 'done' else None, elapsed=round(time.monotonic()-started, 1),
              completed_versions=completed, **details))

    try:
        recipe = read(job/'settings.json')
        label = recipe.pop('source_label',None) or read(job/'metadata.json')['display_name']
        preparation = validate_recipe(recipe['auto_rig'])
        recipe['project_views'] = projection_choice(dict(recipe), recipe['metal_views'], recipe['metal']['texture'])
        check_installation()
        # Staged children stay invisible until complete. The selected ID and cancel
        # target remain constant even while workers change.
        with tempfile.TemporaryDirectory(prefix='.steps-', dir=job) as temp:
            base = Path(temp)
            source, quad, rig = (base/uuid.uuid4().hex for _ in STAGES)
            inputs(source, recipe, label, ['Metal'])
            stage_views(job, source, recipe['metal_views'])
            shutil.copyfile(job/'prepared.png', source/'prepared.png')
            execute(source, 0, report)
            generated = read(source/'settings.json')
            phase = 1
            qsettings = dict(name=recipe['name'][:48]+'-requad', created=time.time(),
                             asset_type='imported', source_kind='requad', parent_id=source.name,
                             metal_views=recipe['metal_views'], project_views=recipe['project_views'],
                             metal_source=True, surface_cleanup=generated.get('surface_cleanup'),
                             preparation=preparation, animation_clips=[], height_m=generated['height_m'],
                             texture_size=generated['texture_size'])
            try:
                inputs(quad, qsettings, label[:70]+' · ReQuad', ['ReQuad'])
                shutil.copyfile(source/'model.glb', quad/'source.glb')
                stage_views(source, quad, recipe['metal_views'])
            finally:
                source.rename(job.parent/source.name)
                completed.append(source.name)
            execute(quad, 1, report)
            remesh = read(quad/'settings.json')
            phase = 2
            # Empty rig_options selects the automatic Mac path, including the final
            # weight, skeleton and deformation checks used by manual Auto-rig.
            rsettings = dict(name=qsettings['name']+'-rig', created=time.time(),
                             asset_type='rigged', source_kind='unirig', parent_id=quad.name,
                             animation_clips=[], rig_options={}, height_m=remesh['height_m'],
                             texture_size=remesh['texture_size'], quads=remesh['quads'],
                             metal=recipe['metal'], metal_views=recipe['metal_views'], auto_rig=preparation)
            rsettings.update({key:remesh[key] for key in ('material_transfer','project_views','reference_projection',
                                                         'surface_cleanup','topology_repair')
                              if key in remesh})
            try:
                inputs(rig, rsettings, label[:74]+' · rig', ['Metal','ReQuad','UniRig'])
                shutil.copyfile(job/'input.png', rig/'input.png')
                shutil.copyfile(quad/'model.glb', rig/'source.glb')
                shutil.copyfile(quad/'model.blend', rig/'requad-source.blend')
            finally:
                quad.rename(job.parent/quad.name)
                completed.append(quad.name)
            result = execute(rig, 2, report)
            if result.get('quads') != remesh['quads']:
                raise ValueError('The rig could not preserve the ReQuad topology.')
            for item in rig.iterdir():
                if item.name not in ('status.json','generation.log','settings.json','metadata.json','input.png'):
                    item.replace(job/item.name)
            # Publish the final model only after the complete rig and its source
            # files have arrived. Keep the original references for reuse.
            (rig/'metadata.json').replace(job/'metadata.json')
            (rig/'settings.json').replace(job/'settings.json')
            stage = 'Rig ready · check deformation' if result.get('rig_warning') else 'Rig ready'
            report('done', stage, 100, result=result)
        return 0
    except Exception as error:
        traceback.print_exc()
        name = STAGES[phase][0]
        saved = ('', ' The generated model is in your collection.',
                 ' The generated model and ReQuad copy are in your collection.')[len(completed)]
        report('error', name+' failed', 0, error=f'{name} failed. {error}{saved}')
        return 1


if __name__ == '__main__':
    def stop(*_):
        raise SystemExit(143)
    signal.signal(signal.SIGTERM, stop)
    sys.exit(run(Path(sys.argv[1]).resolve()))
