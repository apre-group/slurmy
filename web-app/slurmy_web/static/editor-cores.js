// Cores, threads and limits, of each solver and of the workflow.
import {form, knownHardware, threadSupport} from './editor-base.js';
import {updateSolverStatus} from './editor-solver-links.js';
import {rootValue, updateStepStates} from './editor-status.js';

 let coreTopologyState=null;
 const threadChecks=new WeakMap();
 function checkThreads(input){
  const prior=threadChecks.get(input);if(prior){clearTimeout(prior.timer);prior.controller?.abort();prior.finish();}
  const state={};state.ready=new Promise(resolve=>{state.finish=resolve;});threadChecks.set(input,state);delete input.dataset.threadValid;
  const status=input.closest('label').querySelector('.thread-validation');
  const card=input.closest('.configuration,#workflow-resources');
  const value=input.value.trim(), selectedHost=rootValue('host'), partition=rootValue('partition');
  const report=(message,valid)=>{status.replaceChildren(document.createTextNode(message));status.className='thread-validation validation '+(valid?'valid':'invalid');input.setAttribute('aria-invalid',String(!valid));};
  if(!/^[1-9][0-9]*$/.test(value)){report('Enter a positive whole number.',false);refreshResources(card);state.finish();return;}
  status.className='thread-validation validation';status.replaceChildren(el('span',undefined,'spinner'),document.createTextNode(' Checking compute nodes…'));input.removeAttribute('aria-invalid');
  refreshResources(card);
  const key=`${selectedHost}|${partition}`,known=threadSupport.get(key);
  state.timer=setTimeout(async()=>{
   try{
    const supported=await supportedThreads(selectedHost,partition);if(threadChecks.get(input)!==state||!input.isConnected)return;
    if(Number(value)>supported)throw new Error(`${value} threads per core requested, but partition ${partition} on ${selectedHost} supports ${supported}.`);
    input.dataset.threadValid='true';report(`Valid · ${selectedHost}/${partition} supports up to ${supported} threads per core.`,true);
   }catch(error){if(threadChecks.get(input)!==state||!input.isConnected)return;report(error.message,false);}
   finally{state.finish();}
   refreshResources(card);
  },known?.settled?0:350);
 }
 // Hardware does not change: one lookup per host/partition serves every solver card.
 function supportedThreads(selectedHost,partition){
  const key=`${selectedHost}|${partition}`;let entry=threadSupport.get(key);
  if(!entry){
   entry={};entry.promise=(async()=>{
    const response=await fetch('/api/validate-threads',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify({host:selectedHost,partition,threads_per_core:1})});
    const result=await response.json();if(!response.ok)throw new Error(result.error||'Could not validate compute nodes.');
    entry.settled=true;return result.supported;
   })();
   entry.promise.catch(()=>threadSupport.delete(key));threadSupport.set(key,entry);
  }
  return entry.promise;
 }
 function setCoreRequest(field,value){
  field.dataset.coreRequest=String(value);
  if(![...field.options].some(option=>option.value===String(value)))field.append(el('option',String(value)));
  field.value=String(value);
 }
 function ensureCoreTopology(){
  const selectedHost=rootValue('host'),partition=rootValue('partition'),key=JSON.stringify([selectedHost,partition]);
  if(coreTopologyState?.key===key)return coreTopologyState;
  if(coreTopologyState){clearTimeout(coreTopologyState.timer);coreTopologyState.controller?.abort();coreTopologyState.finish();}
  const state={key,loading:true};state.ready=new Promise(resolve=>{state.finish=resolve;});coreTopologyState=state;
  const known=knownHardware[`${selectedHost}|${partition}`];
  if(known&&Number.isSafeInteger(known.sockets)&&Number.isSafeInteger(known.cores_per_socket)){state.topology={sockets:known.sockets,cores_per_socket:known.cores_per_socket};state.loading=false;state.finish();return state;}
  state.timer=setTimeout(async()=>{
   state.controller=new AbortController();
   try{
    const response=await fetch('/api/partition-core-topology',{method:'POST',signal:state.controller.signal,headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify({host:selectedHost,partition})});
    const result=await response.json();if(coreTopologyState!==state)return;
    if(!response.ok)throw new Error(result.error||'Could not inspect compute-node topology.');
    if(!Number.isSafeInteger(result.sockets)||!Number.isSafeInteger(result.cores_per_socket)||result.sockets<1||result.cores_per_socket<1)throw new Error('Incomplete compute-node topology.');
    state.topology=result;
   }catch(error){if(error.name==='AbortError'||coreTopologyState!==state)return;state.error=error.message;}
   finally{state.finish();}
   state.loading=false;
   form.querySelectorAll('.configuration,#workflow-resources').forEach(refreshResources);
  },350);
  return state;
 }
 function syncPlacement(card){
  const cores=card.querySelector('[name="cores"]'),status=card.querySelector('.core-validation');
  const state=ensureCoreTopology(),retry=card.querySelector('[data-core-retry]');
  retry.hidden=!state.error;
  if(!state.topology){
   cores.disabled=true;cores.dataset.coreValid='false';
   status.className='core-validation validation'+(state.error?' invalid':'');
   status.textContent=state.error||'Checking compute-node topology…';return;
  }
  const {sockets,cores_per_socket:perSocket}=state.topology;
  const wholeNode=card.querySelector('[name="exclusive_node"]').value==='true';
  const maximum=!wholeNode&&card.querySelector('[name="exclusive_cpu"]').value==='true'?perSocket:perSocket*sockets;
  if(cores.dataset.placementDefault){setCoreRequest(cores,cores.dataset.placementDefault==='node'?perSocket*sockets:perSocket);delete cores.dataset.placementDefault;}
  let requested=cores.dataset.coreRequest||cores.value||'1';
  if(requested==='all'){requested=String(maximum);cores.dataset.coreRequest=requested;}
  const valid=/^[1-9][0-9]*$/.test(requested)&&Number(requested)<=maximum;
  const signature=JSON.stringify([maximum,requested]);
  if(cores.dataset.coreRange!==signature){
   const options=[];
   if(!valid){const placeholder=el('option','Choose a core count…');placeholder.value='';placeholder.disabled=true;options.push(placeholder);}
   for(let count=1;count<=maximum;count++){const option=el('option',String(count));option.value=String(count);options.push(option);}
   cores.replaceChildren(...options);cores.value=valid?requested:'';cores.dataset.coreRange=signature;
  }
  cores.disabled=false;cores.dataset.coreValid=String(valid);cores.setAttribute('aria-invalid',String(!valid));
  status.className='core-validation validation '+(valid?'valid':'invalid');
  status.textContent=(valid?'':`Previous request (${requested}) exceeds the available range. Choose 1–${maximum}. `)+`${perSocket} cores per socket · ${sockets} sockets per node · maximum ${maximum} cores.`;
 }
 // Default CPU limit = physical cores × wall limit. A value Slurmy filled in follows cores and
 // the wall limit; a value the user typed is kept; a cleared field gets the default again.
 function cpuSuggestion(card){
  const coresField=card.querySelector('[name="cores"]'),wallField=card.querySelector('[name="wc_limit"]');if(!coresField||!wallField)return '';
  const cores=Number(coresField.value||coresField.dataset.coreRequest||1),wall=wallField.value.trim();
  return Number.isSafeInteger(cores)&&cores>0&&/^(0|[1-9][0-9]*)$/.test(wall)?String(cores*Number(wall)):'';
 }
 function syncCpuLimit(card,fill){
  const cpu=card.querySelector('[name="cpu_limit"]'),suggestion=cpu&&cpuSuggestion(card);if(!suggestion)return;
  cpu.placeholder=suggestion;
  if(cpu.dataset.cpuAuto==='true'||(fill&&!cpu.value.trim())){if(cpu.value!==suggestion){cpu.value=suggestion;refreshResources(card);}cpu.dataset.cpuAuto='true';}
 }
 function resourcesReady(card){
  const value=name=>card.querySelector(`[name="${name}"]`).value.trim();
  const positive=name=>{const input=card.querySelector(`[name="${name}"]`);return input.value.trim()!==''&&input.validity.valid&&Number(input.value)>0;};
  return card.querySelector('[name="threads_per_core"]').dataset.threadValid==='true'&&['wc_limit','cpu_limit'].every(name=>/^(0|[1-9][0-9]*)$/.test(value(name)))&&positive('threads_per_core')&&positive('cores')&&card.querySelector('[name="cores"]').dataset.coreValid==='true'&&
   /^\s*(?:\d+(?:\.\d+)?)(?:\s*(?:[kmgpt]i?b?|b))?\s*$/i.test(value('mem_limit'))&&
   ['exclusive_cpu','exclusive_node'].every(name=>['true','false'].includes(value(name)));
 }
 function updateWorkflowResources(section){
  syncPlacement(section);
  section.querySelectorAll('[data-zero-limit]').forEach(option=>{const input=section.querySelector(`[name="${option.dataset.zeroLimit}"]`);option.hidden=!/^0(?:\s*(?:MB|MiB|GB|GiB|TB|TiB))?$/i.test(input.value.trim());});
  const ready=resourcesReady(section);section.dataset.state=ready?'valid':'invalid';
  $('.solver-section-status',section).textContent=ready?'Resources ready':'Set solver-problem pair resources';
  updateWorkflowDefaults();updateStepStates();
 }
 function updateWorkflowDefaults(){
  const wrapper=$('#workflow-defaults');if(!wrapper)return;
  const pending=[['resources',$('#workflow-resources')],['postprocessing',$('#workflow-postprocessing')]].filter(([,group])=>group?.dataset.state!=='valid').map(([name])=>name);
  wrapper.dataset.state=pending.length?'invalid':'valid';
  $('summary .solver-section-status',wrapper).textContent=pending.length?'Check '+pending.join(' and '):'Defaults ready';
 }
 function openWorkflowDefaults(){const wrapper=$('#workflow-defaults');if(wrapper)wrapper.open=true;}
 function refreshResources(card){if(!card)return;if(card.id==='workflow-resources')updateWorkflowResources(card);else updateSolverStatus(card);}

