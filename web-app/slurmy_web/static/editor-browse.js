// Choosing files and folders, on this computer and on the cluster.
import {form, fullPath, shortPath} from './editor-base.js';
import {validatePath} from './editor-checks.js';
import {clusterDisplay, labelTextNode, nameFileContents, nameFilesStatus, nameText, renderNameFiles, setSourceValue} from './editor-problem-names.js';
import {beginWork} from './editor-progress.js';
import {rootValue, updateLimiterStatus} from './editor-status.js';

 const picker=$('#path-browser'),browserLocationKey='slurmy-last-browser-directory';let pickedInput=null,pickerDirectory='',pickedPathCallback=null,browseRequest=0,remoteBrowser=false,pendingDirectory=null;
 let localDirectory='';const remoteDirectories=new Map();
 // Where Browse starts when a field is empty: the folder last used for that kind of field, or else for any.
 const fieldDirectoriesKey='slurmy-browser-directories';let fieldDirectories={};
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
  $('#path-browser h2').textContent=remoteBrowser?`Choose ${rootValue('host')==='local'?'Local':'Cluster'} ${pickedInput?.name==='axiom_glob'?'Axioms':'Problems'} (${document.body.dataset.hostName||rootValue('host')})`:'Choose a Local Path';$('#path-select-directory').textContent=remoteBrowser?'Use this directory as a glob':'Choose this directory';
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

function startBrowsing(){
 try{localDirectory=localStorage.getItem(browserLocationKey)||'';}catch{}
 if(!localDirectory.startsWith('/'))localDirectory='';
 try{fieldDirectories=JSON.parse(localStorage.getItem(fieldDirectoriesKey))||{};}catch{}
 setupBrowsers(form);
 picker.addEventListener('close',()=>{++browseRequest;pendingDirectory=null;pickedPathCallback=null;});
 picker.addEventListener('click',event=>{if(!event.target.closest('.path-combobox'))closeAncestors();});
 $('#path-parent').addEventListener('click',()=>browse($('#path-parent').dataset.path));$('#path-ancestors-toggle').addEventListener('click',()=>{const menu=$('#path-ancestors');menu.hidden=!menu.hidden;const expanded=String(!menu.hidden);$('#path-ancestors-toggle').setAttribute('aria-expanded',expanded);$('#path-location').setAttribute('aria-expanded',expanded);});$('#path-location').addEventListener('blur',event=>{if(picker.open&&event.target.value.trim()!==pickerDirectory){closeAncestors();browse(event.target.value.trim(),false);}});$('#path-location').addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();closeAncestors();browse(event.target.value,false);}else if(event.key==='Escape')closeAncestors();});
 $('#path-select-directory').addEventListener('click',()=>{if(!pickedInput)return;const kind=pickedInput.dataset.path;if(kind==='file')return;pickedInput.value=(pickerDirectory==='/'?'':pickerDirectory.replace(/\/$/,''))+(kind==='glob'?(pickedInput.name==='axiom_glob'?'/**/*.ax':'/**/*.p'):'');if(pickedInput._sourceSelect)setSourceValue(pickedInput,(remoteBrowser?'cluster:':'')+pickedInput.value);else pickedInput.value=shortPath(pickedInput.value);picker.close();validatePath(pickedInput);});
 $('#limiter-browse').addEventListener('click',async()=>{const invocation=$('[name="limiter"]');const current=invocation.value.trim()||invocation.placeholder;const first=current.match(/^(?:'[^']*'|"[^"]*"|\S+)/)?.[0]||'';remoteBrowser=false;const binary=fullPath(first.replace(/^['"]|['"]$/g,''));pickedInput={dataset:{path:'file'},value:binary};pickedPathCallback=path=>{const rest=current.slice(first.length).trimStart();const quoted="'"+shortPath(path).replace(/'/g,"'\\''")+"'";invocation.value=quoted+(rest?' '+rest:'');invocation.refreshShell?.();updateLimiterStatus();};const initial=(binary.startsWith('/')?binary.replace(/\/[^/]*$/,''):'')||startDirectory('limiter');const native=await nativePick('file',initial,'Choose the resource limiter executable',$('#limiter-browse'),'limiter');if(native){if(native.path){const callback=pickedPathCallback;pickedPathCallback=null;callback(native.path);}else pickedPathCallback=null;return;}$('#path-select-directory').hidden=true;picker.showModal();browse(initial);});
}

export {addNameFile, setupBrowsers, startBrowsing};
