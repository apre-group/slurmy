"""slurmy: paths: expanded where a definition comes in, written back where it is saved."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import csv
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from slurmy import REPO, generate, path_at, read_builds
from slurmy_web import portable, slurmy_paths, workflows


class SlurmyPathTests(unittest.TestCase):
    def test_prefix_ignores_the_base_and_other_paths_are_unchanged(self):
        self.assertEqual(path_at('slurmy:workflows/a.p', Path('/elsewhere')), REPO / 'workflows/a.p')
        self.assertEqual(path_at('slurmy:/workflows/a.p', Path('/elsewhere')), REPO / 'workflows/a.p')
        self.assertEqual(path_at('a.p', Path('/elsewhere')), Path('/elsewhere/a.p'))
        self.assertEqual(slurmy_paths.contract_path(f'{REPO}-other/a.p'), f'{REPO}-other/a.p')
        self.assertEqual(slurmy_paths.contract_path('cluster:/share/a.p'), 'cluster:/share/a.p')

    def test_only_path_fields_change_and_the_round_trip_is_exact(self):
        data = dict(globs=[f'{REPO}/p/*.p', 'cluster:/c/*.p', '/q/*.p', None], limiter=f"'{REPO}/bin/limit' --x {{{{solver_command}}}}",
                    configurations=[dict(solver_directory=f'{REPO}/s', command=f'{REPO}/s/run {{{{problem}}}}', environment=f'LIB={REPO}/lib')],
                    resources=[dict(root=f'{REPO}/s', script=f'{REPO}/s/build.sh -j 4', commands=f'cd {REPO}/s')],
                    _previous_directories=[f'{REPO}/workflows/my-workflows/old'], limit=3)
        short = slurmy_paths.contract(data)
        self.assertEqual(short['globs'], ['slurmy:p/*.p', 'cluster:/c/*.p', '/q/*.p', None])
        self.assertEqual(short['limiter'], 'slurmy:bin/limit --x {{solver_command}}')
        self.assertEqual(short['resources'][0], dict(root='slurmy:s', script='slurmy:s/build.sh -j 4', commands=f'cd {REPO}/s'))
        self.assertEqual(short['configurations'][0], dict(solver_directory='slurmy:s', command=f'{REPO}/s/run {{{{problem}}}}', environment=f'LIB={REPO}/lib'))
        self.assertEqual(short['_previous_directories'], data['_previous_directories'])
        self.assertEqual(slurmy_paths.expand(short), {**data, 'limiter': data['limiter'].replace("'", '')})

    def test_pages_and_messages_show_the_short_form(self):
        from slurmy_web.app import create_app
        client = create_app().test_client()
        example = next(path for path in sorted((REPO / 'workflows/example-workflows').iterdir()) if (path / 'Makefile').is_file())
        page = client.get('/workflow', query_string=dict(directory=str(example), host='testcluster')).get_data(as_text=True)
        self.assertIn(f'title="{example}">slurmy:workflows/example-workflows/{example.name}</p>', page)
        self.assertIn('Relative paths start from <code>slurmy:', client.get('/new?host=testcluster').get_data(as_text=True))
        self.assertEqual(slurmy_paths.contract_text(f'Not an existing file: {REPO}/a.p, /x{REPO}/a.p'),
                         f'Not an existing file: slurmy:a.p, /x{REPO}/a.p')

    def test_executable_must_not_use_the_prefix(self):
        with self.assertRaisesRegex(ValueError, 'relative to the folder above'):
            workflows.validate_solver_command('slurmy:x/run', str(REPO), False, 'local')


class SavedWorkflowTests(unittest.TestCase):
    def setUp(self):
        # Inside Slurmy, as the user's own workflows are; a hidden folder, removed again.
        folder = tempfile.TemporaryDirectory(prefix='.test-slurmy-paths-', dir=REPO / 'web-app')
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        for name in ('solver', 'limiter', 'problems', 'runs'):
            (self.root / name).mkdir()
        for name in ('solver/run', 'limiter/limit'):
            (self.root / name).write_text('#!/bin/sh\n'); (self.root / name).chmod(0o755)
        (self.root / 'problems/A.p').write_text('fof(a,axiom,$true).\n')
        self.short = 'slurmy:' + str(self.root.relative_to(REPO))
        for name, value in (('USER_RUNS', self.root / 'runs'),):
            change = patch.object(workflows, name, value); change.start(); self.addCleanup(change.stop)

    def save(self, prefix):
        return workflows.save(dict(host='local', partition='local', name='demo', mode='interactive', batch_size=1, max_outstanding=1, limiter_mode='inline',
            building_mode='create', limiter=f'{prefix}/limiter/limit {{{{solver_command}}}}', globs=[f'{prefix}/problems/*.p'], axiom_globs=[],
            configurations=[dict(solver_name='S', solver_directory=f'{prefix}/solver', command='./run {{problem}}', cpu_limit=1, wc_limit=1,
                                 mem_limit='1GiB', cores=1, threads_per_core=1)],
            resources=[dict(role='solver', root=f'{prefix}/solver', source='', mode='none'),
                       dict(role='limiter', root=f'{prefix}/limiter', source='', mode='none')]))[0]

    def contents(self, directory):
        files = {path.name: path.read_text() for path in directory.iterdir() if path.is_file()}
        return {**files, 'workflow.json': {**json.loads(files['workflow.json']), '_created_at': 0}}

    def check(self, directory):
        files = {path.name: path.read_text() for path in directory.iterdir() if path.is_file()}
        for name in ('workflow.json', 'building.json', 'solvers.csv', 'solver-problem-pairs.csv', 'problem-globs.txt', 'resource-limiter.txt'):
            with self.subTest(file=name):
                self.assertNotIn(str(self.root) + '/', files[name]); self.assertIn(self.short, files[name])
        with (directory / 'solvers.csv').open(newline='') as stream:
            self.assertEqual(next(csv.DictReader(stream))['solver_directory'], self.short + '/solver')
        self.assertEqual(read_builds(directory / 'building.json')[0].root, self.root / 'solver')
        data = workflows.decisions(directory)
        self.assertEqual(data['globs'], [str(self.root / 'problems/*.p')])
        self.assertEqual(data['configurations'][0]['solver_directory'], str(self.root / 'solver'))

    def test_saved_files_are_short_whichever_way_the_paths_were_given(self):
        absolute = self.save(str(self.root)); self.check(absolute)
        first = self.contents(absolute)
        shutil.rmtree(absolute)
        short = self.save(self.short); self.check(short)
        self.assertEqual(self.contents(short), first)

    def test_copy_rename_and_files_saved_by_earlier_versions(self):
        directory = self.save(self.short)
        self.check(workflows.duplicate(directory, 'copy'))
        inside = directory / 'more'; inside.mkdir(); (inside / 'B.p').write_text('')
        data = json.loads((directory / 'workflow.json').read_text())
        data['globs'] = [f'{self.short}/runs/demo/more/*.p']
        (directory / 'workflow.json').write_text(json.dumps(data))
        (directory / 'problem-globs.txt').write_text(data['globs'][0] + '\n')
        renamed = workflows.rename_workflow(directory, 'other')
        self.assertEqual((renamed / 'problem-globs.txt').read_text(), f'{self.short}/runs/other/more/*.p\n')
        self.assertEqual(json.loads((renamed / 'workflow.json').read_text())['globs'], [f'{self.short}/runs/other/more/*.p'])
        for path in renamed.iterdir():  # Absolute paths, as before: still read correctly.
            if path.is_file(): path.write_text(path.read_text().replace(self.short, str(self.root)))
        self.assertEqual(workflows.decisions(renamed)['configurations'][0]['solver_directory'], str(self.root / 'solver'))

    def test_portable_export_import_and_command_line_preparation(self):
        directory = self.save(self.short)
        with portable.export_bundle(directory, 'local') as bundle:
            imported, count = portable.import_bundle(bundle, 'imported', selected_host='local')
        self.assertEqual(count, 1)
        self.assertNotIn('"' + str(self.root), (imported / 'workflow.json').read_text())
        self.assertIn(f'{self.short}/runs/imported/assets/', (imported / 'solver-problem-pairs.csv').read_text())
        self.assertTrue(Path(workflows.imported_rows(imported / 'solver-problem-pairs.csv')[0]['problem']).is_file())
        output = generate(directory / 'solver-problem-pairs.csv', directory / 'building.json', directory / 'resource-limiter.txt')
        self.assertNotIn('slurmy:', str(output))


if __name__ == '__main__':
    unittest.main()
