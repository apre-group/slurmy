// The problems: names typed or read from files, and how cluster paths are shown.
import {shortPath} from './editor-base.js';
import {validatePath} from './editor-checks.js';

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

export {clusterDisplay, initializeProblemNames, labelTextNode, nameFileContents, nameFilesStatus, nameText,
  renderNameFiles, setSourceValue, sourceValue};
