/** Local Tauri image-to-3D workflow. Workshop owns all jobs, files and cancellation. */
const $ = id => document.getElementById(id);
const presets = {
  draft: [512,6,50000], standard: [512,12,150000], high: [1024,12,300000]
};
const views = ['front','left','back','right'];
const icon = name => '<svg class="ui-icon" aria-hidden="true"><use href="/web/icons.svg#'+name+'"/></svg>';
const elapsed = n => Math.floor(n/60)+'m '+String(Math.floor(n%60)).padStart(2,'0')+'s';
const isMetal = job => job?.settings?.source_kind === 'metal';
const isAutoRig = job => job?.settings?.source_kind === 'unirig' && !!job.settings.auto_rig
  && !!job.settings.metal && Array.isArray(job.settings.metal_views);
const reusable = job => isMetal(job) || isAutoRig(job);
const running = job => job && ['running','queued'].includes(job.state);

export function createMetalGenerator({api,refresh,selectJob,start}) {
  const badge=$('studioCurrentVersion');
  if(badge){
    badge.title='Workshop for Mac · Studio core '+badge.textContent;
    badge.textContent='3.22.2';
  }
  const d = document.createElement('dialog');
  d.id = 'metalDialog';
  d.setAttribute('aria-labelledby','metalTitle');
  d.innerHTML = `
  <form id="metalForm">
    <header>
      <div><span class="eyebrow">TRELLIS.2 &nbsp; / &nbsp; APPLE METAL</span><h2 id="metalTitle">Image to 3D</h2></div>
      <button type="button" class="quiet" id="closeMetal" aria-label="Close">${icon('close')}</button>
    </header>
    <div class="mt-layout">
      <section>
        <div class="mt-label">Reference image</div>
        <div id="mtFront"></div>
        <div class="mt-row mt-caption"><span>Additional views</span><small>Optional</small></div>
        <div id="mtSides"></div>
        <p class="mt-hint">Use the same subject and pose in every view. A transparent background skips automatic cutout.</p>
        <div class="mt-workflow mt-hint" data-textured>
          <label class="mt-check check"><input type="checkbox" name="project_views" aria-describedby="mtProjectionHint">Project reference details</label>
          <p class="mt-hint" id="mtProjectionHint">Restore details like eyes from matching cutouts. Overlapping views blend automatically, with a slight preference for the front.</p>
        </div>
      </section>
      <section id="mtOptions">
        <label>Model name<input type="text" name="modelName" maxlength="80" placeholder="New model" autocomplete="off"></label>
        <div><div class="mt-label">Quality</div>
          <div class="mt-choices" id="mtPresets" role="group" aria-label="Quality preset">
            <button type="button" data-preset="draft">Draft</button>
            <button type="button" data-preset="standard">Standard</button>
            <button type="button" data-preset="high">High</button>
          </div>
          <p class="mt-hint" id="mtBrief"></p>
        </div>
        <label>Background<select name="bg_removal">
          <option value="auto">Auto · preserve transparency</option>
          <option value="birefnet">Remove with BiRefNet</option>
          <option value="threshold">Threshold · white background</option>
        </select></label>
        <label class="mt-check"><input type="checkbox" name="texture" checked>Generate PBR textures</label>
        <label class="mt-check" title="Keep the outside surface. Turn off for intentional inner linings."><input type="checkbox" name="cleanShells" checked>Remove duplicate inner walls</label>
        <div class="mt-workflow">
          <label class="mt-check"><input id="mtAutoRig" name="autoRig" type="checkbox" aria-controls="mtRigOptions">Run ReQuad and UniRig</label>
          <div id="mtRigOptions" hidden>
            <label class="mt-target">Target quads<input name="targetQuads" type="number" min="100" max="100000" step="1" value="5000" required disabled></label>
            <p class="mt-hint">Workshop keeps all three versions and opens the rigged model. <span data-textured>ReQuad bakes supported PBR textures onto a new UV map before rigging.</span></p>
          </div>
        </div>
        <details id="mtAdvanced">
          <summary>Advanced settings</summary>
          <div class="mt-grid">
            <label>Resolution<select name="resolution"><option>512</option><option>1024</option><option>1536</option></select></label>
            <label>Sampling steps<input type="number" name="steps" min="1" max="50" required></label>
            <label>Target triangles<input type="number" name="faces" min="1000" max="2000000" required></label>
            <label>Seed<span class="mt-seed"><input type="number" name="seed" value="42" min="0" max="2147483647" required>
              <button type="button" id="mtRandom" title="Randomize seed" aria-label="Randomize seed">${icon('rotate')}</button></span></label>
            <label data-textured>Texture size<select name="atlas">
              <option value="auto">Auto</option><option>512</option><option>1024</option><option>2048</option><option>4096</option><option>8192</option>
            </select></label>
            <label data-textured>UV layout<select name="uv"><option value="box">Box · fast</option><option value="xatlas">xatlas · unique</option></select></label>
          </div>
          <label data-textured class="mt-check"><input type="checkbox" name="normal_map">Bake a normal map</label>
        </details>
        <p class="mt-hint" id="mtCost"></p>
      </section>
    </div>
    <footer><div><div id="mtDevice"></div><div id="mtError" role="alert"></div></div>
      <button type="button" class="secondary" id="mtReset">Reset</button>
      <button type="submit" class="primary" id="mtSubmit">${icon('sparkles')}<span id="mtSubmitText">Generate model</span></button>
    </footer>
  </form>`;
  document.body.append(d);
  const form=$('metalForm'), inputs=form.elements, submit=$('mtSubmit'), error=$('mtError');
  const panel=$('metalStatus');
  panel.innerHTML=`
    <p id="mtOffline" class="hint" data-ready="false" hidden></p>
    <div id="mtActive" hidden>
      <button type="button" id="mtTrack"></button><progress id="mtProgress" max="100"></progress>
      <div class="mt-row"><span id="mtTime"></span><button type="button" id="mtCancel">Cancel</button></div>
    </div>
    <p id="mtFailure" class="hint" data-ready="false" hidden></p>
    <button type="button" id="mtLastGood" hidden>${icon('layers')}<span></span></button>
    <button type="button" id="mtReuse" hidden>${icon('restore')} Use as starting point</button>`;
  const files=new Map(), slots=new Map();
  let projectionChosen=false;
  let selected, active, status, lastGood, posting=false, cancelling=false, restoring=false, autoName='', owned=null;
  const notice = text => window.workshopNotice?.(text);
  const clearError = () => { error.textContent=''; };
  const msg = text => { error.textContent=text; };
  function updateSubmit(){
    const metal=status?.generation_methods?.metal;
    const reason=status?.active ? 'Wait for the current job to finish.' :
      !metal?.ready ? (metal?.message || 'Checking the local Metal engine…') : '';
    $('mtDevice').textContent=reason || 'Local generation · Models on SD';
    $('mtDevice').classList.toggle('mt-warning', !!reason);
    submit.disabled=!!reason||posting||restoring||!files.has('front');
    $('closeMetal').disabled=$('mtReset').disabled=posting||restoring;
  }
  function setFile(role,file){
    const slot=slots.get(role);
    if(file && (!/^(image\/(png|jpeg|webp))$/i.test(file.type)||file.size>25*1024*1024)){
      msg('Use a PNG, JPEG or WebP image up to 25 MB.');return;
    }
    clearError();
    if(slot.url) URL.revokeObjectURL(slot.url);
    slot.url=null;
    slot.image.removeAttribute('src');
    if(file){
      files.set(role,file);
      slot.url=URL.createObjectURL(file);
      slot.image.src=slot.url;
      if(role==='front' && (!inputs.modelName.value||inputs.modelName.value===autoName)){
        autoName=file.name.replace(/\.[^.]+$/,'').slice(0,80);
        inputs.modelName.value=autoName;
      }
    } else files.delete(role);
    slot.box.classList.toggle('filled',!!file);
    slot.remove.hidden=!file;
    slot.input.value='';
    if(!projectionChosen)inputs.project_views.checked=files.size===views.length;
    updateSubmit();
  }
  for(const role of views) {
    const box=document.createElement('div'), label=role[0].toUpperCase()+role.slice(1);
    box.className='mt-slot';box.dataset.role=role;
    box.innerHTML=`<label class="mt-pick"><input type="file" accept="image/png,image/jpeg,image/webp" id="mt-${role}" aria-label="${label} reference">
      <img alt=""><span>${icon(role==='front'?'image':'plus')}${role==='front'?'<strong>Drop an image or click to choose</strong><small>PNG, JPEG or WebP · Paste with ⌘V</small>':label}</span>
      <small class="mt-badge">${label}</small></label>
      <button type="button" aria-label="Remove ${role} image" hidden>${icon('close')}</button>`;
    $(role==='front'?'mtFront':'mtSides').append(box);
    const input=box.querySelector('input'), remove=box.querySelector('button'), image=box.querySelector('img');
    slots.set(role,{input,remove,image,box});
    input.onchange=()=>{if(input.files[0])setFile(role,input.files[0])};
    remove.onclick=()=>setFile(role,null);
    box.ondragover=e=>{e.preventDefault();box.classList.add('drag')};
    box.ondragleave=()=>box.classList.remove('drag');
    box.ondrop=e=>{
      e.preventDefault();e.stopPropagation();box.classList.remove('drag');
      if(!posting&&!restoring&&e.dataTransfer.files[0])setFile(role,e.dataTransfer.files[0]);
    };
  }
  function sync(){
    const values=['resolution','steps','faces'].map(k=>Number(inputs[k].value));
    for (const b of form.querySelectorAll('[data-preset]')){
      b.setAttribute('aria-pressed',String(values.every((v,i)=>v===presets[b.dataset.preset][i])));
    }
    const auto=inputs.autoRig.checked;
    $('mtRigOptions').hidden=!auto;
    inputs.autoRig.setAttribute('aria-expanded',String(auto));
    inputs.targetQuads.disabled=!auto;
    inputs.cleanShells.disabled=!auto&&!inputs.texture.checked;
    $('mtSubmitText').textContent=auto?'Generate & rig':'Generate model';
    $('mtCost').hidden=auto && values[0]===512;
    $('mtBrief').textContent=values[0]+' resolution · '+values[1]+' steps · '+values[2].toLocaleString('en-US')+' triangles';
    $('mtCost').textContent=values[0]>512 ?
      'Higher resolutions need more memory and time. Try 512 for a first pass.' :
      'Allow several minutes. You can browse your collection while the model generates.';
    form.querySelectorAll('[data-textured]').forEach(label=>label.hidden=!inputs.texture.checked);
    inputs.project_views.disabled=!inputs.texture.checked;
    updateSubmit();
  }
  function preset(name){
    ['resolution','steps','faces'].forEach((key,i)=>inputs[key].value=presets[name][i]);
    sync();
  }
  for(const b of form.querySelectorAll('[data-preset]'))b.onclick=()=>preset(b.dataset.preset);
  $('mtRandom').onclick=()=>{inputs.seed.value=crypto.getRandomValues(new Uint32Array(1))[0]>>>1;};
  form.addEventListener('input',e=>{
    if(e.target===inputs.project_views)projectionChosen=true;
    clearError();sync();
  });
  form.addEventListener('invalid',e=>{if(e.target.closest('details'))$('mtAdvanced').open=true;},true);
  function reset(){
    form.reset();projectionChosen=false;autoName='';$('mtAdvanced').open=false;
    for(const role of views)setFile(role,null);
    preset('standard');
  }
  function open(){
    if(d.open||posting||restoring)return;
    clearError();sync();
    d.showModal();form.scrollTop=0;
    refresh();
  }
  window.addEventListener('workshop:generate',open);
  $('openMetal').disabled=false;
  $('closeMetal').onclick=()=>d.close();
  d.addEventListener('cancel',e=>{if(posting||restoring)e.preventDefault()});
  $('mtReset').onclick=reset;
  reset();
  document.addEventListener('paste',e=>{
    if(posting||restoring||(!d.open&&document.querySelector('dialog[open]')))return;
    const file=Array.from(e.clipboardData?.files||[]).find(f=>f.type.startsWith('image/'));
    if(!file)return;
    e.preventDefault();e.stopImmediatePropagation();
    open();setFile(e.target.closest('.mt-slot')?.dataset.role || 'front',file);
  },true);
  const viewport=$('viewport');
  viewport.addEventListener('dragover',e=>{if(e.dataTransfer.types.includes('Files'))e.preventDefault();});
  viewport.addEventListener('drop',e=>{
    const file=e.dataTransfer.files[0];
    if(!file||!file.type.startsWith('image/'))return;
    e.preventDefault();e.stopPropagation();
    open();setFile('front',file);
  });
  form.onsubmit=async e=>{
    e.preventDefault();if(submit.disabled)return;
    const data=new FormData(), options={};
    for(const key of ['resolution','steps','faces','seed'])options[key]=Number(inputs[key].value);
    for(const key of ['bg_removal','atlas','uv'])options[key]=inputs[key].value;
    for(const key of ['texture','normal_map'])options[key]=inputs[key].checked;
    options.project_views=options.texture&&inputs.project_views.checked;
    options.clean_shells=inputs.cleanShells.checked;
    if(inputs.autoRig.checked){
      options.auto_rig={target_quads:inputs.targetQuads.valueAsNumber, clean_shells:inputs.cleanShells.checked};
    }
    data.append('options',JSON.stringify(options));
    data.append('name',inputs.modelName.value.trim()||'New model');
    for(const [role,file] of files)data.append(role==='front'?'image':role,file,file.name);
    posting=true;clearError();updateSubmit();
    try{
      const response=await api('/api/mac/generate',{method:'POST',body:data});
      owned=response.id;d.close();reset();
      await start(owned);
    }catch(err){if(d.open)msg(err.message);else notice(err.message);}
    finally{posting=false;updateSubmit();}
  };
  $('mtTrack').onclick=()=>{if(active)selectJob(active.id)};
  $('mtCancel').onclick=async()=>{
    if(!active||cancelling)return;
    const id=active.id;
    cancelling=true;$('mtCancel').disabled=true;
    try{await api('/api/jobs/'+id+'/cancel',{method:'POST'});await refresh();}
    catch(err){notice(err.message);}
    finally{cancelling=false;$('mtCancel').disabled=false;}
  };
  $('mtLastGood').onclick=()=>{if(lastGood)selectJob(lastGood.id)};
  $('mtReuse').onclick=async()=>{
    if(!reusable(selected)||restoring)return;
    const job=selected;
    reset();open();restoring=true;updateSubmit();
    try{
      const refs=await Promise.all(job.settings.metal_views.map(async role=>{
        if(!views.includes(role))throw Error('Unknown reference view.');
        const filename=role==='front'?'input.png':'input-'+role+'.png';
        const response=await fetch('/api/jobs/'+job.id+'/files/'+filename);
        if(!response.ok)throw Error('Could not restore the '+role+' reference.');
        return [role,new File([await response.blob()],filename,{type:'image/png'})];
      }));
      for(const [role,file] of refs)setFile(role,file);
      for(const key of ['steps','seed','resolution','faces','uv','atlas','bg_removal'])inputs[key].value=job.settings.metal[key];
      for(const key of ['texture','normal_map'])inputs[key].checked=job.settings.metal[key];
      projectionChosen=typeof job.settings.project_views==='boolean';
      if(projectionChosen)inputs.project_views.checked=job.settings.project_views;
      const recipe=job.settings.auto_rig;
      inputs.autoRig.checked=!!recipe;
      inputs.targetQuads.value=recipe?.target_quads??5000;
      inputs.cleanShells.checked=job.settings.clean_shells??recipe?.clean_shells??true;
      inputs.modelName.value=(job.settings.source_label || job.metadata?.display_name || job.settings.name).slice(0,73)+' · copy';
    }catch(err){msg(err.message);}
    finally{restoring=false;sync();}
  };
  let recordsById=new Map();
  return {select(current){
    selected=current;
    const failed=reusable(selected)&&['error','cancelled'].includes(selected.state);
    $('mtFailure').hidden=!failed;
    $('mtFailure').textContent=failed?(selected.error||selected.stage):'';
    lastGood=failed&&selected.completed_versions?.slice().reverse().map(id=>recordsById.get(id)).find(v=>v?.state==='done');
    $('mtLastGood').hidden=!lastGood;
    if(lastGood)$('mtLastGood').querySelector('span').textContent=lastGood.settings.source_kind==='requad'?'Open ReQuad copy':'Open generated model';
    $('mtReuse').hidden=!reusable(selected)||!!running(selected)||!selected.settings.metal;
  },update(engineStatus,records){
    status=engineStatus;
    recordsById=new Map(records.map(job=>[job.id,job]));
    const metal=status.generation_methods?.metal;
    const candidate=records.find(job=>job.id===status.active);
    active=(isMetal(candidate)||candidate?.operation==='metal')&&running(candidate)?candidate:null;
    $('mtOffline').hidden=!!metal?.ready;
    $('mtOffline').textContent=metal?.message||'Metal generation unavailable. Reopen Workshop.';
    $('mtActive').hidden=!active;
    if(active){
      $('mtTrack').textContent=active.stage;
      $('mtProgress').value=active.progress;
      $('mtTime').textContent=active.progress+'% · '+elapsed(active.elapsed||0);
    }
    const mine=owned&&records.find(job=>job.id===owned);
    if(mine&&!running(mine)){
      owned=null;
      const success=isAutoRig(mine)?(mine.result?.rig_warning?'Rig ready. Check deformation in Animate.':'Rigged model ready in your collection.'):'Model ready in your collection.';
      notice(mine.state==='done'?success:mine.error||mine.stage);
    }
    if(d.open)updateSubmit();
  }};
}
