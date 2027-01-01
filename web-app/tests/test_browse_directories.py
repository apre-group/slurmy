"""Browse starts in the folder last used for the same kind of field, also with the system's own dialog."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import _editor
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which('node'), 'Node is optional')
class BrowseDirectoryTests(unittest.TestCase):
    def test_native_dialog_choices_are_remembered_per_kind_of_field(self):
        source = _editor.part('editor-browse')
        memory = source[source.index(" let localDirectory='';"):source.index(' async function browse(')]
        memory += source[source.index(' try{localDirectory='):source.index(' setupBrowsers(form);')]  # as the page opens
        pick = source[source.index(' async function nativePick('):source.index(' function quotedFirstWord(')]
        program = '''const assert=require('assert');
const saved={'slurmy-last-browser-directory':'/packages/Old'},browserLocationKey='slurmy-last-browser-directory';
const localStorage={getItem:k=>saved[k]??null,setItem:(k,v)=>{saved[k]=v;}};
const fullPath=x=>x.replace('slurmy:','/s/'),shortPath=x=>x;let nativePickerUnavailable=false,reply;const api=async()=>reply;
''' + memory + pick + '''
(async()=>{
assert.equal(startDirectory('solver_directory'),'/packages/Old');
reply={path:'/packages/CSE/bin'};await nativePick('directory','','',null,'solver_directory');
reply={path:'/tptp/Problems'};await nativePick('any','','',null,'glob');
reply={cancelled:true};await nativePick('directory','','',null,'solver_directory');
assert.equal(startDirectory('solver_directory'),'/packages/CSE');
assert.equal(startDirectory('glob'),'/tptp');
assert.equal(startDirectory('axiom_glob'),'/tptp'); // Not used yet: the last folder of any field.
assert.equal(JSON.parse(saved['slurmy-browser-directories']).solver_directory,'/packages/CSE');
assert.equal(fieldKind({name:'workflow_postprocessor_directory'}),'postprocessor_directory');
})().catch(error=>{console.error(error);process.exit(1);});'''
        result = subprocess.run(['node', '-e', program], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
