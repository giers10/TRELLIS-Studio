export function createModelImport({api,startJob}){
 const $=id=>document.getElementById(id);
 let uploading=false, revision=0, latest=null;
 const shortcut=document.createElement('button');
 shortcut.type='button';shortcut.className='secondary';shortcut.hidden=true;
 $('importNotice').before(shortcut);
 $('openImport').onclick=async()=>{
  const token=++revision;
  $('importNotice').textContent='';shortcut.hidden=true;latest=null;
  $('importDialog').showModal();
  if($('openImport').dataset.latest!=='yes')return;
  try{
   const item=await api('/api/import/latest',{cache:'no-store'});
   if(token!==revision||!item?.revision||!item.name||uploading)return;
   latest=item.revision;
   shortcut.textContent='Import latest GLB · '+item.name;
   shortcut.hidden=false;
  }catch{ /* The regular file picker works even when the folder is offline. */ }
 };
 $('closeImport').onclick=()=>{if(!uploading)$('importDialog').close();};
 $('importFile').onchange=()=>{const file=$('importFile').files[0];if(file)$('importFileName').textContent=file.name;if(file)$('importName').value=file.name.replace(/\.[^.]+$/,'').slice(0,80);};
 async function send(url,body){
  if(uploading)return;
  uploading=true;
  shortcut.disabled=$('confirmImport').disabled=$('closeImport').disabled=true;
  $('importNotice').textContent='Importing model…';
  try{
   const result=await api(url,{method:'POST',body});
   $('importDialog').close();
   await startJob(result.id);
  }catch(e){$('importNotice').textContent=e.message;}
  finally{uploading=false;shortcut.disabled=$('confirmImport').disabled=$('closeImport').disabled=false;}
 }
 shortcut.onclick=()=>{if(latest)send('/api/import/latest/'+latest);};
 $('importForm').onsubmit=e=>{
  e.preventDefault();
  const file=$('importFile').files[0];
  if(!file)return;
  if(file.size>500*1024*1024){$('importNotice').textContent='The file exceeds 500 MB.';return;}
  send('/api/import',new FormData($('importForm')));
 };
 $('importDialog').addEventListener('cancel',e=>{if(uploading)e.preventDefault();});
}
