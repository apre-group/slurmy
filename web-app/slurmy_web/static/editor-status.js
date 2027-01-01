// What is complete in each step, and which fields apply.
import {form} from './editor-base.js';
import {showBuildChoice} from './editor-builds.js';
import {syncGlobalPostprocessor} from './editor-checks.js';
import {savedSolvers, solverRows, updateSolverStatus} from './editor-solver-links.js';
import {SORTED_BY, solverCards, sortSoon, updateSortOptions} from './editor-solver-list.js';
import {saving, updateDispatch} from './editor-steps.js';

 // Repeated card fields are read from their card, never from a flattened form.
 function rootValue(name){return name==='host'?document.body.dataset.host:form.querySelector(`[name="${name}"]`).value;}
 function updateHeading(){
  const counts=$('#builder-heading-counts');if(!counts)return;
  const heading=$('#builder-heading-name');if(heading)heading.textContent=form.querySelector('[name="name"]')?.value.trim()||heading.dataset.default;
  const jobpairs=rootValue('mode')==='jobpairs';
  if(!jobpairs)counts.dataset.solvers=String((savedSolvers(solverRows())||solverCards()).length);
  const globs=[...document.querySelectorAll('[name="glob"]')];
  if(!jobpairs&&globs.every(input=>input.dataset.validated&&input.dataset.validated===input.value))counts.dataset.problems=String(globs.reduce((sum,input)=>sum+(Number(input.dataset.problemCount)||0),0));
  const part=(n,word)=>` · ${Number(n).toLocaleString()} ${word}${Number(n)===1?'':'s'}`;
  counts.textContent=part(counts.dataset.solvers,'solver')+part(counts.dataset.problems,'problem');
 }
 function updateStepStates(){updateHeading();
  syncGlobalPostprocessor();
  const readyPath=input=>input&&input.value.trim()&&input.dataset.validated===input.value;
  const cards=[...document.querySelectorAll('#configurations .configuration')];$('#solver-sort-field').hidden=cards.length<2;updateSortOptions();if(!SORTED_BY.has(document.activeElement?.name))sortSoon();
  const names=cards.map(card=>card.querySelector('[name="solver_name"]').value.trim().toLocaleLowerCase());
  cards.forEach((card,index)=>{card.dataset.state=names[index]&&names.filter(name=>name===names[index]).length===1&&[...card.querySelectorAll('.solver-card-section')].every(section=>section.dataset.state==='valid')?'valid':'invalid';});
  const mode=rootValue('mode');
  const basics=['name','partition'].every(name=>form.querySelector(`[name="${name}"]`)?.validity.valid&&rootValue(name).trim());
  const solvers=mode==='interactive'?$('#workflow-postprocessing').dataset.state==='valid'&&$('#workflow-resources')?.dataset.state==='valid'&&cards.length>0&&cards.every(card=>card.dataset.state==='valid'):
   mode==='jobpairs'?readyPath(form.querySelector('[name="jobpairs"]')):
   mode==='configurations'?readyPath(form.querySelector('[name="configurations_file"]')):false;
  const problems=['problem-selection','axiom-selection'].every(id=>$('#'+id)?.dataset.state==='valid');
  const limiter=['limiter-invocation-section','limiter-build-section'].every(id=>$('#'+id)?.dataset.state==='valid');
  const review=Number(rootValue('batch_size'))>0&&/^\d+$/.test(rootValue('max_outstanding').trim())&&['problem-major','solver-major','random'].includes(rootValue('pair_order'))&&['batch_size','reservation'].every(name=>form.querySelector(`[name="${name}"]`)?.validity.valid!==false);
  [solvers,problems,limiter,review&&basics].forEach((valid,index)=>{const tab=$('#steps li:nth-child('+(index+2)+')');if(tab)tab.dataset.state=valid?'valid':'invalid';});
  updateSave();updateDispatch();
 }
 // Save is available at every step, once every step has what it needs.
 function updateSave(){
  const save=$('#builder-save'),missing=[...document.querySelectorAll('#steps li:not(.jobs-tab)')].filter(tab=>tab.dataset.state!=='valid').map(tab=>tab.textContent.trim());
  save.disabled=saving||missing.length>0;
  save.title=missing.length?'To save, first complete '+missing.join(', '):'Save the workflow. This does not submit a job.';
 }
 function visibility(){
  const mode=rootValue('mode');document.querySelectorAll('[data-mode]').forEach(n=>n.hidden=n.dataset.mode!==mode);const problemGlobs=$('#problem-glob-selection');if(problemGlobs)problemGlobs.hidden=mode==='jobpairs';else $('#problem-selection').hidden=mode==='jobpairs';
  $('#problems-from-jobpairs').hidden=mode!=='jobpairs';updateProblemStatus();
  const imported=['jobpairs','configurations'].includes(mode);$('#building-create').hidden=!imported;$('#imported-build-help').hidden=!imported;
  document.querySelectorAll('.resource').forEach(card=>{const choice=$('.resource-mode',card).value;showBuildChoice(card);card.querySelectorAll('[data-recipe]').forEach(n=>n.hidden=n.dataset.recipe!==choice);$('[data-resource-build]',card).hidden=choice==='none';});
  document.querySelectorAll('.configuration').forEach(card=>{const choice=card.querySelector('[name="build_mode"]').value;showBuildChoice(card);$('[data-solver-build]',card).hidden=choice==='none';updateSolverStatus(card);});updateLimiterStatus();updateStepStates();
 }
 function updateProblemStatus(){
  const ready=input=>input.value.trim()&&input.dataset.validated===input.value;
  const mode=rootValue('mode');const problems=[...document.querySelectorAll('[name="glob"]')];
  const inputsReady=mode==='jobpairs'||(problems.length>0&&problems.every(ready));
  const axioms=[...document.querySelectorAll('[name="axiom_glob"]')];
  const axiomsReady=axioms.every(ready);
  for(const [id,valid,label] of [
   ['problem-selection',inputsReady,mode==='jobpairs'?'From solver-problem-pairs.csv':inputsReady?`${problems.length} source${problems.length===1?'':'s'} ready`:'Check problem sources'],
   ['axiom-selection',axiomsReady,axiomsReady?(axioms.length?`${axioms.length} axiom source${axioms.length===1?'':'s'} ready`:'No axiom sources'):'Check axiom sources']]){
   const section=$('#'+id),status=$('.solver-section-status',section);if(!status)continue;section.dataset.state=valid?'valid':'invalid';status.textContent=label;
  }
  updateStepStates();
 }
 function updateLimiterStatus(){
  const invocationSection=$('#limiter-invocation-section'),buildSection=$('#limiter-build-section');if(!invocationSection||!buildSection)return;
  const pathReady=input=>input&&input.value.trim()&&input.dataset.validated===input.value;
  const command=rootValue('limiter').trim();
  const resources=[...$('#limiter-resources').querySelectorAll('.resource')];
  const invocationReady=command&&!command.startsWith('/path/to/')&&command.includes('{{solver_command}}')&&resources.length>0&&resources.every(card=>pathReady(card._rootInput));
  const buildReady=resources.length>0&&resources.every(card=>{
   const field=name=>card.querySelector(`[name="${name}"]`),choice=field('mode').value;
   if(choice==='none')return true;
   if(choice==='script'&&!pathReady(field('script')))return false;
   if(choice==='commands'&&!field('commands').value.trim())return false;
   return (!field('source').value.trim()||pathReady(field('source')))&&field('artifact').value.trim();
  });
  for(const [section,ready,good,bad] of [
   [invocationSection,invocationReady,'Runtime ready','Set root and command'],
   [buildSection,buildReady,resources.some(card=>card.querySelector('[name="mode"]').value!=='none')?'Build ready':'No build selected','Set a valid source (or leave blank) and invocation']]){
   section.dataset.state=ready?'valid':'invalid';$('.solver-section-status',section).textContent=ready?good:bad;
  }
  updateStepStates();
 }

function startStatus(){
 form.addEventListener('input',event=>{if(event.target.name==='name'||event.target.name==='mode')updateHeading();});
 form.addEventListener('change',visibility);visibility();
 form.addEventListener('input',event=>{if(event.target.matches('[name="glob"],[name="axiom_glob"]'))updateProblemStatus();});
 form.addEventListener('input',event=>{if(event.target.matches('[name="limiter"],[name="root"]')||event.target.closest('#limiter-resources'))updateLimiterStatus();});
}

export {rootValue, startStatus, updateLimiterStatus, updateProblemStatus, updateSave, updateStepStates, visibility};
