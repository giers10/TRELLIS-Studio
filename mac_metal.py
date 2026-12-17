"""Private, offline TRELLIS.2 image generation for the Mac Workshop."""
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
import time
import uuid

from fastapi import HTTPException
from PIL import Image
from studio_import import find_blender
from studio_workspace import write
from pixal3d_runtime import VIEW_FILES as VIEWS

ROOT = Path(__file__).resolve().parent
SERVER = ROOT.parent / 'metal' / 'trellis-server'
MODELS = ROOT.parent / 'models' / 'trellis-studio'
DEFAULT = dict(resolution=512, steps=12, seed=42, faces=150000, texture=True,
               bg_removal='auto', uv='box', atlas='auto', normal_map=False)
CHOICES = dict(resolution=(512,1024,1536), bg_removal=('auto','birefnet','threshold'),
               uv=('box','xatlas'), atlas=('auto','512','1024','2048','4096','8192'))


def projection_choice(payload, roles, textured=True):
    """Keep Workshop-only settings out of the trellis.cpp request."""
    enabled = payload.pop('project_views', textured and set(roles) == set(VIEWS))
    if type(enabled) is not bool:
        raise ValueError('Choose whether to project the reference images.')
    if enabled and not textured:
        raise ValueError('Enable PBR textures to project the reference images.')
    if enabled and not roles:
        raise ValueError('Choose a textured Metal generation with saved reference images.')
    return enabled


def saved_views(folder, settings):
    """Use only the known local filenames written by create_job."""
    roles = settings.get('metal_views')
    if not isinstance(roles, list) or folder.is_symlink():
        return []
    available = []
    for role, name in VIEWS.items():
        path = folder / name
        if role not in roles or path.is_symlink() or not path.is_file():
            continue
        try:
            if path.stat().st_size > 25 * 1024**2:
                continue
            with Image.open(path, formats=['PNG']) as image:
                if (image.mode == 'RGBA' and image.n_frames == 1
                        and 16 <= min(image.size) <= max(image.size) <= 2048):
                    available.append(role)
        except (OSError, ValueError, Image.DecompressionBombError):
            continue
    return available


def stage_views(source, target, roles):
    """Copy the fixed camera inputs without following links to other files."""
    for role in roles:
        name = VIEWS[role]
        path = source/name
        if source.is_symlink() or path.is_symlink() or not path.is_file():
            raise ValueError(f'The saved {role} reference is unavailable.')
        shutil.copyfile(path, target/name)


def projection_source(folder, settings):
    """Never project an already painted base map a second time."""
    if (settings.get('reference_projection') or {}).get('method') == 'projected':
        return folder/'original.glb'
    return folder/'model.glb'


def requad_views(folder, settings):
    if settings.get('source_kind') != 'metal' or not (settings.get('metal') or {}).get('texture'):
        return []
    path = projection_source(folder, settings)
    if path.is_symlink() or not path.is_file():
        return []
    return saved_views(folder, settings)


def validate_options(data):
    if not isinstance(data, dict) or set(data) - set(DEFAULT):
        raise ValueError('Unknown generation options.')
    options = {**DEFAULT, **data}
    for key, value in options.items():
        if type(value) is not type(DEFAULT[key]) or (key in CHOICES and value not in CHOICES[key]):
            raise ValueError(f'Invalid value for {key}.')
    for key, low, high in [('steps',1,50),('faces',1000,2000000),('seed',0,2147483647)]:
        if not low <= options[key] <= high:
            raise ValueError(f'Choose {low:,} to {high:,} for {key}.')
    if not options['texture']:
        options.update(normal_map=False, atlas='auto')
    return options


