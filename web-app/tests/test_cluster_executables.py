"""Solver executables that exist only on the cluster are written cluster:… and checked there."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from slurmy import COLUMNS, cluster_command, generate
from slurmy_web import workflows


class ClusterExecutableTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup); self.root = self.temp.name

    def check(self, command, host='testcluster', found='/home/me/.local/swipl/bin/swipl'):
        with patch.object(workflows, 'check_cluster_executable', return_value=found) as remote:
            return workflows.validate_solver_command(command, self.root, False, host), remote

    def test_prefixed_executable_is_checked_on_the_cluster(self):
        result, remote = self.check('cluster:/home/me/.local/swipl/bin/swipl GLoop.pl {{problem}} {{cpu_limit}}')
        remote.assert_called_once_with('/home/me/.local/swipl/bin/swipl', 'testcluster')
        self.assertEqual(result['message'], 'Found on the cluster: /home/me/.local/swipl/bin/swipl')
        for command in ('cluster:~/bin/swipl x', 'cluster:swipl x', 'OMP_NUM_THREADS=1 exec cluster:swipl x'):
            self.assertTrue(self.check(command)[0]['cluster'])

    def test_executable_missing_locally_but_on_the_cluster_is_marked(self):
        result, _ = self.check('/home/me/.local/swipl/bin/swipl GLoop.pl {{problem}}')
        self.assertEqual(result['command'], 'cluster:/home/me/.local/swipl/bin/swipl GLoop.pl {{problem}}')
        with self.assertRaisesRegex(ValueError, 'not found on this computer or on the SLURM cluster'):
            self.check('/home/me/missing x', found=None)

    def test_invalid_cluster_executables_are_explained(self):
        with self.assertRaisesRegex(ValueError, 'Not found on the SLURM cluster'):
            self.check('cluster:/nope x', found=None)
        with self.assertRaisesRegex(ValueError, 'need a cluster'):
            self.check('cluster:/home/me/x', host='local')
        with self.assertRaisesRegex(ValueError, 'absolute path'):
            self.check('cluster:bin/x')
        with self.assertRaisesRegex(ValueError, 'right after cluster:'):
            self.check('cluster: x')

    def test_unreachable_cluster_warns_instead_of_blocking(self):
        with patch.object(workflows, 'check_cluster_executable', side_effect=OSError('down')):
            result = workflows.validate_solver_command('cluster:~/bin/swipl x', self.root, False, 'testcluster')
        self.assertIn('assumed to exist on the cluster', result['message'])

    def test_local_backend_never_asks_the_cluster(self):
        with patch.object(workflows, 'check_cluster_executable') as remote, self.assertRaises(ValueError):
            workflows.validate_solver_command('/home/me/missing x', self.root, False, 'local')
        remote.assert_not_called()

    def test_job_preparation_runs_the_command_as_written_without_the_marker(self):
        self.assertEqual(cluster_command('cluster:/home/me/swipl GLoop.pl {{problem}}'), '/home/me/swipl GLoop.pl {{problem}}')
        self.assertEqual(cluster_command('OMP=2 exec cluster:~/bin/x a'), 'OMP=2 exec ~/bin/x a')
        self.assertEqual(cluster_command('./run cluster:/data'), './run cluster:/data')


    def test_prepared_job_calls_the_cluster_executable_directly(self):
        root = Path(self.root); (root/'p.p').touch(); (root/'limiter').touch(); (root/'GLoop.pl').touch()
        row = dict(solver_name='GLoop', command='cluster:/home/me/.local/swipl/bin/swipl GLoop.pl {{problem}} {{cpu_limit}}',
                   solver_directory=str(root), problem=str(root/'p.p'), cpu_limit=60, wc_limit=60, mem_limit='1GiB',
                   cores=1, threads_per_core=1, exclusive_cpu='false', exclusive_node='false', cpus='auto')
        with (root/'jobpairs.csv').open('w') as stream:
            writer = csv.DictWriter(stream, fieldnames=COLUMNS); writer.writeheader(); writer.writerow(row)
        (root/'building.txt').write_text(json.dumps([dict(root=str(root))]))
        (root/'limiter.txt').write_text(str(root/'limiter')+' {{solver_command}}')
        generate(root/'jobpairs.csv', root/'building.txt', root/'limiter.txt')
        solver = (root/'submit.sh.files/calls/0/solver.sh').read_text()
        self.assertIn('/home/me/.local/swipl/bin/swipl GLoop.pl ', solver)
        self.assertNotIn('cluster:', solver)


class ClusterExecutableCacheTests(unittest.TestCase):
    def setUp(self):
        workflows._cluster_executables.clear()
        self.addCleanup(workflows._cluster_executables.clear)

    def test_simultaneous_checks_share_one_ssh_command_and_found_paths_are_kept(self):
        import threading
        calls = []
        def lookup(executables, host):
            calls.append(sorted(executables))
            return {name: '/found/' + name.strip('/~') for name in executables}
        names = [f'/home/me/solver{i}/prove' for i in range(19)] + ['/home/me/solver0/prove']
        with patch.object(workflows, 'lookup_cluster_executables', side_effect=lookup):
            results = {}
            threads = [threading.Thread(target=lambda name=name: results.setdefault(name, workflows.check_cluster_executable(name, 'testcluster'))) for name in names]
            for thread in threads: thread.start()
            for thread in threads: thread.join()
            self.assertEqual(results['/home/me/solver3/prove'], '/found/home/me/solver3/prove')
            self.assertEqual(workflows.check_cluster_executable('/home/me/solver7/prove', 'testcluster'), '/found/home/me/solver7/prove')
        self.assertEqual(len(calls), 1)  # one SSH command for all 19 different executables
        self.assertEqual(len(calls[0]), 19)

    def test_missing_executables_and_unreachable_cluster_are_kept_only_briefly(self):
        with patch.object(workflows, 'lookup_cluster_executables', return_value={'missing': None}), patch.object(workflows, 'CLUSTER_EXECUTABLE_MISS_TTL', 0):
            self.assertIsNone(workflows.check_cluster_executable('missing', 'testcluster'))
        with patch.object(workflows, 'lookup_cluster_executables', return_value={'missing': '/opt/missing'}) as again:
            self.assertEqual(workflows.check_cluster_executable('missing', 'testcluster'), '/opt/missing')
            again.assert_called_once()
        with patch.object(workflows, 'lookup_cluster_executables', side_effect=OSError('cannot reach testcluster')):
            with self.assertRaises(OSError):
                workflows.check_cluster_executable('other', 'testcluster')


if __name__ == '__main__':
    unittest.main()
