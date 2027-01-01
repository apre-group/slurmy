// Checks of environments, postprocessors, commands and paths while they are typed.
import {SZS_FOLDER, SZS_INVOCATION, form, initial, shortFirstWord, shortPath} from './editor-base.js';
import {updateWorkflowDefaults} from './editor-cores.js';
import {clusterDisplay, nameFileContents, nameFilesStatus, nameText, renderNameFiles, setSourceValue, sourceValue} from './editor-problem-names.js';
import {beginWork} from './editor-progress.js';
import {updateSolverStatus} from './editor-solver-links.js';
import {rootValue, updateLimiterStatus, updateProblemStatus, updateStepStates} from './editor-status.js';

 const environmentTimers=new WeakMap();
 async function validateEnvironment(card){
  clearTimeout(environmentTimers.get(card));
  const input=card.querySelector('[name="environment"]'),status=card.querySelector('.environment-validation');
  if(!input)return true;
  const original=input.value;
  if(!original.trim()){input.setCustomValidity('');input.dataset.environmentValidated=original;status.textContent='';updateSolverStatus(card);return true;}
  status.className='environment-validation validation';status.textContent='Checking environment variables…';
  try{
   const result=await api('/api/validate-solver-environment',{environment:original});if(input.value!==original)return false;
   input.setCustomValidity('');input.dataset.environmentValidated=original;status.className='environment-validation validation valid';status.textContent=result.message;updateSolverStatus(card);return true;
  }catch(error){if(input.value!==original)return false;input.setCustomValidity(error.message);delete input.dataset.environmentValidated;status.className='environment-validation validation invalid';status.textContent=error.message;updateSolverStatus(card);return false;}
 }
 function postField(card,name){return card.querySelector(`[name="${card.id==='workflow-postprocessing'?'workflow_':''}postprocessor_${name}"]`);}
 function positiveTimeout(card){const input=postField(card,'timeout');return (card.id!=='workflow-postprocessing'&&input.value==='')||(/^[1-9][0-9]*$/.test(input.value)&&Number(input.value)<=600);}
 function initializePostprocessor(card,values){
  const legacy=values?.postprocessor_override;
  if(values?.postprocessor_mode_inherit===true||legacy===false)postField(card,'mode').value='workflow';
  if(values?.postprocessor_timeout_inherit===true||legacy===false)postField(card,'timeout').value='';
  showPostprocessorValues(card);
 }
 function inheritPostprocessorLabels(card){
  const workflow=$('#workflow-postprocessing'),mode=postField(workflow,'mode').value;
  const label={default:'SZS postprocessor',custom:'Custom postprocessor',none:'None'}[mode];
  const option=postField(card,'mode').querySelector('[value="workflow"]');
  if(option&&option.textContent!==`From workflow (${label})`){option.textContent=`From workflow (${label})`;postField(card,'mode').refreshShell?.();}
  postField(card,'timeout').placeholder=`From workflow (${postField(workflow,'timeout').value||30} seconds)`;
 }
 function postprocessorData(card){return {directory:postField(card,'directory').value,command:postField(card,'command').value};}
 function postprocessorKey(card){return JSON.stringify(postprocessorData(card));}
 function syncGlobalPostprocessor(){
  const card=$('#workflow-postprocessing');if(!card)return;
  const mode=postField(card,'mode').value,root=postField(card,'directory'),command=postField(card,'command');
  card.querySelector('[data-postprocessor-custom]').hidden=false;card.querySelector('[data-postprocessor-default]').hidden=true;card.querySelector('[data-postprocessor-active]').hidden=mode==='none';
  const ready=mode==='none'||(positiveTimeout(card)&&(mode==='default'||(root.value.trim()&&root.dataset.validated===root.value&&command.dataset.commandValidated===postprocessorKey(card))));
  card.dataset.state=ready?'valid':'invalid';card.querySelector('.solver-section-status').textContent=ready?(mode==='none'?'Disabled':mode==='default'?'SZS postprocessor':'Custom postprocessor ready'):'Set folder, command and timeout';
  updateWorkflowDefaults();
 }
 function refreshPostprocessing(card){if(card.id==='workflow-postprocessing'){syncGlobalPostprocessor();document.querySelectorAll('.configuration').forEach(updateSolverStatus);updateStepStates();}else updateSolverStatus(card);}
 async function validatePostprocessor(card){
  if(card.id!=='workflow-postprocessing'&&postField(card,'mode').value==='workflow')return true;
  if(postField(card,'mode').value!=='custom')return true;
  const input=postField(card,'command'),status=card.querySelector('.postprocessor-validation'),key=postprocessorKey(card),data=postprocessorData(card);
  if(input.dataset.commandValidated===key)return true;
  if(!data.directory.trim()||!data.command.trim())return false;
  status.className='postprocessor-validation validation';status.textContent='Checking postprocessor command…';
  try{const result=await api('/api/validate-postprocessor',{...data,allowed_roots:(initial.resources||[]).map(item=>item.root).filter(Boolean)});if(key!==postprocessorKey(card))return false;input.dataset.commandValidated=key;status.className='postprocessor-validation validation valid';status.textContent=result.message;refreshPostprocessing(card);return true;}
  catch(error){if(key!==postprocessorKey(card))return false;delete input.dataset.commandValidated;status.className='postprocessor-validation validation invalid';status.textContent=error.message;refreshPostprocessing(card);return false;}
 }
 // Postprocessing is shown as a folder and an invocation. The hidden mode select follows them:
 // the bundled SZS.py folder and invocation → built-in default; an empty folder → none; else custom.
 // A solver that has not changed them keeps following the workflow defaults (mode "workflow").
 function postModeFor(card){const folder=postField(card,'directory').value.trim().replace(/\/+$/,''),invocation=postField(card,'command').value.trim();return !folder?'none':folder===SZS_FOLDER&&invocation===SZS_INVOCATION?'default':'custom';}
 function showPostprocessorValues(card){
  const mode=postField(card,'mode').value,folder=postField(card,'directory'),invocation=postField(card,'command');
  if(mode==='workflow'){const workflow=$('#workflow-postprocessing');folder.value=postField(workflow,'directory').value;invocation.value=postField(workflow,'command').value;}
  else if(mode==='default'){folder.value=SZS_FOLDER;invocation.value=SZS_INVOCATION;}
  else if(mode==='none')folder.value='';
  invocation.refreshShell?.();
 }
 const postprocessorTimers=new WeakMap();
 function queuePostprocessor(event){if(!/^(workflow_)?postprocessor_/.test(event.target.name))return;const card=event.target.closest('.configuration,#workflow-postprocessing');if(!card)return;delete postField(card,'command').dataset.commandValidated;clearTimeout(postprocessorTimers.get(card));postprocessorTimers.set(card,setTimeout(()=>validatePostprocessor(card),350));}
 const solverCommandTimers=new WeakMap();
 function solverCommandData(card){return {command:card.querySelector('[name="command"]').value,directory:card.querySelector('[name="solver_directory"]').value,build_on_cluster:card.querySelector('[name="build_mode"]').value==='script'};}
 function solverCommandKey(card){return JSON.stringify(solverCommandData(card));}
 async function validateSolverCommand(card){
  clearTimeout(solverCommandTimers.get(card));
  const input=card.querySelector('[name="command"]'),status=card.querySelector('.command-validation'),key=solverCommandKey(card),data=solverCommandData(card);
  if(!data.command.trim()||!data.directory.trim())return false;
  if(input.dataset.commandValidated===key)return true;
  status.className='command-validation validation';status.textContent='Checking solver executable…';
  try{
   const result=await api('/api/validate-solver-command?'+params({host:rootValue('host')}),data);
   if(key!==solverCommandKey(card))return false;
   // An executable found only on the cluster comes back marked cluster: so the command shows where it runs.
   if(result.command&&result.command!==input.value){input.value=result.command;input.refreshShell?.();}
   input.dataset.commandValidated=solverCommandKey(card);status.className='command-validation validation valid';status.textContent=result.message;updateSolverStatus(card);return true;
  }catch(error){
   if(key!==solverCommandKey(card))return false;
   delete input.dataset.commandValidated;status.className='command-validation validation invalid';status.textContent=error.message;updateSolverStatus(card);return false;
  }
 }
 function queueSolverCommand(event){
  if(!['command','solver_directory'].includes(event.target.name)&&!event.target.matches('.build-choice'))return;
  const card=event.target.closest('.configuration');if(!card)return;
  delete card.querySelector('[name="command"]').dataset.commandValidated;
  const status=card.querySelector('.command-validation');status.textContent='';
  clearTimeout(solverCommandTimers.get(card));solverCommandTimers.set(card,setTimeout(()=>validateSolverCommand(card),350));
 }
 async function validatePath(input){
  const status=$('.validation',input.closest('label'));if(!input.value.trim()){if(status)status.textContent='';const card=input.closest('.configuration');if(card)updateSolverStatus(card);return false;}
  const selection=()=>input.name==='glob'?input.closest('.glob-row').querySelector('[name="problem_selection"]')?.value||'':'';
  const originalSelection=selection();
  if(input._sourceSelect||/^(tptp:\/\/|cluster:|local:)/.test(input.value))setSourceValue(input,input.value.trim());
  else{const short=input.dataset.path==='build-script'?shortFirstWord(input.value):shortPath(input.value);if(short!==input.value){input.value=short;input.refreshShell?.();}}
  const original=input.value,originalSource=sourceValue(input);if(status){status.className='validation';status.textContent='Checking…';}
  const finish=beginWork(input.name==='glob'?'Checking problem path or archive…':input.name==='axiom_glob'?'Checking axiom path or archive…':'Checking local path…');
  try{const result=await api('/api/validate-path?'+params({host:rootValue('host')}),{kind:input.dataset.path,role:input.name==='axiom_glob'?'axiom':'problem',value:originalSource,selection:originalSelection});if(input.value!==original||sourceValue(input)!==originalSource||selection()!==originalSelection)return false;if(status){status.className='validation valid';const path=shortPath(clusterDisplay(result.path)),found=(input._sourceSelect&&!path.startsWith('slurmy:')?input._sourceSelect.value+':':'')+path;status.textContent=result.count?`${result.count} files matched · ${found}`:`Found · ${found}`;}input.dataset.validated=original;if(input.name==='glob')input.dataset.problemCount=String(result.count||1);const card=input.closest('.configuration');if(card)updateSolverStatus(card);if(input.name==='glob'||input.name==='axiom_glob')updateProblemStatus();if(input.closest('#limiter-resources,#limiter-invocation-section'))updateLimiterStatus();updateStepStates();return true;}
  catch(error){if(input.value===original&&sourceValue(input)===originalSource&&selection()===originalSelection&&status){status.className='validation invalid';status.textContent=error.message;}delete input.dataset.validated;const card=input.closest('.configuration');if(card)updateSolverStatus(card);if(input.name==='glob'||input.name==='axiom_glob')updateProblemStatus();if(input.closest('#limiter-resources,#limiter-invocation-section'))updateLimiterStatus();updateStepStates();return false;}
  finally{finish();}
 }

