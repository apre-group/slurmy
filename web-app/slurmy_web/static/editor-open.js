// Filling the form with the workflow, and its SLURM accounts.
import {editing, form, initial} from './editor-base.js';
import {addResource, configurationTitle, setCardCollapsed} from './editor-builds.js';
import {initializePostprocessor, showPostprocessorValues, validateEnvironment, validatePostprocessor,
  validateSolverCommand} from './editor-checks.js';
import {checkThreads, setCoreRequest, updateWorkflowResources} from './editor-cores.js';
import {initializeProblemNames, setSourceValue} from './editor-problem-names.js';
import {updateSolverStatus} from './editor-solver-links.js';
import {add, prefillExamples} from './editor-solver-list.js';
import {rootValue, updateStepStates} from './editor-status.js';

 let workflowResources=null; // workflow-level resources section, created before solvers load
 function fill(node,values){for(const [name,value] of Object.entries(values||{})){const field=node.querySelector(`[name="${name}"]`);if(field){if(field.type==='checkbox')field.checked=value===true;else if(['glob','axiom_glob'].includes(name))setSourceValue(field,value??'');else if(name==='cores')setCoreRequest(field,value??'1');else field.value=name==='problem_selection'&&Array.isArray(value)?value.join('\n'):name.startsWith('omit_')?String(value||false).toLowerCase():(value??'');if(name==='cpu_limit')field.dataset.cpuAuto='false';field.refreshShell?.();}}if(node.matches('.glob-row'))initializeProblemNames(node,values);if(node.matches('.configuration')){initializePostprocessor(node,values);configurationTitle(node);updateSolverStatus(node);queueMicrotask(()=>validateSolverCommand(node));queueMicrotask(()=>validatePostprocessor(node));queueMicrotask(()=>validateEnvironment(node));queueMicrotask(()=>checkThreads(node.querySelector('[name="threads_per_core"]')));}}
 const accountField=$('#slurm-account-field'),accountSelect=form.querySelector('[name="account"]'),accountLoading=$('#slurm-account-loading'),accountStatus=$('#slurm-account-status'),accountRetry=$('#slurm-account-retry');
 async function loadAccounts(){
  accountRetry.hidden=true;accountLoading.hidden=false;accountLoading.textContent='Checking SLURM account memberships…';accountSelect.disabled=true;
  try{
   const result=await api('/api/slurm-accounts?'+params({host:rootValue('host')}));
   const requested=accountSelect.dataset.loaded?accountSelect.value:(editing?initial.account:undefined);
   accountSelect.replaceChildren();
   for(const name of result.accounts)accountSelect.add(new Option(name,name));
   const selected=result.accounts.includes(requested)?requested:result.preferred;
   accountSelect.value=selected;accountSelect.dataset.loaded='true';accountSelect.dispatchEvent(Object.assign(new Event('change',{bubbles:true}),{automatic:true}));
   accountField.hidden=result.accounts.length===1;
   accountStatus.textContent=(requested&&requested!==selected?`“${requested}” is unavailable for this cluster user; using ${selected||'the cluster default'}. `:'')+'Accounts available to your cluster user. '+(result.cached?'Checked within the last five minutes.':'Memberships just checked.');
   accountLoading.hidden=true;
  }catch(error){accountField.hidden=true;accountLoading.textContent=error.message+' You can keep editing; the saved account (or cluster default) will be used until memberships are checked.';accountRetry.hidden=false;}
  finally{accountSelect.disabled=false;updateStepStates();}
 }
 // Workflow-level solver-problem pair resources: the same fields as each solver's section, used as the
 // starting values for new solvers and by each solver's "Reset to workflow" button.
 const RESOURCE_FIELDS=['wc_limit','omit_wc_limit','cpu_limit','omit_cpu_limit','mem_limit','omit_mem_limit','exclusive_node','exclusive_cpu','cores','threads_per_core'];
 function workflowResourceValues(){const values=Object.fromEntries(RESOURCE_FIELDS.map(name=>[name,workflowResources.querySelector(`[name="${name}"]`).value]));const cores=workflowResources.querySelector('[name="cores"]');values.cores=cores.value||cores.dataset.coreRequest||'1';values.cpu_auto=workflowResources.querySelector('[name="cpu_limit"]').dataset.cpuAuto==='true';return values;}
 function applyWorkflowResources(card){
  const values=workflowResourceValues();
  for(const name of RESOURCE_FIELDS){const field=card.querySelector(`[name="${name}"]`);if(!field)continue;if(name==='cores')setCoreRequest(field,values.cores);else field.value=values[name];}
  card.querySelector('[name="cpu_limit"]').dataset.cpuAuto=String(values.cpu_auto);
 }
 const globs=initial.globs?.length?initial.globs:[];
 let limiterLoaded=false;

