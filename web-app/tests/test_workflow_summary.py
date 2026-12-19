"""The Workflows page's overview of a workflow, from its saved files only."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import unittest
from unittest.mock import Mock, patch


class WorkflowSummaryTests(unittest.TestCase):
    def test_example_workflow_summary(self):
        from slurmy_web import app as app_module
        cache = Mock(); cache.peek.return_value = None
        with patch.object(app_module, 'SnapshotCache', return_value=cache), patch.object(app_module.workflows, 'migrate_user_runs'):
            app = app_module.create_app()
        app.config['COLLECTOR'] = Mock(side_effect=AssertionError('the overview never queries the cluster'))
        directory = app_module.workflows.REPO / 'workflows/example-workflows/example-e-and-vampire'
        data = app.test_client().get('/api/workflows/summary', query_string=dict(directory=str(directory), host='testcluster')).get_json()
        self.assertEqual(data['name'], 'example-e-and-vampire')
        self.assertTrue(data['example'])
        self.assertEqual([solver['name'] for solver in data['solvers']], ['E---3.5', 'Vampire---5.1.1'])
        self.assertEqual((data['solvers'][0]['wc'], data['solvers'][0]['cpu'], data['solvers'][0]['cores']), ('60', '480', '8'))
        self.assertEqual(len(data['problems']), 2)
        self.assertEqual(data['limiter'], 'runsolver')
        self.assertEqual((data['partition'], data['max_tasks'], data['account'], data['reservation']), ('cpu', '50', '', ''))
        self.assertFalse(data['jobs_known'])
        self.assertIn('/workflow?', data['url'])


if __name__ == '__main__':
    unittest.main()
