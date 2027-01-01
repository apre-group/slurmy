"""The pairs on a problem's page: sorted, in pages, and with links that open any pair of the job."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
from pathlib import Path
import subprocess
import time
import unittest
from unittest.mock import Mock, patch

from slurmy_web import app as web, job_pages
from slurmy_web.monitor import ClusterSnapshot, JobSnapshot, ResultRecord, TaskDefinition

STATIC = Path(__file__).parent.parent / 'slurmy_web/static'


class ProblemPairsTests(unittest.TestCase):
    def setUp(self):
        job = JobSnapshot('example', '/jobs/example', time.time(), metadata={'task_count': 2000, 'batch_size': 100})
        for index in range(2000):
            job.tasks[index] = TaskDefinition(index, solver=f'Solver {index // 10}', problem=f'/problems/name-{index % 10}.p')
            if index % 3 == 0:
                job.results[index] = ResultRecord(index, True, 'ok', cpu_seconds=index / 10, wall_seconds=2000 - index, max_memory_kib=index + 1, szs_status='Theorem')
        snapshot = ClusterSnapshot('cluster', '/jobs', '', time.time(), [job])
        cache = Mock(); cache.get.return_value = snapshot; cache.peek.return_value = snapshot; cache.status.return_value = dict(stale=False)
        with patch.object(job_pages, 'SnapshotCache', return_value=cache):
            app = web.create_app()
        app.config['COLLECTOR'] = lambda *_: Mock(fetch_problem_text=Mock(return_value=('cnf(a,axiom,p).', False)))
        self.client = app.test_client()

    def test_sorting_and_pages(self):
        def ids(**query):
            data = self.client.get('/api/jobs/example/problems/1', query_string=dict(host='cluster', **query)).json
            self.assertEqual(data['matched'], 200)
            return [task['id'] for task in data['tasks']]
        self.assertEqual(ids(sort='id', per_page=3, page=1), [31, 41, 51])
        self.assertEqual(ids(sort='cpu', direction='desc', per_page=2), [1971, 1941])
        self.assertEqual(ids(per_page=2), [1971, 1941])  # By wall-clock time; pairs without results are last.
        self.assertEqual(self.client.get('/api/jobs/example/problems/1?host=cluster&sort=problem').status_code, 400)

    def test_links_from_a_problem_open_any_pair_of_the_job(self):
        self.assertEqual(self.client.get('/api/jobs/example/tasks/1971?host=cluster').json['id'], 1971)
        source = (STATIC / 'app.js').read_text()
        function = source[source.index('async function openLinkedPair('):source.index('async function fetchJob(')]
        script = r'''
const assert=require('node:assert/strict'),opened=[],asked=[];let location={href:'http://x/jobs/j?host=h&call=1971'};
const history={replaceState(a,b,url){location={href:url.href};}},params=()=>'host=h',notice=message=>opened.push(message);
const openOutput=task=>opened.push('output '+task.id),openDiagnostic=task=>opened.push('log '+task.id);
const api=async url=>{asked.push(url);if(url.includes('/404?'))throw Error('gone');return {id:url.match(/tasks\/(\d+)/)[1]};};
''' + function + r'''
(async()=>{await openLinkedPair('j');assert.equal(location.href,'http://x/jobs/j?host=h');await openLinkedPair('j');
location={href:'http://x/jobs/j?diagnostic=5'};await openLinkedPair('j');location={href:'http://x/jobs/j?call=404'};await openLinkedPair('j');
assert.deepEqual(opened,['output 1971','log 5','gone']);assert.equal(asked[0],'/api/jobs/j/tasks/1971?host=h');})().catch(error=>{console.error(error);process.exit(1);});
'''
        subprocess.run(['node', '-e', script], check=True, capture_output=True, text=True)


if __name__ == '__main__':
    unittest.main()
