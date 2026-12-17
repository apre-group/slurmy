"""Async app dialogs validate input, serialize requests, and cancel safely."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
from pathlib import Path
import subprocess
import unittest


class DialogTests(unittest.TestCase):
    def test_dialog_lifecycle(self):
        script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
function node(){return {hidden:false,value:'',checked:false,children:[],listeners:{},attrs:{},style:{},isConnected:true,
 classList:{toggle(){}},focus(){this.focused=true;},select(){this.selected=true;},setAttribute(k,v){this.attrs[k]=v;},removeAttribute(k){delete this.attrs[k];},
 addEventListener(type,fn,options){(this.listeners[type]||=[]).push({fn,once:options?.once});},
 removeEventListener(type,fn){this.listeners[type]=(this.listeners[type]||[]).filter(x=>x.fn!==fn);},
 emit(type,event={}){for(const record of [...this.listeners[type]||[]]){if(record.once)this.removeEventListener(type,record.fn);record.fn(event);}},
 append(child){this.children.push(child);},replaceChildren(){this.children=[];},querySelector(){return this.children[0];},
 getBoundingClientRect(){return {left:10,right:400,top:10,bottom:300};}};}
const nodes={};const get=key=>nodes[key]||=node();
const dialog=get('dialog');dialog.querySelector=get;dialog.showModal=()=>dialog.open=true;dialog.close=()=>{dialog.open=false;dialog.emit('close');};
const previous=node();const context={window:{},document:{querySelector:()=>dialog,createElement:node,activeElement:previous}};
vm.createContext(context);vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),context);
const api=context.window.SlurmyDialog,flush=()=>new Promise(setImmediate);
const submit=()=>get('form').emit('submit',{preventDefault(){},submitter:{value:'accept'}});
(async()=>{
 const answer=api.text({title:'Rename',input:{label:'Name',value:'',validate:value=>value.includes(' ')?'No spaces.':''}});
 await flush();assert.equal(dialog.open,true);assert.equal(get('#app-dialog-input').selected,true);
 submit();assert.equal(dialog.open,true);assert.equal(get('#app-dialog-error').textContent,'Enter a name.');
 get('#app-dialog-input').value='has spaces';submit();assert.equal(get('#app-dialog-error').textContent,'No spaces.');
 get('#app-dialog-input').value=' valid ';submit();assert.equal(await answer,'valid');assert.equal(previous.focused,true);
 const cancelling=api.choose({title:'Delete?',choices:[{value:'delete',label:'Delete'}]});
 await flush();dialog.emit('cancel',{preventDefault(){}});
 assert.equal(await cancelling,null);
 const first=api.choose({title:'First',choices:[{value:'accept',label:'OK'}]});
 const second=api.choose({title:'Second',choices:[{value:'accept',label:'OK'}]});
 await flush();assert.equal(get('#app-dialog-title').textContent,'First');submit();assert.equal(await first,'accept');
 await flush();assert.equal(get('#app-dialog-title').textContent,'Second');submit();assert.equal(await second,'accept');
 const backdrop=api.choose({title:'Outside',choices:[{value:'accept',label:'OK'}]});await flush();
 dialog.emit('click',{target:dialog,clientX:0,clientY:0});assert.equal(await backdrop,null);
})().catch(error=>{console.error(error);process.exitCode=1;});
'''
        path = Path(__file__).parent.parent/'slurmy_web/static/dialog.js'
        subprocess.run(['node','-e',script,str(path)],check=True,capture_output=True,text=True)

    def test_workflow_deletion_always_asks_and_cancel_does_nothing(self):
        script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync(process.argv[1],'utf8');
let stored=JSON.stringify({mode:'permanent',expires:Date.now()+300000}),choice=null,questions=0,offered=null;const calls=[];
const context={localStorage:{getItem:()=>stored,setItem:(key,value)=>stored=value,removeItem:()=>stored=null},
 SlurmyDialog:{choose:async options=>{questions++;offered=options.choices.map(item=>item.value);return choice;}},api:async(url,data)=>calls.push(data),params:()=>'',location:{},notice:()=>{}};
vm.createContext(context);vm.runInContext(source.slice(source.indexOf('async function deleteWorkflow('),source.indexOf("$('#delete-workflow')")),context);
const control={disabled:false,focus(){}};
(async()=>{
 // A choice remembered by an older version is discarded; cancelling deletes nothing.
 await context.deleteWorkflow('/workflow','workflow',control);
 assert.equal(questions,1);assert.equal(calls.length,0);assert.equal(stored,null);assert.equal(control.disabled,false);
 assert.equal(JSON.stringify(offered),'["archive","permanent"]');
 choice='archive';await context.deleteWorkflow('/workflow','workflow',control);assert.equal(calls.at(-1).permanent,false);
 choice='permanent';await context.deleteWorkflow('/workflow','workflow',control);assert.equal(calls.at(-1).permanent,true);
 // Every deletion asks again.
 await context.deleteWorkflow('/other','other',control);assert.equal(questions,4);
})().catch(error=>{console.error(error);process.exitCode=1;});
'''
        path = Path(__file__).parent.parent/'slurmy_web/static/app.js'
        subprocess.run(['node','-e',script,str(path)],check=True,capture_output=True,text=True)

    def test_job_deletion_always_asks_and_offers_the_archive(self):
        script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync(process.argv[1],'utf8');
let choice=null;const offered=[],calls=[];
const context={jobs:[{id:'j1',name:'run'}],jobData:null,operationHidden:false,sessionStorage:{removeItem(){}},
 SlurmyDialog:{choose:async options=>{offered.push(options.choices.map(item=>item.value).join(','));return choice;}},
 api:async(url,data)=>{calls.push(url);return url.includes('delete-options')?{synced:false}:{};},params:()=>'',location:{},notice:()=>{},
 watchOperation(){},savePendingJobs(){},pendingJobs:()=>[],renderJobs(){},setTimeout,window:{dispatchEvent(){}},CustomEvent:class{}};
vm.createContext(context);vm.runInContext(source.slice(source.indexOf('async function deleteJob('),source.indexOf('async function renameJob(')),context);
const control={disabled:false,textContent:'Delete'};
(async()=>{
 await context.deleteJob('j1',control);
 assert.equal(offered.at(-1),'archive,keep');assert.equal(calls.filter(url=>!url.includes('delete-options')).length,0);
 choice='archive';await context.deleteJob('j1',control);assert.ok(calls.at(-1).includes('/archive'));
 // From the archive itself: no archive option.
 choice=null;await context.deleteJob('j1',control,false,false,'run');assert.equal(offered.at(-1),'keep');
 assert.equal(offered.length,3);
})().catch(error=>{console.error(error);process.exitCode=1;});
'''
        path = Path(__file__).parent.parent/'slurmy_web/static/app.js'
        subprocess.run(['node','-e',script,str(path)],check=True,capture_output=True,text=True)

    def test_no_native_popup_calls_in_app_code(self):
        import re
        root=Path(__file__).parent.parent/'slurmy_web/static'
        for path in root.glob('*.js'):
            self.assertIsNone(re.search(r'\b(?:alert|confirm|prompt)\s*\(',path.read_text()),path.name)
