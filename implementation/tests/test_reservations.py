"""A workflow's SLURM reservation is checked before a job is dispatched with it."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
from datetime import datetime
import subprocess
import unittest
from unittest.mock import patch

import reservations

LINE = ('ReservationName=R-01 StartTime=2026-12-18T08:00:00 EndTime=2026-12-20T18:00:00 Duration=2-10:00:00 '
        'Nodes=node-[01-04] NodeCnt=4 PartitionName=cpu Flags= Users=alice,bob Groups=(null) Accounts=research State=ACTIVE')
NOW = datetime(2026, 12, 19, 9)


class ReservationTests(unittest.TestCase):
    def test_access_time_and_partition(self):
        fields = reservations.parse(LINE)
        self.assertEqual(reservations.assess(fields, 'alice', '', 'cpu', NOW)['errors'], [])
        self.assertIn('only for users alice, bob and accounts research', reservations.assess(fields, 'carol', '', 'cpu', NOW)['errors'][0])
        account = reservations.assess(fields, 'carol', 'research', 'gpu', NOW)
        self.assertEqual(account['errors'], [])
        self.assertIn('partition cpu', account['warnings'][0])
        self.assertIn('ended', reservations.assess({**fields, 'EndTime': '2026-12-19T08:00:00'}, 'alice', '', 'cpu', NOW)['errors'][0])
        later = reservations.assess({**fields, 'StartTime': '2026-12-21T08:00:00', 'EndTime': '2026-12-22T08:00:00'}, 'alice', '', 'cpu', NOW)
        self.assertEqual(later['errors'], []); self.assertIn('starts at 2026-12-21 08:00', later['warnings'][0])
        excluding = {**fields, 'Users': '-mallory', 'Accounts': ''}
        self.assertEqual(reservations.assess(excluding, 'carol', '', 'cpu', NOW)['errors'], [])
        self.assertTrue(reservations.assess(excluding, 'mallory', '', 'cpu', NOW)['errors'])

    def test_lookup_on_the_cluster(self):
        found = subprocess.CompletedProcess([], 0, 'alice\n' + LINE + '\n', '')
        with patch.object(reservations, 'run_ssh', return_value=found) as run:
            self.assertEqual(reservations.check('testcluster', 'R-01', '', 'cpu')['name'], 'R-01')
            self.assertIn("scontrol -o show reservation R-01", run.call_args.args[0][-1])
        missing = subprocess.CompletedProcess([], 1, 'alice\n', 'Reservation R-02 not found')
        with patch.object(reservations, 'run_ssh', return_value=missing):
            self.assertIn('was not found', reservations.check('testcluster', 'R-02')['errors'][0])
        with patch.object(reservations, 'run_ssh', return_value=subprocess.CompletedProcess([], 255, '', '')):
            with self.assertRaises(RuntimeError):
                reservations.check('testcluster', 'R-01')
        self.assertIn('not a valid', reservations.check('testcluster', 'R-01; rm -rf ~')['errors'][0])


if __name__ == '__main__':
    unittest.main()
