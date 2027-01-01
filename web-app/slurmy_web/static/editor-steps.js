// Moving between the steps, checking each, saving, and asking before leaving unsaved changes.
import {context, editing, form, sections} from './editor-base.js';
import {batchInput, fitsSubmissionWindow, payload, suggestBatchSize, updateBatchTimeWarning} from './editor-batches.js';
import {revealCard} from './editor-builds.js';
import {syncGlobalPostprocessor, validateEnvironment, validatePath, validatePostprocessor, validateSolverCommand} from './editor-checks.js';
import {coreTopologyState, ensureCoreTopology, openWorkflowDefaults, threadChecks, updateWorkflowResources} from './editor-cores.js';
import {accountSelect, workflowResources} from './editor-open.js';
import {beginWork, streamBuilder} from './editor-progress.js';
import {updateSolverStatus} from './editor-solver-links.js';
import {sortSolvers, updateSortOptions} from './editor-solver-list.js';
import {rootValue, updateLimiterStatus, updateProblemStatus, updateSave, updateStepStates} from './editor-status.js';

 // ?step=N opens the editor at that step (from the workflow page's step links).
 let step=Math.max(0,Math.min(3,Number(new URLSearchParams(location.search).get('step'))||0));
 let updateDispatch=()=>{}; // see startUnsaved()
 let saving=false; // read by updateSave() as soon as the page loads
 let leaving=false;
 let acceptedBatchWarning=null;
 let batchFitCheck=null;
 let navigating=false;
 function renderStep(){if(step===0){updateSortOptions();sortSolvers();}sections.forEach((s,i)=>s.hidden=i!==step);document.querySelectorAll('#steps li:not(.jobs-tab)').forEach((n,i)=>{n.classList.toggle('current',i===step);const tab=$('button',n);if(i===step)tab.setAttribute('aria-current','step');else tab.removeAttribute('aria-current');});$('#builder-next').disabled=navigating||step===3;$('#builder-error').hidden=true;if(step===3)suggestBatchSize();}
 function showError(error){text('#builder-error',error.message);$('#builder-error').hidden=false;}
 async function waitForPlacement(card){
  const input=card.querySelector('[name="threads_per_core"]');
  while(card.isConnected){
   const topology=ensureCoreTopology(),threads=threadChecks.get(input);
   await Promise.all([topology.ready,threads?.ready]);
   if(topology===coreTopologyState&&threads===threadChecks.get(input))return;
  }
 }
 async function checkSubmissionFit(){
  if(rootValue('host')==='local')return;
  if(batchFitCheck)return batchFitCheck;
  batchFitCheck=checkSubmissionFitNow();
  try{return await batchFitCheck;}finally{batchFitCheck=null;}
 }
 async function checkSubmissionFitNow(){
  const current=payload(), signature=JSON.stringify(current);
  if(acceptedBatchWarning===signature)return;
  const plan=await api('/api/suggest-batch-size',current);
  if(signature!==JSON.stringify(payload()))return checkSubmissionFitNow();
  if(fitsSubmissionWindow(plan)&&!plan.selected_size_exceeds_wall)return;
  const recommendation=plan.recommended_batch_size;
  const timeWarning=plan.selected_size_exceeds_wall?`The selected batch size can exceed the ${plan.wall_limit_label||'reported'} SLURM limit for ${plan.account||'this account'}. Slurmy will cap the requested time at that limit. Completed solver-problem pairs are kept; unfinished pairs can be resumed. ${plan.wall_time_unknown?'A zero WC limit cannot guarantee completion within the SLURM allocation. ':`The conservative maximum is ${plan.wall_time_capacity} pairs per batch, including overhead. `}`:'';
  const explanation=timeWarning+`This workflow creates approximately ${plan.estimated_batches} batches. ${plan.account_submit_limit===null?`No account submission cap was reported for ${plan.account||'the selected account'}.`:`The selected account permits up to ${plan.account_submit_limit??50} submitted SLURM tasks for your user, including pending tasks and tasks outside Slurmy.`} ${plan.workflow_submit_limit===null?'This job has no maximum of its own.':`Your submitted-task setting is ${current.max_outstanding}.`}${plan.account_submit_limit!==null&&plan.account_active_tasks!==null?` Your account currently has ${plan.account_active_tasks} active/pending tasks, leaving ${plan.account_free_slots} slots.`:''} Keep this computer awake and the local server running until the final batch is accepted; already submitted tasks continue if you disconnect. `+(recommendation?`Use ${recommendation} solver-problem pairs per batch to create ${plan.recommended_batches} ${plan.recommended_batches===1?'batch':'batches'}, ${plan.suggested_fits?'fitting within the current submission window and any reported account limit':'respecting the time budget, but requiring some batches to wait for submission slots'}. Other submissions can change availability.`:`${plan.submission_budget===0?'Your account currently has no free submission slots; even a single batch must wait. ':''}At least ${plan.minimum_batches} separate batches are required by the distinct SLURM allocation settings. Increasing batch size alone cannot fit them into the current ${plan.submission_budget}-task window. Adjust the allocation requirements or submitted-task setting, or allow local submission to wait.`);
  const choice=await SlurmyDialog.choose({title:plan.selected_size_exceeds_wall?'Batch Size Can Exceed the SLURM Time Limit':'Some Batches Will Need to Wait',message:explanation,choices:[...(recommendation?[{value:'use',label:`Use batch size ${recommendation}`}]:[]),{value:'keep',label:'Keep batch size',secondary:true}]});
  if(!choice)throw new Error('Review the batch size before continuing.');
  if(choice==='use'){batchInput.value=recommendation;updateBatchTimeWarning();updateStepStates();}
  acceptedBatchWarning=JSON.stringify(payload());
 }
 // Check one step, by default the shown one, and point out its first problem.
 async function validSection(at=step){
  if(at===1)for(const row of document.querySelectorAll('#globs .glob-row')){
   if(row.querySelector('.problem-names-mode').value!=='files')continue;
   const picker=row.querySelector('.problem-name-files');
   if(picker._reading)throw new Error('Wait for the selected name files to finish loading.');
   if(picker.validationMessage)throw new Error(picker.validationMessage);
   if(!row.querySelector('[name="problem_selection"]').value.trim())throw new Error('Add a non-empty file of problem names, or choose All matched problems.');
  }

  if(at===0&&rootValue('mode')==='interactive'&&!$('#configurations .configuration'))throw new Error('Add a solver or copy one from an existing workflow before continuing.');
  if(at===0&&rootValue('mode')==='interactive')await Promise.all([...document.querySelectorAll('.configuration,#workflow-resources')].map(waitForPlacement));
  if(at===0&&rootValue('mode')==='interactive'){updateWorkflowResources(workflowResources);if(workflowResources.dataset.state!=='valid'){openWorkflowDefaults();workflowResources.querySelector('input,select')?.focus();throw new Error('Complete the workflow solver-problem pair resources before continuing.');}}
  if(at===0&&rootValue('mode')==='interactive')for(const card of document.querySelectorAll('.configuration'))await validateEnvironment(card);
  if(at===0&&rootValue('mode')==='interactive'&&!await validatePostprocessor($('#workflow-postprocessing'))){openWorkflowDefaults();throw new Error('Correct the workflow postprocessor folder and command.');}
  const inputs=[...sections[at].querySelectorAll('input,textarea,select')].filter(n=>n.type!=='hidden'&&[null,sections[at]].includes(n.closest('[hidden]')));
  for(const input of inputs){if(!input.value.trim()&&!input.dataset.optional){const details=input.closest('.solver-card-section,.problem-card-section,.limiter-card-section');revealCard(input);if(details)details.open=true;input.focus();throw new Error('Fill in each visible setting before continuing.');}if(!input.checkValidity()){const details=input.closest('.solver-card-section,.problem-card-section,.limiter-card-section');revealCard(input);if(details)details.open=true;input.reportValidity();throw new Error('Please correct the highlighted field.');}}
  for(const input of inputs.filter(n=>n.dataset.path&&n.value.trim())){if(input.dataset.validated!==input.value&&!await validatePath(input)){const details=input.closest('.solver-card-section,.problem-card-section,.limiter-card-section');revealCard(input);if(details)details.open=true;throw new Error('Correct the path highlighted above.');}}
  if(at===0&&rootValue('mode')==='interactive'){syncGlobalPostprocessor();if($('#workflow-postprocessing').dataset.state!=='valid'){openWorkflowDefaults();throw new Error('Complete workflow postprocessing before continuing.');}}
  if(at===0&&rootValue('mode')==='interactive')for(const card of document.querySelectorAll('.configuration')){
   if(!await validatePostprocessor(card)){revealCard(card);const section=card.querySelector('[data-solver-section="postprocessing"]');section.open=true;throw new Error('Correct the custom postprocessor folder and command.');}
   if(!await validateSolverCommand(card)){revealCard(card);throw new Error('Correct the solver executable highlighted under Invocation.');}
   updateSolverStatus(card);const section=card.querySelector('.solver-card-section[data-state="invalid"]');if(section&&!section.hidden){revealCard(card);section.open=true;section.querySelector('input,textarea,select')?.focus();throw new Error('Complete the highlighted solver section before continuing.');}
  }
  if(at===0&&rootValue('mode')==='interactive'&&[...document.querySelectorAll('#configurations .configuration')].some(card=>card.dataset.state==='invalid')){document.querySelectorAll('#configurations .configuration[data-state="invalid"]').forEach(revealCard);throw new Error('Give each solver a distinct name.');}
  if(at===1){updateProblemStatus();const section=sections[at].querySelector('.problem-card-section[data-state="invalid"]');if(section){section.open=true;throw new Error('Complete the highlighted problem or axiom section before continuing.');}}
  if(at===2){updateLimiterStatus();const section=sections[at].querySelector('.limiter-card-section[data-state="invalid"]');if(section){section.open=true;throw new Error('Complete the highlighted limiter section before continuing.');}}
 }
 async function navigate(target){if(navigating||target===step)return;navigating=true;const finish=beginWork('Checking this step before continuing…');const tabs=[...document.querySelectorAll('#steps button')];tabs.forEach(tab=>tab.disabled=true);$('#builder-next').disabled=true;
  try{if(target<step){step=target;renderStep();return;}for(let current=step;current<target;current++){step=current;renderStep();await validSection();}step=target;renderStep();}
  catch(error){if(error.cancelled)notice(error.message);else showError(error);}finally{finish();navigating=false;tabs.forEach(tab=>tab.disabled=false);$('#builder-next').disabled=step===3;}
 }
 // Leaving the editor with unsaved changes asks first. What the workflow looked like is noted just
 // before the first click or key, when everything has been filled in.
 let unchanged=null;
 function workflowState(){
  try{const data=payload();if(!accountSelect.dataset.chosen)delete data.account;return JSON.stringify(data);}
  catch{return [...form.querySelectorAll('input,select,textarea')].map(input=>input.name+'='+(input.type==='checkbox'?input.checked:input.value)).join('\n');}
 }
 const noteState=()=>{if(unchanged===null)unchanged=workflowState();};
 const unsaved=()=>!leaving&&unchanged!==null&&workflowState()!==unchanged;
 async function mayLeave(){
  const choice=await SlurmyDialog.choose({title:'Leave Without Saving?',message:'Your changes to this workflow have not been saved.',cancelLabel:'Keep editing',choices:[{value:'leave',label:'Leave without saving',danger:true}]});
  if(choice==='leave')leaving=true;
  return leaving;
 }

