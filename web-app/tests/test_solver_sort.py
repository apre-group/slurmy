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
        functions = source[source.index(' let solversAdded=0;'):source.index(' // Sorted again after a change to the solvers')]
        program = '''const assert=require('assert');
const sort={value:'added'};
const list={cards:[],moves:0,querySelectorAll(){return this.cards;},append(...cards){this.moves++;this.cards=cards;}};let lastEdited=null;
const document={querySelectorAll:()=>list.cards},$=id=>id==='#solver-sort'?sort:list;
''' + functions + '''
const usedSolvers=item=>new Set(item.uses||[]);
const card=(name,...uses)=>{const item={name,uses,_added:solversAdded++,contains:()=>false,querySelector:()=>({value:item.name})};list.cards.push(item);return item;};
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
// By dependency: a solver comes after those whose results it uses, also through another one.
list.cards=[];for(const [name,...uses] of [['Checker','Vampire','E'],['Report','Checker','Missing'],['Zebra'],['Vampire'],['E'],['Alpha']])card(name,...uses);
sort.value='dependency-added';sortSolvers();assert.deepEqual(shown(),['Zebra','Vampire','E','Checker','Report','Alpha']);
sort.value='dependency-name';sortSolvers();assert.deepEqual(shown(),['Alpha','E','Vampire','Checker','Report','Zebra']);
assert.deepEqual(saved(),['Checker','Report','Zebra','Vampire','E','Alpha']);
list.cards=[];card('A','B');card('B','A');card('C');sortSolvers();assert.deepEqual(shown().sort(),['A','B','C']); // A circle: nothing is lost.
'''
        result = subprocess.run(['node', '-e', program], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        # Every change to the solvers sorts them again, except in the middle of typing a name.
        self.assertIn("updateSortOptions();if(!SORTED_BY.has(document.activeElement?.name))sortSoon();", source)
        self.assertIn('const cards=solverCards();data.configurations=', source)


if __name__ == '__main__':
    unittest.main()
