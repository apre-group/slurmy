"""Old operation logs are removed when the app starts; recent ones and settings are kept."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import os
from pathlib import Path
import tempfile
import time
import unittest

from slurmy_web.launcher import remove_old_operation_logs


class OperationLogTests(unittest.TestCase):
    def test_only_old_operation_logs_are_removed(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            now = time.time()
            old, recent = state / ('a' * 24 + '.log'), state / ('b' * 24 + '.log')
            kept = [state / 'server.log', state / 'hardware.json', state / 'notes.log']
            for path in (old, recent, *kept):
                path.write_text('x')
            os.utime(old, (now - 8 * 86400, now - 8 * 86400))
            for path in kept:
                os.utime(path, (now - 30 * 86400, now - 30 * 86400))
            self.assertEqual(remove_old_operation_logs(state, now=now), 1)
            self.assertFalse(old.exists())
            self.assertTrue(recent.exists() and all(path.exists() for path in kept))


if __name__ == '__main__':
    unittest.main()
