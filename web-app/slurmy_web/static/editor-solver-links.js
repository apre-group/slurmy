// Solvers that use the results of others, and the status of each solver.
import {form} from './editor-base.js';
import {configurationTitle} from './editor-builds.js';
import {inheritPostprocessorLabels, positiveTimeout, postField, postprocessorKey, solverCommandKey,
  validateSolverCommand} from './editor-checks.js';
import {checkThreads, resourcesReady, syncPlacement, updateWorkflowResources} from './editor-cores.js';
import {applyWorkflowResources, workflowResources} from './editor-open.js';
import {solverCards} from './editor-solver-list.js';
import {rootValue, updateStepStates} from './editor-status.js';

 // Commands that use other solvers' results: {{stdout(NAME)}}, {{stderr(NAME)}} and {{data(NAME,FIELD)}} (solver_inputs.py).
 // NAME may stand for several solvers, e.g. *; the solver then has a copy for each of them (solver-copies.js).
 // Functions, not constants: opening a saved workflow needs them before this line is reached.
 function solverRows(){return solverCards().map(card=>({name:card.querySelector('[name="solver_name"]').value.trim(),command:card.querySelector('[name="command"]').value}));}
 function savedSolvers(rows){try{return SlurmyCopies.expand(rows);}catch{return null;}}
 // The names of the solvers of this workflow that a solver runs after, and those that it names but that are missing.
 function usedSolvers(card){
  const command=card.querySelector('[name="command"]').value,named=SlurmyCopies.references(command);if(!named.length)return new Set();
  const rows=solverRows(),state=(()=>{try{return SlurmyCopies.plan(rows);}catch{return null;}})(),index=solverCards().indexOf(card),used=new Set();
  let saved=null;
  for(const name of named){
   if(!SlurmyCopies.isMany(name)){
    const copy=rows.some(row=>row.name===name)?null:(saved??=savedSolvers(rows)||[]).find(item=>item.name===name);
    used.add(copy?rows[copy.row].name:name);continue;
   }
   try{
    for(const group of state.groups(index)){
     if(group.before)used.add(rows[state.source(group.before,index)].name);
     else for(const other of group.names||rows.filter((row,at)=>row.name&&!state.wanted[at].length).map(row=>row.name))used.add(other);
    }
   }catch{}
  }
  return used;
 }
 function showLinks(card){
  const note=card.querySelector('.command-links'),problems=[],warnings=[],cards=solverCards(),rows=solverRows(),index=cards.indexOf(card);
  const field=(node,name)=>node.querySelector(`[name="${name}"]`).value.trim(),command=field(card,'command'),named=SlurmyCopies.references(command);
  if(!named.length){note.className='command-links validation valid';note.textContent='';return true;}
  const list=names=>names.length<2?names.join(''):names.slice(0,-1).join(', ')+' and '+names.at(-1),single=named.filter(name=>!SlurmyCopies.isMany(name));
  let copies=null,saved=null;
  try{if(single.length<named.length)copies=[...SlurmyCopies.plan(rows).make(index).values()];saved=SlurmyCopies.expand(rows);}
  catch(error){if(copies||single.length<named.length)problems.push(error.message);}
  // The card of a solver, or of the solver that a copy was made of. Every copy has its core settings.
  const settings=name=>{const copy=saved?.find(item=>item.name===name);return copy?cards[copy.row]:cards.find(node=>field(node,'solver_name')===name);};
  for(const name of single){
   const other=settings(name);
   if(name===rows[index].name)problems.push('A solver cannot use its own results.');
   else if(rows.some(row=>row.name===name&&SlurmyCopies.references(row.command).some(SlurmyCopies.isMany)))problems.push(SlurmyCopies.asCopies(rows[index].name,name));
   else if(!other)problems.push(`This workflow has no solver named ${name||'(empty)'}.`);
  }
  // Pairs with the same core settings share a batch. Others have batches of their own, which wait in SLURM.
  const apart=problems.length?[]:[...new Set(copies?copies.flatMap(copy=>SlurmyCopies.references(copy.command)):single)].filter(name=>{const other=settings(name);return other&&['cores','threads_per_core','exclusive_node','exclusive_cpu'].some(key=>field(other,key)!==field(card,key));});
  const where=apart.length?`in separate batches from ${list(apart)}, because the core settings differ`:'in the same batch';
  const silent=[...new Set(SlurmyCopies.references((command.match(/\{\{\s*data\(.*?\)\s*\}\}/g)||[]).join(' ')).flatMap(name=>copies&&SlurmyCopies.isMany(name)?[...usedSolvers(card)]:[name]))].filter(name=>{
   const other=cards.find(node=>field(node,'solver_name')===name)||cards[saved?.find(item=>item.name===name)?.row];if(!other)return false;
   const mode=field(other,'postprocessor_mode');return mode==='none'||mode==='workflow'&&postField($('#workflow-postprocessing'),'mode').value==='none';});
  if(silent.length)warnings.push(`${list(silent)} ${silent.length>1?'have no postprocessing, so they report':'has no postprocessing, so it reports'} no data except a limit ${silent.length>1?'they':'it'} reached.`);
  note.className='command-links validation '+(problems.length?'invalid':warnings.length?'warning':'valid');
  note.textContent=[...problems,...warnings].join(' ')||(copies?`${copies.length===1?'One copy is':copies.length+' copies are'} made of this solver: ${list(copies.map(copy=>copy.name))}. ${copies.length===1?'It':'Each'} runs after the solver it is for on each problem, ${where}.`
   :`Runs after ${list(named)} on each problem, ${where}.`);
  return !problems.length;
 }
 function updateLinkedSolvers(changed){for(const card of solverCards())if(card!==changed&&usedSolvers(card).size)updateSolverStatus(card);}
 function updateSolverStatus(card){
  syncPlacement(card);const linksReady=showLinks(card);
  const value=name=>card.querySelector(`[name="${name}"]`).value.trim();
  card.querySelectorAll('[data-zero-limit]').forEach(option=>{const input=card.querySelector(`[name="${option.dataset.zeroLimit}"]`);option.hidden=!/^0(?:\s*(?:MB|MiB|GB|GiB|TB|TiB))?$/i.test(input.value.trim());});
  const buildSelected=rootValue('building_mode')==='create'&&value('build_mode')==='script';
  const pathReady=name=>{const input=card.querySelector(`[name="${name}"]`);return input.value.trim()&&input.dataset.validated===input.value;};
  const root=value('solver_directory');
  const environment=card.querySelector('[name="environment"]');
  const environmentReady=!environment?.value.trim()||environment.dataset.environmentValidated===environment.value;
  const runtimeReady=linksReady&&environmentReady&&/^(\/|slurmy:)/.test(root)&&!root.includes('/path/to/')&&pathReady('solver_directory')&&
   value('command')&&value('command')!==card.querySelector('[name="command"]').placeholder&&
   card.querySelector('[name="command"]').dataset.commandValidated===solverCommandKey(card);
  const postMode=value('postprocessor_mode');
  inheritPostprocessorLabels(card);
  card.querySelector('[data-postprocessor-custom]').hidden=false;
  card.querySelector('[data-postprocessor-default]').hidden=true;
  const resetPost=card.querySelector('[data-reset-postprocessor]');if(resetPost)resetPost.disabled=postMode==='workflow';
  card.querySelector('[data-postprocessor-active]').hidden=postMode==='none'||(postMode==='workflow'&&postField($('#workflow-postprocessing'),'mode').value==='none');
  const override=postMode!=='workflow';
  const postReady=positiveTimeout(card)&&(!override||postMode==='none'||postMode==='default'||(pathReady('postprocessor_directory')&&card.querySelector('[name="postprocessor_command"]').dataset.commandValidated===postprocessorKey(card)));
  const buildReady=!buildSelected||((!value('build_source')||pathReady('build_source'))&&pathReady('build_script'));
  const limitsReady=resourcesReady(card);
  for(const [section,ready,good,bad] of [
   ['postprocessing',postReady,!override?'Uses workflow setting':postMode==='none'?'Disabled':postMode==='default'?'SZS postprocessor':'Custom postprocessor ready','Set folder, command and timeout'],
   ['runtime',runtimeReady,'Runtime ready',linksReady?'Set root and command':'Check the other solvers used'],
   ['build',buildReady,buildSelected?'Build ready':'No build selected','Set a valid source (or leave blank) and invocation'],
   ['limits',limitsReady,'Resources ready','Set solver-problem pair resources']]){
   const details=card.querySelector(`[data-solver-section="${section}"]`);details.dataset.state=ready?'valid':'invalid';$('.solver-section-status',details).textContent=ready?good:bad;
  }
  card.dataset.state=Boolean(value('solver_name'))&&[...card.querySelectorAll('.solver-card-section')].every(section=>section.dataset.state==='valid')?'valid':'invalid';
  updateStepStates();
 }

