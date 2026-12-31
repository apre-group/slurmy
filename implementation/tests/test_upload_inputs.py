"""The upload reports what has arrived, and an interrupted one fails."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import upload_inputs


class UploadInputsTests(unittest.TestCase):
    def upload(self, ssh, contents):
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        root = Path(temporary.name); home = root / 'cluster'; self.incoming = home / 'jobs/with space/incoming'; self.incoming.mkdir(parents=True)
        (root / 'ssh').write_text('#!/bin/bash\nexport HOME="$CLUSTER"\nfor command; do :; done\n' + ssh); (root / 'ssh').chmod(0o755)
        files = []
        for name, content in contents.items():
            (root / name).write_bytes(content); files.append(str(root / name))
        return subprocess.run([sys.executable, upload_inputs.__file__, 'testcluster', 'jobs/with space/incoming', '-o', 'BatchMode=yes', '--', *files],
                              env={**os.environ, 'PATH': f"{root}:{os.environ['PATH']}", 'CLUSTER': str(home)}, capture_output=True, text=True, timeout=60)

    CONTENTS = {'inputs.tar.gz': os.urandom(3_000_000), 'job-files.tar.gz': os.urandom(1234), 'empty': b''}

    def test_files_arrive_unchanged_with_progress(self):
        slow = 'python3 -c "\nimport sys,time\nwhile chunk:=sys.stdin.buffer.read(700000):sys.stdout.buffer.write(chunk);sys.stdout.flush();time.sleep(.5)\n" | bash -c "$command"\n'
        result = self.upload(slow, self.CONTENTS)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({path.name: path.read_bytes() for path in self.incoming.iterdir()}, self.CONTENTS)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], 'Upload progress: 0 kB of 3.0 MB (0%)'); self.assertRegex(lines[-1], r'^Upload progress: complete, 3\.0 MB in \d+ s$')
        self.assertTrue(any('left' in line for line in lines), lines)

    def test_a_lost_connection_fails(self):
        self.assertNotEqual(self.upload('head -c 1000000 | bash -c "$command"\n', self.CONTENTS).returncode, 0)
        self.assertEqual(self.upload('head -c 1000 >/dev/null; exit 255\n', self.CONTENTS).returncode, 255)

    def test_speed_and_time_left(self):
        progress = upload_inputs.Progress(24_000_000, 0)
        self.assertEqual(progress.line(0, 0), 'Upload progress: 0 kB of 24.0 MB (0%)')
        self.assertIsNone(progress.line(100_000, 0.5))
        self.assertEqual(progress.line(3_000_000, 10), 'Upload progress: 3.0 MB of 24.0 MB (12%), 300 kB/s, about 70 s left')
        self.assertEqual(progress.line(6_000_000, 40), 'Upload progress: 6.0 MB of 24.0 MB (25%), 100 kB/s, about 3 min left')
        progress.line(6_000_000, 50)
        self.assertIn('waiting for the connection', progress.line(6_000_000, 60))


if __name__ == '__main__':
    unittest.main()
