"""Workflow progress must describe this submission, not old prepared inputs."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from slurmy_web import app as web, job_pages, places, operations


class DispatchProgressTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.workflow = root / 'workflow'
        self.workflow.mkdir()
        (self.workflow / 'Makefile').touch()
        self.metadata = self.workflow / 'submit.sh.files' / 'metadata.json'
        self.metadata.parent.mkdir()
        (self.metadata.parent / 'local_dispatch.py').touch()
        self.metadata.write_text(json.dumps(dict(task_count=26990)))
        os.utime(self.metadata, (1, 1))
        for target, value in [('places.STATE', root / 'state'), ('workflows.USER_RUNS', root),
                              ('operations.threading.Thread', unittest.mock.Mock()), ('operations.shutil.which', lambda tool: '/usr/bin/' + tool)]:
            patcher = patch('slurmy_web.' + target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.app = web.create_app()
        self.app.config['COLLECTOR'] = lambda *args: SimpleNamespace(
            fetch=lambda *args: SimpleNamespace(jobs=[], fetched_epoch=123))
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session['csrf'] = 'test'

    def test_workflow_dispatch_drops_parent_make_overrides_and_resume_marker(self):
        with patch.dict(os.environ,MAKEFLAGS='-- SLURMY_RESERVATION=slurm-cpu',GNUMAKEFLAGS='-e',SLURMY_RESUME_JOB_ID='old-job'):
            self.start()
        worker=operations.threading.Thread.call_args.kwargs['target']
        with patch.object(operations.subprocess,'run',return_value=SimpleNamespace(returncode=0)) as run:
            worker()
        child=run.call_args.kwargs['env']
        for key in ('MAKEFLAGS','GNUMAKEFLAGS','SLURMY_RESUME_JOB_ID'):
            self.assertNotIn(key,child)

    def test_workflow_list_does_not_compute_summaries_for_unrelated_jobs(self):
        from slurmy_web.monitor import JobSnapshot
        selected=JobSnapshot('selected','/jobs/selected',123,metadata={'workflow_directory':str(self.workflow)})
        other=JobSnapshot('other','/jobs/other',123,metadata={'workflow_directory':'/other-workflow'})
        self.app.config['COLLECTOR']=lambda *args:SimpleNamespace(fetch=lambda *args:SimpleNamespace(jobs=[selected,other],fetched_epoch=123))
        original=job_pages.summary
        def summarize(job):
            self.assertEqual(job.job_id,'selected')
            return original(job)
        with patch.object(job_pages, 'summary',side_effect=summarize) as summary:
            jobs=self.jobs()
        self.assertEqual([job['id'] for job in jobs],['selected'])
        self.assertEqual(summary.call_count,1)

    def start(self, action='prepare-submit'):
        response = self.client.post('/api/workflow/action',
            query_string={'directory': str(self.workflow)}, json={'action': action},
            headers={'X-CSRF-Token': 'test'})
        self.assertEqual(response.status_code, 202, response.json)
        return response.json['id']

    def jobs(self):
        response = self.client.get('/api/jobs', query_string={'directory': str(self.workflow)})
        self.assertEqual(response.status_code, 200, response.json)
        return response.json['jobs']

    def test_prepare_ignores_old_count_and_refreshes_after_generation(self):
        self.start()
        self.assertEqual(self.jobs()[0]['total'], 0)
        self.assertEqual(self.jobs()[0]['workflow_name'], 'workflow')
        self.assertEqual(self.jobs()[0]['state'], 'DISPATCHING')
        self.metadata.write_text(json.dumps(dict(task_count=2858)))
        self.assertEqual(self.jobs()[0]['total'], 2858)

    def test_submit_only_uses_existing_prepared_count(self):
        self.start('submit')
        self.assertEqual(self.jobs()[0]['total'], 26990)

    def test_unchanged_prepared_inputs_become_known_when_submission_starts(self):
        operation = self.start()
        self.assertEqual(self.jobs()[0]['total'], 0)
        (places.STATE / (operation + '.log')).write_text('Submission phase: Building dependencies on cluster compute nodes\n')
        self.assertEqual(self.jobs()[0]['total'], 26990)

    def test_running_submit_promotes_real_id_before_worker_finishes(self):
        operation = self.start()
        self.metadata.write_text(json.dumps(dict(task_count=2858)))
        (places.STATE / (operation + '.log')).write_text('Slurmy job ID: current-job_1234567890_12\n')
        jobs = self.jobs()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]['id'], 'current-job_1234567890_12')
        self.assertFalse(jobs[0]['provisional'])
        self.assertEqual(jobs[0]['workflow_name'], 'workflow')
        self.assertEqual(jobs[0]['state'], 'SUBMITTED')
        self.assertEqual(jobs[0]['total'], 2858)
        self.assertEqual(self.jobs(), jobs)

    def test_archived_prepared_submitter_must_be_refreshed_before_dispatch(self):
        (self.metadata.parent/'local_dispatch.py').unlink()
        response=self.client.post('/api/workflow/action',query_string={'directory':str(self.workflow)},
                                  json={'action':'submit'},headers={'X-CSRF-Token':'test'})
        self.assertEqual(response.status_code,400)
        self.assertIn('archived submitter',response.json['error'])


if __name__ == '__main__':
    unittest.main()
