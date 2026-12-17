export function createModelImport({api,startJob}){
 const $=id=>document.getElementById(id);let uploading=false;
 let lastRevision=null;
 $('openImport').onclick=async()=>{
  $('importNotice').textContent='';$('lastMetalOutput').hidden=true;
  $('importDialog').showModal();
  try{
   const recent=await api('/api/mac/trellis-output',{cache:'no-store'});
   if(recent.available){
    lastRevision=recent.revision;
    $('importLatestMetal').textContent='Import '+recent.name;
    $('lastMetalOutput').hidden=false;
   }
  }catch{ /* The file picker works without the desktop app. */ }
 };
 $('importLatestMetal').onclick=async()=>{
  if(uploading||!lastRevision)return;
  uploading=true;$('confirmImport').disabled=$('closeImport').disabled=$('importLatestMetal').disabled=true;
  $('importNotice').textContent='Importing from Trellis Studio…';
  try{
   const result=await api('/api/mac/trellis-output/'+lastRevision,{method:'POST'});
   $('importDialog').close();await startJob(result.id);
  }catch(e){$('importNotice').textContent=e.message;}
  finally{uploading=false;$('confirmImport').disabled=$('closeImport').disabled=$('importLatestMetal').disabled=false;}
 };
 $('closeImport').onclick=()=>{if(!uploading)$('importDialog').close();};
 $('importFile').onchange=()=>{const file=$('importFile').files[0];if(file)$('importFileName').textContent=file.name;if(file)$('importName').value=file.name.replace(/\.[^.]+$/,'').slice(0,80);};
 $('importForm').onsubmit=async e=>{e.preventDefault();if(uploading)return;const file=$('importFile').files[0];if(!file)return;if(file.size>500*1024*1024){$('importNotice').textContent='The file exceeds 500 MB.';return;}
  uploading=true;$('confirmImport').disabled=true;$('closeImport').disabled=true;$('importNotice').textContent='Uploading to the local studio…';
  try{const result=await api('/api/import',{method:'POST',body:new FormData($('importForm'))});$('importDialog').close();await startJob(result.id);}
  catch(e){$('importNotice').textContent=e.message;}
  finally{uploading=false;$('confirmImport').disabled=false;$('closeImport').disabled=false;}
 };
 $('importDialog').addEventListener('cancel',e=>{if(uploading)e.preventDefault();});
}