function startCores(){
 form.addEventListener('input',event=>{if(event.target.name==='threads_per_core')checkThreads(event.target);else if(['host','partition'].includes(event.target.name))form.querySelectorAll('[name="threads_per_core"]').forEach(checkThreads);});
 form.addEventListener('change',event=>{if(['host','partition'].includes(event.target.name))form.querySelectorAll('[name="threads_per_core"]').forEach(checkThreads);});
 form.querySelectorAll('[name="threads_per_core"]').forEach(checkThreads);
 form.addEventListener('input',event=>{
  const card=event.target.closest('.configuration,#workflow-resources');if(!card)return;
  if(event.target.name==='cpu_limit')event.target.dataset.cpuAuto='false';
  if(event.target.name==='wc_limit')syncCpuLimit(card,true);
 });
 form.addEventListener('focusout',event=>{if(event.target.name==='cpu_limit'&&!event.target.value.trim()){const card=event.target.closest('.configuration,#workflow-resources');if(card)syncCpuLimit(card,true);}});
 form.addEventListener('change',event=>{
  const card=event.target.closest('.configuration,#workflow-resources');if(!card)return;
  if(['cores','exclusive_cpu','exclusive_node'].includes(event.target.name))queueMicrotask(()=>syncCpuLimit(card,true));
  if(event.target.name==='exclusive_node'){card.querySelector('[name="exclusive_cpu"]').value='false';if(event.target.value==='true')card.querySelector('[name="cores"]').dataset.placementDefault='node';}
  if(event.target.name==='exclusive_cpu'&&event.target.value==='true'&&card.querySelector('[name="exclusive_node"]').value!=='true')card.querySelector('[name="cores"]').dataset.placementDefault='socket';
  if(event.target.name==='cores')event.target.dataset.coreRequest=event.target.value;
  refreshResources(card);
 });
 form.addEventListener('click',event=>{
  if(!event.target.closest('[data-core-retry]'))return;
  coreTopologyState=null;form.querySelectorAll('.configuration,#workflow-resources').forEach(refreshResources);
 });
}

export {checkThreads, coreTopologyState, ensureCoreTopology, openWorkflowDefaults, resourcesReady, setCoreRequest,
  startCores, syncPlacement, threadChecks, updateWorkflowDefaults, updateWorkflowResources};