function startChecks(){
 form.addEventListener('input',event=>{if(event.target.name!=='environment')return;const card=event.target.closest('.configuration');event.target.setCustomValidity('');delete event.target.dataset.environmentValidated;clearTimeout(environmentTimers.get(card));environmentTimers.set(card,setTimeout(()=>validateEnvironment(card),300));});
 form.addEventListener('focusout',event=>{if(event.target.name==='environment')validateEnvironment(event.target.closest('.configuration'));});
 for(const card of document.querySelectorAll('.configuration'))queueMicrotask(()=>validateEnvironment(card));
 form.addEventListener('input',event=>{
  if(!/^(workflow_)?postprocessor_(directory|command)$/.test(event.target.name||''))return;
  const card=event.target.closest('.configuration,#workflow-postprocessing');if(!card)return;
  const mode=postField(card,'mode');mode.value=postModeFor(card);mode.refreshShell?.();
  if(card.id==='workflow-postprocessing')document.querySelectorAll('.configuration').forEach(other=>{if(postField(other,'mode').value==='workflow')showPostprocessorValues(other);});
 },true);
 form.addEventListener('click',event=>{
  const reset=event.target.closest('[data-reset-postprocessor]');if(!reset)return;
  const card=reset.closest('.configuration');postField(card,'mode').value='workflow';postField(card,'timeout').value='';showPostprocessorValues(card);
  delete postField(card,'command').dataset.commandValidated;refreshPostprocessing(card);
 });
 form.addEventListener('input',event=>{if(event.target.name?.startsWith('workflow_postprocessor_'))document.querySelectorAll('.configuration').forEach(updateSolverStatus);});
 form.addEventListener('change',event=>{if(event.target.name?.startsWith('workflow_postprocessor_'))document.querySelectorAll('.configuration').forEach(updateSolverStatus);});
 form.addEventListener('input',queuePostprocessor);form.addEventListener('change',queuePostprocessor);
 form.addEventListener('focusout',event=>{if(/^(workflow_)?postprocessor_(directory|command)$/.test(event.target.name))validatePostprocessor(event.target.closest('.configuration,#workflow-postprocessing'));});
 for(const card of document.querySelectorAll('.configuration,#workflow-postprocessing'))queueMicrotask(()=>validatePostprocessor(card));
 $('#workflow-postprocessing').querySelectorAll('textarea').forEach(shellEditor);
 for(const input of $('#workflow-postprocessing').querySelectorAll('[data-path]'))if(input.value.trim())validatePath(input);
 form.addEventListener('input',queueSolverCommand);form.addEventListener('change',queueSolverCommand);
 form.addEventListener('focusout',event=>{if(['command','solver_directory'].includes(event.target.name)){const card=event.target.closest('.configuration');if(card)validateSolverCommand(card);}});
 for(const card of document.querySelectorAll('.configuration'))queueMicrotask(()=>validateSolverCommand(card));
 form.addEventListener('focusout',event=>{if(event.target.matches('[data-path]'))validatePath(event.target);});
 form.addEventListener('input',event=>{if(event.target.name==='problem_selection'){const input=event.target.closest('.glob-row').querySelector('[name="glob"]');delete input.dataset.validated;}});
 form.addEventListener('focusout',event=>{if(event.target.name==='problem_selection')validatePath(event.target.closest('.glob-row').querySelector('[name="glob"]'));});
 form.addEventListener('change',async event=>{
  if(!event.target.matches('.problem-names-mode,.problem-name-files'))return;
  const row=event.target.closest('.glob-row'),mode=row.querySelector('.problem-names-mode'),picker=row.querySelector('.problem-name-files'),text=row.querySelector('[name="problem_selection"]'),status=row.querySelector('.problem-names-status');
  row.querySelector('.problem-names-files').hidden=mode.value!=='files';
  row.querySelector('.problem-names-text').hidden=mode.value!=='names';
  if(event.target===mode){
   picker._request=null;picker._reading=false;
   if(row._namesMode==='files')row._filesDraft=text.value;else if(row._namesMode==='names')row._namesDraft=text.value;
   text.value=mode.value==='files'?(row._filesDraft||''):mode.value==='names'?(row._namesDraft||''):'';
   row._namesMode=mode.value;picker.setCustomValidity(mode.value==='files'&&!text.value.trim()&&!picker.files.length?'Choose one or more files of problem names.':'');
   status.textContent=mode.value==='files'&&text.value.trim()?nameFilesStatus(row):'';
   text.dispatchEvent(new Event('input',{bubbles:true}));await validatePath(row.querySelector('[name="glob"]'));return;
  }
  const files=[...picker.files];if(!files.length)return;
  const request={};picker._request=request;picker.setCustomValidity('Reading files of problem names…');status.textContent='Reading files…';picker._reading=true;
  const finish=beginWork('Reading files of problem names…');
  try{
   const contents=await Promise.all(files.map(file=>file.text()));if(picker._request!==request)return;
   row._nameFiles=(row._nameFiles||[]).concat(files.map((file,index)=>({name:file.name,content:nameText(contents[index])})));
   text.value=nameFileContents(row._nameFiles);row._filesDraft=text.value;renderNameFiles(row);picker.value='';
   picker.setCustomValidity('');status.textContent=nameFilesStatus(row);
   text.dispatchEvent(new Event('input',{bubbles:true}));await validatePath(row.querySelector('[name="glob"]'));
  }catch(error){if(picker._request===request){picker.setCustomValidity('Could not read the selected files. Choose them again.');status.textContent='Could not read the selected files. The previous names have been kept.';}}
  finally{if(picker._request===request)picker._reading=false;finish();}
 });

 for(const card of document.querySelectorAll('.configuration'))for(const input of card.querySelectorAll('[data-path]')){
  if(input.value.trim()&&!input.value.includes('/path/to/'))validatePath(input);
 }
 for(const input of document.querySelectorAll('[name="glob"],[name="axiom_glob"]'))if(input.value.trim()&&!input.value.includes('/path/to/'))validatePath(input);
 for(const input of document.querySelectorAll('#limiter-resources [data-path],#limiter-invocation-section [name="root"]'))if(input.value.trim()&&!input.value.includes('/path/to/'))validatePath(input);
}

export {inheritPostprocessorLabels, initializePostprocessor, positiveTimeout, postField, postprocessorKey,
  showPostprocessorValues, solverCommandKey, startChecks, syncGlobalPostprocessor, validateEnvironment,
  validatePath, validatePostprocessor, validateSolverCommand};
