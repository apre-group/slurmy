"""A deleted job does not come back into the lists from data that is older than the deletion."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from slurmy_web import app as web, job_pages, places, operations
from slurmy_web.monitor import ClusterSnapshot, JobSnapshot


class DeletedJobTests(unittest.TestCase):
    def test_older_data_does_not_bring_it_back(self):
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        old = lambda: ClusterSnapshot('cluster', '/home/me', '', time.time(), [JobSnapshot(name, '/jobs/' + name, 1, metadata=dict(task_count=1)) for name in ('kept_1', 'gone_2')])
        cache = Mock(); cache.peek.return_value = None; cache.status.return_value = dict(stale=True, refreshing=True)
        cache.get.side_effect = lambda *_, **__: old()  # Also an update that was on its way during the deletion.
        with patch.object(places, 'STATE', Path(temporary.name)), patch.object(job_pages, 'SnapshotCache', return_value=cache), \
                patch.object(operations.threading, 'Thread', Mock()):
            client = web.create_app().test_client()
            client.get('/jobs/kept_1?host=cluster')
            with client.session_transaction() as session: session['csrf'] = 'x'
            jobs = lambda host='cluster': [job['id'] for job in client.get('/api/jobs?host=' + host).json['jobs']]
            def delete(code):
                self.assertEqual(client.post('/api/jobs/gone_2/delete?host=cluster', json={}, headers={'X-CSRF-Token': 'x'}).status_code, 202)
                with patch.object(operations.subprocess, 'run', return_value=SimpleNamespace(returncode=code)): operations.threading.Thread.call_args.kwargs['target']()
            delete(1); self.assertEqual(jobs(), ['kept_1', 'gone_2'])  # It could not be deleted.
            delete(0); self.assertEqual(jobs(), ['kept_1'])
            self.assertEqual(jobs('other'), ['kept_1', 'gone_2'])
            self.assertEqual(client.get('/api/jobs/gone_2?host=cluster').status_code, 404)


if __name__ == '__main__':
    unittest.main()
