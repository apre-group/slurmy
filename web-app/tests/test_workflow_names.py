"""Workflow names: letters, digits, hyphens and underscores, as typed; names that
differ only in letter case count as the same (macOS folders ignore case)."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from slurmy_web import workflows


class WorkflowNameTests(unittest.TestCase):
    def test_allowed_names(self):
        for name in ['demo', 'Demo-Workflow', 'LEO_II-tests', '2026_TPTP', 'a']:
            self.assertEqual(workflows.check_workflow_name(name), name)
        for name in ['', '-demo', '_demo', 'my workflow', 'a.b', 'ä', 'x' * 101, None]:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'letters, numbers, hyphens and underscores'):
                workflows.check_workflow_name(name)

    def test_taken_ignores_case_but_not_the_workflow_itself(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(workflows, 'USER_RUNS', Path(folder)):
            (Path(folder) / 'Demo_Run').mkdir()
            self.assertEqual(workflows.workflow_name_taken('demo_run'), Path(folder) / 'Demo_Run')
            self.assertIsNone(workflows.workflow_name_taken('demo_run', source=Path(folder) / 'Demo_Run'))
            self.assertIsNone(workflows.workflow_name_taken('other'))

    def test_copy_refuses_a_name_differing_only_in_case(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(workflows, 'USER_RUNS', Path(folder)):
            (Path(folder) / 'Demo').mkdir()
            with patch.object(workflows, 'decisions', return_value={}), self.assertRaisesRegex(ValueError, 'already exists'):
                workflows.duplicate(Path(folder) / 'Demo', 'demo')

    def test_case_only_folder_rename_goes_through_a_temporary_name(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'demo'; source.mkdir(); (source / 'file').write_text('x')
            seen = []
            original = Path.rename
            def rename(path, target):
                seen.append((path.name, Path(target).name)); return original(path, target)
            with patch.object(Path, 'rename', rename):
                workflows.move_folder(source, Path(folder) / 'Demo')
            self.assertEqual(seen, [('demo', '.renaming-demo'), ('.renaming-demo', 'Demo')])
            self.assertEqual([p.name for p in Path(folder).iterdir()], ['Demo'])


if __name__ == '__main__':
    unittest.main()
