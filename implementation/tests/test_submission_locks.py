"""Lock files of finished local submissions are removed; an active submitter's is kept."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import fcntl
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import local_dispatch
import slurm_api


class SubmissionLockTests(unittest.TestCase):
    def test_only_unused_locks_are_removed_and_run_relocks_a_removed_file(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(slurm_api, 'CONFIG', Path(folder) / 'connections.json'):
            self.assertEqual(local_dispatch.remove_unused_locks(), 0)  # no folder yet
            finished = [local_dispatch.lock_path('cluster', f'job_{i}') for i in range(3)]
            active = local_dispatch.lock_path('cluster', 'running')
            active.parent.mkdir(parents=True)
            for path in finished + [active]:
                path.write_text('123')
            with active.open('r') as holder:
                fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.assertEqual(local_dispatch.remove_unused_locks(), 3)
                self.assertEqual(sorted(active.parent.iterdir()), [active])
                self.assertTrue(local_dispatch.is_active('cluster', 'running'))
            # A submitter locks the file that is at the path, even if one was removed meanwhile.
            with patch.object(local_dispatch, '_run', side_effect=lambda *args: local_dispatch.is_active('cluster', 'new')) as run:
                self.assertTrue(local_dispatch.run('cluster', ['new']))
            self.assertFalse(local_dispatch.is_active('cluster', 'new'))


if __name__ == '__main__':
    unittest.main()
