"""The job page lists the git commits recorded when the job was prepared."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
from pathlib import Path
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which('node'), 'Node is optional')
class GitVersionsPanelTests(unittest.TestCase):
    def test_rows_and_hidden_without_records(self):
        source = (Path(__file__).parents[1] / 'slurmy_web/static/app.js').read_text()
        function = source[source.index('let shownGitVersions=null;'):source.index('\nasync function fetchJobs(')]
        program = '''const assert=require('assert');
const make=text=>({text:text||'',children:[],append(...n){this.children.push(...n);},replaceChildren(...n){this.children=n;},get all(){return this.text+this.children.map(c=>c.all??c).join('|');}});
const slurmyPath=value=>value,el=(tag,text)=>make(text),panel=make(),body=make(),$=id=>id==='#job-git-versions'?panel:body;
''' + function + '''
showGitVersions(undefined);assert.equal(panel.hidden,true);
showGitVersions([{kind:'solver',name:'LEO-II',commit:'0123456789abcdef',tag:'v1',branch:'main',changes:true,repository:'https://example.org/x.git'},
 {kind:'problems',name:'',files:1200,commit:'fedcba9876543210',tag:'',branch:'main',changes:null,folder:'/p'}]);
assert.equal(panel.hidden,false);assert.equal(body.children.length,2);
assert(body.children[0].all.startsWith('LEO-II|0123456789ab|v1|Yes|https://example.org/x.git'),body.children[0].all);
assert(body.children[1].all.includes('files)|fedcba987654|main|Unknown|/p'),body.children[1].all);
'''
        result = subprocess.run(['node', '-e', program], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
