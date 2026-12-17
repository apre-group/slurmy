"""The jobs recovery archive hides jobs from the job lists until they are restored."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch


class JobArchiveTests(unittest.TestCase):
    def client(self):
        from slurmy_web import app as app_module
        from slurmy_web.monitor import ClusterSnapshot, JobSnapshot, TaskDefinition, ResultRecord
        job = JobSnapshot('finished', '/jobs/finished', time.time(), metadata={'task_count': 1, 'batch_size': 1, 'batch_count': 1, 'job_name': 'my run'})
        job.tasks = {0: TaskDefinition(0, solver='E', problem='/T/A.p')}
        job.results[0] = ResultRecord(0, True, 'ok', wall_seconds=1.0, cpu_seconds=1.0, szs_status='Theorem')
        snapshot = ClusterSnapshot('testcluster', '/home/test', 'example', time.time(), [job])
        cache = Mock(); cache.get.return_value = snapshot; cache.peek.return_value = snapshot
        cache.status.return_value = dict(stale=False, updated=snapshot.fetched_epoch)
        with patch.object(app_module, 'SnapshotCache', return_value=cache), patch.object(app_module.workflows, 'migrate_user_runs'):
            app = app_module.create_app()
        app.config['COLLECTOR'] = Mock(side_effect=AssertionError('reuse the snapshot'))
        client = app.test_client()
        with client.session_transaction() as session:
            session['csrf'] = 'test'
        return client

    def test_archive_hides_restore_returns_and_the_archive_is_per_host(self):
        from slurmy_web import app as app_module
        client = self.client()
        post = lambda path: client.post(f'{path}?host=testcluster', json={}, headers={'X-CSRF-Token': 'test'})
        listed = lambda: [job['id'] for job in client.get('/api/jobs?host=testcluster').get_json()['jobs']]
        with tempfile.TemporaryDirectory() as folder, patch.object(app_module, 'STATE', Path(folder)):
            self.assertEqual(listed(), ['finished'])
            self.assertFalse(client.get('/api/jobs/finished?host=testcluster').get_json()['archived'])
            # A finished job is archived at once, without a stop operation.
            self.assertEqual(post('/api/jobs/finished/archive').get_json(), {'archived': True})
            self.assertEqual(listed(), [])
            entries = client.get('/api/jobs/archive?host=testcluster').get_json()['entries']
            self.assertEqual([(entry['id'], entry['name']) for entry in entries], [('finished', 'my run')])
            self.assertTrue(client.get('/api/jobs/finished?host=testcluster').get_json()['archived'])
            self.assertEqual(client.get('/api/jobs/archive?host=other').get_json()['entries'], [])
            post('/api/jobs/finished/restore')
            self.assertEqual(listed(), ['finished'])
            self.assertEqual(client.get('/api/jobs/archive?host=testcluster').get_json()['entries'], [])


if __name__ == '__main__':
    unittest.main()
