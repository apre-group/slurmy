"""Solvers that use each other's results, in the editor and when saving."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import json
from pathlib import Path
import shutil
import subprocess
import unittest

from slurmy_web import workflows
import solver_inputs

STATIC = Path(__file__).parents[1] / 'slurmy_web/static'
CASES = Path(__file__).parents[2] / 'implementation/tests/solver_copies.json'


class LinkedSolverTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node is needed for the editor checks')
    def test_the_editor_and_saving_make_the_same_copies(self):
        script = r"""
const fs=require('fs'),assert=require('assert');global.window={};eval(fs.readFileSync(process.argv[1],'utf8'));const C=window.SlurmyCopies;
for(const item of JSON.parse(fs.readFileSync(process.argv[2]))){
 const rows=Object.entries(item.solvers).map(([name,command])=>({name,command}));let result=null,message='';
 try{result=C.expand(rows);}catch(error){message=error.message;}
 if(item.error)assert(message.includes(item.error),item.about+': '+message);
 else assert.deepEqual(result?.map(copy=>[copy.name,copy.command]),Object.entries(item.copies),item.about+': '+message);
}
const solvers={E:'./e',V:'./v {{problem}}',GDV:'./g {{stdout([E,V])}} {{data([E, V],status)}}',LP:'./l {{stdout(GDV-*)}} {{stdout(E)}}',T:'./t {{stdout(LP-GDV-[E])}} {{stdout(LP-*)}}',S:'./s {{stdout(GDV-E)}} {{stdout(LP-GDV-V)}}'};
const rename=(from,to)=>C.renamed(Object.entries(solvers).map(([name,command])=>({name:name===from?to:name,command})),Object.keys(solvers).indexOf(from),from).slice(2);
assert.deepEqual(rename('E','E---3.5'),['./g {{stdout([E---3.5,V])}} {{data([E---3.5,V],status)}}','./l {{stdout(GDV-*)}} {{stdout(E---3.5)}}','./t {{stdout(LP-GDV-[E---3.5])}} {{stdout(LP-*)}}','./s {{stdout(GDV-E---3.5)}} {{stdout(LP-GDV-V)}}']);
assert.deepEqual(rename('GDV','G2').slice(1),['./l {{stdout(G2-*)}} {{stdout(E)}}','./t {{stdout(LP-G2-[E])}} {{stdout(LP-*)}}','./s {{stdout(G2-E)}} {{stdout(LP-G2-V)}}']);
"""
        result = subprocess.run(['node', '-e', script, str(STATIC / 'solver-copies.js'), str(CASES)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_the_editor_has_the_copies_before_a_saved_workflow_is_filled_in(self):
        page = (STATIC.parent / 'templates/new.html').read_text()
        self.assertLess(page.index("filename='solver-copies.js'"), page.index("filename='builder.js'"))

    def test_what_opening_a_saved_workflow_needs_is_a_function(self):
        # A constant that is defined further down would stop the editor while it fills in the solvers.
        source = (STATIC / 'builder.js').read_text()
        for name in ('solverRows', 'savedSolvers', 'usedSolvers', 'showLinks'):
            self.assertIn(f' function {name}(', source)

    @unittest.skipUnless(shutil.which('node'), 'Node is needed for the page checks')
    def test_the_saved_page_has_the_same_short_headings(self):
        uses = {'P-E': ['E'], 'Q-E': ['E'], 'P-V': ['V'], 'L-P-E': ['P-E', 'E'], 'Show': ['E'], 'X-V': []}
        page = (STATIC.parent / 'templates/export/pairs.html').read_text()
        function = page[page.index('function headings('):page.index('const orderSelect')]
        for names in (['E', 'P-E', 'V', 'P-V'], ['E', 'P-E', 'L-P-E', 'Q-E', 'V'], ['E', 'V', 'P-E', 'P-V'], ['P-E', 'E'], ['E', 'Show', 'P-E'], ['V', 'X-V'], ['P-E', 'L-P-E']):
            shown = json.loads(subprocess.run(['node', '-e', function + f'console.log(JSON.stringify(headings({json.dumps(names)},{json.dumps(uses)})))'], capture_output=True, text=True, check=True).stdout)
            self.assertEqual(shown, solver_inputs.headings(names, uses))

    def test_groups_and_mistakes(self):
        solver = lambda name, command, **extra: dict(solver_name=name, command=command, **extra)
        self.assertEqual(workflows.linked_solvers([solver('B', './b {{stdout(A)}}'), solver('C', './c'), solver('A', './a')]), ([[2, 0]], {0: 0, 2: 0}))
        with self.assertRaisesRegex(ValueError, 'does not have'):
            workflows.linked_solvers([solver('B', './b {{stdout(A)}}')])
        # With other core settings it has later batches of its own.
        self.assertEqual(workflows.linked_solvers([solver('B', './b {{stdout(A)}}', cores=2), solver('A', './a')]), ([], {0: 1, 1: 0}))


if __name__ == '__main__':
    unittest.main()
