"""Local browsing opens the system's file dialog when one exists, otherwise Slurmy's own browser."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import subprocess
import unittest
from unittest.mock import patch

from slurmy_web import native_picker as picker


def done(stdout='', code=0, stderr=''):
    return subprocess.CompletedProcess([], code, stdout, stderr)


class NativePickerTests(unittest.TestCase):
    def test_macos_panel_returns_the_path_and_cancel_is_not_an_error(self):
        with patch.object(picker.sys, 'platform', 'darwin'), patch.object(picker.subprocess, 'run', return_value=done('/Users/me/E\n')) as run:
            self.assertEqual(picker.pick('directory', '/Users/me', 'Choose: Solver root directory')['path'], '/Users/me/E')
        self.assertEqual(run.call_args[0][0][:3], ['osascript', '-l', 'JavaScript'])
        with patch.object(picker.sys, 'platform', 'darwin'), patch.object(picker.subprocess, 'run', return_value=done('\n')):
            self.assertEqual(picker.pick('file'), {'cancelled': True})

    def test_macos_falls_back_to_applescript_when_the_panel_fails(self):
        answers = iter([done(code=1, stderr='panel refused'), done('/Users/me/run.sh\n')])
        with patch.object(picker.sys, 'platform', 'darwin'), patch.object(picker.subprocess, 'run', side_effect=lambda *a, **k: next(answers)) as run:
            self.assertEqual(picker.pick('file')['path'], '/Users/me/run.sh')
        self.assertEqual(run.call_args_list[1][0][0][:2], ['osascript', '-e'])

    def test_linux_without_a_desktop_or_under_wsl_is_unavailable(self):
        with patch.object(picker.sys, 'platform', 'linux'), patch.dict('os.environ', {'DISPLAY': '', 'WAYLAND_DISPLAY': ''}):
            self.assertTrue(picker.pick('file')['unavailable'])
        with patch.object(picker.sys, 'platform', 'linux'), patch.dict('os.environ', {'WSL_DISTRO_NAME': 'Ubuntu', 'DISPLAY': ':0'}):
            self.assertTrue(picker.pick('file')['unavailable'])

    def test_unknown_kind_is_rejected(self):
        with self.assertRaises(ValueError):
            picker.pick('everything')


if __name__ == '__main__':
    unittest.main()