def availability(options=None):
    options = options or DEFAULT
    if not SERVER.is_file() or not os.access(SERVER,os.X_OK):
        return dict(ready=False, message='The Workshop Metal engine is missing. Restore the local installation.')
    if not MODELS.is_dir():
        return dict(ready=False, message='Connect the SD drive to load the TRELLIS.2 models.')
    names = ['ss_flow','ss_dec','dinov3','shape_flow_512','shape_dec']
    if options['resolution'] > 512:
        names.append('shape_flow_1024')
    if options['texture']:
        names.extend(['tex_flow_512','tex_dec'])
        if options['resolution'] > 512:
            names.append('tex_flow_1024')
    if options['bg_removal'] == 'birefnet':
        names.append('birefnet')
    for name in names:
        weight = MODELS / (name + '.gguf')
        if not weight.is_file() or not os.access(weight, os.R_OK):
            return dict(ready=False, message=f'Check {weight.name} on the SD drive.')
    if not find_blender():
        return dict(ready=False, message='Install Blender in Applications to prepare the model.')
    return dict(ready=True, message='TRELLIS.2 · Metal · Models on SD', multiview=True)


async def create_job(output, read_image, launch, name, raw_options, uploads):
    """Stage normalized uploads, then publish the complete job in one rename."""
    try:
        raw = json.loads(raw_options)
        if not isinstance(raw,dict):
            raise ValueError('Expected a JSON object of generation options.')
        auto_rig = None
        if 'auto_rig' in raw:
            from mac_metal_pipeline import validate_recipe, check_installation
            auto_rig = validate_recipe(raw.pop('auto_rig'))
            if auto_rig:
                check_installation()
        clean_shells = raw.pop('clean_shells', (auto_rig or {}).get('clean_shells', True))
        if type(clean_shells) is not bool:
            raise ValueError('Choose whether to remove duplicate inner walls.')
        if auto_rig:
            auto_rig['clean_shells'] = clean_shells
        supplied = [role for role in VIEWS if uploads.get(role) is not None]
        project_views = projection_choice(raw, supplied, raw.get('texture',True))
        options = validate_options(raw)
    except (ValueError,TypeError) as error:
        raise HTTPException(400,str(error)) from error
    status = availability(options)
    if not status['ready']:
        raise HTTPException(503,status['message'])
    name = name.strip() or 'New model'
    if len(name)>80 or any(ord(char)<32 for char in name):
        raise HTTPException(400,'Use a model name of up to 80 characters.')
    safe = re.sub('[^A-Za-z0-9_-]+','-',name).strip('-')[:50] or 'Model'
    folder = output / uuid.uuid4().hex
    with TemporaryDirectory(prefix='.metal-', dir=output) as temp:
        job = Path(temp) / folder.name
        job.mkdir()
        views = []
        for view,upload in uploads.items():
            if upload is None:
                continue
            picture, _, _format = await read_image(upload, view.title()+' image',
                                                   restrict_formats=True, preserve_original=True)
            if not picture.getchannel('A').getbbox():
                raise HTTPException(400,f'The {view} image is fully transparent.')
            if min(picture.size) < 16:
                raise HTTPException(400,'Use an image at least 16 pixels across.')
            picture.save(job / VIEWS[view], compress_level=2)
            views.append(view)
        # Workshop uses prepared.png for the in-progress reference.
        (job / 'prepared.png').write_bytes((job / 'input.png').read_bytes())
        write(job/'settings.json', dict(name=safe, asset_type='imported', source_kind='metal',
              engine='trellis.cpp', created=time.time(), source_filename=safe+'.glb', original_file='original.glb',
              height_m=0, texture_size=0, triangles=0, resolution=options['resolution'],
              seed=options['seed'], metal=options, metal_views=views, project_views=project_views,
              clean_shells=clean_shells,
              **({'auto_rig':auto_rig, 'source_label':name} if auto_rig else {})))
        write(job/'metadata.json',dict(display_name=(name[:65]+' · Auto-rig' if auto_rig else name),review_state='review',favorite=False,tags=['Metal']))
        write(job/'status.json',dict(state='queued',stage='Starting TRELLIS.2 on Metal',progress=1,operation='metal'))
        job.rename(folder)
    try:
        launch(folder,'mac_metal_pipeline.py' if auto_rig else 'mac_metal_worker.py')
    except OSError as error:
        write(folder/'status.json',dict(state='error', stage='Metal startup failed', progress=0,
                                         operation='metal',error=str(error)))
        raise HTTPException(503,'Unable to start the Metal worker.') from error
    return {'id':folder.name}
