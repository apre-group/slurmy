"""Open the operating system's own file dialog on this computer and return the chosen path.

The Slurmy server runs on the user's computer, so it can show a native dialog
(macOS: an NSOpenPanel through osascript; Linux desktops: zenity or kdialog) and
hand back the full path, which a browser's own file picker never reveals.
Anything unavailable (WSL, no desktop session, no dialog tool, an error) is
reported as unavailable so the page falls back to Slurmy's built-in browser.
"""
from __future__ import annotations

import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

KINDS = {'directory', 'file', 'any'}
TIMEOUT = 1800  # a dialog may stay open while the user looks around

# JavaScript for Automation: one panel that can allow files, folders or both.
_JXA = r'''
ObjC.import('AppKit');
function run(argv) {
  var kind = argv[0], start = argv[1], title = argv[2];
  var app = $.NSApplication.sharedApplication;
  app.setActivationPolicy($.NSApplicationActivationPolicyAccessory);
  var panel = $.NSOpenPanel.openPanel;
  panel.setCanChooseFiles(kind !== 'directory');
  panel.setCanChooseDirectories(kind !== 'file');
  panel.setAllowsMultipleSelection(false);
  panel.setCanCreateDirectories(false);
  panel.setResolvesAliases(true);
  if (title) { panel.setMessage($(title)); }
  if (start) { panel.setDirectoryURL($.NSURL.fileURLWithPath($(start))); }
  app.activateIgnoringOtherApps(true);
  if (panel.runModal != $.NSModalResponseOK) { return ''; }
  return ObjC.unwrap(panel.URLs.objectAtIndex(0).path);
}
'''

# Plain AppleScript fallback (files or folders, not both).
_APPLESCRIPT = r'''
on run argv
  set kind to item 1 of argv
  set startPath to item 2 of argv
  set prompt to item 3 of argv
  try
    if kind is "directory" then
      if startPath is "" then
        set chosen to choose folder with prompt prompt
      else
        set chosen to choose folder with prompt prompt default location (POSIX file startPath)
      end if
    else
      if startPath is "" then
        set chosen to choose file with prompt prompt
      else
        set chosen to choose file with prompt prompt default location (POSIX file startPath)
      end if
    end if
    return POSIX path of chosen
  on error number -128
    return ""
  end try
end run
'''


def _start_directory(start: str) -> str:
    """The nearest existing folder at or above the requested start, or the home folder."""
    try:
        path = Path(start).expanduser() if start else Path.home()
        while not path.is_dir() and path != path.parent:
            path = path.parent
        return str(path if path.is_dir() else Path.home())
    except (OSError, RuntimeError):
        return str(Path.home())


def _finish(result: subprocess.CompletedProcess, cancel_codes=(1,)) -> dict:
    chosen = result.stdout.strip()
    if result.returncode == 0 and chosen:
        return dict(path=chosen.rstrip('/') or '/')
    if result.returncode == 0 or result.returncode in cancel_codes:
        return dict(cancelled=True)
    return dict(unavailable=True, reason=(result.stderr.strip() or 'The file dialog failed.')[:300])


def _macos(kind: str, start: str, title: str) -> dict:
    try:
        panel = subprocess.run(['osascript', '-l', 'JavaScript', '-e', _JXA, kind, start, title],
                               capture_output=True, text=True, timeout=TIMEOUT, check=False)
        if panel.returncode == 0:
            return _finish(panel)
        # Older systems or a refused panel: plain AppleScript (files or folders, not both).
        script = subprocess.run(['osascript', '-e', _APPLESCRIPT, 'directory' if kind == 'directory' else 'file', start, title],
                                capture_output=True, text=True, timeout=TIMEOUT, check=False)
        return _finish(script, cancel_codes=())
    except subprocess.TimeoutExpired:
        return dict(cancelled=True)
    except OSError as error:
        return dict(unavailable=True, reason=str(error))


def _linux(kind: str, start: str, title: str) -> dict:
    if 'microsoft' in platform.release().lower() or os.environ.get('WSL_DISTRO_NAME'):
        return dict(unavailable=True, reason='Native dialogs are not used under WSL.')
    if not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):
        return dict(unavailable=True, reason='No desktop session for a dialog.')
    if kind == 'any':
        # GTK and KDE dialogs pick files or folders, not both; problem sources use the built-in browser.
        return dict(unavailable=True, reason='This dialog cannot offer both files and folders.')
    try:
        if shutil.which('zenity'):
            command = ['zenity', '--file-selection', '--title', title or 'Choose', '--filename', start.rstrip('/') + '/']
            if kind == 'directory':
                command.append('--directory')
            return _finish(subprocess.run(command, capture_output=True, text=True, timeout=TIMEOUT, check=False))
        if shutil.which('kdialog'):
            flag = '--getexistingdirectory' if kind == 'directory' else '--getopenfilename'
            command = ['kdialog', '--title', title or 'Choose', flag, start]
            return _finish(subprocess.run(command, capture_output=True, text=True, timeout=TIMEOUT, check=False))
    except subprocess.TimeoutExpired:
        return dict(cancelled=True)
    except OSError as error:
        return dict(unavailable=True, reason=str(error))
    return dict(unavailable=True, reason='Neither zenity nor kdialog is installed.')


def pick(kind: str, start: str = '', title: str = '') -> dict:
    """Return {'path': ...}, {'cancelled': True} or {'unavailable': True, 'reason': ...}."""
    if kind not in KINDS:
        raise ValueError('Choose a file, a folder, or either.')
    title = str(title or '')[:200]
    start = _start_directory(str(start or ''))
    if sys.platform == 'darwin':
        result = _macos(kind, start, title)
    elif sys.platform.startswith('linux'):
        result = _linux(kind, start, title)
    else:
        return dict(unavailable=True, reason='No native file dialog on this platform.')
    if 'path' in result:
        result['directory'] = os.path.isdir(result['path'])
    return result
