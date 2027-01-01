"""The workflow editor's Save button, and its question before unsaved changes are left."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import _editor
from pathlib import Path
import re
import shutil
import subprocess
import unittest

STATIC = Path(__file__).parents[1] / 'slurmy_web'


@unittest.skipUnless(shutil.which('node'), 'Node is needed for the editor checks')
class EditorSaveTests(unittest.TestCase):
    def setUp(self):
        self.source = _editor.source()

    def node(self, script):
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_continue_and_save_follow_the_steps_and_there_is_no_save_step(self):
        page = (STATIC / 'templates/new.html').read_text()
        steps, buttons = page.index('id="steps"'), page.index('class="step-actions"')
        self.assertLess(steps, buttons)
        self.assertLess(page.index('id="builder-next"'), page.index('id="builder-save"'))
        self.assertLess(page.index('id="builder-save"'), page.index('id="builder"'))
        self.assertNotIn('data-step-tab="4"', page)
        self.assertNotIn('data-step="4"', page)

    def test_the_job_panel_is_above_the_tabs_of_the_workflow_page_and_the_editor(self):
        for name, tabs in (('experiment.html', 'class="steps"'), ('new.html', 'id="steps"')):
            page = (STATIC / 'templates' / name).read_text()
            self.assertLess(page.index('{{ dispatch_controls('), page.index(tabs), name)
            self.assertLess(page.index(tabs), page.index('class="step-actions"'), name)

    def test_the_header_is_complete_before_scripts_run(self):
        # Icons added by a script would widen the buttons after the page is first shown.
        for name in ('_dispatch.html', 'experiment.html', 'new.html'):
            page = (STATIC / 'templates' / name).read_text()
            for control in re.findall(r'<(?:a|button)[^>]*(?:id="(?:submit|submit-menu-toggle|builder-next|builder-save)"|data-step-tab)[^>]*', page):
                self.assertIn('data-action-icon=', control)
        base = (STATIC / 'templates/base.html').read_text()
        self.assertNotIn("') }}\" defer></script>", base)

    def test_save_is_enabled_only_when_every_step_is_complete(self):
        start = self.source.index(' function updateSave(){')
        function = self.source[start:self.source.index('\n }\n', start) + 4]
        self.node(r'''
const assert=require('assert');let saving=false;const save={};const $=()=>save;
const tabs=['2 · Solvers','3 · Problems'].map(textContent=>({textContent,dataset:{state:'valid'}}));
const document={querySelectorAll:()=>tabs};
''' + function + r'''
updateSave();assert.equal(save.disabled,false);
tabs[1].dataset.state='invalid';updateSave();assert.equal(save.disabled,true);assert.match(save.title,/3 · Problems/);assert.doesNotMatch(save.title,/Solvers/);
tabs[1].dataset.state='valid';saving=true;updateSave();assert.equal(save.disabled,true);
''')

    def test_leaving_asks_only_with_unsaved_changes(self):
        start = self.source.index(' let unchanged=null;')
        guard = self.source[start:self.source.index('function startSteps()', start)]
        begin = self.source.index('function startUnsaved()')
        guard += self.source[begin:self.source.index('\n}\n', begin) + 3] + 'startUnsaved();'
        self.node(r'''
const assert=require('assert');let leaving=false,value='a',answer=null,asked=0;
const listeners={},location={href:'here'};
const document={addEventListener:(type,fn)=>(listeners[type]??=[]).push(fn)},window={addEventListener:(type,fn)=>listeners[type]=[fn]};
let updateDispatch,saving=false;const editing=true,rootValue=()=>'';const accountSelect={dataset:{},addEventListener(){}},form={querySelectorAll:()=>[]},dispatch={dataset:{}},$=id=>id==='#submit'?dispatch:null;
const payload=()=>({value,account:String(asked)});
const SlurmyDialog={choose:async()=>{asked++;return answer;}};
''' + guard + r'''
async function click(target='',href='/jobs'){
 let prevented=false;const link={href,target,getAttribute:()=>href,hasAttribute:()=>false};
 const event={target:{closest:()=>link},button:0,preventDefault(){prevented=true;}};
 for(const fn of listeners.click)await fn(event);return prevented;
}
const unload=()=>{let prevented=false;listeners.beforeunload[0]({preventDefault(){prevented=true;}});return prevented;};
(async()=>{
 assert.equal(dispatch.disabled,false);listeners.pointerdown[0]();
 assert.equal(await click(),false);assert.equal(unload(),false);
 value='b';assert.equal(unload(),true);
 updateDispatch();assert.equal(dispatch.disabled,true);assert.match(dispatch.title,/Save/);
 assert.equal(await click('_blank'),false);assert.equal(await click('','#top'),false);assert.equal(asked,0);
 assert.equal(await click(),true);assert.equal(asked,1);assert.equal(location.href,'here');
 value='a';assert.equal(await click(),false);updateDispatch();assert.equal(dispatch.disabled,false);
 value='b';answer='leave';await click();assert.equal(location.href,'/jobs');assert.equal(unload(),false);
})().catch(error=>{console.error(error);process.exitCode=1;});
''')


if __name__ == '__main__':
    unittest.main()
