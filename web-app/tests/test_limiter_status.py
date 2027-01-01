"""The limiter's step is checked again whichever of its paths is answered last."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import _editor
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which('node'), 'Node is optional')
class LimiterStatusTests(unittest.TestCase):
    def test_the_root_folder_in_the_invocation_section_counts(self):
        source = _editor.part('editor-checks')
        function = source[source.index(' async function validatePath('):source.index('function startChecks()')]
        program = '''const assert=require('assert');let updates=0,fail=false;
const $=()=>({}),updateLimiterStatus=()=>{updates++;},updateStepStates=()=>{},updateSolverStatus=()=>{},updateProblemStatus=()=>{},beginWork=()=>()=>{};
const sourceValue=input=>input.value,setSourceValue=()=>{},shortPath=x=>x,shortFirstWord=x=>x,clusterDisplay=x=>x,params=()=>'',rootValue=()=>'local';
const api=async()=>{if(fail)throw Error('not found');return {path:'/limiter'};};
''' + function + '''
const input=section=>({name:'root',value:'/limiter',dataset:{path:'directory'},closest:selector=>selector.split(',').includes(section)||selector==='label'?{}:null});
(async()=>{
 for(const section of ['#limiter-invocation-section','#limiter-resources'])for(fail of [false,true]){updates=0;await validatePath(input(section));assert.equal(updates,1,section);}
 fail=false;updates=0;await validatePath(input('#configurations'));assert.equal(updates,0);
})().catch(error=>{console.error(error);process.exit(1);});'''
        result = subprocess.run(['node', '-e', program], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
