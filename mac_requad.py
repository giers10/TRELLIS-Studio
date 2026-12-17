"""ReQuad jobs for the local Workshop. GLB previews accompany native Blender meshes."""
from pathlib import Path
import json
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import traceback

from studio_import import find_blender, validate_glb
from studio_workspace import write

ROOT = Path(__file__).resolve().parent
EXTENSION = ROOT.parent / 'requad'
MIN_QUADS, MAX_QUADS = 100, 100000


def inspect_source(path):
    if not find_blender():
        raise ValueError('Install or configure Blender before using ReQuad.')
    if not (EXTENSION / '__init__.py').is_file() or not (ROOT / 'mac_requad_blender.py').is_file():
        raise ValueError('The local ReQuad installation is incomplete.')
    data = validate_glb(path)
    if data.get('skins') or data.get('animations'):
        raise ValueError('Select the original unrigged model. Remesh it before rigging.')
    count = 0
    for mesh in data['meshes']:
        for p in mesh['primitives']:
            if p.get('mode',4) != 4 or p.get('targets'):
                raise ValueError('ReQuad needs a static triangle surface without shape keys.')
            ref = p.get('indices',p['attributes']['POSITION'])
            count += data['accessors'][ref]['count'] // 3
    if not count:
        raise ValueError('ReQuad needs a surface with faces.')
    return dict(supported=True, source_triangles=count, min_target=MIN_QUADS,
                max_target=MAX_QUADS, default_target=5000)


def run(job):
    from native_process import owned_process
    start = time.monotonic()
    def state(status, label, progress, **details):
        write(job/'status.json',dict(state=status,stage=label,progress=progress,
              elapsed=round(time.monotonic()-start,1),operation='requad',**details))
    try:
        state('running', 'Preparing mesh for ReQuad', 8)
        settings=json.loads((job/'settings.json').read_text())
        info=inspect_source(job/'source.glb')
        command = [str(find_blender()), '--background', '--factory-startup', '--disable-autoexec', '--offline-mode',
                   '--python-exit-code','1','--python',str(ROOT/'mac_requad_blender.py'),'--',str(job)]
        surface = settings.get('surface_cleanup') or {}
        prepared = False
        with TemporaryDirectory(prefix='.exterior-', dir=job) as tmp:
            if (settings.get('metal_source') and settings['preparation'].get('clean_shells',True)
                    and surface.get('method') not in ('exterior','repaired')):
                from mac_legacy_shell import prepare, describe
                state('running','Checking for connected inner walls',14)
                replacement = Path(tmp)/'exterior.glb'
                surface = describe(prepare(job/'source.glb', replacement))
                if surface.pop('applied'):
                    validate_glb(replacement)
                    command.append(str(replacement))
                    prepared = True
            state('running', 'ReQuad · rebuilding topology', 30)
            with owned_process(command, cwd=ROOT, stdout=sys.stdout, stderr=subprocess.STDOUT) as child:
                code=child.process.wait(timeout=2400)
        if code:
            reason=job/'requad-error.json'
            if reason.is_file():
                raise ValueError(json.loads(reason.read_text())['message'])
            raise ValueError('ReQuad could not complete this surface. Try a different quad count or repair non-manifold areas.')
        state('running','Checking quad mesh and Blender file',85)
        result=json.loads((job/'result.json').read_text())
        validate_glb(job/'model.glb')
        if not (job/'model.blend').stat().st_size or not result.get('quads'):
            raise ValueError('No editable quad mesh was produced.')
        result.update(source_triangles=info['source_triangles'], topology_engine='ReQuad')
        if result.get('removed_inner_triangles'):
            surface = dict(method='repaired', removed_inner_triangles=result['removed_inner_triangles'])
        elif prepared:
            result['removed_inner_triangles'] = surface['removed_inner_triangles']
        if surface:
            result['surface_cleanup'] = settings['surface_cleanup'] = surface
        method = result.get('material_transfer',{}).get('method')
        if settings.get('project_views'):
            if method == 'baked':
                from mac_reference_project import project
                state('running','ReQuad · projecting reference details onto the new UVs',90)
                projection = project(job, settings['metal_views'])
            else:
                projection = dict(method='skipped', views=[], skipped={},
                                  reason='Reference details require a successful material bake.')
            result['reference_projection'] = settings['reference_projection'] = projection
        settings.update({key:result[key] for key in ('height_m','triangles','texture_size','quads','material_transfer','topology_repair') if key in result})
        write(job/'settings.json',settings)
        write(job/'result.json',result)
        extra = {'baked':' · materials baked', 'fallback':' · check projected UVs'}.get(method,'')
        if settings.get('project_views'):
            extra += (' · reference details applied' if projection['method']=='projected'
                      else ' · reference projection skipped')
        state('done',f"ReQuad · {result['quads']:,} quads"+extra,100,result=result)
    except Exception as exc:
        traceback.print_exc()
        error = ('ReQuad timed out. Try a smaller target.' if isinstance(exc,subprocess.TimeoutExpired)
                 else str(exc) if isinstance(exc,ValueError) else 'See the ReQuad job log for details.')
        state('error','ReQuad interrupted',0,error=error)
        sys.exit(1)


if __name__ == '__main__':
    run(Path(sys.argv[1]).resolve())
