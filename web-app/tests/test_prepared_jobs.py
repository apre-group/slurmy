"""Jobs that were only prepared are listed as PREPARED, and Start submits them."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from slurmy_web import app as web, prepared_jobs, workflows
from slurmy_web.monitor import ClusterSnapshot


class PreparedJobTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve(); self.workflow = self.root / 'mine'; self.state = self.root / 'state'
        (self.workflow / 'submit.sh.files').mkdir(parents=True); (self.workflow / 'Makefile').touch(); (self.workflow / 'solvers.csv').write_text('solver_name\n')
        self.problem = self.root / 'P1.p'; self.problem.write_text('cnf(a,axiom,p).')
        self.prepare()
        snapshot = ClusterSnapshot('cluster', '/home/me', '', time.time(), [])
        cache = Mock(); cache.get.return_value = snapshot; cache.peek.return_value = snapshot; cache.status.return_value = dict(stale=False, updated=time.time())
        for target, value in (('STATE', self.state), ('SnapshotCache', Mock(return_value=cache)), ('threading.Thread', Mock()), ('workflows.migrate_user_runs', Mock()), ('workflows.USER_RUNS', self.root)):
            patcher = patch.object(web if '.' not in target else getattr(web, target.split('.')[0]), target.split('.')[-1], value); patcher.start(); self.addCleanup(patcher.stop)
        self.client = web.create_app().test_client()
        self.client.get('/jobs?host=cluster')
        with self.client.session_transaction() as session: session['csrf'] = 'x'

    def prepare(self):
        files = self.workflow / 'submit.sh.files'
        files.mkdir(exist_ok=True)
        (files / 'metadata.json').write_text(json.dumps(dict(task_count=3, batch_count=2, batch_size=2, workflow_directory='/elsewhere', planned_batch_tasks=[[2, 0], [1]])))
        (files / 'manifest.jsonl').write_text(''.join(json.dumps(dict(task_id=i, solver=solver, problem=str(self.problem), remote_command='./run')) + '\n' for i, solver in enumerate(['E', 'V', 'C'])))
        (self.workflow / 'submit.sh').write_text('JOB_NAME_B64=\n'); (files / 'local_dispatch.py').touch()

    def get(self, path, **query): return self.client.get(path, query_string=dict(host='cluster', **query))
    def post(self, path, data, **query): return self.client.post(path, query_string=dict(host='cluster', **query), json=data, headers={'X-CSRF-Token': 'x'})

    def run_operation(self, output='', code=0):
        """Runs the operation just started, with OUTPUT in place of its command."""
        def run(argv, stdout, **_):
            stdout.write(output); stdout.flush(); self.argv = argv; return SimpleNamespace(returncode=code)
        with patch.object(web.subprocess, 'run', run): web.threading.Thread.call_args.kwargs['target']()

    def prepared(self, name=''):
        with patch.object(web.shutil, 'which', return_value='/bin/true'):
            response = self.post('/api/workflow/action', dict(action='prepare', name=name), directory=str(self.workflow))
        self.assertEqual(response.status_code, 202, response.json); self.run_operation()
        return self.get('/api/operations/' + response.json['id']).json

    def test_prepare_only_makes_a_job_that_both_lists_show(self):
        self.assertEqual(self.get('/api/jobs').json['jobs'], [])
        operation = self.prepared('My job'); job_id = operation['prepared_job']
        self.assertEqual(operation['outcome'], 'Prepared 2 batches. Nothing has been submitted.')
        for query in ({}, dict(directory=str(self.workflow))):
            jobs = self.get('/api/jobs', **query).json['jobs']
            self.assertEqual([(job['id'], job['name'], job['state'], job['total'], job['completed'], job['directory'], job['attention']) for job in jobs], [(job_id, 'My job', 'PREPARED', 3, 0, str(self.workflow), '')])
        self.assertEqual(self.get('/api/jobs', directory=str(self.root / 'other')).json['jobs'], [])
        self.assertEqual(self.client.get('/api/jobs?host=local2').json['jobs'], [])  # Prepared for another host.

    def test_the_job_page_shows_the_plan(self):
        job_id = self.prepared()['prepared_job']; url = '/api/jobs/' + job_id
        data = self.get(url).json
        self.assertEqual((data['state'], data['name'], data['solver_count'], {task['state'] for task in data['tasks']}), ('PREPARED', 'mine', 3, {'prepared'}))
        self.assertEqual([(batch['state'], batch['total']) for batch in self.get(url + '/batches').json['batches']], [('Prepared', 2), ('Prepared', 1)])
        self.assertEqual([task['id'] for task in self.get(url + '/batches/0').json['tasks']], [2, 0])
        self.assertEqual(self.get(url + '/matrix').json['rows'][0]['cells'][0]['state'], 'prepared')
        self.assertEqual(self.get(url + '/problems/0').json['text'], 'cnf(a,axiom,p).')
        self.assertEqual(self.post(url + '/action', dict(action='stop')).status_code, 400)
        self.assertEqual(self.post(url + '/name', dict(name='New name')).json['id'], job_id)
        self.assertEqual(self.get(url).json['name'], 'New name')

    def test_start_submits_it_and_the_page_leads_to_the_new_job(self):
        job_id = self.prepared('My job')['prepared_job']
        with patch.object(web.shutil, 'which', return_value='/bin/true'):
            response = self.post(f'/api/jobs/{job_id}/action', dict(action='start'))
        self.assertEqual((response.status_code, response.json['label'], response.json['requested_name']), (202, 'dispatch prepared SLURM job', 'My job'), response.json)
        self.assertEqual([job['state'] for job in self.get('/api/jobs').json['jobs']], ['DISPATCHING'])  # Not twice.
        self.run_operation('Slurmy job ID: mine_1\n'); self.assertEqual(self.argv[:2], ['make', 'submit'])
        self.assertEqual([(job['id'], job['state']) for job in self.get('/api/jobs').json['jobs']], [('mine_1', 'SUBMITTED')])
        self.assertEqual(self.get('/api/jobs/' + job_id).status_code, 404)
        self.assertIn('/jobs/mine_1', self.get('/jobs/' + job_id).location)

    def test_a_failed_start_leaves_it_prepared(self):
        job_id = self.prepared()['prepared_job']
        with patch.object(web.shutil, 'which', return_value='/bin/true'): self.post(f'/api/jobs/{job_id}/action', dict(action='start'))
        self.run_operation('No connection\n', code=1)
        self.assertEqual([job['id'] for job in self.get('/api/jobs').json['jobs']], [job_id])

    def test_it_disappears_with_its_files_and_says_when_the_workflow_changed(self):
        job_id = self.prepared()['prepared_job']
        later = time.time() + 10; web.os.utime(self.workflow / 'solvers.csv', (later, later))
        self.assertIn('changed since', self.get('/api/jobs').json['jobs'][0]['attention'])
        (self.workflow / 'submit.sh').unlink()
        self.assertEqual(self.get('/api/jobs').json['jobs'], []); self.assertEqual(self.get('/api/jobs/' + job_id).status_code, 404)

    def test_archive_restore_and_delete(self):
        job_id = self.prepared()['prepared_job']; url = '/api/jobs/' + job_id
        self.assertTrue(self.get(url + '/delete-options').json['prepared'])
        self.assertEqual(self.post(url + '/archive', {}).json, dict(archived=True))
        self.assertEqual(self.get('/api/jobs').json['jobs'], []); self.assertEqual(self.get('/api/jobs/archive').json['entries'][0]['id'], job_id)
        self.post(url + '/restore', {}); self.assertEqual(len(self.get('/api/jobs').json['jobs']), 1)
        self.post(url + '/archive', {}); self.prepared()  # Preparing again makes a new job, which is not archived.
        self.assertEqual(len(self.get('/api/jobs').json['jobs']), 1)
        self.assertEqual(self.post(url + '/delete', {}).json, dict(state='done'))
        self.assertEqual(self.get('/api/jobs').json['jobs'], [])
        self.assertEqual(sorted(path.name for path in self.workflow.iterdir()), ['Makefile', 'solvers.csv'])

    def test_a_renamed_workflow_keeps_its_prepared_job(self):
        self.prepared('My job'); new = self.root / 'renamed'; self.workflow.rename(new)
        prepared_jobs.move(self.state, self.workflow, new)
        self.assertEqual([(job['name'], job['directory']) for job in self.get('/api/jobs').json['jobs']], [('My job', str(new))])


if __name__ == '__main__':
    unittest.main()
