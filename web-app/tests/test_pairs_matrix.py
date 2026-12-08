"""The Solver-Problem Pairs Table: problems × solvers with status, CPU and wall time."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import slurmy_web as web
from slurmy_web.app import pair_matrix, problem_name


def result(szs='', status='ok', cpu=1.0, wall=0.5):
    return NS(postprocess_status='', postprocess_data={}, szs_status=szs, status=status, cpu_seconds=cpu, wall_seconds=wall)


class PairsMatrixTests(unittest.TestCase):
    def matrix(self):
        pairs = [('E', '/T/B.p'), ('V', '/T/B.p'), ('E', '/T/A.p'), ('V', '/T/A.p'), ('E', '/T/C.p'), ('V', '/T/C.p')]
        tasks = {i: NS(solver=s, problem=p) for i, (s, p) in enumerate(pairs)}
        results = {0: result('Theorem'), 1: result('Theorem'), 2: result('GaveUp'),
                   3: result(status='time-limit', cpu=60, wall=60), 4: result('Satisfiable')}
        return pair_matrix(NS(tasks=tasks, results=results, call_progress={5: NS(state='running')}))

    def test_solvers_by_success_and_problems_in_workflow_order(self):
        matrix = self.matrix()
        self.assertEqual(list(zip(matrix['solvers'], matrix['success'])), [('E', 2), ('V', 1)])
        self.assertEqual([problem_name(p) for p in matrix['problems']], ['B.p', 'A.p', 'C.p'])

    def test_cells_hold_status_cpu_and_wall(self):
        cells = self.matrix()['cells']
        self.assertEqual({k: cells[('/T/A.p', s)][k] for s in ['V'] for k in ('code', 'cpu', 'wall', 'success')},
                         dict(code='TMO', cpu=60, wall=60, success=False))
        self.assertEqual(cells[('/T/B.p', 'E')]['code'], 'THM')
        self.assertEqual(cells[('/T/C.p', 'V')]['code'], 'running')
        self.assertFalse(cells[('/T/C.p', 'V')]['finished']); self.assertTrue(cells[('/T/A.p', 'E')]['finished'])
        self.assertEqual(problem_name('tptp:/share/TPTP/Problems/COM/COM180^1.p'), 'COM180^1.p')

    def test_section_sits_before_the_solver_problem_pairs(self):
        with patch.object(web.workflows, 'migrate_user_runs'):
            app = web.create_app()
        html = app.test_client().get('/jobs/example?host=local').text
        self.assertIn('<details id="pairs-matrix" class="panel"><summary>Solver-Problem Pairs Table</summary>', html)
        self.assertLess(html.index('id="pairs-matrix"'), html.index('id="remote-data"'))
        self.assertIn('>Sort problems by name</button>', html)


    def test_interrupted_pairs_are_szs_stopped(self):
        from slurmy_web.app import call_outcome
        stopped = result(status='interrupted')
        self.assertEqual(call_outcome(stopped), ('Stopped', 'controller'))
        matrix = pair_matrix(NS(tasks={0: NS(solver='V', problem='/T/A.p')}, results={0: stopped}, call_progress={}))
        self.assertEqual(matrix['cells'][('/T/A.p', 'V')]['code'], 'STP')


if __name__ == '__main__':
    unittest.main()
