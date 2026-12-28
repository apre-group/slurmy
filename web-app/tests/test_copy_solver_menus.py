"""The editor's copy menus list workflows in the order of the Workflows page."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from slurmy_web import app as app_module, workflows


class CopySolverMenuTests(unittest.TestCase):
    def test_workflows_are_in_the_order_of_the_workflows_page(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(workflows, 'USER_RUNS', Path(folder)), \
                patch.object(workflows, 'migrate_user_runs'):
            for name in ('zeta', 'Beta_run', 'alpha'):
                (Path(folder) / name).mkdir(); (Path(folder) / name / 'Makefile').write_text('')
            client = app_module.create_app().test_client()
            listed = [item['directory'] for item in client.get('/api/solver-configurations?host=local').get_json()['workflows']]
            page = client.get('/workflows?host=local').get_data(as_text=True)
        cards = [directory for directory in re.findall(r'class="[^"]*duplicate-workflow-card[^"]*"[^>]*data-directory="([^"]+)"', page)]
        self.assertGreater(len(cards), 3)
        self.assertEqual(listed, cards)
        # Alphabetical, ignoring case.
        self.assertEqual([Path(directory).name for directory in cards[:3]], ['alpha', 'Beta_run', 'zeta'])

    def test_solvers_to_copy_are_sorted_like_the_solver_list(self):
        source = (Path(__file__).parents[1] / 'slurmy_web/static/builder.js').read_text()
        self.assertIn("copyChoices=shortPaths(data.configurations||[]).sort((a,b)=>compareSolverNames(", source)


if __name__ == '__main__':
    unittest.main()
