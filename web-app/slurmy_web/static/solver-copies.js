'use strict';
// A solver written once for several others, e.g. ./check {{stdout(*)}}: see copies() in implementation/solver_inputs.py,
// which makes the copies when the workflow is saved. This gives the same answers while it is edited; both are tested
// with implementation/tests/solver_copies.json.
window.SlurmyCopies=(()=>{
 const RESULT_OF=/\{\{\s*(stdout|stderr|data)\((.*?)\)\s*\}\}/g;
 const fieldOf=(kind,text)=>kind==='data'?text.match(/,[^,]*$/)?.[0]||'':'';
 // The solvers' names in a command, each once: {{stdout(NAME)}} etc.
 function references(command){
  return [...new Set([...String(command||'').matchAll(RESULT_OF)].map(([,kind,text])=>text.slice(0,text.length-fieldOf(kind,text).length).trim()))];
 }
 // COMMAND with each solver's name replaced by change(name).
 function replaceNames(command,change){
  return command.replace(RESULT_OF,(whole,kind,text)=>{const field=fieldOf(kind,text),name=text.slice(0,text.length-field.length).trim(),after=change(name);return after===name?whole:`{{${kind}(${after}${field.replace(/^,\s*/,',').trimEnd()})}}`;});
 }
 // For * and [A,B], alone or after V-: the solver V (or '') and the names (null for *). null for one solver's name.
 function many(name){
  const match=name.match(/^(?:([^]+)-)?(?:\*|\[([^]*)\])$/);if(!match)return null;
  if(match[2]===undefined)return {before:match[1]||'',names:null};
  const names=match[2].split(',').map(part=>part.trim());
  if(names.some(part=>!part))throw new Error(`${name} needs the names of solvers, separated by commas, for example [E,Vampire].`);
  return {before:match[1]||'',names:[...new Set(names)]};
 }
 const isMany=name=>/^(?:[^]+-)?(?:\*|\[[^]*\])$/.test(name);
 const asCopies=(user,name)=>`The command of ${user} refers to ${name}, which has a copy for each of several solvers. Use ${name}-* or ${name}-[...] for them.`;
 // rows: {name, command}. label(i): how the names of its copies start; make(i): its copies, by the solver each is for.
 function plan(rows){
  const names=rows.map(row=>row.name.trim()),wanted=rows.map(row=>references(row.command));
  const repeated=wanted.map(items=>items.some(isMany)),labels=new Map(),made=new Map();
  const groups=index=>wanted[index].filter(isMany).map(many);
  const plain=()=>names.filter((name,index)=>name&&!wanted[index].length);
  function label(index,waiting=[]){
   if(waiting.includes(index))throw new Error("These solvers wait for each other's results in a circle: "+waiting.map(other=>names[other]).join(', ')+'.');
   if(!labels.has(index)){
    const before=groups(index).find(group=>group.before)?.before||'';
    labels.set(index,names[index]+(before?'-'+label(source(before,index,waiting),[...waiting,index]):''));
   }
   return labels.get(index);
  }
  function source(start,user,waiting=[]){
   let found=names.findIndex((name,index)=>repeated[index]&&name===start);
   if(found<0)found=names.findIndex((name,index)=>repeated[index]&&index!==user&&!waiting.includes(index)&&label(index,[...waiting,user])===start);
   if(found<0)throw new Error(`The command of ${names[user]} refers to the copies of ${start}, but `+(names.includes(start)?`${start} is not used for several solvers.`:`this workflow does not have the solver ${start}.`));
   return found;
  }
  function make(index){
   if(made.has(index))return made.get(index);
   for(const name of names)if(/[*[\],]/.test(name))throw new Error(`The solver name ${name} cannot contain *, [, ] or a comma, because the workflow uses them to choose solvers.`);
   const name=names[index],start=label(index),found=groups(index),lists=found.filter(group=>group.names).map(group=>group.names);
   if(lists.some(list=>list.length!==lists[0].length||list.some(other=>!lists[0].includes(other))))throw new Error(`The command of ${name} has different lists of solvers; they must be the same.`);
   const earlier=new Map();for(const {before} of found)if(before&&!earlier.has(before))earlier.set(before,make(source(before,index)));
   const all=[...earlier.values()],chosen=lists[0]||(all.length?[...all[0].keys()]:plain()).filter(other=>all.every(group=>group.has(other)));
   if(!chosen.length)throw new Error(`The command of ${name} is for other solvers, but there are none.`);
   for(const other of chosen){
    const at=names.indexOf(other);
    if(at<0)throw new Error(`The command of ${name} refers to the solver ${other}, which this workflow does not have.`);
    if(repeated[at])throw new Error(asCopies(name,other));
    for(const [before,group] of earlier)if(!group.has(other))throw new Error(`The command of ${name} refers to the copy of ${before} for ${other}, but ${before} is not used for ${other}.`);
   }
   const copies=new Map();
   for(const other of chosen){
    const copy={name:`${start}-${other}`,row:index,of:other,command:replaceNames(rows[index].command,text=>{const group=isMany(text)&&many(text);return group?(group.before?label(source(group.before,index))+'-':'')+other:text;})};
    if([...copy.name].length>80)throw new Error(`The name ${copy.name} has more than 80 characters. Use shorter solver names.`);
    copies.set(other,copy);
   }
   made.set(index,copies);return copies;
  }
  return {names,wanted,repeated,groups,label,source,make};
 }
 // All solvers with their copies, as they are saved. Throws an Error that explains what is wrong.
 function expand(rows){
  const state=plan(rows);
  state.wanted.forEach((items,index)=>items.forEach(name=>{if(!isMany(name)&&state.repeated[state.names.indexOf(name)])throw new Error(asCopies(state.names[index],name));}));
  const result=rows.flatMap((row,index)=>state.repeated[index]?[...state.make(index).values()]:[{name:row.name.trim(),row:index,of:'',command:row.command}]),seen=new Set();
  if(!state.repeated.some(Boolean))return result;
  for(const {name} of result){const key=name.toLowerCase();if(name&&seen.has(key))throw new Error(`Two solvers would be called ${name}. Rename one of the solvers.`);seen.add(key);}
  return result;
 }
 // The commands after the solver at INDEX was renamed from BEFORE.
 function renamed(rows,index,before){
  const old=rows.map((row,at)=>at===index?{...row,name:before}:row),state=plan(old),after=rows[index].name.trim();
  let copiesBefore=null;try{copiesBefore=expand(old);}catch{}
  const start=(text,user)=>{ // V- or W-V-, as the names of the copies start
   let at;try{at=state.source(text,user);}catch{return text===before?after:text;}
   const own=at===index?after:state.names[at];if(text===state.names[at])return own;
   const next=state.groups(at).find(group=>group.before)?.before;return own+(next?'-'+start(next,at):'');
  };
  let commands=rows.map((row,user)=>replaceNames(row.command,text=>{
   if(!isMany(text))return text===before?after:text;
   const group=text.match(/^(?:([^]+)-)?(\*|\[([^]*)\])$/),many=group[2]==='*'?'*':'['+group[3].split(',').map(part=>part.trim()).map(part=>part===before?after:part).join(',')+']';
   return (group[1]?start(group[1],user)+'-':'')+many;
  }));
  // Copies that are named one by one, such as V-A.
  if(copiesBefore){
   let copiesAfter=null;try{copiesAfter=expand(rows.map((row,at)=>({...row,command:commands[at]})));}catch{}
   if(copiesAfter?.length===copiesBefore.length){const names=new Map(copiesBefore.map((copy,at)=>[copy.name,copiesAfter[at].name]));names.delete(before);commands=commands.map(command=>replaceNames(command,text=>names.get(text)??text));}
  }
  return commands;
 }
 return {references,isMany,asCopies,plan,expand,renamed};
})();