function startSteps(){
 document.querySelectorAll('#steps button').forEach((tab,index)=>tab.addEventListener('click',()=>navigate(index)));
 batchInput.addEventListener('change',async()=>{if(step!==3||navigating||!batchInput.checkValidity())return;try{await checkSubmissionFit();}catch(error){showError(error);}});
 $('#builder-next').addEventListener('click',()=>navigate(step+1));
 $('#builder-save').addEventListener('click',async()=>{
  if(saving||navigating)return;
  saving=true;updateSave();const finish=beginWork('Saving the complete workflow and solver-problem pair list…');
  try{
   if(!rootValue('name').trim())throw new Error('This workflow has no name. Start again from New workflow on the Workflows page.');
   for(let at=0;at<sections.length;at++){
    // Show the step that needs attention, so that its problem can be pointed out.
    try{await validSection(at);}catch(error){if(at===step)throw error;step=at;renderStep();await validSection();}
   }
   await checkSubmissionFit();
   const current=payload();const endpoint=editing?'/api/workflows/update?stream=1&'+params({directory:context.dataset.directory}):'/api/workflows?stream=1';
   const data=await streamBuilder(endpoint,current,finish.update);
   leaving=true;location.href='/workflow?'+new URLSearchParams({host:current.host,directory:data.directory});
  }catch(error){if(error.cancelled)notice(error.message);else showError(error);}
  finally{finish();saving=leaving;updateStepStates();}
 });
 form.addEventListener('input',updateStepStates);form.addEventListener('change',updateStepStates);
 form.addEventListener('submit',e=>e.preventDefault());renderStep();updateStepStates();
 // A new workflow's name comes from New workflow (?name=…), or is asked for here.
 if(!editing){
  const field=form.querySelector('[name="name"]'),requested=new URLSearchParams(location.search).get('name');
  if(requested&&/^[A-Za-z0-9][A-Za-z0-9_-]*$/.test(requested)){field.value=requested;updateStepStates();}
  else (async()=>{let existing=[];try{existing=JSON.parse(document.body.dataset.existingNames||'[]');}catch{}
   const name=await window.askNewWorkflowName?.(existing);
   if(!name){location.href='/workflows?'+params({});return;}
   field.value=name;updateStepStates();})();
 }
}

