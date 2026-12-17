// Only compiled into the opt-in integration-test build, with dedicated test data.
(() => {
  if (location.origin !== 'http://127.0.0.1:17873' || location.pathname !== '/') return;
  const $ = id => document.getElementById(id);
  const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
  const trace = async (...args) => {document.title = 'QA ' + JSON.stringify(args); await pause(250)};
  const check = (v, why) => {if (!v) throw new Error(why)};
  const wait = async (test, why, timeout=10000) => {
    const end = Date.now()+timeout;
    while (!test()) {
      if (Date.now() > end) throw new Error(why);
      await pause(180);
    }
  };
  const faults = [];
  addEventListener('error', e => {if(e.message) faults.push(e.message+" @ "+e.lineno)});
  addEventListener('unhandledrejection', e => faults.push(String(e.reason)));
  addEventListener('load',async () => {
    try {
      await trace('window',innerWidth,innerHeight,!!$('desktopTools'),typeof HTMLDialogElement,
                  typeof HTMLElement.prototype.showPopover,HTMLScriptElement.supports('importmap'));
      await wait(()=>$('librarySelect').options.length===4 && $('prepareReQuad'), 'library', 18000);
      const canvas = document.querySelector('#viewport canvas');
      check(canvas && canvas.getContext('webgl2'), 'WebGL2');
      await trace('render',canvas.width,canvas.height,'library', $('librarySelect').options.length-1, $('desktopTools').innerText);
      workshopAction('import');
      await pause(420);
      check($('importDialog').open,'import');
      $('closeImport').click();
      const select = async id => {
        const select = $('librarySelect');
        select.value = Array.from(select.options).find(v=>v.value.startsWith(id)).value;
        select.dispatchEvent(new Event('change', {bubbles:true}));
        await pause(680);
        await wait(()=>$('empty').hidden && $('viewerError').hidden, 'preview');
        await trace('model',id,$('stats').textContent,$('engineLabel').textContent);
      };
      await select('41d134');
      workshopAction('topology');
      check($('reQuadDialog').open,'ReQuad');
      $('reQuadDialog').close();
      await select('c1595c');
      await wait(()=>$('wireframe').title.includes('ReQuad'),'wireframe');
      workshopAction('wireframe');
      check($('wireframe').getAttribute('aria-pressed')==='true','editable edges');
      workshopAction('wireframe');
      workshopAction('animate');
      await wait(()=>!$('macAutoRig').hidden && !$('macAutoRig').disabled,'auto-rig');
      await trace('UniRig ready',!$('rigPanel').hidden,$('animationRigState').innerText);
      $('imageTab').click();
      await select('af13284');
      await wait(()=>$('clipSelect').options.length>=2,'animation clips');
      await trace('clips',$('clipSelect').options.length, $('clipTime').max);
      workshopAction('export');
      check($('exportDialog').open,'export');
      $('exportDialog').close();
      $('downloadBlender').click();
      await pause(1700);
      await trace('package', $('workshopToast').textContent);
      const a = document.createElement('a');
      a.href=URL.createObjectURL(new Blob(['{"test":true}'],{type:'application/json'}));
      a.download='workshop-test.json';
      document.body.append(a);
      a.click();
      await pause(1400);
      await trace('blob', $('workshopToast').textContent);
      // Execute the actual macOS pipeline in the isolated library and attempt a busy quit.
      const source = '41d13473add943c2a1a2d395aa829f0b';
      await select(source);
      workshopAction('topology');
      const target = $('reQuadDialog').querySelector('input[type=number]');
      await wait(()=>!target.disabled, 'ReQuad settings');
      target.value = 5000;
      $('reQuadDialog').querySelector('button.primary').click();
      await wait(()=>!$('reQuadDialog').open,'remesh submit');
      location.assign('/__desktop/quit-workshop');
      await wait(()=>/before quitting/.test($('workshopToast').textContent),'busy quit');
      await trace('protected job', $('workshopToast').textContent);
      const finish = async (parent, kind) => {
        for(let i=0;i<180;i++) {
          const jobs = await (await fetch('/api/jobs')).json();
          const job = jobs.find(v=>v.settings.parent_id===parent && v.settings.source_kind===kind &&
            !v.id.startsWith('c1595c') && !v.id.startsWith('af13284'));
          if(job?.state==='done') return job;
          if(job?.state==='error') throw Error(job.stage);
          await pause(1250);
        }
        throw Error('timeout '+kind);
      };
      const quads = await finish(source,'requad');
      await trace('completed remesh',quads.result.quads);
      await wait(()=>$('librarySelect').value===quads.id,'new model selected');
      workshopAction('animate');
      await wait(()=>!$('macAutoRig').hidden && !$('macAutoRig').disabled,'rig enabled');
      $('macAutoRig').click();
      await trace('started real UniRig');
      const rig = await finish(quads.id,'unirig');
      await trace('completed rig',rig.result.bones,rig.settings.quads);
      await trace('done', faults.slice(0,5));
    } catch(error) {
      await trace('fail',String(error),faults.slice(0,5),$('notice')?.innerText,$('viewerError')?.innerText,$('workshopToast')?.innerText);
    }
    await pause(550);
    location.assign('/__desktop/quit-workshop');
  });
})();
