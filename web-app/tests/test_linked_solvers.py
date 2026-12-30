"""Solvers that use each other's results, in the editor and when saving."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
from pathlib import Path
import unittest

from slurmy_web import workflows

BUILDER = Path(__file__).parents[1] / 'slurmy_web/static/builder.js'


class LinkedSolverTests(unittest.TestCase):
    def test_pattern_is_defined_before_a_saved_workflow_is_filled_in(self):
        source = BUILDER.read_text()
        self.assertLess(source.index('const RESULT_OF='), source.index('for(const values of initial.configurations'))

    def test_groups_and_mistakes(self):
        solver = lambda name, command, **extra: dict(solver_name=name, command=command, **extra)
        self.assertEqual(workflows.linked_solvers([solver('B', './b {{stdout(A)}}'), solver('C', './c'), solver('A', './a')]), [[2, 0]])
        with self.assertRaisesRegex(ValueError, 'does not have'):
            workflows.linked_solvers([solver('B', './b {{stdout(A)}}')])
        with self.assertRaisesRegex(ValueError, 'physical cores'):
            workflows.linked_solvers([solver('B', './b {{stdout(A)}}', cores=2), solver('A', './a')])


if __name__ == '__main__':
    unittest.main()
