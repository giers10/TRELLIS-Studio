"""Run one private trellis.cpp Metal server for one owned Workshop job."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import uuid

from mac_metal import MODELS, SERVER, VIEWS, availability, validate_options
from native_process import owned_process
from studio_import import MAX_BYTES, validate_glb
from studio_workspace import read, write

HOST = '127.0.0.1'
STAGES = {
    1: ('Preparing the reference', 6, 12),
    2: ('Encoding image features', 12, 20),
    3: ('Building the 3D structure', 20, 45),
    4: ('Generating shape', 45, 65),
    5: ('Decoding the mesh', 65, 70),
    6: ('Generating PBR materials', 70, 87),
    7: ('Finishing the surface', 87, 94),
}


def multipart(job, options, views):
    boundary = uuid.uuid4().hex
    chunks = []
    def part(key, content, filename=None):
        header = f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"'
        if filename:
            header += f'; filename="{filename}"\r\nContent-Type: image/png'
        chunks.extend([(header+'\r\n\r\n').encode(), content, b'\r\n'])
    for view in views:
        filename=VIEWS[view]
        part('image',(job / filename).read_bytes(),filename)
    fields = dict(model='trellis', webp='off', **{k:v for k,v in options.items() if k != 'steps'})
    if len(views)>1:
        fields['azimuths'] = ','.join(views)
        fields['elevations'] = ','.join('0' for _ in views)
    for key,value in fields.items():
        if value == 'auto':
            continue
        if type(value) is bool:
            value = 'on' if value else 'off'
        part(key,str(value).encode())
    chunks.append(f'--{boundary}--\r\n'.encode())
    return b''.join(chunks), {'Content-Type': 'multipart/form-data; boundary='+boundary}


def call(port, path, method='GET', body=None, headers=None, dest=None):
    conn = HTTPConnection(HOST,port,timeout=60 if dest or body else 8)
    try:
        conn.request(method,path,body=body,headers=headers or {})
        response = conn.getresponse()
        if response.status not in (200,202):
            detail=response.read(4096).decode(errors='replace')
            raise RuntimeError(f'Metal engine returned {response.status}. {detail[:300]}')
        if dest is not None:
            total = 0
            with dest.open('xb') as stream:
                while data:=response.read(1024*1024):
                    total += len(data)
                    if total>MAX_BYTES:
                        raise ValueError('Model exceeds 500 MB. Lower the face count or texture size.')
                    stream.write(data)
            return
        return json.loads(response.read(65536))
    finally:
        conn.close()


def wait_for_engine(port, child):
    # Verify the listener belongs to this job before sharing any reference images.
    deadline=time.monotonic()+35
    while time.monotonic()<deadline:
        if child.poll() is not None:
            raise RuntimeError('Metal failed to start. Check the generation log.')
        listeners=subprocess.run(['/usr/sbin/lsof','-nP','-a','-p',str(child.pid),
                  f'-iTCP@{HOST}:{port}','-sTCP:LISTEN','-t'],capture_output=True,text=True,timeout=4)
        if str(child.pid) in listeners.stdout.splitlines():
            caps=call(port,'/capabilities')
            if not caps.get('models',{}).get('trellis'):
                raise RuntimeError('TRELLIS.2 weights unavailable. Check the SD drive.')
            return caps
        time.sleep(.25)
    raise RuntimeError('The Metal engine did not start in time.')


def clean_shells(settings):
    return settings.get('clean_shells', (settings.get('auto_rig') or {}).get('clean_shells', True))


def engine_env(tmp, settings):
    env=dict(os.environ,TMPDIR=tmp+'/',TRELLIS_FA_FAST='1')
    for key in ('TRELLIS_BACKEND','TRELLIS_WORKSHOP_EXTERIOR','TRELLIS_WORKSHOP_SEAL_RADIUS',
                'TRELLIS_QEM_PRESERVE_TOPOLOGY','TRELLIS_REMESH_TETS'):
        env.pop(key,None)
    if settings['metal']['texture'] and clean_shells(settings):
        env.update(TRELLIS_WORKSHOP_EXTERIOR='1', TRELLIS_QEM_PRESERVE_TOPOLOGY='1')
    return env


def generate(job, settings, report):
    options=validate_options(settings['metal'])
    views=settings['metal_views']
    if not views or views[0]!='front' or len(views)!=len(set(views)) or set(views)-set(VIEWS):
        raise ValueError('Invalid reference views.')
    status=availability(options)
    if not status['ready']:
        raise RuntimeError(status['message'])
    with socket.socket() as sock:
        sock.bind((HOST,0))
        port=sock.getsockname()[1]
    command=[str(SERVER),'--models',str(MODELS),'--gpu','0','--require-gpu',
             '--host',HOST,'--port',str(port),'--steps',str(options['steps'])]
    with tempfile.TemporaryDirectory(prefix='trellis-metal-') as tmp:
        env=engine_env(tmp,settings)
        with (Path(tmp)/'engine.log').open('wb') as out, owned_process(command,cwd=tmp,
                stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,env=env) as owner, \
                (Path(tmp)/'engine.log').open('rb') as log:
            def drain():
                nonlocal phase, label, progress
                raw = log.read().decode('utf-8','replace')
                if not raw: return
                print(raw, end='', flush=True)
                for line in raw.splitlines():
                    if stage:=re.search(r'\[([1-7])/[67]\]',line):
                        phase=int(stage[1])
                        label, start, _=STAGES[phase]
                        progress=max(progress,start)
                    if phase and '[flow]' in line and (match:=re.search(r'(\d+)/(\d+)',line)):
                        count,total=map(int,match.groups())
                        name,start,end=STAGES[phase]
                        label=f'{name} · {count}/{total}'
                        progress=max(progress, start+int((end-start)*count/max(1,total)))
            phase, label, progress=0,'Starting Apple Metal',3
            process=owner.process
            try:
                caps=wait_for_engine(port,process)
                if len(views)>1 and not caps.get('multiview'):
                    raise RuntimeError('This Metal engine only supports one image.')
                body,headers=multipart(job,options,views)
                response=call(port,'/jobs','POST',body,headers)
                del body
                identifier=response['id']
                if not re.fullmatch(r'[\w-]+',identifier):
                    raise RuntimeError('Invalid job returned by the Metal engine.')
                path='/jobs/'+identifier
                deadline=time.monotonic()+4*3600
                while time.monotonic()<deadline:
                    if process.poll() is not None:
                        raise RuntimeError('Metal stopped unexpectedly. Try 512 resolution and check the SD drive.')
                    drain()
                    report('running',label,progress)
                    info=call(port,path)
                    if info['status']=='done':
                        call(port,path+'/result',dest=job/'original.glb')
                        validate_glb(job/'original.glb')
                        return
                    if info['status'] not in ('running','queued'):
                        raise RuntimeError(info.get('error') or 'The Metal job stopped.')
                    time.sleep(1.5)
                raise TimeoutError('The Metal job exceeded four hours.')
            finally:
                drain()


def run(job):
    start=time.monotonic()
    def report(state,stage,progress,**extra):
        write(job/'status.json',dict(state=state,stage=stage,progress=progress,operation='metal',
              elapsed=round(time.monotonic()-start,1),**extra))
    try:
        report('running','Loading TRELLIS.2',2)
        settings=json.loads((job/'settings.json').read_text())
        generate(job,settings,report)
        surface = None
        if settings.get('metal',{}).get('texture') and (job/'original.glb').is_file():
            surface = dict(method='kept')
            if clean_shells(settings):
                # Large openings may defeat the grid flood. Only replace a
                # residual thin double wall if its exterior can be verified.
                from mac_legacy_shell import prepare, describe
                report('running','Checking the exterior surface',95)
                with tempfile.TemporaryDirectory(dir=job) as scratch:
                    replacement = Path(scratch)/'exterior.glb'
                    source = job/'original.glb'
                    surface = describe(prepare(source, replacement), default='exterior')
                    # The optional second pass reports only its own changes.
                    # An ordinary native extraction needs no fallback.
                    if surface.pop('applied'):
                        validate_glb(replacement)
                        os.link(source, job/'engine.glb')
                        replacement.replace(source)
        report('running','Preparing the Blender scene',96)
        from mac_metal_finish import finish
        result=finish(job)
        if surface:
            result['surface_cleanup'] = surface
            write(job/'result.json',result)
            write(job/'settings.json',dict(read(job/'settings.json'),surface_cleanup=surface))
        # In a chained job ReQuad first creates a new, non-overlapping UV map.
        # Preserve its unpainted source and project once on that new map instead.
        if settings.get('project_views') and not settings.get('auto_rig'):
            from mac_reference_project import project
            report('running','Projecting reference details onto the model',98)
            projection = project(job, settings['metal_views'])
            result['reference_projection'] = projection
            write(job/'result.json',result)
            write(job/'settings.json', dict(read(job/'settings.json'),reference_projection=projection))
        report('done','Generated on Apple Metal',100,result=result)
    except Exception as error:
        traceback.print_exc()
        report('error','Generation failed',0,error=str(error) or 'Check the generation log.')
        return 1
    return 0


if __name__=='__main__':
    def stop(*_):
        raise SystemExit(143)
    signal.signal(signal.SIGTERM,stop)
    sys.exit(run(Path(sys.argv[1])))
