"""A solver's command can use the results of other solvers for the same problem."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import csv
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import unittest.mock

import solver_inputs
from slurmy import COLUMNS, SlurmyError, generate


class PlaceholderTests(unittest.TestCase):
    def test_references_and_quoted_variables(self):
        self.assertEqual(solver_inputs.references('run {{stdout(E---3.2)}} {{ data(A, b (c), status) }} {{stdout(E---3.2)}} {{problem}}'), [
            dict(kind='stdout', solver='E---3.2', field=''), dict(kind='data', solver='A, b (c)', field='status')])
        self.assertEqual(solver_inputs.substitute('./run -s={{data(E,status)}} "in {{data(E,note)}}" {{stderr(E)}} {{problem}}'),
                         './run -s="${SLURMY_1_data_E_status}" "in ${SLURMY_2_data_E_note}" "${SLURMY_3_stderr_E}" {{problem}}')
        self.assertEqual(solver_inputs.substitute("./run it\\'s {{problem}}"), "./run it\\'s {{problem}}")

    def test_mistakes_are_explained(self):
        for command, message in (('{{status(E)}}', r'data\(E,status\)'), ('{{data(E)}}', 'SOLVER,FIELD'), ('{{stdout()}}', 'name of a solver'),
                                 ("'{{stdout(E)}}'", 'single quotes'), ('{{file(E)}}', 'Unknown placeholder')):
            with self.subTest(command=command), self.assertRaisesRegex(ValueError, message):
                solver_inputs.substitute(command)

    def test_missing_values(self):
        value = solver_inputs._value
        self.assertEqual(value(dict(status='time-limit', postprocess_data='{}'), 'status'), 'Timeout')
        self.assertEqual(value(dict(status='memory-limit', postprocess_data=''), 'status'), 'MemoryOut')
        self.assertEqual(value(dict(status='unknown', postprocess_data='{}'), 'status'), 'Unknown')
        self.assertEqual(value(dict(status='time-limit', postprocess_data='{"status":"Theorem"}'), 'status'), 'Theorem')
        self.assertEqual(value(dict(status='time-limit', postprocess_data='{}'), 'output'), '')


class CopyTests(unittest.TestCase):
    """The same cases are given to the workflow editor in web-app/tests/test_linked_solvers.py."""
    CASES = json.loads(Path(__file__).with_name('solver_copies.json').read_text())

    def test_copies(self):
        for case in self.CASES:
            rows = [dict(solver_name=name, command=command) for name, command in case['solvers'].items()]
            with self.subTest(case=case['about']):
                if 'error' in case:
                    with self.assertRaises(ValueError) as caught:
                        solver_inputs.copies(rows)
                    self.assertIn(case['error'], str(caught.exception))
                else:
                    self.assertEqual({row['solver_name']: row['command'] for row in solver_inputs.copies(rows)}, case['copies'])
                    self.assertEqual([row['solver_name'] for row in solver_inputs.copies(rows)], list(case['copies']))

    def test_copies_keep_their_own_settings(self):
        rows = [dict(solver_name='E', command='./e', cores='8', exclusive_cpu='true', wc_limit='60'), dict(solver_name='V', command='./v', cores='4', wc_limit='60'),
                dict(solver_name='P', command='./p {{stdout(*)}}', cores='1', exclusive_cpu='false', wc_limit='30')]
        self.assertEqual([(row['cores'], row.get('exclusive_cpu'), row['wc_limit']) for row in solver_inputs.copies(rows)[2:]], [('1', 'false', '30')] * 2)
        self.assertEqual(rows[2]['command'], './p {{stdout(*)}}')

    def test_long_names_and_lists_of_pairs(self):
        with self.assertRaisesRegex(ValueError, '80 characters'):
            solver_inputs.copies([dict(solver_name='E' * 50, command='./e'), dict(solver_name='P' * 50, command='./p {{stdout(*)}}')])


class HeadingTests(unittest.TestCase):
    """The saved web page of the pairs is tested with the same cases in web-app/tests/test_linked_solvers.py."""
    USES = {'P-E': ['E'], 'Q-E': ['E'], 'P-V': ['V'], 'L-P-E': ['P-E', 'E'], 'Show': ['E'], 'X-V': []}
    CASES = [(['E', 'P-E', 'V', 'P-V'], ['E', 'P', 'V', 'P']), (['E', 'P-E', 'L-P-E', 'Q-E', 'V'], ['E', 'P', 'L', 'Q', 'V']),
             (['E', 'V', 'P-E', 'P-V'], ['E', 'V', 'P-E', 'P-V']), (['P-E', 'E'], ['P-E', 'E']), (['E', 'Show', 'P-E'], ['E', 'Show', 'P']),
             (['V', 'X-V'], ['V', 'X-V']), (['L-P-E', 'P-V'], ['L-P-E', 'P-V']), (['P-E', 'L-P-E'], ['P-E', 'L'])]

    def test_a_copy_beside_its_solver_has_a_short_heading(self):
        for names, shown in self.CASES:
            self.assertEqual(solver_inputs.headings(names, self.USES), shown)


class LinkedPairTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve(); self.tools = self.root / 'tools'; self.tools.mkdir()
        self.script('limit', 'shift\nexec "$@"')
        for name in ('A.p', 'B.p'):
            (self.root / name).write_text('')

    def script(self, name, body):
        path = self.tools / name; path.write_text('#!/bin/bash\n' + body + '\n'); path.chmod(0o755)

    def prepare(self, solvers, problems=('A.p', 'B.p'), batch_size=1, order=None):
        rows = [dict(dict(solver_name=name, command=command, solver_directory=str(self.tools), problem=str(self.root / problem), wc_limit=5,
                          cpu_limit=0, mem_limit='100MiB', cores=1, threads_per_core=1, cpus='auto', exclusive_cpu='false', exclusive_node='false'), **extra)
                for name, command, extra in solvers for problem in problems]
        with (self.root / 'jobpairs.csv').open('w', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=COLUMNS); writer.writeheader(); writer.writerows(rows)
        (self.root / 'building.txt').write_text(str(self.tools) + '\n\n')
        (self.root / 'limiter.txt').write_text(f'{self.tools}/limit {{{{wc_limit}}}} {{{{solver_command}}}}')
        for old in (self.root / 'submit.sh', self.root / 'submit.sh.files'):
            subprocess.run(['rm', '-rf', str(old)], check=True)
        generate(self.root / 'jobpairs.csv', self.root / 'building.txt', self.root / 'limiter.txt', get_computer_info=False, batch_size=batch_size, pair_order=order)
        return self.root / 'submit.sh.files'

    def batches(self, job):
        return json.loads((job / 'metadata.json').read_text())['planned_batch_tasks']

    def test_linked_pairs_share_a_batch_in_the_order_of_their_results(self):
        # The user comes first in the list: C needs B, which needs A. D is not linked.
        solvers = [('C', './c {{stdout(B)}}', {}), ('B', './b {{data(A,status)}} {{stdout(A)}}', {}), ('A', './a {{problem}}', {}), ('D', './d', {})]
        self.assertEqual(self.batches(self.prepare(solvers)), [[4, 2, 0], [5, 3, 1], [6], [7]])  # A group may exceed the batch size,
        self.assertEqual(self.batches(self.prepare(solvers, batch_size=4)), [[4, 2, 0], [5, 3, 1, 6], [7]])  # and is never split.

    def plan(self, job):
        metadata = json.loads((job / 'metadata.json').read_text())
        rows = [json.loads(line) for line in (job / 'manifest.jsonl').read_text().splitlines()]
        return [[f"{rows[task]['solver']}{Path(rows[task]['problem']).stem}" for task in batch] for batch in metadata['planned_batch_tasks']], metadata.get('batch_dependencies')

    def test_a_solver_with_other_core_settings_has_later_batches(self):
        big = dict(cores=2)
        # P checks E and V, which have two cores each; Q has P's settings and needs P, so they share batches.
        solvers = [('P-E', './p {{stdout(E)}}', {}), ('Q-E', './q {{stdout(P-E)}} {{stdout(E)}}', {}), ('E', './e', big), ('V', './v', big), ('P-V', './p {{stdout(V)}}', {})]
        self.assertEqual(self.plan(self.prepare(solvers)), ([['EA'], ['EB'], ['VA'], ['VB'], ['P-EA', 'Q-EA'], ['P-EB', 'Q-EB'], ['P-VA'], ['P-VB']],
                                                            [[], [], [], [], [0], [1], [2], [3]]))
        self.assertEqual(self.plan(self.prepare(solvers, batch_size=2)), ([['EA', 'EB'], ['VA', 'VB'], ['P-EA', 'Q-EA'], ['P-EB', 'Q-EB'], ['P-VA', 'P-VB']], [[], [], [0], [0], [1]]))
        job = self.prepare(solvers, batch_size=2)
        self.assertIn('DEPENDS_ON=(\n  1\n)', (job / 'plans/batch_000004.sh').read_text())
        self.assertNotIn('DEPENDS_ON', (job / 'plans/batch_000000.sh').read_text())
        inputs = [json.loads(line).get('inputs') for line in (job / 'manifest.jsonl').read_text().splitlines()]
        self.assertEqual([item.get('batch') for item in inputs[2]], [None, 0])  # Q-E on A: P-E is in its own batch, E in batch 0.

    def test_settings_that_change_back_make_a_third_stage(self):
        big = dict(cores=2)
        solvers = [('A', './a', big), ('B', './b {{stdout(A)}}', {}), ('C', './c {{stdout(B)}} {{stdout(A)}}', big), ('D', './d', big)]
        batches, dependencies = self.plan(self.prepare(solvers, problems=('A.p',), batch_size=9))
        self.assertEqual((batches, dependencies), ([['AA', 'DA'], ['BA'], ['CA']], [[], [0], [0, 1]]))

    def test_without_links_nothing_waits(self):
        self.assertEqual(self.plan(self.prepare([('A', './a', {}), ('B', './b', dict(cores=2))])), ([['AA'], ['AB'], ['BA'], ['BB']], None))

    def test_results_of_an_earlier_batch(self):
        self.script('prove', 'echo "SZS status Theorem"; echo step 1')
        self.script('check', 'cat "$2"; echo "SZS status $1"')
        job = self.prepare([('P', './check {{data(E,status)}} {{stdout(E)}}', {}), ('E', './prove', dict(cores=2))], problems=('A.p',))
        with unittest.mock.patch.dict(os.environ, SLURMY_WAIT_SECONDS='1'):
            result, row = self.call(job, 0, 1)
            self.assertIn('E has no complete result', result.stderr); self.assertIsNone(row)
        self.call(job, 1, 0)
        result, row = self.call(job, 0, 1)
        self.assertEqual((row['complete'], json.loads(row['postprocess_data'])['status']), ('true', 'Theorem'), result.stderr)

    def test_impossible_links_are_refused(self):
        a = ('A', './a', {})
        for solvers, message in (
                ([a, ('B', './b {{stdout(X)}}', {})], 'refers to the solver X, which'), ([a, ('B', './b {{stdout(a)}}', {})], 'Did you mean A'),
                ([('A', './a {{stdout(A)}}', {})], 'its own results'), ([('A', './a {{stdout(B)}}', {}), ('B', './b {{stdout(A)}}', {})], 'in a circle: A, B'),
                ([a, ('B', './b {{stdout(*)}}', {})], 'only for the solvers of a workflow')):
            with self.subTest(message=message), self.assertRaisesRegex(SlurmyError, message):
                self.prepare(solvers)

    def call(self, job, task, batch):
        for folder in ('results/index', 'progress'):
            (job / folder).mkdir(parents=True, exist_ok=True)
        mirrored = job / 'rootfs' / str(self.tools).lstrip('/')
        if not mirrored.exists():
            mirrored.parent.mkdir(parents=True); mirrored.symlink_to(self.tools)
        result = subprocess.run(['bash', str(job / 'call.sh'), str(task), str(batch)], env={**os.environ, 'JOB_DIR': str(job)}, capture_output=True, text=True, timeout=30)
        path = job / f'results/batch_{batch:06d}_task_{task:09d}.csv'
        row = next(csv.DictReader(path.open(newline=''))) if path.is_file() else None
        return result, row

    def test_a_checker_reads_the_status_and_the_proof(self):
        # The note tries to run a command and to be several arguments.
        self.script('prove', 'echo "SZS status Theorem"; echo "SZS output start Proof"; echo "step 1"; echo "SZS output end Proof"\n'
                             'echo "SZS data note = a  b; touch $PWD/hacked \\$(touch $PWD/hacked) \\"x\\" * $PWD"; echo warning >&2')
        self.script('check', '[[ $# == 6 ]] || { echo "wrong number of arguments: $#"; exit; }\n'
                             'echo "SZS data seen = $1|$2|$3|$4"; grep -q "step 1" "$5" && [[ "$(cat "$6")" == warning ]] && echo "SZS status Success"')
        self.script('post.py', '')
        (self.tools / 'post.py').write_text('import sys\nfor line in open(sys.argv[1]): print(line, end="")\n')
        post = dict(postprocessor_mode='custom', postprocessor_directory=str(self.tools), postprocessor_command='python3 post.py {{stdout}} {{stderr}}', postprocessor_timeout=20)
        job = self.prepare([('Checker', './check {{data(P,status)}} {{data(P,output)}} {{data(P,missing)}} {{data(P,note)}} {{stdout(P)}} {{stderr(P)}}', post),
                            ('P', './prove', post)], problems=('A.p',))
        self.assertEqual(self.batches(job), [[1, 0]])
        result, row = self.call(job, 0, 0)  # Before the prover: nothing is recorded, so that Resume runs it later.
        self.assertEqual(result.returncode, 1); self.assertIsNone(row); self.assertIn('P has no complete result', result.stderr)
        result, row = self.call(job, 1, 0); self.assertEqual(result.returncode, 0, result.stderr)
        result, row = self.call(job, 0, 0); self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(row['szs_status'], 'Success', row)
        self.assertTrue(json.loads(row['postprocess_data'])['seen'].startswith('Theorem|Proof||a  b; touch '))
        self.assertFalse((self.tools / 'hacked').exists())


if __name__ == '__main__':
    unittest.main()
