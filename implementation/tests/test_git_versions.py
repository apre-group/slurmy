"""Jobs record the git commit of solvers, problems and axioms that are in clones."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import git_versions


@unittest.skipUnless(shutil.which('git'), 'git is optional')
class GitVersionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.clone = self.root / 'Solver'
        (self.clone / 'bin').mkdir(parents=True); (self.clone / 'Problems').mkdir()
        (self.clone / 'bin/run').write_text('run'); (self.clone / 'Problems/a.p').write_text('a')
        (self.clone / '.gitignore').write_text('*.o\n')
        self.git('init', '-q'); self.git('add', '.'); self.git('commit', '-qm', 'first')
        self.git('tag', 'v1.0'); self.git('remote', 'add', 'origin', 'https://me:secret@example.org/solver.git')

    def git(self, *arguments):
        return subprocess.run(['git', '-c', 'user.name=T', '-c', 'user.email=t@example.org', '-c', 'commit.gpgsign=false', *arguments],
                              cwd=self.clone, check=True, capture_output=True, text=True).stdout.strip()

    def test_records_commit_tag_repository_and_changes_per_use(self):
        problem = self.clone / 'Problems/a.p'
        solver, problems = git_versions.collect({'S': {self.clone / 'bin'}}, [problem])
        self.assertEqual((solver['kind'], solver['name'], solver['tag'], solver['changes']), ('solver', 'S', 'v1.0', False))
        self.assertEqual(solver['commit'], self.git('rev-parse', 'HEAD'))
        # A password or token in the clone's address is never recorded.
        self.assertEqual(solver['repository'], 'https://example.org/solver.git')
        self.assertEqual((problems['kind'], problems['files'], problems['changes']), ('problems', 1, False))
        # Ignored files are not changes; only changes in the folders used count.
        (self.clone / 'bin/x.o').write_text('object')
        problem.write_text('changed')
        solver, problems = git_versions.collect({'S': {self.clone / 'bin'}}, [problem])
        self.assertEqual((solver['changes'], problems['changes']), (False, True))
        self.assertIn('with uncommitted changes', git_versions.describe(problems))

    def test_nothing_recorded_outside_clones_without_commits_or_without_git(self):
        plain = self.root / 'plain'; plain.mkdir()
        self.assertEqual(git_versions.collect({'S': {plain, '/cluster/only/path'}}), [])
        empty = self.root / 'empty'; empty.mkdir(); subprocess.run(['git', 'init', '-q', str(empty)], check=True)
        self.assertEqual(git_versions.collect({'S': {empty}}), [])
        with patch.object(git_versions.subprocess, 'run', side_effect=FileNotFoundError):
            self.assertEqual(git_versions.collect({'S': {self.clone}}), [])

    def test_folders_ignored_by_slurmys_own_clone_are_not_attributed_to_it(self):
        (self.clone / '.gitignore').write_text('mine/\n'); self.git('commit', '-qam', 'ignore')
        (self.clone / 'mine').mkdir()
        with patch.object(git_versions, 'REPO', self.clone):
            self.assertEqual(git_versions.collect({'S': {self.clone / 'mine'}}), [])
            self.assertEqual(len(git_versions.collect({'S': {self.clone / 'bin'}})), 1)

    def test_prepared_job_keeps_the_versions(self):
        import json
        from test_batching import SequentialBatchTests
        assets = SequentialBatchTests().prepare(self.clone, [(False, False)], 100)
        records = json.loads((assets / 'metadata.json').read_text())['git_versions']
        self.assertEqual({record['kind'] for record in records}, {'solver', 'problems'})
        self.assertTrue(all(record['tag'] == 'v1.0' for record in records))


if __name__ == '__main__':
    unittest.main()
