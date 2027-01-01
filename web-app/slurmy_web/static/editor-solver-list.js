// The list of solvers: adding them, their order, and the buttons that insert placeholders.
import {form} from './editor-base.js';
import {addNameFile, setupBrowsers} from './editor-browse.js';
import {showPostprocessorValues} from './editor-checks.js';
import {checkThreads} from './editor-cores.js';
import {applyWorkflowResources, workflowResources} from './editor-open.js';
import {setSourceValue} from './editor-problem-names.js';
import {updateSolverStatus, usedSolvers} from './editor-solver-links.js';
import {rootValue, updateLimiterStatus, updateProblemStatus, updateStepStates, visibility} from './editor-status.js';

 function prefillExamples(root){root.querySelectorAll('input[placeholder],textarea[placeholder]').forEach(input=>{if(!input.value && !['glob','account'].includes(input.name))input.value=input.placeholder;});}
 // Solvers can be listed alphabetically, but are always saved and run in the order added.
 let solversAdded=0;
 function solverCards(){return [...document.querySelectorAll('#configurations .configuration')].sort((a,b)=>a._added-b._added);}
 function solverAddedAfter(source,card){
  const cards=solverCards().filter(other=>other!==card);cards.splice(cards.indexOf(source)+1,0,card);
  cards.forEach((other,index)=>{other._added=index;});solversAdded=cards.length;
 }
 // Alphabetical, ignoring case, with numbers by value (3.5 before 3.10).
 function compareSolverNames(a,b){return a.localeCompare(b,undefined,{sensitivity:'base',numeric:true});}
 // Each solver after those whose results it uses, otherwise in the given order. Solvers in a circle keep that order.
 function byDependency(cards){
  const name=card=>card.querySelector('[name="solver_name"]').value.trim(),names=new Set(cards.map(name)),left=[...cards],placed=new Set(),result=[];
  while(left.length){
   const next=left.findIndex(card=>[...usedSolvers(card)].every(used=>placed.has(used)||!names.has(used)||used===name(card)));
   const [card]=left.splice(Math.max(next,0),1);placed.add(name(card));result.push(card);
  }
  return result;
 }
 // The orders by dependency are offered only while some solver uses the results of another.
 let solverOrder='added';
 function updateSortOptions(){
  const sort=$('#solver-sort'),linked=solverCards().some(card=>usedSolvers(card).size>0),offered=sort.querySelector('[value="dependency-name"]');
  if(linked&&!offered)for(const [value,label] of [['dependency-name','By dependency – alphabetically'],['dependency-added','By dependency – in the order added']]){const option=el('option',label);option.value=value;sort.append(option);}
  if(!linked&&offered)sort.querySelectorAll('[value^="dependency-"]').forEach(option=>option.remove());
  const shown=linked?solverOrder:solverOrder.replace('dependency-','');
  if(sort.value!==shown){sort.value=shown;return true;}
  return false;
 }
 function sortSolvers(){
  const list=$('#configurations'),cards=solverCards(),name=card=>card.querySelector('[name="solver_name"]').value.trim();
  const order=$('#solver-sort').value;
  if(order.endsWith('name'))cards.sort((a,b)=>Number(!name(a))-Number(!name(b))||compareSolverNames(name(a),name(b)));
  if(order.startsWith('dependency-'))cards.splice(0,cards.length,...byDependency(cards));
  const shown=list.querySelectorAll(':scope>.configuration');
  if(!cards.some((card,index)=>card!==shown[index]))return;
  // The card in use stays where it is, on the page and on the screen, and the others move around it:
  // moving it would take the keyboard focus out of it.
  const kept=cards.find(card=>card.contains(document.activeElement))||(cards.includes(lastEdited)?lastEdited:null);
  if(!kept){list.append(...cards);return;}
  const top=kept.getBoundingClientRect().top,at=cards.indexOf(kept);
  kept.before(...cards.slice(0,at));kept.after(...cards.slice(at+1));
  window.scrollBy({top:kept.getBoundingClientRect().top-top,behavior:'instant'});
 }
 // Sorted again after a change to the solvers, but never between pressing and releasing the mouse button, as the
 // click would then miss what it was aimed at.
 let lastEdited=null,sortTimer=null,pressed=false;
 function sortSoon(delay=0){
  clearTimeout(sortTimer);
  sortTimer=setTimeout(()=>{if(pressed){sortSoon(50);return;}updateSortOptions();sortSolvers();},delay);
 }
 const SORTED_BY=new Set(['solver_name','command']);
 function add(template,target){const node=$('#'+template).content.firstElementChild.cloneNode(true);node.querySelector('.add-name-files')?.addEventListener('click',event=>addNameFile(node,event.currentTarget));prefillExamples(node);if(node.matches('.configuration')){node._added=solversAdded++;node.querySelector('[name="solver_name"]').value='';node.querySelector('[name="cpu_limit"]').dataset.cpuAuto='true';if(workflowResources)applyWorkflowResources(node);}$('.remove',node).addEventListener('click',()=>{node.remove();if(target==='globs'||target==='axiom-globs')updateProblemStatus();if(target==='limiter-resources')updateLimiterStatus();updateStepStates();});$('#'+target).append(node);setupBrowsers(node);if(['globs','axiom-globs'].includes(target)&&rootValue('host')!=='local'&&document.body.dataset.tptpRoot){const input=node.querySelector('[data-path]');setSourceValue(input,`cluster:${document.body.dataset.tptpRoot.replace(/\/$/,'')}/${document.body.dataset.tptpVersion}/${target==='globs'?'Problems':'Axioms'}/**/*.${target==='globs'?'p':'ax'}`);}shellEditors(node);node.querySelectorAll('textarea[name="postprocessor_command"]').forEach(shellEditor);window.initCollapsibles?.();if(node.matches('.configuration')){showPostprocessorValues(node);updateSolverStatus(node);queueMicrotask(()=>checkThreads(node.querySelector('[name="threads_per_core"]')));}if(target==='globs'||target==='axiom-globs')updateProblemStatus();if(target==='limiter-resources')updateLimiterStatus();updateStepStates();return node;}