function openWorkflow(){
 fill($('#workflow-postprocessing'),Object.fromEntries(Object.entries(initial.postprocessor||{mode:'default',timeout:30}).map(([key,value])=>['workflow_postprocessor_'+key,value])));showPostprocessorValues($('#workflow-postprocessing'));
 if(document.body.dataset.host==='local'){for(const name of ['partition','reservation','account','max_outstanding'])form.querySelector(`[name="${name}"]`)?.closest('label')?.setAttribute('hidden','');for(const button of form.querySelectorAll('[data-browse-tptp]'))button.textContent='Browse local TPTP…';}
 for(const name of ['name','partition','account','reservation','batch_size','max_outstanding','pair_order','mode','jobpairs','configurations_file','limiter_mode','limiter_file','limiter']){const field=form.querySelector(`[name="${name}"]`);if(field&&initial[name]!==undefined)field.value=initial[name];}
 $('[name="get_computer_info"]').checked=initial.get_computer_info!==false;
 if(initial.account){accountSelect.add(new Option(initial.account,initial.account));accountSelect.value=initial.account;}
 accountRetry.addEventListener('click',loadAccounts);
 loadAccounts();

 $('[name="limiter_mode"]').value='inline';$('[name="limiter_file"]').value='';
 if(!editing&&!initial.limiter){$('[name="limiter_mode"]').value='inline';$('[name="limiter"]').value=`slurmy:implementation/build/runsolver/runsolver --cpu-limit {{cpu_limit}} --wall-clock-limit {{wc_limit}} --rss-swap-limit {{mem_limit_mib}} --timestamp --add-eof --watcher-data {{watcher_log}} --var {{var_file}} --solver-data {{solver_log}} {{solver_command}}`;}
 workflowResources=(()=>{
  // The same fields as a solver's resources section, as the first group inside "Workflow defaults".
  const body=$('#configuration-template').content.querySelector('[data-solver-section="limits"] .solver-section-body').cloneNode(true);
  body.querySelector('.resources-reset')?.remove();
  const section=el('div',undefined,'workflow-default-group');section.id='workflow-resources';section.dataset.solverSection='limits';
  const heading=el('div',undefined,'workflow-default-heading'),status=el('span','Checking…','solver-section-status');status.setAttribute('aria-live','polite');
  heading.append(el('span','Solver-Problem Pair Resources'),status);
  section.append(heading,body);
  $('#workflow-postprocessing').before(section);
  prefillExamples(section);section.querySelector('[name="cpu_limit"]').dataset.cpuAuto='true';
  const saved=initial.pair_resources;
  if(saved&&typeof saved==='object'){
   fill(section,Object.fromEntries(RESOURCE_FIELDS.filter(name=>name in saved).map(name=>[name,saved[name]])));
   section.querySelector('[name="cpu_limit"]').dataset.cpuAuto=String(saved.cpu_auto===true||!('cpu_limit' in saved));
  }
  queueMicrotask(()=>{checkThreads(section.querySelector('[name="threads_per_core"]'));updateWorkflowResources(section);});
  return section;
 })();
 for(const values of initial.configurations||[]){const card=add('configuration-template','configurations');fill(card,{...values,solver_name:values.solver_name||values.command?.trim().split(/\s+/)[0]?.split('/').pop()||''});const resource=(initial.resources||[]).find(item=>item.role==='solver'&&item.root===values.solver_directory);if(resource)fill(card,{build_mode:resource.mode,build_source:resource.source,build_script:resource.script,build_policy:resource.build_policy||'always',build_parallel:resource.build_parallel!==false});setCardCollapsed(card,true);}for(const [index,value] of globs.entries())fill(add('glob-template','globs'),value===null?null:{glob:value,problem_selection:initial.problem_selections?.[index]||'',problem_selection_mode:initial.problem_selection_modes?.[index],problem_selection_files:initial.problem_selection_files?.[index]});
 for(const value of Array.isArray(initial.axiom_globs)?initial.axiom_globs:document.body.dataset.host==='local'||!document.body.dataset.tptpRoot?[]:[`cluster:${document.body.dataset.tptpRoot.replace(/\/$/,'')}/${document.body.dataset.tptpVersion}/Axioms/**/*.ax`])fill(add('axiom-glob-template','axiom-globs'),{axiom_glob:value});
 for(const values of initial.resources||[])if(values.role==='limiter'){if(!limiterLoaded){addResource('limiter',values);limiterLoaded=true;}}else if(initial.mode!=='interactive')addResource('solver',values);
}

function completeOpening(){
 if(!limiterLoaded)addResource('limiter',editing?null:{root:`slurmy:implementation/build/runsolver`,mode:'none',build_policy:'changed',script:`slurmy:implementation/build/runsolver/build.sh`,artifact:'runsolver',source:`slurmy:implementation/build/runsolver/source`});
 prefillExamples(form);
}

export {accountSelect, applyWorkflowResources, completeOpening, fill, openWorkflow, workflowResourceValues,
  workflowResources};
