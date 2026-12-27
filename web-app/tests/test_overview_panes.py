"""Overview panes: a job's Results Overview on the Jobs page, in the job page's order."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
from pathlib import Path
import re
import shutil
import subprocess
import unittest
from unittest.mock import patch

import slurmy_web as web
from slurmy_web.app import outcome_breakdown, summary
from slurmy_web.monitor import JobSnapshot, ResultRecord, TaskDefinition

STATIC = Path(__file__).parents[1] / 'slurmy_web/static'


class OverviewPaneTests(unittest.TestCase):
    def test_job_overview_has_the_counts_and_order_of_the_job_page(self):
        job = JobSnapshot('example', '/jobs/example', 0, metadata={'task_count': 7})
        statuses = ['GaveUp', 'Unsatisfiable', 'Theorem', 'Theorem', 'CounterSatisfiable']
        job.tasks = {i: TaskDefinition(i, solver='E', problem=f'/p{i}.p') for i in range(7)}
        job.results = {i: ResultRecord(i, True, 'ok', szs_status=status) for i, status in enumerate(statuses)}
        job.results[5] = ResultRecord(5, True, 'time-limit')
        listed = summary(job)
        order = [(listed['outcomes'][i]['label'], listed['outcomes'][i]['count']) for i in listed['outcome_order']]
        self.assertEqual(order, [(item['label'], item['count']) for item in outcome_breakdown(job)])
        self.assertEqual(order[0], ('Theorem', 2)); self.assertEqual(order[-1], ('Not finished', 1))

    def test_the_pages_load_the_panes(self):
        with patch.object(web.workflows, 'migrate_user_runs'):
            client = web.create_app().test_client()
        example = web.workflows.REPO / 'workflows/example-workflows/example-vampire'
        for path in ('/?host=local', '/workflows?host=local', '/jobs/example?host=local', f'/workflow?host=local&directory={example}'):
            self.assertIn('workflow-summary.js', client.get(path).get_data(as_text=True))

    @unittest.skipUnless(shutil.which('node'), 'Node is optional')
    def test_choosing_a_status_in_the_pane_never_touches_the_job_page_selection(self):
        source = (STATIC / 'app.js').read_text()
        function = source[source.index('function renderOutcomes(outcomes,overview){'):source.index('\nfunction ', source.index('function renderOutcomes(outcomes,overview){') + 10)]
        program = '''const assert=require('assert');
const make=(tag,text)=>({tag,text,children:[],style:{},events:{},classList:{toggle(){}},append(...n){this.children.push(...n);},replaceChildren(...n){this.children=n;},setAttribute(){},addEventListener(k,f){this.events[k]=f;}});
const el=make,window={SlurmyPie:{setSegments(){}}},outcomeColors={},otherOutcomeColors=['#111'],opened=[];
const $=()=>{throw Error('the pane must not draw on the page');},successOutcome=i=>i.label==='Theorem',orderOutcomeStatuses=i=>i;
const outcomeName=i=>i.label,outcomeSource=s=>s,outcomeSelected=()=>false,chooseOutcome=()=>{throw Error('selected on the page');},updateOutcomeFilter=chooseOutcome;
const summaryTable=(items,total,open)=>{assert.equal(typeof open,'function');return make('div');};
''' + function + '''
const chart=make('div'),breakdown=make('div');
renderOutcomes([{label:'Theorem',source:'solver',count:3},{label:'GaveUp',source:'solver',count:1}],{chart,breakdown,open:s=>opened.push(...s)});
const rows=[];(function walk(n){if(n.events?.click)rows.push(n);(n.children||[]).forEach(walk);})(breakdown);
assert.equal(rows.length,2);rows[1].events.click();assert.equal(opened[0].label,'GaveUp');assert.equal(window.outcomeCubeData,undefined);
'''
        result = subprocess.run(['node', '-e', program], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
