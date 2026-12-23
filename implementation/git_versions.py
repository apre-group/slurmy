"""Record which git commit a job's solvers, problems and axioms came from.

Slurmy only reads the clones: it never fetches, updates or changes them. Folders that
are not in a git clone, and computers without git, simply have nothing recorded.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
from urllib.parse import urlsplit, urlunsplit

REPO = Path(__file__).resolve().parents[1]


def _git(top, *arguments, timeout=30):
    # Never write to the clone, ask for a password, or run a program its config names.
    environment = {**{key: value for key, value in os.environ.items() if not key.startswith('GIT_')},
                   'GIT_OPTIONAL_LOCKS': '0', 'GIT_TERMINAL_PROMPT': '0', 'LC_ALL': 'C'}
    try:
        return subprocess.run(['git', '-c', 'core.fsmonitor=false', '-C', str(top), *arguments], env=environment,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, errors='replace',
                              timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _output(top, *arguments):
    result = _git(top, *arguments)
    return result.stdout.strip() if result is not None and result.returncode == 0 else ''


def clean_url(url: str) -> str:
    """A remote's address without any user name, password or token in it."""
    if '://' not in url:
        return url
    try:
        parts = urlsplit(url)
        host = parts.netloc.rpartition('@')[2]
        return urlunsplit((parts.scheme, host, parts.path, '', ''))
    except ValueError:
        return ''


class Clones:
    """Finds the clone a path belongs to, looking at each folder and each clone once."""

    def __init__(self):
        self.tops, self.commits = {}, {}

    def top(self, folder: Path) -> Path | None:
        visited, found = [], None
        for candidate in (folder, *folder.parents):
            if candidate in self.tops:
                found = self.tops[candidate]
                break
            visited.append(candidate)
            if (candidate / '.git').exists():
                found = candidate
                break
        self.tops.update(dict.fromkeys(visited, found))
        return found

    def version(self, top: Path) -> dict | None:
        if top not in self.commits:
            commit = _output(top, 'rev-parse', '--verify', 'HEAD')
            self.commits[top] = dict(commit=commit, tag=_output(top, 'describe', '--tags', '--exact-match', 'HEAD'),
                                     branch=_output(top, 'symbolic-ref', '--quiet', '--short', 'HEAD'),
                                     repository=clean_url(_output(top, 'remote', 'get-url', 'origin'))) if commit else None
        return self.commits[top]


def _changes(top: Path, folders) -> bool | None:
    """Are there uncommitted changes, or files git does not know, in FOLDERS? None if unknown."""
    folders = sorted({str(folder) for folder in folders})
    result = _git(top, 'status', '--porcelain', '--', *(folders if len(folders) <= 200 else [str(top)]), timeout=120)
    return bool(result.stdout.strip()) if result is not None and result.returncode == 0 else None


def collect(solvers: dict[str, set], problems=(), axioms=()) -> list[dict]:
    """SOLVERS maps each solver's name to its folders; PROBLEMS and AXIOMS are files."""
    clones, found = Clones(), {}

    def add(kind, name, folder, files=0):
        try:
            folder = Path(folder).resolve()
        except OSError:
            return
        top = clones.top(folder)
        if top is None or clones.version(top) is None:
            return
        entry = found.setdefault((kind, name, top), dict(folders=set(), files=0))
        entry['folders'].add(folder)
        entry['files'] += files

    for name, folders in solvers.items():
        for folder in folders:
            add('solver', name, folder)
    for kind, files in (('problems', problems), ('axioms', axioms)):
        parents = {}
        for path in files:
            parent = Path(path).parent
            parents[parent] = parents.get(parent, 0) + 1
        for parent, count in parents.items():
            add(kind, '', parent, count)

    records = []
    for (kind, name, top), entry in found.items():
        folders = entry['folders']
        if top == REPO:
            # Slurmy is itself a clone. Folders its git ignores (your workflows, unpacked
            # archives) are not part of it, so its commit says nothing about them.
            folders = {folder for folder in folders if (result := _git(top, 'check-ignore', '-q', str(folder))) is None or result.returncode != 0}
            if not folders:
                continue
        records.append(dict(kind=kind, name=name, folder=str(top), **clones.version(top), changes=_changes(top, folders),
                            **({'files': entry['files']} if entry['files'] else {})))
    return records


def describe(record: dict) -> str:
    what = f"solver {record['name']}" if record['kind'] == 'solver' else f"{record['files']} {record['kind'].removesuffix('s')} file{'' if record['files'] == 1 else 's'}"
    label = record['tag'] or record['branch']
    state = {True: ', with uncommitted changes', False: '', None: ', changes unknown'}[record['changes']]
    return f"Git version of {what}: {record['commit'][:12]}{f' ({label})' if label else ''}{state}, {record['repository'] or record['folder']}"