function startSolverLinks(){
 // A renamed solver keeps its name in the commands that use its results.
 form.addEventListener('focusin',event=>{if(event.target.name==='solver_name')event.target.dataset.before=event.target.value.trim();});
 form.addEventListener('change',event=>{
  if(event.target.name!=='solver_name')return;
  const input=event.target,before=input.dataset.before,after=input.value.trim();
  if(!before||!after||before===after||solverCards().some(card=>card.querySelector('[name="solver_name"]').value.trim()===before))return;
  input.dataset.before=after;
  const cards=solverCards(),commands=SlurmyCopies.renamed(solverRows(),cards.indexOf(input.closest('.configuration')),before);
  for(const [index,card] of cards.entries()){
   const command=card.querySelector('[name="command"]'),value=commands[index];
   if(value!==command.value){command.value=value;command.refreshShell?.();validateSolverCommand(card);}
  }
 });
 form.addEventListener('input',event=>updateLinkedSolvers(event.target.closest('.configuration')));
 form.addEventListener('change',event=>updateLinkedSolvers(event.target.closest('.configuration')));
 form.addEventListener('click',event=>{if(event.target.closest('.remove'))setTimeout(updateLinkedSolvers);});
 form.addEventListener('input',event=>{const card=event.target.closest('.configuration');if(card){if(event.target.name==='solver_name')configurationTitle(card);updateSolverStatus(card);}else if(event.target.closest('#workflow-resources'))updateWorkflowResources(workflowResources);});
 form.addEventListener('change',event=>{const card=event.target.closest('.configuration');if(card)updateSolverStatus(card);else if(event.target.closest('#workflow-resources'))updateWorkflowResources(workflowResources);});
 form.addEventListener('click',event=>{
  const reset=event.target.closest('[data-reset-resources]');if(!reset)return;
  const card=reset.closest('.configuration');applyWorkflowResources(card);
  checkThreads(card.querySelector('[name="threads_per_core"]'));updateSolverStatus(card);
 });
}

export {savedSolvers, solverRows, startSolverLinks, updateSolverStatus, usedSolvers};