function startUnsaved(){
 for(const type of ['pointerdown','keydown','dragenter'])document.addEventListener(type,noteState,true);
 accountSelect.addEventListener('change',event=>{if(!event.automatic)accountSelect.dataset.chosen='true';});
 // A job runs the saved workflow, so it can be dispatched only without unsaved changes.
 updateDispatch=()=>{
  const ready=editing&&!saving&&!unsaved();
  for(const id of ['submit','submit-menu-toggle','prepare','submit-only']){const control=$('#'+id);if(control&&!control.dataset.busy){control.disabled=!ready;control.title=ready?'':'Save the workflow first';}}
  const summary=$('.slurm-summary'),shown=name=>rootValue(name).trim()||'None';
  if(summary)summary.textContent=`Partition: ${shown('partition')}. Max tasks: ${rootValue('max_outstanding').trim()==='0'?'No maximum':shown('max_outstanding')}. Account: ${shown('account')}. Reservation: ${shown('reservation')}.`;
  const job=$('#new-job-name');if(!editing&&job&&!job.dataset.edited){job.value=rootValue('name');window.fitJobName?.();}
 };
 updateDispatch();document.addEventListener('click',()=>setTimeout(updateDispatch));
 document.addEventListener('click',async event=>{
  const link=event.target.closest?.('a[href]');
  if(!link||event.defaultPrevented||event.button||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey||link.target==='_blank'||link.hasAttribute('download')||link.getAttribute('href').startsWith('#')||!unsaved())return;
  event.preventDefault();if(await mayLeave())location.href=link.href;
 });
 $('#host-form')?.addEventListener('submit',async event=>{
  if(!unsaved())return;
  event.preventDefault();event.stopImmediatePropagation();const connection=event.currentTarget;
  if(await mayLeave())connection.requestSubmit();
 },true);
 // Closing the tab, reloading and the Back button can only show the browser's own question.
 window.addEventListener('beforeunload',event=>{if(unsaved()){event.preventDefault();event.returnValue='';}});
}

export {saving, showError, startSteps, startUnsaved, step, updateDispatch};
