"""The step that a submission is at, for the progress window and the jobs list."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import unittest
from unittest.mock import patch

from slurmy_web.submission_progress import current, follow, shorter, text


class SubmissionProgressTests(unittest.TestCase):
    def test_steps(self):
        for line, expected in {
                '': ('Preparing submission files…', '', None),
                'Preparation progress: Generating SLURM batch plans: 1/4': ('Preparing', 'Generating SLURM batch plans: 1 of 4', 25),
                'Preparation progress: Writing resource manifest': ('Preparing', 'Writing resource manifest', None),
                'Build progress: 1/3 resources (resource-0)': ('Building', '1/3 resources (resource-0)', None),
                'Packaging progress: inputs: 59.1 MiB processed, 23.7 MiB compressed, 1s elapsed': ('Packaging', '59.1 MiB processed, 23.7 MiB compressed, 1s elapsed', None),
                'Upload progress: 9.4 MB of 24.0 MB (39%), 310 kB/s, about 47 s left': ('Uploading', '9.4 MB of 24.0 MB (39%), 310 kB/s, about 47 s left', 39),
                'Upload progress: the connection was lost; trying again (2 of 3)': ('Uploading', 'the connection was lost; trying again (2 of 3)', None),
                'Upload progress: complete, 24.0 MB in 75 s': ('Unpacking on the cluster', '', None),
                'Submission progress: 0/4 batches accepted (at most 50 submitted)': ('Submitting batches', '0 of 4 accepted', 0),
                'Batch 1: SLURM 1650531_0 (2/4 accepted)': ('Submitting batches', '2 of 4 accepted', 50),
                'Submission waiting locally: checking again in 60s': ('Waiting', 'checking again in 60s', None),
                'Submission phase: Packaging inputs': ('Packaging inputs', '', None)}.items():
            with self.subTest(line=line):
                self.assertEqual(tuple(current('Submission phase: Earlier\n' * bool(line) + line + '\nsomething else: 3/4\n').values()), expected)
        self.assertEqual(text(current('Batch 1: SLURM 5_0 (2/4 accepted)')), 'Submitting batches · 2 of 4 accepted')

    def test_time_since_a_step_began(self):
        operation = {}
        with patch('slurmy_web.submission_progress.time.time', side_effect=[100, 100, 130, 140, 140]):
            self.assertEqual([follow(operation, dict(name=name))['seconds'] for name in ('Building', 'Building', 'Waiting')], [0, 30, 0])

    def test_the_log_keeps_only_the_latest_report_of_the_upload(self):
        self.assertEqual(shorter('a\nUpload progress: 1\nUpload progress: 2\nb\nUpload progress: 3\n'), 'a\nUpload progress: 2\nb\nUpload progress: 3\n')


if __name__ == '__main__':
    unittest.main()
