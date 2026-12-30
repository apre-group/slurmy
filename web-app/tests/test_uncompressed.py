"""Uncompressed problem archives: a visible folder with recognisable names, and the move from the older hidden one."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import slurmy_archives as archives
from slurmy_web import uncompressed, workflows


def make_archive(path, files):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, 'w:gz') as output:
        for name, text in files.items():
            member = tarfile.TarInfo(name); member.size = len(text)
            output.addfile(member, io.BytesIO(text.encode()))
    return path


class UncompressedTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.runs = self.root / 'workflows/my-workflows'
        self.legacy, self.new = self.runs / '.problem-archives', self.root / 'workflows/uncompressed-problems'
        self.runs.mkdir(parents=True)
        for target, name, value in ((archives, 'UNCOMPRESSED', self.new), (uncompressed, 'LEGACY', self.legacy),
                                    (workflows, 'USER_RUNS', self.runs), (workflows, 'DELETED', self.runs / '.deleted-workflows')):
            change = patch.object(target, name, value); change.start(); self.addCleanup(change.stop)

    def test_folders_are_named_after_the_archive_and_its_version(self):
        path = make_archive(self.root / 'My Problems.tar.gz', {'Problems/A.p': 'a'})
        first = archives.archive_problems(path)[0]
        self.assertRegex(str(first.relative_to(self.new)), r'^My_Problems-[0-9a-f]{8}/Problems/A\.p$')
        self.assertEqual(first.read_text(), 'a')
        self.assertEqual(archives.archive_problems(path)[0], first)
        make_archive(path, {'Problems/A.p': 'changed'}); os.utime(path, (1, 1))
        second = archives.archive_problems(path)[0]
        self.assertNotEqual(first, second); self.assertEqual((first.read_text(), second.read_text()), ('a', 'changed'))

    def test_move_from_the_hidden_folder_updates_workflows_and_keeps_times(self):
        path = make_archive(self.root / 'Mine.tgz', {'A.p': 'a'})
        code = archives.uncompressed_code(path, (), 'Problem')
        other = '0123456789abcdef0123'
        for name in (code[:20], other):
            (self.legacy / name).mkdir(parents=True); (self.legacy / name / 'A.p').write_text('a')
        (self.legacy / code[:20] / '.complete').write_text(''); (self.legacy / code[:20] / '.members.json').write_text('["A.p"]')
        folder = self.runs / 'demo'; bundles = folder / 'submit.sh.files/call-bundles'; bundles.mkdir(parents=True)
        archived = workflows.DELETED / 'old-1'; archived.mkdir(parents=True)
        used, unknown = f'workflows/my-workflows/.problem-archives/{code[:20]}/A.p', f'workflows/my-workflows/.problem-archives/{other}/A.p'
        for place in (folder, archived):
            (place / 'Makefile').write_text('')
        (folder / 'workflow.json').write_text(json.dumps(dict(mode='interactive', globs=[str(path)], configurations=[], resources=[])))
        (archived / 'workflow.json').write_text('unreadable')
        pairs = folder / 'solver-problem-pairs.csv'; pairs.write_text(f'problem\nslurmy:{used}\n/x/{unknown}\n'); os.utime(pairs, (1000, 1000))
        (archived / 'solver-problem-pairs.csv').write_text(f'problem\nslurmy:{unknown}\n')
        make_archive(bundles / 'batch_000000.tar.gz', {'0/solver.sh': f'./run "$JOB_DIR/rootfs/x/{used}"'})
        with redirect_stdout(io.StringIO()):
            uncompressed.migrate()
        name = archives.uncompressed_name(path, code)
        self.assertEqual(name, 'Mine-' + code[:8])
        self.assertFalse(self.legacy.exists())
        self.assertEqual(sorted(item.name for item in self.new.iterdir()), sorted([name, 'earlier-01234567']))
        self.assertEqual(pairs.read_text(), f'problem\nslurmy:workflows/uncompressed-problems/{name}/A.p\n/x/workflows/uncompressed-problems/earlier-01234567/A.p\n')
        self.assertEqual(pairs.stat().st_mtime, 1000)  # Nothing prepared becomes out of date.
        self.assertIn('earlier-01234567/A.p', (archived / 'solver-problem-pairs.csv').read_text())
        with tarfile.open(bundles / 'batch_000000.tar.gz') as bundle:
            self.assertIn(f'uncompressed-problems/{name}/A.p', bundle.extractfile('0/solver.sh').read().decode())
        self.assertEqual(archives.archive_problems(path), [self.new / name / 'A.p'])  # Not unpacked again.
        uncompressed.migrate()  # Nothing left to do.

    def test_a_failed_move_does_not_stop_slurmy(self):
        self.legacy.mkdir(parents=True)
        with patch.object(uncompressed, '_workflow_folders', side_effect=OSError('no access')), redirect_stderr(io.StringIO()) as output:
            uncompressed.migrate()
        self.assertIn('no access', output.getvalue()); self.assertTrue(self.legacy.is_dir())


if __name__ == '__main__':
    unittest.main()
