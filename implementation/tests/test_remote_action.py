"""Stop, Resume and Delete over SSH, with SLURM asked through the REST API."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import local_dispatch

IMPLEMENTATION = Path(local_dispatch.__file__).parent


class RemoteActionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        tools = self.root / 'tools'; tools.mkdir()
        # As sshd does: the login shell gets the whole command as one argument.
        (tools / 'ssh').write_text('#!/bin/bash\nexec bash -c "${@: -1}"\n')
        (tools / 'flock').write_text('#!/bin/bash\nexit 0\n')
        for tool in tools.iterdir(): tool.chmod(0o755)
        environment = patch.dict(os.environ, HOME=str(self.root), PATH=f'{tools}{os.pathsep}{os.environ["PATH"]}')
        environment.start(); self.addCleanup(environment.stop)

    def test_long_script_with_scheduler_replies_arguments_and_exit_status(self):
        script = ('set -euo pipefail\ncat <<\'END\' | wc -c\n' + 'x' * 300_000 + '\nEND\n'
                  'answer=$(squeue -h)\necho "$1: $answer"\nfalse\necho unreachable\n')
        with patch.object(local_dispatch, 'rpc', return_value=dict(returncode=0, stdout='two words\n', stderr='')) as rpc:
            result = local_dispatch.remote_action('testcluster', script, ['a job'])
        self.assertEqual(result.stdout.split('\n')[0].strip(), '300001')
        self.assertIn('a job: two words\n', result.stdout)
        self.assertNotIn('unreachable', result.stdout)
        self.assertEqual(result.returncode, 1)
        rpc.assert_called_once_with('testcluster', dict(argv=['squeue', '-h']))

    def test_no_connection_reports_what_ssh_says(self):
        (self.root / 'tools/ssh').write_text('#!/bin/bash\necho "Connection refused"\nexit 255\n')
        result = local_dispatch.remote_action('testcluster', 'x' * 3_000_000, [])
        self.assertEqual((result.returncode, result.stdout), (255, 'Connection refused\n'))

    def test_resume_updates_the_job_files_and_continues(self):
        job = self.root / 'slurmy/jobs/job_1'; job.mkdir(parents=True)
        (job / '.stopped').touch(); (job / 'remote_submit.sh').write_text('old')
        (job / 'submission_context.sh').write_text('SAVED_PARTITION=cpu\nSAVED_MAX_OUTSTANDING=5\nSAVED_JOB_PREFIX=job\nSAVED_JOB_NAME_B64=eA==\n')
        program = ('import sys,runpy\nfrom unittest.mock import patch\nimport slurm_api,local_dispatch\n'
                   'slurm_api.enabled=lambda host:True\nlocal_dispatch.stop=lambda *a:None\nlocal_dispatch.is_active=lambda *a:False\n'
                   'local_dispatch.rpc=lambda *a:dict(returncode=0,stdout="",stderr="")\n'
                   'local_dispatch.run=lambda host,args:print("RUN",args) or 0\n'
                   'sys.argv=["slurmy-job.py","resume","job_1","--host","testcluster"]\n'
                   f'runpy.run_path({str(IMPLEMENTATION / "slurmy-job.py")!r},run_name="__main__")\n')
        result = subprocess.run([sys.executable, '-c', program], cwd=IMPLEMENTATION, capture_output=True, text=True, env=os.environ, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("RUN ['job_1', 'cpu', '5'", result.stdout)
        self.assertEqual((job / 'call.sh').read_bytes(), (IMPLEMENTATION / 'templates/call.sh').read_bytes())
        self.assertFalse((job / '.stopped').exists())


if __name__ == '__main__':
    unittest.main()
