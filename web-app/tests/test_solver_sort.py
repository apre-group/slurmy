"""Solvers can be listed alphabetically, but are always saved in the order added."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
from pathlib import Path
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which('node'), 'Node is optional')
class SolverSortTests(unittest.TestCase):
    def test_alphabetical_order_ignores_case_and_keeps_the_order_added(self):
        source = (Path(__file__).parents[1] / 'slurmy_web/static/builder.js').read_text()
        functions = source[source.index(' let solversAdded=0;'):source.index(' function add(template,target){')]
        program = '''const assert=require('assert');
const sort={value:'added'};
const list={cards:[],moves:0,querySelectorAll(){return this.cards;},append(...cards){this.moves++;this.cards=cards;}};
const document={querySelectorAll:()=>list.cards},$=id=>id==='#solver-sort'?sort:list;
''' + functions + '''
const card=name=>{const item={name,_added:solversAdded++,querySelector:()=>({value:item.name})};list.cards.push(item);return item;};
const shown=()=>list.cards.map(item=>item.name),saved=()=>solverCards().map(item=>item.name);
for(const name of ['vampire','E---3.10','','LEO-II','E---3.5'])card(name);
sortSolvers();assert.equal(list.moves,0);
sort.value='name';sortSolvers();
assert.deepEqual(shown(),['E---3.5','E---3.10','LEO-II','vampire','']);
assert.deepEqual(saved(),['vampire','E---3.10','','LEO-II','E---3.5']);
sortSolvers();assert.equal(list.moves,1);
// A copy of a solver is added right after the original, whatever is shown.
const source=list.cards.find(item=>item.name==='E---3.10');solverAddedAfter(source,card('A copy'));sortSolvers();
assert.equal(shown()[0],'A copy');assert.deepEqual(saved(),['vampire','E---3.10','A copy','','LEO-II','E---3.5']);
card('last');sort.value='added';sortSolvers();
assert.deepEqual(shown(),['vampire','E---3.10','A copy','','LEO-II','E---3.5','last']);
'''
        result = subprocess.run(['node', '-e', program], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('const cards=solverCards();data.configurations=', source)


if __name__ == '__main__':
    unittest.main()
