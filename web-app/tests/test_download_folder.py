"""Downloads go to TOP/TYPE/JOB, where TOP is chosen per job and holds its download cache."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import slurmy
import test_job_archive


class DownloadFolderTests(unittest.TestCase):
    client = test_job_archive.JobArchiveTests.client

    def test_folder_is_named_after_the_job_and_top_level_is_remembered(self):
        from slurmy_web import app as app_module
        client = self.client()
        post = lambda path, body: client.post(f'{path}?host=testcluster', json=body, headers={'X-CSRF-Token': 'test'})
        with tempfile.TemporaryDirectory() as folder, patch.object(app_module, 'STATE', Path(folder) / 'state'), \
                patch.object(app_module, 'REPO', Path(folder)), patch.object(app_module.threading, 'Thread'):
            info = client.get('/api/jobs/finished/download-folder?host=testcluster').get_json()
            self.assertEqual(info['root'], str(Path(folder) / 'job-results'))
            self.assertEqual(info['folder'], 'my-run')
            self.assertEqual(post('/api/jobs/finished/download-folder', {'root': 'relative/path'}).status_code, 400)
            self.assertEqual(post('/api/jobs/finished/download-folder', {'root': 'slurmy:job-results'}).get_json()['root'], str(slurmy.REPO / 'job-results'))
            chosen = Path(folder) / 'elsewhere'
            self.assertEqual(post('/api/jobs/finished/download-folder', {'root': str(chosen)}).get_json()['root'], str(chosen))
            self.assertEqual(client.get('/api/jobs/finished/download-folder?host=testcluster').get_json()['root'], str(chosen))
            # A standard download uses TOP/standard/JOB.
            post('/api/jobs/finished/action', {'action': 'sync'})
            worker = app_module.threading.Thread.call_args.kwargs['target']
            with patch.object(app_module.subprocess, 'run', return_value=type('Result', (), {'returncode': 0})()) as run:
                worker()
            argv = run.call_args.args[0]
            self.assertEqual(argv[argv.index('--output') + 1], str(chosen / 'standard' / info['folder']))
            self.assertNotIn('--incremental', argv)
            # "Download only new results" is the same download, incremental.
            started = post('/api/jobs/finished/action', {'action': 'sync', 'incremental': True}).get_json()
            worker = app_module.threading.Thread.call_args.kwargs['target']
            with patch.object(app_module.subprocess, 'run', return_value=type('Result', (), {'returncode': 0})()) as run:
                worker()
            argv = run.call_args.args[0]
            self.assertIn('--incremental', argv)
            phase = client.get('/api/operations/' + started['id'] + '?host=datalab').get_json()['phase']
            self.assertEqual(phase, 'Download only new results')
            self.assertEqual(argv[argv.index('--output') + 1], str(chosen / 'standard' / info['folder']))
            # A StarExec download uses TOP/starexec/JOB, with TOP holding the job's cache.
            response = post('/api/jobs/finished/action', {'action': 'sync_starexec'})
            self.assertEqual(response.status_code, 202)
            worker = app_module.threading.Thread.call_args.kwargs['target']
            with patch.object(app_module.subprocess, 'run', return_value=type('Result', (), {'returncode': 0})()) as run:
                worker()
            argv = run.call_args.args[0]
            self.assertEqual(argv[argv.index('--root') + 1], str(chosen))
            self.assertEqual(argv[argv.index('--output') + 1], str(chosen / 'starexec' / info['folder']))
            # Deleting the downloads also looks in the chosen top level.
            post('/api/jobs/finished/delete', {'delete_local': True})
            worker = app_module.threading.Thread.call_args.kwargs['target']
            with patch.object(app_module.subprocess, 'run', return_value=type('Result', (), {'returncode': 0})()) as run:
                worker()
            argv = run.call_args.args[0]
            self.assertEqual(argv[argv.index('--results-root') + 1], str(chosen))

if __name__ == '__main__':
    unittest.main()
