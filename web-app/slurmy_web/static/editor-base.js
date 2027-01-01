// What every part of the workflow editor uses: the form, the workflow as it was opened, and slurmy:… paths.

 const form=$('#builder');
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
 }
 const initial=shortPaths(JSON.parse($('#builder-initial').textContent||'{}'));
 const context=$('#builder-context');
 const editing=context?.dataset.editing==='true';
 if(!editing&&!initial.mode)initial.mode='interactive';
 const sections=[...form.querySelectorAll('[data-step]')];

export {SZS_FOLDER, SZS_INVOCATION, context, editing, form, fullPath, initial, knownHardware, sections,
  shortFirstWord, shortPath, shortPaths, threadSupport};
