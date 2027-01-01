"""The table of solutions, and of what the solvers that follow say of them."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
from types import SimpleNamespace as NS
import unittest

from slurmy_web import app as app_module, pairs_table
from slurmy_web.following import followers, following_table
from slurmy_web.monitor import TaskDefinition


def result(szs='', status='ok'):
    return NS(postprocess_status='', postprocess_data={}, szs_status=szs, status=status, cpu_seconds=1.0, wall_seconds=1.0)


class FollowingSolversTests(unittest.TestCase):
    def matrix(self, solvers):
        """SOLVERS: for each name, the solvers it uses and its statuses for the problems A, B, C, …"""
        tasks, results = {}, {}
        for name, (uses, *statuses) in solvers.items():
            for problem, status in zip('ABCDEF', statuses):
                task = len(tasks)
                tasks[task] = TaskDefinition(task, solver=name, problem=f'/T/{problem}.p', uses=tuple(uses))
                if status:
                    results[task] = result(status=status) if status == 'time-limit' else result(status)
        return pairs_table.pair_matrix(NS(tasks=tasks, results=results, call_progress={}, metadata={}))

    def checked(self):
        return self.matrix({'LP-GDV-E': (['GDV-E', 'E'], 'VerifiedGood', 'VerifiedGood', None, 'VerifiedBad'), 'GDV-E': (['E'], 'VerifiedGood', 'VerifiedBad', 'VerifiedGood', 'VerifiedBad'),
                            'E': ([], 'Theorem', 'Theorem', 'Unsatisfiable', 'time-limit'), 'V': ([], 'time-limit', 'Theorem', 'GaveUp', 'GaveUp'),
                            'GDV-V': (['V'], 'VerifiedBad', 'time-limit', 'VerifiedBad', 'VerifiedBad'), 'Other': ([], 'Theorem', 'Theorem', 'Theorem', 'Theorem')})

    def test_counts_are_of_the_solved_problems(self):
        matrix = self.checked()
        self.assertEqual(followers(matrix), {'E': ['GDV-E', 'LP-GDV-E'], 'V': ['GDV-V']})
        table = following_table(matrix)
        self.assertEqual(table['columns'], ['GDV', 'LP'])
        shown = {row['solver']: (row['solutions'], [cell and (cell['solver'], ', '.join(f"{item['count']} {item['short']}" for item in cell['counts'])) for cell in row['cells']]) for row in table['rows']}
        self.assertEqual(shown, {'E': (3, [('GDV-E', '2 VSG, 1 VSB'), ('LP-GDV-E', '2 VSG, 1 INP')]), 'V': (1, [('GDV-V', '1 TMO (limiter)'), None])})

    def test_a_count_gives_its_problems(self):
        matrix, app = self.checked(), app_module.Flask('test')
        def problems(query):
            with app.test_request_context('/?' + query):
                return [path[-3] for path in pairs_table.following_problems(matrix, matrix['problems'])]
        self.assertEqual(problems('solved=E'), ['A', 'B', 'C'])
        self.assertEqual(problems('solved=E&by=GDV-E&bylabel=VerifiedBad&byorigin=solver'), ['B'])  # Not D, which E did not solve.
        self.assertEqual(problems('solved=E&by=LP-GDV-E&bylabel=Not finished&byorigin='), ['C'])
        self.assertEqual(problems('solved=X'), [])
        self.assertEqual(problems(''), ['A', 'B', 'C', 'D'])

    def test_a_solver_that_compares_several_is_in_each_row(self):
        matrix = self.matrix({'E': ([], 'Theorem'), 'V': ([], 'Theorem'), 'Compare': (['E', 'V'], 'Success')})
        table = following_table(matrix)
        self.assertEqual((table['columns'], [row['solver'] for row in table['rows']]), (['Compare'], ['E', 'V']))

    def test_no_table_without_solvers_that_follow(self):
        self.assertEqual(following_table(self.matrix({'E': ([], 'Theorem'), 'V': ([], 'Theorem')}))['rows'], [])


if __name__ == '__main__':
    unittest.main()
