// Resources and how they are built, and collapsing cards.
import {form} from './editor-base.js';
import {openWorkflowDefaults} from './editor-cores.js';
import {fill} from './editor-open.js';
import {labelTextNode} from './editor-problem-names.js';
import {add} from './editor-solver-list.js';
import {updateLimiterStatus, visibility} from './editor-status.js';

 let resourceOrder=0;
 // One menu for whether and how often to build; it stands for the build's mode and policy.
 function buildSettings(card){return {choice:$('.build-choice',card),mode:card.querySelector('[name="build_mode"],[name="mode"]'),policy:card.querySelector('[name="build_policy"]')};}
 function showBuildChoice(card){const {choice,mode,policy}=buildSettings(card);choice.value=mode.value==='none'?'none':policy.value||'always';}
 function addResource(role,values){
  if(role==='limiter'&&values?.mode==='none'&&values.root===`slurmy:implementation/build/runsolver`){values={...values,script:values.script||`slurmy:implementation/build/runsolver/build.sh`,source:values.source||`slurmy:implementation/build/runsolver/source`,artifact:values.artifact||'runsolver'};}
  const node=add('resource-template',role==='limiter'?'limiter-resources':'solver-resources');node.dataset.resourceRole=role;node.dataset.resourceOrder=resourceOrder++;const caption=$('h3',node);const toggle=$('.collapse-toggle',caption);caption.textContent=role==='limiter'?'Limiter Resource':'Cluster Build for Imported Solver';if(toggle){toggle.setAttribute('aria-label',`Collapse ${caption.textContent}`);caption.prepend(toggle);}if(role==='solver')node.querySelector('[name="artifact"]').placeholder='solver';else $('.remove',node).hidden=true;fill(node,values);if(role==='limiter'){
  // The same three build choices as for a solver; they set the mode and the policy.
  $('[data-build-choice]',node).hidden=false;
  for(const name of ['mode','build_policy'])node.querySelector(`[name="${name}"]`).closest('label').hidden=true;
  const rootLabel=node.querySelector('[name="root"]').closest('label');node._rootInput=rootLabel.querySelector('input');
  labelTextNode(rootLabel).textContent='Limiter root directory';
  // Same field order as a solver's build: Source directory, Invocation, then the limiter's executable.
  const buildFields=$('[data-resource-build]',node),sourceLabel=buildFields.querySelector('[name="source"]').closest('label');
  sourceLabel.after(node.querySelector('[data-recipe="script"]'),node.querySelector('[data-recipe="commands"]'));
  const artifactLabel=buildFields.querySelector('[name="artifact"]').closest('label');labelTextNode(artifactLabel).textContent='Expected executable relative to the limiter root';
  $('#limiter-invocation-section .solver-section-body').prepend(rootLabel);
  updateLimiterStatus();
 }return node;}
 function setCardCollapsed(card,collapsed){card.classList.toggle('collapsed',collapsed);const toggle=card.querySelector(':scope > .collapse-header .collapse-toggle');if(toggle){toggle.setAttribute('aria-expanded',String(!collapsed));toggle.title=`${collapsed?'Expand':'Collapse'} section`;}if(card.matches('.configuration'))configurationTitle(card);}
 function revealCard(node){const card=node?.closest?.('.configuration.collapsed');if(card)setCardCollapsed(card,false);if(node?.closest?.('#workflow-defaults'))openWorkflowDefaults();}
 function configurationTitle(card){const name=card.querySelector('[name="solver_name"]').value.trim(),caption=$('h3',card);const toggle=$('.collapse-toggle',caption);caption.textContent=name||'New solver';if(toggle){toggle.setAttribute('aria-label',`${card.classList.contains('collapsed')?'Expand':'Collapse'} ${caption.textContent}`);caption.prepend(toggle);}}

function startBuilds(){
 form.addEventListener('change',event=>{
  if(!event.target.matches('.build-choice'))return;
  const card=event.target.closest('.configuration,.resource'),{choice,mode,policy}=buildSettings(card);
  if(choice.value==='none'){if(mode.value!=='none')card.dataset.lastBuildMode=mode.value;mode.value='none';}
  else{if(mode.value==='none')mode.value=card.dataset.lastBuildMode||'script';policy.value=choice.value;} // an older workflow's Bash build commands stay
 },true);
 $('#add-solver-resource').addEventListener('click',()=>{addResource('solver',{mode:'script',artifact:''});visibility();});
}

export {addResource, configurationTitle, revealCard, setCardCollapsed, showBuildChoice, startBuilds};
