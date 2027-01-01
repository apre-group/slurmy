// Copying solvers, problems, axioms and the limiter from other workflows.
import {form, shortPath, shortPaths} from './editor-base.js';
import {fields} from './editor-batches.js';
import {addResource, configurationTitle} from './editor-builds.js';
import {validatePath} from './editor-checks.js';
import {fill} from './editor-open.js';
import {clusterDisplay, sourceValue} from './editor-problem-names.js';
import {add, compareSolverNames, solverAddedAfter, sortSolvers} from './editor-solver-list.js';
import {updateLimiterStatus, updateProblemStatus, visibility} from './editor-status.js';

 const copyDialog=$('#copy-configuration-dialog'),copyWorkflow=$('#copy-workflow'),copySolver=$('#copy-solver'),copyPreview=$('#copy-configuration-preview'),copyConfirm=$('#confirm-copy-configuration');
 let copyChoices=[],copyRequest=0;
 function copyError(message){text('#copy-configuration-error',message);$('#copy-configuration-error').hidden=!message;}
 // "Copy" on a solver: a new solver in this workflow with the same settings, right below it.
 function copyName(name){
  const taken=new Set([...document.querySelectorAll('#configurations [name="solver_name"]')].map(input=>input.value.trim().toLocaleLowerCase()));
  const base=`${name.trim()||'Solver'} copy`;let candidate=base,number=2;
  while(taken.has(candidate.toLocaleLowerCase()))candidate=`${base} ${number++}`;
  return candidate.slice(0,80);
 }
 const limiterDialog=$('#copy-limiter-dialog'),limiterWorkflow=$('#copy-limiter-workflow'),limiterPreview=$('#copy-limiter-preview'),limiterConfirm=$('#confirm-copy-limiter');
 let limiterChoice=null,limiterRequest=0;
 function limiterCopyError(message){text('#copy-limiter-error',message);$('#copy-limiter-error').hidden=!message;}

