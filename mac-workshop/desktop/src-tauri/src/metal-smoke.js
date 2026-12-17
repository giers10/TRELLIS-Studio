(() => {
  if(location.origin!=='http://127.0.0.1:17873'||location.pathname!=='/')return;
  const $=id=>document.getElementById(id);
  const pause=n=>new Promise(r=>setTimeout(r,n));
  const trace=async (...msg)=>{document.title='QA '+JSON.stringify(msg);await pause(240)};
  const check=(v,why)=>{if(!v)throw Error(why)};
  const wait=async (test,why,ms=12000)=>{
    const end=Date.now()+ms;
    while(!test()){if(Date.now()>end)throw Error(why);await pause(230);}
  };
  const faults=[];
  addEventListener('error',e=>{if(e.message)faults.push(e.message+' @ '+e.lineno)});
  addEventListener('unhandledrejection',e=>faults.push(String(e.reason)));
  addEventListener('load',async()=>{
    try{
      const fixture='afb4901ce8e24e54b57cb7371f3dee59';
      const library=$('librarySelect');
      await wait(()=>!!$('metalForm')&&library.options.length>1,'controls');
      const inputs=$('metalForm').elements;
      const image=await (await fetch('/api/jobs/'+fixture+'/files/input.png')).blob();
      function provide(view){
        const dt=new DataTransfer();
        dt.items.add(new File([image],'Test reference.png',{type:'image/png'}));
        const el=$('mt-'+view);
        el.files=dt.files;el.dispatchEvent(new Event('change',{bubbles:true}));
      }
      workshopAction('generator');
      check($('metalDialog').open&&$('mtSubmit').disabled,'dialog');
      provide('front');provide('left');
      await wait(()=>!$('mtSubmit').disabled,'image selected');
      await trace('dialog', $('mtBrief').textContent,$('mtDevice').textContent,
                  $('metalDialog').offsetWidth, $('metalForm').scrollHeight, $('metalForm').clientHeight);
      $('mtSubmit').click();
      await wait(()=>!$('mtActive').hidden&&$('mtProgress').value>=3,'two views');
      await pause(1300);
      await trace('progress',$('mtTrack').textContent,$('engineLabel').textContent);
      $('mtCancel').click();
      await wait(()=>$('mtActive').hidden && !$('mtFailure').hidden,'cancellation',22000);
      await trace('cancelled',$('mtFailure').textContent);
      $('mtReuse').click();
      await wait(()=>document.querySelectorAll('.mt-slot.filled').length===2,'restore two views');
      $('closeMetal').click();
      library.value=fixture;
      library.dispatchEvent(new Event('change',{bubbles:true}));
      await wait(()=>!$('mtReuse').hidden&&$('viewerError').hidden&&$('empty').hidden,'preview');
      await pause(2200);
      $('mtReuse').click();
      await wait(()=>!$('mtSubmit').disabled,'restored');
      check(inputs.steps.value==='8'&&inputs.faces.value==='45000','restored settings');
      document.querySelector('[data-preset="draft"]').click();
      check(inputs.steps.value==='6'&&inputs.faces.value==='50000','draft');
      inputs.modelName.value='Desktop generation test';
      await trace('restored',document.querySelectorAll('.mt-slot.filled').length,$('mtBrief').textContent);
      $('mtSubmit').click();
      await wait(()=>!$('mtActive').hidden,'draft started');
      await wait(()=>$('mtActive').hidden,'draft complete',650000);
      await wait(()=>!$('prepareReQuad').disabled&&$('viewerError').hidden&&$('empty').hidden,'draft preview');
      await trace('generated',$('modelTitle').textContent,$('engineLabel').textContent,$('stats').textContent);
      check($('modelTitle').textContent==='Desktop generation test','automatic selection');
      $('downloadBlender').click();
      await wait(()=>$('workshopToast').textContent.includes('Saved to Downloads'),'zip',30000);
      await trace('package',$('workshopToast').textContent);
      await trace('done',faults.slice(0,4));
    }catch(error){
      await trace('fail',String(error),faults.slice(0,3),$('mtError')?.textContent,$('mtDevice')?.textContent,$('mtFailure')?.textContent,$('workshopToast')?.textContent);
    }
    location.assign('/__desktop/quit-workshop');
  });
})();
