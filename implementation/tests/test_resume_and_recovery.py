"""Which pairs a resumed job runs again, and when an idle job may be resumed automatically."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

TEMPLATES = Path(__file__).parent.parent / 'templates'


class ResumeAndRecoveryTests(unittest.TestCase):
    def test_resume_uses_compact_results_and_retries_only_unfinished_pairs(self):
        import json
        import sys
        script = (TEMPLATES / 'remote_submit.sh').read_text()
        code = script.split("resume_batches=$(python3 - <<'PY'\n", 1)[1].split('\nPY\n', 1)[0]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'metadata.json').write_text(json.dumps({'planned_batch_tasks': [[0], [1], [2], [3]]}))
            index = root / 'results/index'
            index.mkdir(parents=True)
            (index / '.ready').touch()
            (index / 'batch_000000.csv').write_text('task_id,complete\n0,true\n1,false\n2,true\n')
            # A raw directory scan would incorrectly count task 3 as finished.
            (root / 'results/batch_000003_task_000000003.csv').write_text('task_id,complete\n3,true\n')
            result = subprocess.run([sys.executable, '-c', code], cwd=root, capture_output=True, text=True, check=True)
            self.assertEqual(result.stdout.splitlines(), ['1', '3'])
            (index / '.ready').unlink()
            result = subprocess.run([sys.executable, '-c', code], cwd=root, capture_output=True, text=True, check=True)
            self.assertEqual(result.stdout.splitlines(), ['0', '1', '2'])

    def test_automatic_recovery_never_stops_live_or_intentionally_stopped_work(self):
        for state in ('running', 'stopped', 'queue-error'):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                job = root / 'slurmy/jobs/test-job'
                job.mkdir(parents=True)
                if state == 'stopped':
                    (job / '.stopped').touch()
                tools = root / 'tools'
                tools.mkdir()
                queue = tools / 'squeue'
                queue.write_text('#!/bin/sh\n' + ('exit 23\n' if state == 'queue-error' else f'echo "{job}"\n'))
                queue.chmod(0o755)
                script = (TEMPLATES / 'remote_recover.sh').read_text() + '\ntouch "$job/SHOULD_NOT_RUN"\n'
                result = subprocess.run(['bash', '-s', '--', 'test-job'], input=script, text=True,
                                        env={**os.environ, 'SLURMY_CONTROLLER_MODE': 'connected', 'HOME': folder, 'PATH': str(tools) + os.pathsep + os.environ['PATH']},
                                        capture_output=True)
                self.assertEqual(result.returncode == 0, state != 'queue-error')
                self.assertFalse((job / 'SHOULD_NOT_RUN').exists())
                self.assertEqual((job / '.stopped').exists(), state == 'stopped')


if __name__ == '__main__':
    unittest.main()