function startCopying(){
 $('#close-copy-configuration').addEventListener('click',()=>copyDialog.close());
 $('#copy-configuration').addEventListener('click',async()=>{
  const request=++copyRequest;copyChoices=[];copyDialog.showModal();copyError('');copyWorkflow.replaceChildren(el('option','Loading workflows…'));copyWorkflow.disabled=true;copySolver.replaceChildren(el('option','Choose a workflow first…'));copySolver.disabled=true;copyConfirm.disabled=true;copyPreview.textContent='Loading workflows…';
  try{const data=await api('/api/solver-configurations?'+params({}));if(request!==copyRequest)return;copyWorkflow.replaceChildren(el('option','Choose a workflow…'));copyWorkflow.firstChild.value='';for(const item of data.workflows){const option=el('option',`${item.group} · ${item.name}`);option.value=item.directory;copyWorkflow.append(option);}copyWorkflow.disabled=false;copyPreview.textContent=data.workflows.length?'Select a workflow to see its solvers.':'No workflows are available yet.';}
  catch(error){if(request!==copyRequest)return;copyError(error.message);copyPreview.textContent='Could not load workflows.';}
 });
 copyWorkflow.addEventListener('change',async()=>{
  const request=++copyRequest;copyChoices=[];copySolver.replaceChildren(el('option','Loading solvers…'));copySolver.disabled=true;copyConfirm.disabled=true;copyPreview.textContent='Loading solvers…';copyError('');
  if(!copyWorkflow.value){copySolver.firstChild.textContent='Choose a workflow first…';copyPreview.textContent='Select a workflow to see its solvers.';return;}
  try{const data=await api('/api/solver-configurations?'+params({directory:copyWorkflow.value}));if(request!==copyRequest)return;copyChoices=shortPaths(data.configurations||[]).sort((a,b)=>compareSolverNames(a.solver_name||'',b.solver_name||''));copySolver.replaceChildren(el('option',copyChoices.length?'Choose a solver…':'This workflow has no solver configurations.'));copySolver.firstChild.value='';copyChoices.forEach((item,index)=>{const option=el('option',`${item.solver_name} — ${item.solver_directory}`);option.value=String(index);copySolver.append(option);});copySolver.disabled=!copyChoices.length;copyPreview.textContent=copyChoices.length?`${copyChoices.length} solver${copyChoices.length===1?'':'s'} available.`:'There is nothing to copy from this workflow.';}
  catch(error){if(request!==copyRequest)return;copyError(error.message);copyPreview.textContent='Could not load solvers.';}
 });
 copySolver.addEventListener('change',()=>{const choice=copySolver.value?copyChoices[Number(copySolver.value)]:null;copyConfirm.disabled=!choice;if(choice)highlightShell(copyPreview,`${choice.command}\nRoot: ${choice.solver_directory}\nLimits: ${choice.cpu_limit}s CPU, ${choice.wc_limit}s WC, ${choice.mem_limit}, ${choice.cores} core(s), ${choice.threads_per_core||1} thread(s)/core\nBuild: ${choice.build_mode==='script'?choice.build_script:'none'}`);else copyPreview.textContent='Choose a solver to preview it.';});
 form.addEventListener('click',event=>{
  const control=event.target.closest('.copy-solver');if(!control)return;
  const source=control.closest('.configuration'),values=fields(source);
  values.solver_name=copyName(values.solver_name);
  const card=add('configuration-template','configurations');solverAddedAfter(source,card);fill(card,values);sortSolvers();
  card.querySelector('[name="cpu_limit"]').dataset.cpuAuto=source.querySelector('[name="cpu_limit"]').dataset.cpuAuto||'false';
  configurationTitle(card);$('#builder-error').hidden=true;visibility();
  for(const input of card.querySelectorAll('[data-path]'))if(input.value.trim())validatePath(input);
  card.scrollIntoView({behavior:'smooth',block:'center'});card.querySelector('[name="solver_name"]').focus({preventScroll:true});
 });
 copyConfirm.addEventListener('click',()=>{const choice=copyChoices[Number(copySolver.value)];if(!copySolver.value||!choice)return;const card=add('configuration-template','configurations');fill(card,choice);sortSolvers();$('#builder-error').hidden=true;visibility();copyDialog.close();card.scrollIntoView({behavior:'smooth',block:'center'});for(const input of card.querySelectorAll('[data-path]'))if(input.value.trim())validatePath(input);});
 for(const [plural,singular,target,template,field] of [
  ['problems','problem','globs','glob-template','glob'],
  ['axioms','axiom','axiom-globs','axiom-glob-template','axiom_glob']]){
  const dialog=$(`#copy-${plural}-dialog`),workflow=$(`#copy-${plural}-workflow`),confirm=$(`#confirm-copy-${plural}`);
  const trigger=$(`#copy-${plural}`);
  if(!dialog||!workflow||!confirm||!trigger)continue;
  let choices=[],requestId=0;
  const error=message=>{text(`#copy-${plural}-error`,message);$(`#copy-${plural}-error`).hidden=!message;};
  const preview=message=>text(`#copy-${plural}-preview`,message);
  $(`#close-copy-${plural}`).addEventListener('click',()=>dialog.close());
  dialog.addEventListener('close',()=>{++requestId;});
  trigger.addEventListener('click',async()=>{
   const request=++requestId;choices=[];confirm.disabled=true;error('');preview(`Select a workflow to see its ${singular} sources.`);
   dialog.showModal();workflow.disabled=true;workflow.replaceChildren(el('option','Loading workflows…'));
   try{const data=await api('/api/solver-configurations?'+params({}));if(request!==requestId)return;workflow.replaceChildren(el('option','Choose a workflow…'));workflow.firstChild.value='';for(const item of data.workflows){const option=el('option',`${item.group} · ${item.name}`);option.value=item.directory;workflow.append(option);}workflow.disabled=false;}
   catch(failure){if(request===requestId)error(failure.message);}
  });
  workflow.addEventListener('change',async()=>{
   const request=++requestId;choices=[];confirm.disabled=true;error('');
   if(!workflow.value){preview(`Select a workflow to see its ${singular} sources.`);return;}
   preview(`Loading ${singular} sources…`);
   try{const data=await api(`/api/${singular}-sources?`+params({directory:workflow.value}));if(request!==requestId)return;choices=shortPaths(data.globs||[],'globs').map((glob,index)=>({glob,selection:data.problem_selections?.[index]||'',selectionMode:data.problem_selection_modes?.[index]}));preview(choices.map(item=>(/^(tptp:\/\/|cluster:)/.test(item.glob)?'cluster:':/^[/~]/.test(item.glob)?'local:':'')+clusterDisplay(item.glob)).join('\n')||`This workflow has no ${singular} sources.`);confirm.disabled=!choices.length;}
   catch(failure){if(request===requestId)error(failure.message);}
  });
  confirm.addEventListener('click',()=>{
   const sourceKey=(glob,selection)=>{const normalized=/^(tptp:\/\/|cluster:)/.test(glob)?'cluster:'+clusterDisplay(glob):shortPath(glob);return singular==='problem'?JSON.stringify([normalized,selection||'']):normalized;};
   const existing=new Set([...document.querySelectorAll(`[name="${field}"]`)].map(input=>sourceKey(sourceValue(input).trim(),input.closest('.glob-row').querySelector('[name="problem_selection"]')?.value)));
   for(const item of choices){const glob=item.glob,key=sourceKey(glob,item.selection);if(!existing.has(key)){const row=add(template,target);fill(row,{[field]:glob,problem_selection:item.selection,problem_selection_mode:item.selectionMode});existing.add(key);validatePath($(`[name="${field}"]`,row));}}
   dialog.close();updateProblemStatus();
  });
 }
 $('#close-copy-limiter').addEventListener('click',()=>limiterDialog.close());
 $('#copy-limiter').addEventListener('click',async()=>{
  const request=++limiterRequest;limiterChoice=null;limiterDialog.showModal();limiterCopyError('');limiterWorkflow.replaceChildren(el('option','Loading workflows…'));limiterWorkflow.disabled=true;limiterConfirm.disabled=true;limiterPreview.textContent='Loading workflows…';
  try{const data=await api('/api/solver-configurations?'+params({}));if(request!==limiterRequest)return;limiterWorkflow.replaceChildren(el('option','Choose a workflow…'));limiterWorkflow.firstChild.value='';for(const item of data.workflows){const option=el('option',`${item.group} · ${item.name}`);option.value=item.directory;limiterWorkflow.append(option);}limiterWorkflow.disabled=false;limiterPreview.textContent=data.workflows.length?'Select a workflow to preview its limiter.':'No workflows are available yet.';}
  catch(error){if(request!==limiterRequest)return;limiterCopyError(error.message);limiterPreview.textContent='Could not load workflows.';}
 });
 limiterWorkflow.addEventListener('change',async()=>{
  const request=++limiterRequest;limiterChoice=null;limiterConfirm.disabled=true;limiterCopyError('');limiterPreview.textContent=limiterWorkflow.value?'Loading limiter…':'Select a workflow to preview its limiter.';if(!limiterWorkflow.value)return;
  try{const choice=shortPaths(await api('/api/limiter-configuration?'+params({directory:limiterWorkflow.value})));if(request!==limiterRequest)return;limiterChoice=choice;highlightShell(limiterPreview,`${choice.invocation}\nRoot: ${choice.resource.root}\nBuild: ${choice.resource.mode==='script'?choice.resource.script:choice.resource.mode==='commands'?'Inline commands':'No build'}`);limiterConfirm.disabled=false;}
  catch(error){if(request!==limiterRequest)return;limiterCopyError(error.message);limiterPreview.textContent='Could not load this limiter.';}
 });
 limiterConfirm.addEventListener('click',()=>{if(!limiterChoice)return;$('[name="limiter"]').value=limiterChoice.invocation;$('[name="limiter"]').refreshShell?.();let card=$('#limiter-resources .resource');if(!card)card=addResource('limiter');fill(card,limiterChoice.resource);if(card._rootInput&&limiterChoice.resource?.root!==undefined)card._rootInput.value=limiterChoice.resource.root;visibility();for(const input of [...card.querySelectorAll('[data-path]'),card._rootInput].filter(Boolean)){delete input.dataset.validated;if(input.value.trim())validatePath(input);}updateLimiterStatus();limiterDialog.close();});
}

export {startCopying};
