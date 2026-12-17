'use strict';
// The Jobs page's recovery archive: archived jobs can be opened, restored, or deleted permanently.
(() => {
  const trigger=document.querySelector('#open-job-archive');
  if(!trigger)return;
  const dialog=document.querySelector('#job-archive-dialog');
  const list=document.querySelector('#job-archive-entries');
  const message=document.querySelector('#job-archive-message');
  const csrf=document.querySelector('meta[name="csrf-token"]').content;
  const host=()=>document.body.dataset.host||'';
  const node=(tag,text,cls)=>{const item=document.createElement(tag);if(text!==undefined)item.textContent=text;if(cls)item.className=cls;return item;};
  async function request(path,data){
    const url=path+'?'+new URLSearchParams({host:host()});
    const response=await fetch(url,data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify(data)});
    const result=await response.json();if(!response.ok)throw Error(result.error||'Could not access the recovery archive.');return result;
  }
  const report=(text,error=false)=>{message.textContent=text;message.className=error?'error':'muted';};
  async function load(){
    report('Loading archived jobs…');list.replaceChildren();
    try{
      const data=await request('/api/jobs/archive');
      report(data.entries.length?`${data.entries.length} archived job${data.entries.length===1?'':'s'}`:'The recovery archive is empty.');
      for(const entry of data.entries){
        const card=node('article',undefined,'recovery-entry');
        const header=node('div',undefined,'section-heading');
        const info=node('div'),title=node('h3');
        const link=node('a',entry.name);link.href='/jobs/'+encodeURIComponent(entry.id)+'?'+new URLSearchParams({host:host()});title.append(link);
        info.append(title,node('small',(entry.workflow?`Workflow ${entry.workflow} · `:'')+'Archived '+entry.archived,'muted'));
        const actions=node('div',undefined,'tools');
        const open=node('a','Open','button secondary');open.href=link.href;
        const restore=node('button','Restore','secondary');restore.type='button';
        const remove=node('button','Delete permanently','danger');remove.type='button';
        actions.append(open,restore,remove);header.append(info,actions);card.append(header);list.append(card);
        restore.addEventListener('click',async()=>{
          restore.disabled=remove.disabled=true;report(`Restoring ${entry.name}…`);
          try{await request('/api/jobs/'+encodeURIComponent(entry.id)+'/restore',{});location.href='/?'+new URLSearchParams({host:host()});}
          catch(error){report(error.message,true);restore.disabled=remove.disabled=false;}
        });
        // The usual job deletion, which always asks (here without the archive option).
        remove.addEventListener('click',()=>window.deleteJob?.(entry.id,remove,false,false,entry.name));
      }
    }catch(error){report(error.message,true);}
  }
  window.addEventListener('slurmy-job-deleted',()=>{if(dialog.open)load();});
  trigger.addEventListener('click',event=>{event.preventDefault();dialog.showModal();load();});
  document.querySelector('#close-job-archive').addEventListener('click',()=>dialog.close());
  dialog.addEventListener('close',()=>trigger.focus());
})();
