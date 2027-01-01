// The progress panel, for reading files, checking and saving, with its Cancel button.
import {showError} from './editor-steps.js';

 const pendingWork=new Map();let workTimer=null;
 function showWork(){const panel=$('#builder-progress');if(!pendingWork.size){panel.hidden=true;if(workTimer){clearInterval(workTimer);workTimer=null;}return;}const latest=[...pendingWork.values()].at(-1);panel.hidden=false;if($('#builder-progress-message').textContent!==latest.message)text('#builder-progress-message',latest.message);const bar=$('#builder-progress-bar'),detail=$('#builder-progress-detail');bar.hidden=!latest.total;if(latest.total){bar.value=Math.min(100,latest.completed/latest.total*100);detail.textContent=latest.unit==='bytes'?`${memory(latest.completed)} / ${memory(latest.total)} · ${Math.floor(bar.value)}%`:`${latest.completed.toLocaleString()} / ${latest.total.toLocaleString()} · ${Math.floor(bar.value)}%`;}else detail.textContent=latest.detail||'';text('#builder-progress-time',`${Math.floor((Date.now()-latest.started)/1000)}s elapsed`);if(!workTimer)workTimer=setInterval(showWork,1000);}
 function beginWork(message){const key=Symbol();pendingWork.set(key,{message,started:Date.now()});showWork();const finish=()=>{pendingWork.delete(key);showWork();};finish.update=event=>{const work=pendingWork.get(key);if(!work)return;if(event.phase==='extracting'||event.phase==='extracted'){work.message=`${event.phase==='extracted'?'Extracted':'Extracting'} ${event.path.split('/').pop()}…`;work.completed=event.completed;work.total=event.total;work.unit='bytes';}else if(event.phase==='scanning'||event.phase==='indexed'){work.message=`${event.phase==='indexed'?'Indexed':'Scanning'} ${event.path.split('/').pop()}…`;work.completed=null;work.total=null;work.detail=`${event.completed.toLocaleString()} files found`;}else if(['calls','batches','paths'].includes(event.phase)){work.message=event.path+'…';work.completed=event.completed;work.total=event.total;work.unit='items';}else{work.message=event.path;work.completed=null;work.total=null;work.detail='';}showWork();};return finish;}
 let activeBuilderOperation=null;
 async function streamBuilder(path,data,onProgress){
  const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify(data)});
  if(!response.ok){const value=await response.json();throw new Error(value.error||`Request failed (${response.status})`);}
  if(!response.body)throw new Error('This browser cannot display live build progress.');
  const reader=response.body.getReader(),decoder=new TextDecoder();let buffer='',operationId=null;
  try{while(true){const {value,done}=await reader.read();buffer+=decoder.decode(value||new Uint8Array(),{stream:!done});let newline;
   while((newline=buffer.indexOf('\n'))>=0){const line=buffer.slice(0,newline);buffer=buffer.slice(newline+1);if(!line)continue;const event=JSON.parse(line);
    if(event.type==='started'){operationId=event.id;activeBuilderOperation=event.id;$('#builder-cancel').hidden=false;$('#builder-cancel').disabled=false;}
    else if(event.type==='progress'){onProgress(event);if(event.phase==='committing')$('#builder-cancel').hidden=true;}
    else if(event.type==='cancelled'){const error=new Error('Workflow preparation cancelled.');error.cancelled=true;throw error;}
    else if(event.type==='error')throw new Error(event.error);
    else if(event.type==='result')return event;
   }
   if(done)break;
  }}finally{if(activeBuilderOperation===operationId){activeBuilderOperation=null;$('#builder-cancel').hidden=true;}reader.cancel().catch(()=>{});}
  throw new Error('The progress stream ended before the workflow operation completed.');
 }

function startProgress(){
 $('#builder-cancel').addEventListener('click',async()=>{if(!activeBuilderOperation)return;const cancel=$('#builder-cancel');cancel.disabled=true;try{const response=await api('/api/builder/cancel',{id:activeBuilderOperation});if(response.cancelled){text('#builder-progress-message','Cancelling workflow preparation…');}else{cancel.hidden=true;text('#builder-progress-message','Finishing workflow files; cancellation is no longer available…');}}catch(error){cancel.disabled=false;showError(error);}});
}

export {beginWork, startProgress, streamBuilder};
