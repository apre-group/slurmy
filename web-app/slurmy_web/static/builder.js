'use strict';
if(document.body.dataset.page==='new'){
 const form=$('#builder');
 // ?step=N opens the editor at that step (from the workflow page's step links).
 let step=Math.max(0,Math.min(3,Number(new URLSearchParams(location.search).get('step'))||0));
 const SZS_FOLDER='slurmy:implementation/postprocessors',SZS_INVOCATION='python3 SZS.py {{stdout}} {{stderr}}';
 // Hardware does not change: remembered values come with the page; one lookup per host/partition serves every card.
 const threadSupport=new Map(),knownHardware=JSON.parse(document.getElementById('builder-hardware')?.textContent||'{}');
 for(const [key,value] of Object.entries(knownHardware))if(Number.isSafeInteger(value.threads))threadSupport.set(key,{settled:true,promise:Promise.resolve(value.threads)});
 // Paths inside the local Slurmy folder are shown and saved as slurmy:… (see slurmy_paths.py).
 const SLURMY_FOLDER=document.body.dataset.repoRoot+'/';
 function fullPath(value){return value.startsWith('slurmy:')?SLURMY_FOLDER+value.slice(7).replace(/^\/+/,''):value;}
 function shortPath(value){return value.startsWith(SLURMY_FOLDER)?'slurmy:'+value.slice(SLURMY_FOLDER.length):value;}
 function shortFirstWord(value){
  const match=String(value||'').match(/^(\s*)(?:'([^']*)'|"([^"]*)"|(\S+))/);if(!match)return value;
  const word=match[2]??match[3]??match[4],short=shortPath(word);if(short===word)return value;
  return match[1]+(/^[\w@%+=:,.\/-]+$/.test(short)?short:"'"+short.replace(/'/g,"'\\''")+"'")+value.slice(match[0].length);
 }
 const PATH_FIELDS=new Set(['solver_directory','postprocessor_directory','directory','root','source','build_source','globs','axiom_globs']),COMMAND_FIELDS=new Set(['limiter','invocation','script','build_script']);
 function shortPaths(value,key=''){
  if(Array.isArray(value))return value.map(item=>shortPaths(item,key));
  if(value&&typeof value==='object')return Object.fromEntries(Object.entries(value).map(([name,item])=>[name,shortPaths(item,name)]));
  return typeof value!=='string'?value:PATH_FIELDS.has(key)?shortPath(value):COMMAND_FIELDS.has(key)?shortFirstWord(value):value;
 }const initial=shortPaths(JSON.parse($('#builder-initial').textContent||'{}'));const context=$('#builder-context');const editing=context?.dataset.editing==='true';

 let coreTopologyState=null;
 if(!editing&&!initial.mode)initial.mode='interactive';
 const sections=[...form.querySelectorAll('[data-step]')];
 let updateDispatch=()=>{}; // see the end of this file
 let saving=false,leaving=false; // read by updateSave() as soon as the page loads
 const pendingWork=new Map();let workTimer=null;
 function showWork(){const panel=$('#builder-progress');if(!pendingWork.size){panel.hidden=true;if(workTimer){clearInterval(workTimer);workTimer=null;}return;}const latest=[...pendingWork.values()].at(-1);panel.hidden=false;if($('#builder-progress-message').textContent!==latest.message)text('#builder-progress-message',latest.message);const bar=$('#builder-progress-bar'),detail=$('#builder-progress-detail');bar.hidden=!latest.total;if(latest.total){bar.value=Math.min(100,latest.completed/latest.total*100);detail.textContent=latest.unit==='bytes'?`${memory(latest.completed)} / ${memory(latest.total)} · ${Math.floor(bar.value)}%`:`${latest.completed.toLocaleString()} / ${latest.total.toLocaleString()} · ${Math.floor(bar.value)}%`;}else detail.textContent=latest.detail||'';text('#builder-progress-time',`${Math.floor((Date.now()-latest.started)/1000)}s elapsed`);if(!workTimer)workTimer=setInterval(showWork,1000);}
 function beginWork(message){const key=Symbol();pendingWork.set(key,{message,started:Date.now()});showWork();const finish=()=>{pendingWork.delete(key);showWork();};finish.update=event=>{const work=pendingWork.get(key);if(!work)return;if(event.phase==='extracting'||event.phase==='extracted'){work.message=`${event.phase==='extracted'?'Extracted':'Extracting'} ${event.path.split('/').pop()}…`;work.completed=event.completed;work.total=event.total;work.unit='bytes';}else if(event.phase==='scanning'||event.phase==='indexed'){work.message=`${event.phase==='indexed'?'Indexed':'Scanning'} ${event.path.split('/').pop()}…`;work.completed=null;work.total=null;work.detail=`${event.completed.toLocaleString()} files found`;}else if(['calls','batches','paths'].includes(event.phase)){work.message=event.path+'…';work.completed=event.completed;work.total=event.total;work.unit='items';}else{work.message=event.path;work.completed=null;work.total=null;work.detail='';}showWork();};return finish;}
 let activeBuilderOperation=null;
 $('#builder-cancel').addEventListener('click',async()=>{if(!activeBuilderOperation)return;const cancel=$('#builder-cancel');cancel.disabled=true;try{const response=await api('/api/builder/cancel',{id:activeBuilderOperation});if(response.cancelled){text('#builder-progress-message','Cancelling workflow preparation…');}else{cancel.hidden=true;text('#builder-progress-message','Finishing workflow files; cancellation is no longer available…');}}catch(error){cancel.disabled=false;showError(error);}});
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
 let workflowResources=null; // workflow-level resources section, created before solvers load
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
 window.addEventListener('pointerdown',()=>{pressed=true;},true);
 for(const type of ['pointerup','pointercancel','blur'])window.addEventListener(type,()=>setTimeout(()=>{pressed=false;}),true);
 const SORTED_BY=new Set(['solver_name','command']);
 form.addEventListener('input',event=>{
  const card=event.target.closest?.('.configuration');if(!card||!SORTED_BY.has(event.target.name))return;
  lastEdited=card;if(event.target.name==='command')sortSoon(800); // a name is sorted once it is complete
 });
 form.addEventListener('focusout',event=>{if(SORTED_BY.has(event.target.name)&&event.target.closest('.configuration'))sortSoon();});
 function add(template,target){const node=$('#'+template).content.firstElementChild.cloneNode(true);node.querySelector('.add-name-files')?.addEventListener('click',event=>addNameFile(node,event.currentTarget));prefillExamples(node);if(node.matches('.configuration')){node._added=solversAdded++;node.querySelector('[name="solver_name"]').value='';node.querySelector('[name="cpu_limit"]').dataset.cpuAuto='true';if(workflowResources)applyWorkflowResources(node);}$('.remove',node).addEventListener('click',()=>{node.remove();if(target==='globs'||target==='axiom-globs')updateProblemStatus();if(target==='limiter-resources')updateLimiterStatus();updateStepStates();});$('#'+target).append(node);setupBrowsers(node);if(['globs','axiom-globs'].includes(target)&&rootValue('host')!=='local'&&document.body.dataset.tptpRoot){const input=node.querySelector('[data-path]');setSourceValue(input,`cluster:${document.body.dataset.tptpRoot.replace(/\/$/,'')}/${document.body.dataset.tptpVersion}/${target==='globs'?'Problems':'Axioms'}/**/*.${target==='globs'?'p':'ax'}`);}shellEditors(node);node.querySelectorAll('textarea[name="postprocessor_command"]').forEach(shellEditor);window.initCollapsibles?.();if(node.matches('.configuration')){showPostprocessorValues(node);updateSolverStatus(node);queueMicrotask(()=>checkThreads(node.querySelector('[name="threads_per_core"]')));}if(target==='globs'||target==='axiom-globs')updateProblemStatus();if(target==='limiter-resources')updateLimiterStatus();updateStepStates();return node;}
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
 let resourceOrder=0;
 // One menu for whether and how often to build; it stands for the build's mode and policy.
 function buildSettings(card){return {choice:$('.build-choice',card),mode:card.querySelector('[name="build_mode"],[name="mode"]'),policy:card.querySelector('[name="build_policy"]')};}
 function showBuildChoice(card){const {choice,mode,policy}=buildSettings(card);choice.value=mode.value==='none'?'none':policy.value||'always';}
 form.addEventListener('change',event=>{
  if(!event.target.matches('.build-choice'))return;
  const card=event.target.closest('.configuration,.resource'),{choice,mode,policy}=buildSettings(card);
  if(choice.value==='none'){if(mode.value!=='none')card.dataset.lastBuildMode=mode.value;mode.value='none';}
  else{if(mode.value==='none')mode.value=card.dataset.lastBuildMode||'script';policy.value=choice.value;} // an older workflow's Bash build commands stay
 },true);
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
 $('#add-solver-resource').addEventListener('click',()=>{addResource('solver',{mode:'script',artifact:''});visibility();});
 function setCardCollapsed(card,collapsed){card.classList.toggle('collapsed',collapsed);const toggle=card.querySelector(':scope > .collapse-header .collapse-toggle');if(toggle){toggle.setAttribute('aria-expanded',String(!collapsed));toggle.title=`${collapsed?'Expand':'Collapse'} section`;}if(card.matches('.configuration'))configurationTitle(card);}
 function revealCard(node){const card=node?.closest?.('.configuration.collapsed');if(card)setCardCollapsed(card,false);if(node?.closest?.('#workflow-defaults'))openWorkflowDefaults();}
 function configurationTitle(card){const name=card.querySelector('[name="solver_name"]').value.trim(),caption=$('h3',card);const toggle=$('.collapse-toggle',caption);caption.textContent=name||'New solver';if(toggle){toggle.setAttribute('aria-label',`${card.classList.contains('collapsed')?'Expand':'Collapse'} ${caption.textContent}`);caption.prepend(toggle);}}
 // A field's label text: path fields wrap it, with the (i) help, in .path-label.
 function labelTextNode(label){return label?(label.querySelector(':scope>.path-label')||label).firstChild:null;}
 function nameFileContents(files){return files.map(file=>file.content).join('\n');}
 // Line endings as a text box keeps them, so names read from a Windows-style file still match their files when the workflow is opened again.
 function nameText(text){return String(text||'').replace(/^\uFEFF/,'').replace(/\r\n?/g,'\n');}
function nameFilesStatus(row){return (row._nameFiles||[]).some(file=>file.path)?'Read again from disk when saving and dispatching.':'';}
 function renderNameFiles(row){
  const list=row.querySelector('.problem-name-file-list');if(!list)return;
  row._cancelNameFileDrag?.();
  list.replaceChildren();
  for(const [index,file] of (row._nameFiles||[]).entries()){
   const item=document.createElement('li'),name=document.createElement('span'),remove=document.createElement('button');
   name.textContent=file.name;name.title=file.name;remove.type='button';remove.className='secondary remove-name-file';remove.textContent='×';remove.title=`Remove ${file.name}`;remove.setAttribute('aria-label',`Remove ${file.name}`);
   remove.addEventListener('click',async()=>{
    row.querySelector('.problem-name-files')._request=null;row.querySelector('.problem-name-files')._reading=false;row._nameFiles.splice(index,1);renderNameFiles(row);
    const text=row.querySelector('[name="problem_selection"]');text.value=nameFileContents(row._nameFiles);row._filesDraft=text.value;
    const picker=row.querySelector('.problem-name-files');picker.value='';picker.setCustomValidity(row._nameFiles.length?'':'Choose one or more files of problem names.');
    row.querySelector('.problem-names-status').textContent=nameFilesStatus(row);
    text.dispatchEvent(new Event('input',{bubbles:true}));await validatePath(row.querySelector('[name="glob"]'));
   });
   item.title='Drag to reorder';name.textContent='⠿ '+file.name;
    let drag = null;
    const clearDrag = () => {
      if (drag?.placeholder) drag.placeholder.remove();
      if (drag?.active) {
        item.hidePopover();
        item.removeAttribute('popover');
        item.style.cssText = drag.originalStyle;
      }
      drag = null; item.classList.remove('name-file-dragging');
    };
    item.addEventListener('pointerdown', event => {
      if (event.button !== 0 || !event.isPrimary || event.target.closest('button')) return;
      row._cancelNameFileDrag?.();row._cancelNameFileDrag=clearDrag;
      const bounds = item.getBoundingClientRect();
      drag = {pointer: event.pointerId, x: event.clientX, y: event.clientY,
        offsetX: event.clientX - bounds.left, offsetY: event.clientY - bounds.top,
        width: bounds.width, height: bounds.height, originalStyle: item.style.cssText,
        active: false, to: index};
      item.setPointerCapture(event.pointerId);
    });
    item.addEventListener('pointermove', event => {
      if (!drag || event.pointerId !== drag.pointer) return;
      if (!drag.active && Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 5) return;
      if (!drag.active) {
        drag.active = true;
        const placeholder = document.createElement('li');
        placeholder.className = 'name-file-placeholder';
        placeholder.setAttribute('aria-hidden', 'true');
        placeholder.style.width = `${drag.width}px`; placeholder.style.height = `${drag.height}px`;
        item.before(placeholder); drag.placeholder = placeholder;
        item.classList.add('name-file-dragging');
        // Glass/filtered panels establish a containing block for fixed children.
        // The browser's top layer uses viewport coordinates regardless of those
        // ancestors, while keeping the real item and pointer capture intact.
        item.setAttribute('popover', 'manual');
        item.showPopover();
        item.style.width = `${drag.width}px`; item.style.height = `${drag.height}px`;
      }
      // Move the actual item with the pointer, preserving the initial grab offset.
      item.style.left = `${event.clientX - drag.offsetX}px`;
      item.style.top = `${event.clientY - drag.offsetY}px`;
      const bounds = list.getBoundingClientRect();
      if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) {
        drag.to = -1; return;
      }
      const hit = document.elementFromPoint(event.clientX, event.clientY);
      if (hit === drag.placeholder) {
        drag.to = [...list.children].filter(node => node !== item).indexOf(drag.placeholder);
        return;
      }
      const candidates = [...list.querySelectorAll('li:not(.name-file-placeholder)')].filter(node => node !== item);
      // Nearest rectangle also handles gaps between chips and wrapped rows.
      const distance = node => {
        const box = node.getBoundingClientRect();
        return Math.max(box.left - event.clientX, 0, event.clientX - box.right) ** 2 +
          Math.max(box.top - event.clientY, 0, event.clientY - box.bottom) ** 2;
      };
      const target = candidates.sort((a, b) => distance(a) - distance(b))[0];
      if (target) {
        const box = target.getBoundingClientRect();
        if (event.clientX >= box.left + box.width / 2) target.after(drag.placeholder);
        else target.before(drag.placeholder);
      }
      drag.to = [...list.children].filter(node => node !== item).indexOf(drag.placeholder);
    });
    item.addEventListener('pointerup', event => {
      if (!drag || event.pointerId !== drag.pointer) return;
      const dropped = drag;
      clearDrag();
      if (item.hasPointerCapture(event.pointerId)) item.releasePointerCapture(event.pointerId);
      if (dropped.active && dropped.to >= 0) { const [moved]=row._nameFiles.splice(index,1);row._nameFiles.splice(dropped.to,0,moved);renderNameFiles(row);const text=row.querySelector('[name="problem_selection"]');text.value=nameFileContents(row._nameFiles);row._filesDraft=text.value;text.dispatchEvent(new Event('input',{bubbles:true}));void validatePath(row.querySelector('[name="glob"]')); }
    });
    item.addEventListener('pointercancel', clearDrag);
    item.addEventListener('lostpointercapture', clearDrag);
   item.append(name,remove);list.append(item);
  }
  const preview=row.querySelector('.problem-name-preview');
  if(preview){
   const names=[...new Set(nameFileContents(row._nameFiles||[]).split('\n').map(line=>line.trim()).filter(Boolean))];
   preview.hidden=!names.length;
   preview.querySelector('summary').textContent=`Show the ${names.length.toLocaleString()} problem name${names.length===1?'':'s'}, in order`;
   const items=preview.querySelector('ol');items.replaceChildren(...names.map(text=>{const item=document.createElement('li');item.textContent=text;return item;}));
  }
 }
 function initializeProblemNames(row,values){
  const mode=row.querySelector('.problem-names-mode');if(!mode)return;
  const text=row.querySelector('[name="problem_selection"]');
  mode.value=values?.problem_selection_mode|| (text.value.trim()?'names':'disabled');
  row._namesMode=mode.value;row._namesDraft=mode.value==='names'?text.value:'';row._filesDraft=mode.value==='files'?text.value:'';
  row.querySelector('.problem-names-files').hidden=mode.value!=='files';row.querySelector('.problem-names-text').hidden=mode.value!=='names';
  if(mode.value==='disabled')text.value='';
  const selection=row.querySelector('.problem-filename-selection');if(selection)selection.open=mode.value!=='disabled';  // Open when the source has a selection of names.
  row._nameFiles=Array.isArray(values?.problem_selection_files)?values.problem_selection_files.filter(file=>typeof file?.name==='string'&&typeof file?.content==='string').map(file=>({name:file.name,content:nameText(file.content),...(typeof file.path==='string'&&file.path?{path:file.path}:{})})):[];
  if(mode.value==='files'&&nameFileContents(row._nameFiles)!==nameText(text.value)){const names=row._nameFiles.map(file=>file.name).join(', ');row._nameFiles=text.value?[{name:names?`Saved names (from ${names})`:'Saved names',content:nameText(text.value)}]:[];}
  renderNameFiles(row);
  if(mode.value==='files')row.querySelector('.problem-names-status').textContent=nameFilesStatus(row);
  mode.refreshShell?.();
 }
 function clusterDisplay(value){
  if(value.startsWith('cluster:'))return value.slice(8);
  if(!value.startsWith('tptp://'))return value;
  let relative=value.slice(7).replace(/^\/+|\/+$/g,'');
  if(!relative.startsWith('TPTP-'))relative=document.body.dataset.tptpVersion+'/'+(/^(Problems|Axioms)\//.test(relative)?relative:'Problems/'+relative);
  return (document.body.dataset.tptpRoot||'').replace(/\/$/,'')+'/'+relative;
 }
 // A problem or axiom source can be on this computer or on the cluster: an absolute path always shows
 // which, as local: or cluster:. The saved files mark only cluster: paths.
 function setSourceValue(input,value){
  const remote=/^(tptp:\/\/|cluster:)/.test(value),path=remote?clusterDisplay(value):shortPath(value.replace(/^local:/,''));
  input.value=!input._sourceSelect?path:remote?'cluster:'+path:(/^[/~]/.test(path)?'local:':'')+path;
 }
 function sourceValue(input){
  if(!input._sourceSelect)return input.value;
  const value=input.value.trim();
  return input._sourceSelect.value==='cluster'?'cluster:'+clusterDisplay(value):value.replace(/^local:/,'');
 }
 function fill(node,values){for(const [name,value] of Object.entries(values||{})){const field=node.querySelector(`[name="${name}"]`);if(field){if(field.type==='checkbox')field.checked=value===true;else if(['glob','axiom_glob'].includes(name))setSourceValue(field,value??'');else if(name==='cores')setCoreRequest(field,value??'1');else field.value=name==='problem_selection'&&Array.isArray(value)?value.join('\n'):name.startsWith('omit_')?String(value||false).toLowerCase():(value??'');if(name==='cpu_limit')field.dataset.cpuAuto='false';field.refreshShell?.();}}if(node.matches('.glob-row'))initializeProblemNames(node,values);if(node.matches('.configuration')){initializePostprocessor(node,values);configurationTitle(node);updateSolverStatus(node);queueMicrotask(()=>validateSolverCommand(node));queueMicrotask(()=>validatePostprocessor(node));queueMicrotask(()=>validateEnvironment(node));queueMicrotask(()=>checkThreads(node.querySelector('[name="threads_per_core"]')));}}
 fill($('#workflow-postprocessing'),Object.fromEntries(Object.entries(initial.postprocessor||{mode:'default',timeout:30}).map(([key,value])=>['workflow_postprocessor_'+key,value])));showPostprocessorValues($('#workflow-postprocessing'));
 if(document.body.dataset.host==='local'){for(const name of ['partition','reservation','account','max_outstanding'])form.querySelector(`[name="${name}"]`)?.closest('label')?.setAttribute('hidden','');for(const button of form.querySelectorAll('[data-browse-tptp]'))button.textContent='Browse local TPTP…';}
 for(const name of ['name','partition','account','reservation','batch_size','max_outstanding','pair_order','mode','jobpairs','configurations_file','limiter_mode','limiter_file','limiter']){const field=form.querySelector(`[name="${name}"]`);if(field&&initial[name]!==undefined)field.value=initial[name];}
 $('[name="get_computer_info"]').checked=initial.get_computer_info!==false;
 const accountField=$('#slurm-account-field'),accountSelect=form.querySelector('[name="account"]'),accountLoading=$('#slurm-account-loading'),accountStatus=$('#slurm-account-status'),accountRetry=$('#slurm-account-retry');
 if(initial.account){accountSelect.add(new Option(initial.account,initial.account));accountSelect.value=initial.account;}
 let accountsReady=false;
 async function loadAccounts(){
  accountsReady=false;accountRetry.hidden=true;accountLoading.hidden=false;accountLoading.textContent='Checking SLURM account memberships…';accountSelect.disabled=true;
  try{
   const result=await api('/api/slurm-accounts?'+params({host:rootValue('host')}));
   const requested=accountSelect.dataset.loaded?accountSelect.value:(editing?initial.account:undefined);
   accountSelect.replaceChildren();
   for(const name of result.accounts)accountSelect.add(new Option(name,name));
   const selected=result.accounts.includes(requested)?requested:result.preferred;
   accountSelect.value=selected;accountSelect.dataset.loaded='true';accountSelect.dispatchEvent(Object.assign(new Event('change',{bubbles:true}),{automatic:true}));
   accountField.hidden=result.accounts.length===1;
   accountStatus.textContent=(requested&&requested!==selected?`“${requested}” is unavailable for this cluster user; using ${selected||'the cluster default'}. `:'')+'Accounts available to your cluster user. '+(result.cached?'Checked within the last five minutes.':'Memberships just checked.');
   accountLoading.hidden=true;accountsReady=true;
  }catch(error){accountField.hidden=true;accountLoading.textContent=error.message+' You can keep editing; the saved account (or cluster default) will be used until memberships are checked.';accountRetry.hidden=false;}
  finally{accountSelect.disabled=false;updateStepStates();}
 }
 accountRetry.addEventListener('click',loadAccounts);
 loadAccounts();

 $('[name="limiter_mode"]').value='inline';$('[name="limiter_file"]').value='';
 if(!editing&&!initial.limiter){$('[name="limiter_mode"]').value='inline';$('[name="limiter"]').value=`slurmy:implementation/build/runsolver/runsolver --cpu-limit {{cpu_limit}} --wall-clock-limit {{wc_limit}} --rss-swap-limit {{mem_limit_mib}} --timestamp --add-eof --watcher-data {{watcher_log}} --var {{var_file}} --solver-data {{solver_log}} {{solver_command}}`;}
 // Workflow-level solver-problem pair resources: the same fields as each solver's section, used as the
 // starting values for new solvers and by each solver's "Reset to workflow" button.
 const RESOURCE_FIELDS=['wc_limit','omit_wc_limit','cpu_limit','omit_cpu_limit','mem_limit','omit_mem_limit','exclusive_node','exclusive_cpu','cores','threads_per_core'];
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
 function workflowResourceValues(){const values=Object.fromEntries(RESOURCE_FIELDS.map(name=>[name,workflowResources.querySelector(`[name="${name}"]`).value]));const cores=workflowResources.querySelector('[name="cores"]');values.cores=cores.value||cores.dataset.coreRequest||'1';values.cpu_auto=workflowResources.querySelector('[name="cpu_limit"]').dataset.cpuAuto==='true';return values;}
 function applyWorkflowResources(card){
  const values=workflowResourceValues();
  for(const name of RESOURCE_FIELDS){const field=card.querySelector(`[name="${name}"]`);if(!field)continue;if(name==='cores')setCoreRequest(field,values.cores);else field.value=values[name];}
  card.querySelector('[name="cpu_limit"]').dataset.cpuAuto=String(values.cpu_auto);
 }
 for(const values of initial.configurations||[]){const card=add('configuration-template','configurations');fill(card,{...values,solver_name:values.solver_name||values.command?.trim().split(/\s+/)[0]?.split('/').pop()||''});const resource=(initial.resources||[]).find(item=>item.role==='solver'&&item.root===values.solver_directory);if(resource)fill(card,{build_mode:resource.mode,build_source:resource.source,build_script:resource.script,build_policy:resource.build_policy||'always',build_parallel:resource.build_parallel!==false});setCardCollapsed(card,true);}
 const globs=initial.globs?.length?initial.globs:[];for(const [index,value] of globs.entries())fill(add('glob-template','globs'),value===null?null:{glob:value,problem_selection:initial.problem_selections?.[index]||'',problem_selection_mode:initial.problem_selection_modes?.[index],problem_selection_files:initial.problem_selection_files?.[index]});
 for(const value of Array.isArray(initial.axiom_globs)?initial.axiom_globs:document.body.dataset.host==='local'||!document.body.dataset.tptpRoot?[]:[`cluster:${document.body.dataset.tptpRoot.replace(/\/$/,'')}/${document.body.dataset.tptpVersion}/Axioms/**/*.ax`])fill(add('axiom-glob-template','axiom-globs'),{axiom_glob:value});
 let limiterLoaded=false;
 for(const values of initial.resources||[])if(values.role==='limiter'){if(!limiterLoaded){addResource('limiter',values);limiterLoaded=true;}}else if(initial.mode!=='interactive')addResource('solver',values);
 const copyDialog=$('#copy-configuration-dialog'),copyWorkflow=$('#copy-workflow'),copySolver=$('#copy-solver'),copyPreview=$('#copy-configuration-preview'),copyConfirm=$('#confirm-copy-configuration');
 let copyChoices=[],copyRequest=0;
 function copyError(message){text('#copy-configuration-error',message);$('#copy-configuration-error').hidden=!message;}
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
 // "Copy" on a solver: a new solver in this workflow with the same settings, right below it.
 function copyName(name){
  const taken=new Set([...document.querySelectorAll('#configurations [name="solver_name"]')].map(input=>input.value.trim().toLocaleLowerCase()));
  const base=`${name.trim()||'Solver'} copy`;let candidate=base,number=2;
  while(taken.has(candidate.toLocaleLowerCase()))candidate=`${base} ${number++}`;
  return candidate.slice(0,80);
 }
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
 const limiterDialog=$('#copy-limiter-dialog'),limiterWorkflow=$('#copy-limiter-workflow'),limiterPreview=$('#copy-limiter-preview'),limiterConfirm=$('#confirm-copy-limiter');
 let limiterChoice=null,limiterRequest=0;
 function limiterCopyError(message){text('#copy-limiter-error',message);$('#copy-limiter-error').hidden=!message;}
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
 if(!limiterLoaded)addResource('limiter',editing?null:{root:`slurmy:implementation/build/runsolver`,mode:'none',build_policy:'changed',script:`slurmy:implementation/build/runsolver/build.sh`,artifact:'runsolver',source:`slurmy:implementation/build/runsolver/source`});
 prefillExamples(form);
 const picker=$('#path-browser'),browserLocationKey='slurmy-last-browser-directory';let pickedInput=null,pickerDirectory='',pickedPathCallback=null,browseRequest=0,remoteBrowser=false,pendingDirectory=null;
 let localDirectory='';const remoteDirectories=new Map();
 try{localDirectory=localStorage.getItem(browserLocationKey)||'';}catch{}
 if(!localDirectory.startsWith('/'))localDirectory='';
 // Where Browse starts when a field is empty: the folder last used for that kind of field, or else for any.
 const fieldDirectoriesKey='slurmy-browser-directories';let fieldDirectories={};
 try{fieldDirectories=JSON.parse(localStorage.getItem(fieldDirectoriesKey))||{};}catch{}
 function fieldKind(input){return (input?.name||'limiter').replace(/^workflow_/,'');}
 function startDirectory(kind){const saved=fieldDirectories[kind];return typeof saved==='string'&&saved.startsWith('/')?saved:localDirectory;}
 function rememberDirectory(kind,directory){
  localDirectory=fieldDirectories[kind]=directory||'/';
  try{localStorage.setItem(browserLocationKey,localDirectory);localStorage.setItem(fieldDirectoriesKey,JSON.stringify(fieldDirectories));}catch{}
 }
 async function browse(directory,fallback=true){
  if(directory===pendingDirectory)return;pendingDirectory=directory;
  const request=++browseRequest;const remote=remoteBrowser,selectedHost=rootValue('host');
  $('#path-items').replaceChildren();$('#path-select-directory').disabled=true;$('#path-parent').disabled=true;text('#path-help',remote?'Loading cluster directories…':'Loading local directories…');
  $('#path-browser h2').textContent=remoteBrowser?`Choose ${rootValue('host')==='local'?'Local':'Cluster'} ${pickedInput?.name==='axiom_glob'?'Axioms':'Problems'} (${rootValue('host')})`:'Choose a Local Path';$('#path-select-directory').textContent=remoteBrowser?'Use this directory as a glob':'Choose this directory';
  try{if(!remote&&directory.startsWith('tptp://'))throw new Error('This browser shows local files. Choose Cluster to browse files on the cluster.');
   const data=await api(remote?'/api/browse-cluster':'/api/browse-path',{directory,host:selectedHost});if(request!==browseRequest)return;pickerDirectory=data.directory;if(remote)remoteDirectories.set(selectedHost+':'+pickedInput?.name,pickerDirectory);else rememberDirectory(fieldKind(pickedInput),pickerDirectory);$('#path-select-directory').disabled=false;$('#path-parent').disabled=false;$('#path-location').value=data.directory;const ancestors=$('#path-ancestors');ancestors.replaceChildren();let current=data.directory;while(true){const ancestor=current;ancestors.append(button(ancestor,()=>{closeAncestors();browse(ancestor);},'path-ancestor'));if(current==='/')break;current=current.replace(/\/[^/]+$/,'')||'/';}closeAncestors();const items=$('#path-items');items.replaceChildren();
   for(const item of data.items){const selectable=item.directory||['file','glob','build-script'].includes(pickedInput?.dataset.path);const row=button(`${item.directory?'📁':'📄'}  ${item.name}`,()=>{if(item.directory)browse(item.path);else if(selectable){if(pickedInput.dataset.path==='build-script'){const first=pickedInput.value.match(/^(?:'[^']*'|"[^"]*"|\S+)/)?.[0]||'';const rest=pickedInput.value.slice(first.length);pickedInput.value="'"+shortPath(item.path).replace(/'/g,"'\\''")+"'"+rest;pickedInput.refreshShell?.();}else if(pickedInput._sourceSelect)setSourceValue(pickedInput,(remoteBrowser?'cluster:':'')+item.path);else pickedInput.value=shortPath(item.path);picker.close();if(pickedPathCallback){const callback=pickedPathCallback;pickedPathCallback=null;callback(item.path);}else validatePath(pickedInput);}},'path-item');row.disabled=!selectable;items.append(row);}
   text('#path-help',data.truncated?'Showing the first 1,000 entries (folders and archives first). Type a more specific directory above.':pickedInput?.dataset.path==='file'?'Open folders or choose a file.':pickedInput?.dataset.path==='glob'?'Choose a file or open a folder to select a path pattern.':'Open folders, then choose the current directory.');$('#path-parent').dataset.path=data.parent;
  }catch(error){if(request!==browseRequest)return;if(fallback&&directory)browse('',false);else text('#path-help',error.message);}
  finally{if(request===browseRequest)pendingDirectory=null;}
 }
 function closeAncestors(){const menu=$('#path-ancestors');menu.hidden=true;$('#path-ancestors-toggle').setAttribute('aria-expanded','false');$('#path-location').setAttribute('aria-expanded','false');}
 // Local browsing uses the system's own file dialog (shown by the Slurmy server on this computer),
 // falling back to the built-in browser when none is available (WSL, no desktop, an error).
 let nativePickerUnavailable=false;
 async function addNameFile(row,control){
  const picker=row.querySelector('.problem-name-files'),status=row.querySelector('.problem-names-status'),text=row.querySelector('[name="problem_selection"]');
  const last=(row._nameFiles||[]).map(file=>file.path).filter(Boolean).pop();
  const result=await nativePick('file',last?last.replace(/\/[^/]*$/,''):startDirectory('problem_names'),'Choose a file of problem names',control,'problem_names');
  if(!result){picker.value='';picker.click();return;}  // No system dialog here: the browser's upload copies the names once.
  if(result.cancelled)return;
  const finish=beginWork('Reading file of problem names…');
  try{
   const file=await api('/api/name-file',{path:result.path});
   row._nameFiles=(row._nameFiles||[]).concat([{name:file.name,path:file.path,content:nameText(file.content)}]);
   text.value=nameFileContents(row._nameFiles);row._filesDraft=text.value;renderNameFiles(row);
   picker.setCustomValidity('');status.textContent=nameFilesStatus(row);
   text.dispatchEvent(new Event('input',{bubbles:true}));await validatePath(row.querySelector('[name="glob"]'));
  }catch(error){status.textContent=error.message;}
  finally{finish();}
 }
 async function nativePick(kind,start,title,control,field){
  if(nativePickerUnavailable)return null;
  if(control)control.disabled=true;
  try{const result=await api('/api/native-pick',{kind,start:fullPath(start),title});if(result.unavailable){nativePickerUnavailable=true;return null;}if(result.path)rememberDirectory(field,result.path.replace(/\/[^/]*$/,''));return result;}
  catch{nativePickerUnavailable=true;return null;}
  finally{if(control)control.disabled=false;}
 }
 function quotedFirstWord(value,path){const first=value.match(/^(?:'[^']*'|"[^"]*"|\S+)/)?.[0]||'';return "'"+path.replace(/'/g,"'\\''")+"'"+value.slice(first.length);}
 async function nativeBrowse(input,start,control){
  const kind={directory:'directory',file:'file','build-script':'file',glob:'any'}[input.dataset.path];if(!kind)return false;
  const label=(labelTextNode(input.closest('label'))?.textContent||'').trim();
  const result=await nativePick(kind,start,label?`Choose: ${label}`:'',control,fieldKind(input));
  if(!result)return false;
  if(result.cancelled)return true;
  const path=shortPath(result.path);
  if(input.dataset.path==='build-script')input.value=quotedFirstWord(input.value,path);
  else if(input.dataset.path==='glob')input.value=result.directory?path.replace(/\/$/,'')+(input.name==='axiom_glob'?'/**/*.ax':'/**/*.p'):path;
  else input.value=path;
  if(input._sourceSelect)setSourceValue(input,input.value);
  delete input.dataset.validated;input.dispatchEvent(new Event('input',{bubbles:true}));validatePath(input);
  return true;
 }
 function setupBrowsers(root){root.querySelectorAll('[data-path]').forEach(input=>{if(input.dataset.browserReady)return;input.dataset.browserReady='true';const choose=button(['glob','axiom_glob'].includes(input.name)?'Browse local…':'Browse…',async()=>{pickedInput=input;const current=fullPath(input.value.trim().replace(/^local:/,''));remoteBrowser=false;let start=input._sourceSelect?.value==='cluster'||current.startsWith('tptp://')?'':current;
   if(input.dataset.path==='glob'&&input._sourceSelect?.value!=='cluster'){
    if(/\.(?:p|tptp|zip|tar|tar\.gz|tgz|tar\.bz2|tbz2|tar\.xz|txz)$/i.test(current))start=current.replace(/\/[^/]*$/,'');
    const cuts=['*','?','['].map(mark=>current.indexOf(mark)).filter(index=>index>=0);
    const cut=cuts.length?Math.min(...cuts):current.length;
    if(cuts.length)start=current.slice(0,cut).replace(/\/$/,'');
   }
   if(input.dataset.path==='build-script'){const word=current.match(/^(?:'([^']*)'|"([^"]*)"|(\S+))/);start=fullPath(word?.slice(1).find(Boolean)||'').replace(/\/[^/]*$/,'');}
   if(input.dataset.path==='file')start=current.replace(/\/[^/]*$/,'');
   const initial=(current!==input.placeholder&&start.startsWith('/')?start:'')||startDirectory(fieldKind(input));
   if(await nativeBrowse(input,initial,choose))return;
   pickedInput=input;remoteBrowser=false;
   $('#path-select-directory').hidden=['file','build-script'].includes(input.dataset.path);picker.showModal();browse(initial);},'secondary path-browse');
   const row=el('div',undefined,'path-input-row');input.replaceWith(row);
   if(['glob','axiom_glob'].includes(input.name))input.setAttribute('aria-label',input.name==='glob'?'Problem path or glob':'Axiom path or glob');
   if(['glob','axiom_glob'].includes(input.name)&&rootValue('host')!=='local'){
    // The path's own prefix says where it is; the Browse buttons fill it in.
    input._sourceSelect={get value(){return /^(tptp:\/\/|cluster:)/.test(input.value.trim())?'cluster':'local';}};
   }
   row.append(input,choose);
   if(['glob','axiom_glob'].includes(input.name))row.append(button(rootValue('host')==='local'?'Browse local TPTP…':'Browse cluster…',()=>{
    pickedInput=input;remoteBrowser=true;
    $('#path-select-directory').hidden=false;picker.showModal();
    const value=input._sourceSelect&&input._sourceSelect.value!=='cluster'?'':clusterDisplay(input.value.trim());
    const prefix=value.split(/[?*\[]/,1)[0].replace(/\/$/,'');
    const start=/[?*\[]/.test(value)?value.split(/[?*\[]/,1)[0].replace(/\/[^/]*$/,''):/\.(p|tptp|ax)$/.test(prefix)?prefix.replace(/\/[^/]*$/,''):prefix;
    browse((start.startsWith('/')?start:'')||remoteDirectories.get(rootValue('host')+':'+input.name)||'');
   },'secondary path-browse'));

 });}
 setupBrowsers(form);
 picker.addEventListener('close',()=>{++browseRequest;pendingDirectory=null;pickedPathCallback=null;});
 picker.addEventListener('click',event=>{if(!event.target.closest('.path-combobox'))closeAncestors();});
 $('#path-parent').addEventListener('click',()=>browse($('#path-parent').dataset.path));$('#path-ancestors-toggle').addEventListener('click',()=>{const menu=$('#path-ancestors');menu.hidden=!menu.hidden;const expanded=String(!menu.hidden);$('#path-ancestors-toggle').setAttribute('aria-expanded',expanded);$('#path-location').setAttribute('aria-expanded',expanded);});$('#path-location').addEventListener('blur',event=>{if(picker.open&&event.target.value.trim()!==pickerDirectory){closeAncestors();browse(event.target.value.trim(),false);}});$('#path-location').addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();closeAncestors();browse(event.target.value,false);}else if(event.key==='Escape')closeAncestors();});
 $('#path-select-directory').addEventListener('click',()=>{if(!pickedInput)return;const kind=pickedInput.dataset.path;if(kind==='file')return;pickedInput.value=(pickerDirectory==='/'?'':pickerDirectory.replace(/\/$/,''))+(kind==='glob'?(pickedInput.name==='axiom_glob'?'/**/*.ax':'/**/*.p'):'');if(pickedInput._sourceSelect)setSourceValue(pickedInput,(remoteBrowser?'cluster:':'')+pickedInput.value);else pickedInput.value=shortPath(pickedInput.value);picker.close();validatePath(pickedInput);});
 $('#limiter-browse').addEventListener('click',async()=>{const invocation=$('[name="limiter"]');const current=invocation.value.trim()||invocation.placeholder;const first=current.match(/^(?:'[^']*'|"[^"]*"|\S+)/)?.[0]||'';remoteBrowser=false;const binary=fullPath(first.replace(/^['"]|['"]$/g,''));pickedInput={dataset:{path:'file'},value:binary};pickedPathCallback=path=>{const rest=current.slice(first.length).trimStart();const quoted="'"+shortPath(path).replace(/'/g,"'\\''")+"'";invocation.value=quoted+(rest?' '+rest:'');invocation.refreshShell?.();updateLimiterStatus();};const initial=(binary.startsWith('/')?binary.replace(/\/[^/]*$/,''):'')||startDirectory('limiter');const native=await nativePick('file',initial,'Choose the resource limiter executable',$('#limiter-browse'),'limiter');if(native){if(native.path){const callback=pickedPathCallback;pickedPathCallback=null;callback(native.path);}else pickedPathCallback=null;return;}$('#path-select-directory').hidden=true;picker.showModal();browse(initial);});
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
 form.addEventListener('input',event=>{if(event.target.name==='name'||event.target.name==='mode')updateHeading();});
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
 form.addEventListener('change',visibility);visibility();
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
 form.addEventListener('input',event=>{if(event.target.matches('[name="glob"],[name="axiom_glob"]'))updateProblemStatus();});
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
 form.addEventListener('input',event=>{if(event.target.matches('[name="limiter"],[name="root"]')||event.target.closest('#limiter-resources'))updateLimiterStatus();});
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
 form.addEventListener('input',event=>{if(event.target.name==='threads_per_core')checkThreads(event.target);else if(['host','partition'].includes(event.target.name))form.querySelectorAll('[name="threads_per_core"]').forEach(checkThreads);});
 form.addEventListener('change',event=>{if(['host','partition'].includes(event.target.name))form.querySelectorAll('[name="threads_per_core"]').forEach(checkThreads);});
 form.querySelectorAll('[name="threads_per_core"]').forEach(checkThreads);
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
 form.addEventListener('input',event=>{const card=event.target.closest('.configuration');if(card){if(event.target.name==='solver_name')configurationTitle(card);updateSolverStatus(card);}else if(event.target.closest('#workflow-resources'))updateWorkflowResources(workflowResources);});
 form.addEventListener('change',event=>{const card=event.target.closest('.configuration');if(card)updateSolverStatus(card);else if(event.target.closest('#workflow-resources'))updateWorkflowResources(workflowResources);});
 form.addEventListener('click',event=>{
  const reset=event.target.closest('[data-reset-resources]');if(!reset)return;
  const card=reset.closest('.configuration');applyWorkflowResources(card);
  checkThreads(card.querySelector('[name="threads_per_core"]'));updateSolverStatus(card);
 });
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
 form.addEventListener('input',event=>{if(event.target.name!=='environment')return;const card=event.target.closest('.configuration');event.target.setCustomValidity('');delete event.target.dataset.environmentValidated;clearTimeout(environmentTimers.get(card));environmentTimers.set(card,setTimeout(()=>validateEnvironment(card),300));});
 form.addEventListener('focusout',event=>{if(event.target.name==='environment')validateEnvironment(event.target.closest('.configuration'));});
 for(const card of document.querySelectorAll('.configuration'))queueMicrotask(()=>validateEnvironment(card));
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
 const postprocessorTimers=new WeakMap();
 form.addEventListener('input',event=>{if(event.target.name?.startsWith('workflow_postprocessor_'))document.querySelectorAll('.configuration').forEach(updateSolverStatus);});
 form.addEventListener('change',event=>{if(event.target.name?.startsWith('workflow_postprocessor_'))document.querySelectorAll('.configuration').forEach(updateSolverStatus);});
 function queuePostprocessor(event){if(!/^(workflow_)?postprocessor_/.test(event.target.name))return;const card=event.target.closest('.configuration,#workflow-postprocessing');if(!card)return;delete postField(card,'command').dataset.commandValidated;clearTimeout(postprocessorTimers.get(card));postprocessorTimers.set(card,setTimeout(()=>validatePostprocessor(card),350));}
 form.addEventListener('input',queuePostprocessor);form.addEventListener('change',queuePostprocessor);
 form.addEventListener('focusout',event=>{if(/^(workflow_)?postprocessor_(directory|command)$/.test(event.target.name))validatePostprocessor(event.target.closest('.configuration,#workflow-postprocessing'));});
 for(const card of document.querySelectorAll('.configuration,#workflow-postprocessing'))queueMicrotask(()=>validatePostprocessor(card));
 $('#workflow-postprocessing').querySelectorAll('textarea').forEach(shellEditor);
 for(const input of $('#workflow-postprocessing').querySelectorAll('[data-path]'))if(input.value.trim())validatePath(input);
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
 form.addEventListener('input',queueSolverCommand);form.addEventListener('change',queueSolverCommand);
 form.addEventListener('focusout',event=>{if(['command','solver_directory'].includes(event.target.name)){const card=event.target.closest('.configuration');if(card)validateSolverCommand(card);}});
 for(const card of document.querySelectorAll('.configuration'))queueMicrotask(()=>validateSolverCommand(card));
 async function validatePath(input){
  const status=$('.validation',input.closest('label'));if(!input.value.trim()){if(status)status.textContent='';const card=input.closest('.configuration');if(card)updateSolverStatus(card);return false;}
  const selection=()=>input.name==='glob'?input.closest('.glob-row').querySelector('[name="problem_selection"]')?.value||'':'';
  const originalSelection=selection();
  if(input._sourceSelect||/^(tptp:\/\/|cluster:|local:)/.test(input.value))setSourceValue(input,input.value.trim());
  else{const short=input.dataset.path==='build-script'?shortFirstWord(input.value):shortPath(input.value);if(short!==input.value){input.value=short;input.refreshShell?.();}}
  const original=input.value,originalSource=sourceValue(input);if(status){status.className='validation';status.textContent='Checking…';}
  const finish=beginWork(input.name==='glob'?'Checking problem path or archive…':input.name==='axiom_glob'?'Checking axiom path or archive…':'Checking local path…');
  try{const result=await api('/api/validate-path?'+params({host:rootValue('host')}),{kind:input.dataset.path,role:input.name==='axiom_glob'?'axiom':'problem',value:originalSource,selection:originalSelection});if(input.value!==original||sourceValue(input)!==originalSource||selection()!==originalSelection)return false;if(status){status.className='validation valid';const path=shortPath(clusterDisplay(result.path)),found=(input._sourceSelect&&!path.startsWith('slurmy:')?input._sourceSelect.value+':':'')+path;status.textContent=result.count?`${result.count} files matched · ${found}`:`Found · ${found}`;}input.dataset.validated=original;if(input.name==='glob')input.dataset.problemCount=String(result.count||1);const card=input.closest('.configuration');if(card)updateSolverStatus(card);if(input.name==='glob'||input.name==='axiom_glob')updateProblemStatus();if(input.closest('#limiter-resources'))updateLimiterStatus();updateStepStates();return true;}
  catch(error){if(input.value===original&&sourceValue(input)===originalSource&&selection()===originalSelection&&status){status.className='validation invalid';status.textContent=error.message;}delete input.dataset.validated;const card=input.closest('.configuration');if(card)updateSolverStatus(card);if(input.name==='glob'||input.name==='axiom_glob')updateProblemStatus();if(input.closest('#limiter-resources'))updateLimiterStatus();updateStepStates();return false;}
  finally{finish();}
 }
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
 function fields(card){return Object.fromEntries([...card.querySelectorAll('[name]')].map(n=>[n.name,n.type==='checkbox'?n.checked:n.value]));}
 function payload(){const names=['name','partition','account','reservation','batch_size','max_outstanding','pair_order','mode','jobpairs','configurations_file','building_mode','building_file','limiter_mode','limiter_file','limiter'];const data=Object.fromEntries(names.map(n=>[n,rootValue(n)]));data.host=rootValue('host');data.postprocessor=Object.fromEntries(['mode','directory','command','timeout'].map(key=>[key,postField($('#workflow-postprocessing'),key).value]));data.get_computer_info=form.querySelector('[name="get_computer_info"]').checked;const cards=solverCards();data.configurations=cards.map(card=>{const row=fields(card);for(const key of Object.keys(row))if(key.startsWith('build_'))delete row[key];row.cpus='auto';return row;});data.resources=[...document.querySelectorAll('.resource')].sort((a,b)=>Number(a.dataset.resourceOrder)-Number(b.dataset.resourceOrder)).filter(node=>data.mode!=='interactive'||node.dataset.resourceRole==='limiter').map(node=>({...fields(node),...(node._rootInput?{root:node._rootInput.value}:{}),role:node.dataset.resourceRole}));if(data.mode==='interactive'&&data.building_mode==='create'){const seen=new Map();for(const card of cards){const value=fields(card);const resource={role:'solver',root:value.solver_directory,mode:value.build_mode,source:value.build_source,script:value.build_script,build_policy:value.build_policy,build_parallel:value.build_parallel,artifact:value.build_mode==='script'?solverArtifact(value.command,value.solver_directory):''};const previous=seen.get(resource.root);if(previous){if(resource.mode!=='none'&&previous.mode!=='none'&&JSON.stringify(resource)!==JSON.stringify(previous))throw new Error(`Conflicting build settings for solver root ${resource.root}`);if(previous.mode==='none'&&resource.mode!=='none')Object.assign(previous,resource);}else{seen.set(resource.root,resource);data.resources.push(resource);}}}data.globs=[...document.querySelectorAll('[name="glob"]')].map(sourceValue);data.problem_selections=[...document.querySelectorAll('[name="problem_selection"]')].map(n=>n.value);data.problem_selection_files=[...document.querySelectorAll('#globs .glob-row')].map(row=>row._nameFiles||[]);data.problem_selection_modes=[...document.querySelectorAll('.problem-names-mode')].map(n=>n.value);data.pair_resources=workflowResourceValues();data.axiom_mode='custom';data.axiom_globs=[...document.querySelectorAll('[name="axiom_glob"]')].map(sourceValue);return data;}
 function solverArtifact(command,root){if(/^(?:\s*(?:[A-Za-z_][A-Za-z0-9_]*=\S*|exec)\s+)*\s*cluster:/.test(command))throw new Error('A cluster: executable already exists on the cluster; choose No build for this solver.');const executable=command.trim().match(/^(?:'([^']+)'|"([^"]+)"|(\S+))/)?.slice(1).find(Boolean)||'';if(!executable)throw new Error('Enter the solver command before configuring its build.');root=fullPath(root);const path=executable.startsWith(root+'/')?executable.slice(root.length+1):executable.replace(/^\.\//,'');if(path.startsWith('/')||path==='..'||path.startsWith('../')||path.includes('/../')||path.includes('{{'))throw new Error('For a remote build, start the solver command with an executable relative to the solver root.');return path;}
 const batchInput=form.querySelector('[name="batch_size"]');
 let batchRequest=0,batchTimer=null,lastBatchSuggestion=null;
 let acceptedBatchWarning=null,batchFitCheck=null;
 const batchDialog=$('#batch-explanation-dialog');let lastBatchPlan=null;
 $('#close-batch-explanation').addEventListener('click',()=>batchDialog.close());
 $('#explain-batch-suggestion').addEventListener('click',async()=>{batchDialog.showModal();if(!lastBatchPlan)await suggestBatchSize();if(lastBatchPlan)renderBatchExplanation(lastBatchPlan);else text('#batch-explanation-content','The calculation is unavailable. Complete the solver and problem settings, then try again.');});
 function renderBatchExplanation(data){
  if(rootValue('host')==='local'){text('#batch-explanation-content',`There are ${data.total_pairs} solver-problem pairs. Using half the local CPU capacity gives ${data.assumed_parallelism} parallel batches; dividing the pairs by that capacity and rounding up suggests ${data.batch_size} pairs per batch. Local batches queue automatically without a SLURM submission or WC time limit. CPU and memory budgets are configured under Connection on the Local Status page.`);return;}
  const content=$('#batch-explanation-content');content.replaceChildren();
  const flow=el('div',undefined,'batch-math-flow');content.append(flow);
  const amount=(number,singular,plural=singular+'s')=>`${number.toLocaleString()} ${number===1?singular:plural}`;
  function calculation(value){
   const code=el('code',undefined,'batch-calculation');let offset=0;
   for(const match of value.matchAll(/\b(?:floor|ceil|min|max)(?=\s*\()|\d[\d,]*(?:\.\d+)?|[÷×=+−<>()]/g)){
    if(match.index>offset)code.append(el('span',value.slice(offset,match.index),'math-unit'));
    code.append(el('span',match[0],/^(floor|ceil|min|max)$/.test(match[0])?'math-function':/^\d/.test(match[0])?'math-number':'math-operator'));
    offset=match.index+match[0].length;
   }
   if(offset<value.length)code.append(el('span',value.slice(offset),'math-unit'));
   return code;
  }
  function card(title,formula,explanation){const node=el('article',undefined,'batch-math-card');node.append(el('h3',title),calculation(formula),el('p',explanation));flow.append(node);return node;}
  function explain(node,formula,meaning){node.append(calculation(formula),el('p',meaning));}
  const pairs=amount(data.total_pairs,'solver-problem pair');
  const accountLimit=data.account_submit_limit===undefined?null:data.account_submit_limit;
  const accountSlots=accountLimit===null?'':`, ${amount(accountLimit,'account task slot')}`;
  // null: this job has no maximum (the setting is 0), or nothing limits its submitted tasks.
  const jobLimit=data.workflow_submit_limit,jobSlots=jobLimit===null?'':`, ${amount(jobLimit,'workflow task slot')}`,noLimit=data.submission_budget===null;
  card('1. Count the Work',data.problem_count===null?pairs:`${amount(data.configuration_count,'solver configuration')} × ${amount(data.problem_count,'distinct problem')} = ${pairs}`,data.problem_count===null?'Each explicit solver-problem pair is one row in the input file.':'Every solver is paired with every selected problem. Overlapping problem sources count only once.');
  const hardware=card('2. Find Parallel Capacity',amount(data.hardware_parallelism,'parallel batch','parallel batches')+' at full capacity',`${amount(data.node_count,'compute node')} in the selected partition. For each solver, calculate how many batches its cores and placement allow. Use the smallest capacity across solvers. This counts total capacity, not currently idle nodes.`);
  data.configuration_parallelism.forEach((count,index)=>{
   hardware.append(el('p',data.configuration_names[index],'batch-solver-name'));
   const groups=data.capacity_breakdown?.[index];
   const formula=groups?.map(group=>`${amount(group.nodes,'compute node')} × ${group.formula}`).join(' + ')||'Hardware capacity';
   hardware.append(calculation(`${formula} = ${amount(count,'parallel batch','parallel batches')}`));
  });
  const halfFormula=data.hardware_parallelism<2?`max(1 parallel batch, floor(${amount(data.hardware_parallelism,'parallel batch','parallel batches')} ÷ 2))`:`floor(${amount(data.hardware_parallelism,'parallel batch','parallel batches')} ÷ 2)`;
  const conservative=card('3. Assume Half the Capacity Is Available',`${halfFormula} = ${amount(data.assumed_hardware_parallelism,'assumed parallel batch','assumed parallel batches')}`,'Divide the hardware capacity by 2 to leave room for other cluster users. floor rounds DOWN to a whole batch; always allow at least one. This is a conservative assumption, not a measurement of current availability.');
  if(noLimit)conservative.append(el('p','This job has no maximum number of submitted SLURM tasks, and no account limit was reported, so only the hardware capacity counts.'));
  else explain(conservative,`min(${amount(data.assumed_hardware_parallelism,'assumed parallel batch','assumed parallel batches')}${jobSlots}${accountSlots}) = ${amount(data.assumed_parallelism,'parallel batch','parallel batches')}`,`A batch uses one SLURM task. min chooses the smallest allowance: the assumed hardware capacity${jobLimit===null?' and the reported account limit. This job has no maximum of its own.':', your workflow submission limit, and any reported account limit.'}`);
  const quotient=data.total_pairs/data.assumed_parallelism;
  const fraction=quotient.toLocaleString(undefined,{maximumSignificantDigits:4});
  explain(conservative,`ceil(${pairs} ÷ ${amount(data.assumed_parallelism,'parallel batch','parallel batches')}) = ${amount(data.balance_batch_size,'pair','pairs')}/batch`,`Dividing the pairs among the assumed parallel batches gives ${fraction} pairs per batch. ceil rounds UP so the batch size is a whole number: ${amount(data.balance_batch_size,'solver-problem pair')} per batch.${data.total_pairs<data.assumed_parallelism?' There are fewer pairs than parallel slots, so some slots are unused; no empty batches are created.':''}`);
  const fit=card('4. Fit the Submission Window',data.fit_batch_size?`At least ${amount(data.fit_batch_size,'solver-problem pair')} per batch`:'No batch size fits immediately','Any reported account limit includes your running and pending SLURM tasks in that account, including tasks outside Slurmy.');
  if(accountLimit===null){fit.append(el('p',`No account submission cap was reported for ${data.account||'the selected account'}. ${jobLimit===null?'This job has no maximum either, so all its batches can be submitted at once':'The workflow submission window applies'}; SLURM still enforces any account or QOS policy.`));}
  else if(data.account_active_tasks!==null){
   explain(fit,`max(0 task slots, ${amount(accountLimit,'account task slot')} − ${amount(data.account_active_tasks,'submitted task')}) = ${amount(data.account_free_slots,'free task slot')}`,'Subtract tasks already submitted by your cluster user. Do not count a negative number of free slots.');
  }else fit.append(el('p',`Current account usage is unknown; this estimate assumes ${accountLimit} free task slots.`));
  if(accountLimit!==null&&jobLimit!==null)explain(fit,`min(${amount(data.account_free_slots,'free account task slot')}, ${amount(jobLimit,'workflow task slot')}) = ${amount(data.submission_budget,'usable task slot')}`,'This is how many batches can be submitted together under both limits. Availability can change.');
  fit.append(el('p',`${amount(data.minimum_batches,'separate group')} must be kept separate because their SLURM allocation settings differ. Round each group’s batch count UP, then add the counts. ${noLimit?'Any batch size fits, because nothing limits the number of submitted tasks.':'Find the smallest batch size whose total fits the usable task slots.'}`));
  function groupCount(node,size,total){
   const counts=data.group_pair_counts||[data.total_pairs];
   const terms=counts.slice(0,6).map(count=>`ceil(${amount(count,'pair')} ÷ ${amount(size,'pair','pairs')}/batch)`);
   if(counts.length>6)terms.push('…');
   explain(node,`${terms.join(' + ')} = ${amount(total,'SLURM batch','SLURM batches')}`,counts.length>6?`The sum includes all ${amount(counts.length,'group')}; only the first six terms are shown.`:'Each rounded-up term is the number of batches for one group.');
  }
  if(data.fit_batch_size){
   const counts=data.group_pair_counts||[data.total_pairs];
   groupCount(fit,data.fit_batch_size,counts.reduce((sum,count)=>sum+Math.ceil(count/data.fit_batch_size),0));
  }
  if(data.wall_limit_seconds){
   const time=card('5. Respect the SLURM WC Time Limit',`${amount(data.wall_limit_seconds,'second')}/batch = ${data.wall_limit_label||'reported SLURM limit'}/batch`,'Use the largest WC (wall-clock) limit of any pair as a conservative bound. Include the same startup and per-pair overhead as the submission planner.');
   if(data.wall_time_unknown)time.append(el('p','A zero WC limit is unbounded, so no finite batch size can be guaranteed to finish within the reported SLURM time limit. The capacity/window estimate is retained; SLURM may stop an unfinished batch at its allocation limit.'));
   else{
    (data.configuration_wall_seconds||[]).forEach((wall,index)=>explain(time,`${data.configuration_names[index]}: ${amount(wall,'second')}/pair WC + ${amount(data.pair_overhead_seconds,'second')}/pair overhead + ${amount(data.configuration_postprocessor_seconds[index],'second')}/pair postprocessing = ${amount(wall+data.pair_overhead_seconds+data.configuration_postprocessor_seconds[index],'second')}/pair`,'Active postprocessing reserves timeout + 5 seconds; disabled postprocessing reserves zero.'));
    explain(time,`floor((${amount(data.wall_limit_seconds,'second')}/batch − ${amount(data.batch_startup_seconds,'second')}/batch startup) ÷ ${amount(data.max_pair_budget_seconds,'second')}/pair combined budget) = ${amount(data.wall_time_capacity,'pair')}/batch`,'Postprocessing reserves timeout + 5 seconds per active pair; None adds zero. The capacity uses the largest combined pair budget. Faster pairs may finish sooner.');
    if(!data.wall_single_pair_fits)time.append(el('p','Even one pair can exceed this budget. A batch size of 1 is suggested, but finishing before the SLURM limit cannot be guaranteed.'));
   }
  }
  const chosen=data.wall_time_capacity!=null?`min(${amount(data.unconstrained_batch_size,'pair','pairs')}/batch, ${amount(Math.max(1,data.wall_time_capacity),'pair','pairs')}/batch) = ${amount(data.batch_size,'pair','pairs')}/batch`:
   data.fit_batch_size?`max(${amount(data.balance_batch_size,'pair','pairs')}/batch, ${amount(data.fit_batch_size,'pair','pairs')}/batch) = ${amount(data.batch_size,'pair','pairs')}/batch`:`Use ${amount(data.batch_size,'pair')} per batch as the half-capacity estimate`;
  const final=card(data.wall_limit_seconds?'6. Choose the Batch Size':'5. Use the Larger Size',chosen,'Start with the larger capacity/window estimate, then cap it by the WC time budget when a finite bound is available. If the time cap requires more batches than the submission window, later batches must wait locally.');
  if(data.linked_pairs>1)final.append(el('p',`Solvers that use each other’s results and have the same core settings run in the same batch, up to ${amount(data.linked_pairs,'pair','pairs')} for each problem, and are never split. So the size is rounded to a multiple of ${data.linked_pairs}, and never less.`));
  if(!(data.linked_pairs>1))groupCount(final,data.batch_size,data.suggested_batches);
  final.append(el('p',noLimit?'All batches can be submitted at once.':data.suggested_fits?`${amount(data.suggested_batches,'batch','batches')} fit the ${amount(data.submission_budget,'usable task slot')}.`:'Some batches must wait. Keep the local server running until all batches are accepted.'));
  final.append(el('p','Each batch runs its pairs sequentially; different batches can run in parallel.'));
  const picture=el('div',undefined,'batch-window-picture');picture.setAttribute('aria-label',`${data.suggested_batches} suggested batches; ${noLimit?'no limit on':data.submission_budget} available submission slots`);
  const shown=Math.min(data.suggested_batches,100);for(let i=0;i<shown;i++){const fits=noLimit||i<data.submission_budget,square=el('span',String(i+1),fits?'batch-slot fits':'batch-slot waits');square.title=`Batch ${i+1}: ${fits?'fits the current submission window':'must wait for a free submission slot'}`;picture.append(square);}content.append(picture,el('p','Each numbered box is one SLURM batch.'+(data.suggested_batches>100?' Only the first 100 are shown.':'')+' Account usage can change after this calculation.','muted'));
 }
 function updateBatchTimeWarning(){
  const warning=$('#batch-time-warning'),data=lastBatchPlan,size=Number(batchInput.value);
  if(!data||!data.wall_limit_seconds||!Number.isInteger(size)||size<1){warning.hidden=true;return;}
  const budget=data.wall_time_unknown?604800:data.batch_startup_seconds+Math.max(size,data.linked_pairs||1)*data.max_pair_budget_seconds;
  warning.hidden=budget<=data.wall_limit_seconds;
  warning.textContent=warning.hidden?'':`This batch size may need more than the ${data.wall_limit_label||'reported'} SLURM limit for ${data.account||'the selected account'}. Slurmy will cap the requested time at that limit. SLURM may stop unfinished work; completed solver-problem pairs are kept and the rest can be resumed.`;
 }
 // submission_budget is null when neither the job nor the account limits submitted tasks.
 function fitsSubmissionWindow(plan){return plan.submission_budget===null||plan.estimated_batches<=plan.submission_budget;}
 async function suggestBatchSize(){
  const request=++batchRequest, status=$('#batch-suggestion'), use=$('#use-batch-suggestion');
  status.className='validation';status.textContent='Checking partition nodes and counting solver-problem pairs…';use.hidden=true;
  try{
   const data=await api('/api/suggest-batch-size',payload());
   if(request!==batchRequest)return;
   lastBatchSuggestion=data.batch_size;lastBatchPlan=data;renderBatchExplanation(data);updateBatchTimeWarning();
   status.className='validation valid';
   status.textContent=`Suggested: ${data.batch_size} ${data.batch_size===1?'pair':'pairs'} per batch · ${data.suggested_batches} ${data.suggested_batches===1?'batch':'batches'}. ${Number(batchInput.value)>0?`Your batch size creates ${data.estimated_batches} batches. ${fitsSubmissionWindow(data)?'Fits the current submission window.':'Some batches will need to wait.'}`:(data.suggested_fits?'Fits the current submission window.':'Some batches will need to wait.')} ${data.account_submit_limit===null?`No submission cap was reported for ${data.account||'the selected account'}; ${data.workflow_submit_limit===null?'this job has no maximum either.':`your ${data.workflow_submit_limit}-task setting applies.`}`:`Account submission cap: ${data.account_submit_limit??50} tasks.`}${data.wall_time_policy?.policy_verified===false?' Account/QOS policy could not be fully verified; the reported limits are used conservatively.':''}`;
   use.hidden=Number(batchInput.value)===data.batch_size;
   updateStepStates();
  }catch(error){if(request!==batchRequest)return;lastBatchSuggestion=null;lastBatchPlan=null;updateBatchTimeWarning();status.className='validation invalid';status.textContent=`Could not suggest a batch size: ${error.message} You can enter a size manually.`;}
 }
 batchInput.addEventListener('input',()=>{++batchRequest;clearTimeout(batchTimer);if(Number(batchInput.value)>0)batchTimer=setTimeout(suggestBatchSize,400);updateBatchTimeWarning();$('#use-batch-suggestion').hidden=lastBatchSuggestion===null||Number(batchInput.value)===lastBatchSuggestion;});
 $('#use-batch-suggestion').addEventListener('click',()=>{if(lastBatchSuggestion!==null){batchInput.value=lastBatchSuggestion;$('#use-batch-suggestion').hidden=true;updateBatchTimeWarning();updateStepStates();}});
 form.addEventListener('input',event=>{
  if(event.target===batchInput)return;
  ++batchRequest;lastBatchSuggestion=null;lastBatchPlan=null;updateBatchTimeWarning();clearTimeout(batchTimer);
  if(step===3)batchTimer=setTimeout(suggestBatchSize,400);
 });
 form.addEventListener('change',event=>{if(event.target!==batchInput&&step===3){++batchRequest;clearTimeout(batchTimer);batchTimer=setTimeout(suggestBatchSize,400);}});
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
 // The order solvers are listed in is remembered for all workflows. It is not part of the
 // workflow, so changing it is not an unsaved change.
 {const sort=$('#solver-sort'),orders=['added','name','dependency-name','dependency-added'];
  try{const saved=localStorage.getItem('slurmy-solver-sort');if(orders.includes(saved))solverOrder=saved;}catch{}
  updateSortOptions();sortSolvers();
  // Only the display: the solvers are saved in the order added, so sorting is not a change to save.
  sort.addEventListener('input',event=>event.stopPropagation());
  sort.addEventListener('change',event=>{event.stopPropagation();solverOrder=sort.value;try{localStorage.setItem('slurmy-solver-sort',solverOrder);}catch{}sortSolvers();});}
 // Leaving the editor with unsaved changes asks first. What the workflow looked like is noted just
 // before the first click or key, when everything has been filled in.
 let unchanged=null;
 function workflowState(){
  try{const data=payload();if(!accountSelect.dataset.chosen)delete data.account;return JSON.stringify(data);}
  catch{return [...form.querySelectorAll('input,select,textarea')].map(input=>input.name+'='+(input.type==='checkbox'?input.checked:input.value)).join('\n');}
 }
 const noteState=()=>{if(unchanged===null)unchanged=workflowState();};
 for(const type of ['pointerdown','keydown','dragenter'])document.addEventListener(type,noteState,true);
 accountSelect.addEventListener('change',event=>{if(!event.automatic)accountSelect.dataset.chosen='true';});
 const unsaved=()=>!leaving&&unchanged!==null&&workflowState()!==unchanged;
 // A job runs the saved workflow, so it can be dispatched only without unsaved changes.
 updateDispatch=()=>{
  const ready=editing&&!saving&&!unsaved();
  for(const id of ['submit','submit-menu-toggle','prepare','submit-only']){const control=$('#'+id);if(control&&!control.dataset.busy){control.disabled=!ready;control.title=ready?'':'Save the workflow first';}}
  const summary=$('.slurm-summary'),shown=name=>rootValue(name).trim()||'None';
  if(summary)summary.textContent=`Partition: ${shown('partition')}. Max tasks: ${rootValue('max_outstanding').trim()==='0'?'No maximum':shown('max_outstanding')}. Account: ${shown('account')}. Reservation: ${shown('reservation')}.`;
  const job=$('#new-job-name');if(!editing&&job&&!job.dataset.edited){job.value=rootValue('name');window.fitJobName?.();}
 };
 updateDispatch();document.addEventListener('click',()=>setTimeout(updateDispatch));
 async function mayLeave(){
  const choice=await SlurmyDialog.choose({title:'Leave Without Saving?',message:'Your changes to this workflow have not been saved.',cancelLabel:'Keep editing',choices:[{value:'leave',label:'Leave without saving',danger:true}]});
  if(choice==='leave')leaving=true;
  return leaving;
 }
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