function startSolverList(){
 window.addEventListener('pointerdown',()=>{pressed=true;},true);
 for(const type of ['pointerup','pointercancel','blur'])window.addEventListener(type,()=>setTimeout(()=>{pressed=false;}),true);
 form.addEventListener('input',event=>{
  const card=event.target.closest?.('.configuration');if(!card||!SORTED_BY.has(event.target.name))return;
  lastEdited=card;if(event.target.name==='command')sortSoon(800); // a name is sorted once it is complete
 });
 form.addEventListener('focusout',event=>{if(SORTED_BY.has(event.target.name)&&event.target.closest('.configuration'))sortSoon();});
 $('#add-configuration').addEventListener('click',()=>{const card=add('configuration-template','configurations');$('#builder-error').hidden=true;visibility();card.scrollIntoView({behavior:'smooth',block:'start'});});
 $('#add-glob').addEventListener('click',()=>add('glob-template','globs'));
 $('#add-axiom-glob').addEventListener('click',()=>add('axiom-glob-template','axiom-globs'));
 // A click on a placeholder adds it at the end of the invocation; in the limiter's before {{solver_command}}, as what
 // follows that belongs to the solver. SOLVER becomes the name of the other solver if there is only one, and is
 // otherwise selected, to be typed over.
 // The invocation keeps the focus: checking it when it loses the focus could move the buttons during the click.
 form.addEventListener('mousedown',event=>{if(event.target.closest('.placeholder-insert'))event.preventDefault();});
 form.addEventListener('click',event=>{
  const button=event.target.closest('.placeholder-insert');if(!button)return;
  const field=button.closest('.command-field').querySelector('textarea'),card=button.closest('.configuration');
  let text=button.dataset.placeholder;
  if(card&&text.includes('SOLVER')){
   const others=solverCards().filter(other=>other!==card).map(other=>other.querySelector('[name="solver_name"]').value.trim()).filter(Boolean);
   if(others.length===1)text=text.replace('SOLVER',()=>others[0]);
  }
  const value=field.value,last=field.name==='limiter'&&text!=='{{solver_command}}'?value.lastIndexOf('{{solver_command}}'):-1;
  const before=last<0?value:value.slice(0,last),after=last<0?'':value.slice(last),start=before+(before&&!/\s$/.test(before)?' ':'');
  field.value=start+text+(after?' ':'')+after;
  const word=['SOLVER','FIELD'].find(name=>text.includes(name)),at=start.length+(word?text.indexOf(word):text.length);
  field.focus();field.setSelectionRange(at,at+(word?word.length:0));
  field.dispatchEvent(new Event('input',{bubbles:true}));
  if(!after)field.scrollLeft=field.scrollWidth;
 });
}

function startSorting(){
 // The order solvers are listed in is remembered for all workflows. It is not part of the
 // workflow, so changing it is not an unsaved change.
 {const sort=$('#solver-sort'),orders=['added','name','dependency-name','dependency-added'];
  try{const saved=localStorage.getItem('slurmy-solver-sort');if(orders.includes(saved))solverOrder=saved;}catch{}
  updateSortOptions();sortSolvers();
  // Only the display: the solvers are saved in the order added, so sorting is not a change to save.
  sort.addEventListener('input',event=>event.stopPropagation());
  sort.addEventListener('change',event=>{event.stopPropagation();solverOrder=sort.value;try{localStorage.setItem('slurmy-solver-sort',solverOrder);}catch{}sortSolvers();});}
}

export {SORTED_BY, add, compareSolverNames, prefillExamples, solverAddedAfter, solverCards, sortSolvers, sortSoon,
  startSolverList, startSorting, updateSortOptions};
