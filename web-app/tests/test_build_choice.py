"""The one menu for building a solver or the limiter, in the workflow editor."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import json
from pathlib import Path
import re
import shutil
import tempfile
import unittest
from unittest.mock import patch

import slurmy_web as web
from slurmy_web import app  # noqa: F401 -- loads web.workflows


class BuildChoiceTests(unittest.TestCase):
    """Solver and limiter builds are chosen in one menu, and laid out like Root Directory and Invocation."""

    def setUp(self):
        with patch.object(web.workflows, 'migrate_user_runs'):
            self.html = web.create_app().test_client().get('/new?host=local').get_data(as_text=True)

    def template(self, name):
        return re.search(rf'<template id="{name}">.*?</template>', self.html, re.S).group(0)

    def test_one_menu_with_four_choices(self):
        for name, what in [('configuration-template', 'solver root'), ('resource-template', 'limiter')]:
            menu = re.search(r'<select class="build-choice">.*?</select>', self.template(name)).group(0)
            self.assertEqual(re.findall(r'<option value="([\w-]+)">([^<]+)', menu), [
                ('none', f'No build — use the {what} as-is'),
                ('changed', 'Only build on first job or when source changes'),
                ('always', 'Build for every job'),
                ('build-only', 'Build and save (no job created)')])
        self.assertNotIn('Build on every run?', self.template('configuration-template'))

    def test_source_directory_is_above_the_invocation(self):
        card = self.template('configuration-template')
        build = card[card.index('data-solver-section="build"'):card.index('data-solver-section="limits"')]
        self.assertLess(build.index('>Source directory<'), build.index('>Invocation<'))
        self.assertRegex(build, r'<textarea name="build_script" rows="1" data-path="build-script"')
        self.assertNotIn('form-grid', build)
        self.assertNotIn('Build script (with arguments)', self.html)

    def test_workflow_page_offers_build_and_save_instead_of_a_job(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(web.workflows, 'migrate_user_runs'):
            source = web.workflows.REPO / 'workflows/example-workflows/example-vampire'
            path = Path(folder) / 'example'
            shutil.copytree(source, path)
            builds = json.loads((path / 'building.json').read_text())
            client = web.create_app().test_client()
            for policy, only in [('always', False), ('build-only', True)]:
                builds[0].update(recipe=str(source / 'x.sh'), artifact='vampire', build_policy=policy)
                (path / 'building.json').write_text(json.dumps(builds))
                with patch.object(web.workflows, 'USER_RUNS', Path(folder)):
                    page = client.get('/workflow', query_string=dict(host='local', directory=str(path))).get_data(as_text=True)
                self.assertEqual('type="button">Build and save</button>' in page, only)
                self.assertEqual('Dispatch prepared job</button>' in page, not only)


if __name__ == '__main__':
    unittest.main()
