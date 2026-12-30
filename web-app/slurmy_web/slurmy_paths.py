"""Paths inside the local Slurmy folder, written slurmy:… in saved workflows and in the editor.

Slurmy itself works with absolute paths: expand() turns slurmy: paths into them where a
definition comes in, and contract() and contract_file() turn them back where it is saved.
Solver commands, environment variables and Bash build commands are never changed.
"""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path
import re
import shlex

from slurmy import REPO, SLURMY_PREFIX, path_at

# The fields holding one path (or a list of them), and those starting with an executable's path.
PATHS = {'solver_directory', 'problem', 'postprocessor_directory', 'directory', 'root', 'source', 'recipe', 'globs',
         'axiom_globs', 'jobpairs', 'configurations_file', 'building_file', 'limiter_file', '_problem_order'}
COMMANDS = {'limiter', 'script'}
_FIRST_WORD = re.compile(r"""^(\s*)('[^']*'|"[^"]*"|\S+)""")


def expand_path(value):
    return str(path_at(value, REPO)) if value.startswith(SLURMY_PREFIX) else value


def contract_path(value):
    root = str(REPO)
    return SLURMY_PREFIX + value[len(root) + 1:] if value.startswith(root + '/') else value


def contract_text(text):
    """A message with the paths inside Slurmy that it mentions as slurmy:…"""
    return re.sub(r'(?<![\w./~-])' + re.escape(str(REPO)) + '/', SLURMY_PREFIX, text)


def _first_word(value, change):
    match = _FIRST_WORD.match(value)
    if not match:
        return value
    word = match[2][1:-1] if match[2][0] in '\'"' else match[2]
    changed = change(word)
    return value if changed == word else match[1] + shlex.quote(changed) + value[match.end():]


def _walk(value, change, key=''):
    if isinstance(value, dict):
        return {name: _walk(item, change, name) for name, item in value.items()}
    if isinstance(value, list):
        return [_walk(item, change, key) for item in value]
    if isinstance(value, str):
        if key in PATHS:
            return change(value.strip() if value.strip().startswith(SLURMY_PREFIX) else value)
        if key in COMMANDS:
            return _first_word(value, change)
    return value


def expand(data):
    return _walk(data, expand_path)


def contract(data):
    return _walk(data, contract_path)


def contract_file(name, body):
    """The BODY of a workflow's definition file NAME with its paths inside Slurmy as slurmy:…"""
    if str(REPO) not in body:
        return body
    if name == 'workflow.json':
        return json.dumps(contract(json.loads(body)), indent=2, sort_keys=True) + '\n'
    if name == 'building.json':
        return json.dumps(contract(json.loads(body)), indent=2) + '\n'
    if name in {'solvers.csv', 'solver-problem-pairs.csv'}:
        reader = csv.DictReader(io.StringIO(body, newline=''))
        stream = io.StringIO(newline='')
        writer = csv.DictWriter(stream, fieldnames=reader.fieldnames)
        writer.writeheader()
        writer.writerows(contract(row) for row in reader)
        return stream.getvalue()
    if name in {'problem-globs.txt', 'axiom-globs.txt'}:
        return ''.join(contract_path(line) + '\n' for line in body.splitlines())
    if name == 'resource-limiter.txt':
        return _first_word(body, contract_path)
    return body


def contract_files(directory):
    """Rewrite the definition files of the workflow in DIRECTORY."""
    for name in ('workflow.json', 'building.json', 'solvers.csv', 'solver-problem-pairs.csv', 'problem-globs.txt',
                 'axiom-globs.txt', 'resource-limiter.txt'):
        file = Path(directory) / name
        if file.is_file() and not file.is_symlink():
            with file.open(encoding='utf-8', newline='') as stream:
                body = stream.read()
            contracted = contract_file(name, body)
            if contracted != body:
                with file.open('w', encoding='utf-8', newline='') as stream:
                    stream.write(contracted)


def problem_source(definition):
    """The problem of a job's solver-problem pair, marked tptp: when it is on the cluster. Jobs record the
    plain path, and separately whether it is there."""
    path = str(definition.problem)
    return 'tptp:' + path if getattr(definition, 'remote_problem', False) is True and not path.startswith('tptp:') else path


def problem_path(path):
    """A problem's path as the workflow editor writes its sources: cluster:/… on the cluster,
    slurmy:… in the Slurmy folder, and local:/… elsewhere on this computer."""
    path = str(path)
    if path.startswith('tptp:'):
        return 'cluster:' + path[len('tptp:'):]
    shown = contract_path(path)
    return 'local:' + path if shown == path and path.startswith('/') else shown


def download_path(path):
    """A problem's path in downloads, which are used outside Slurmy: a full path for a problem on this
    computer, and cluster:/… for one on the cluster."""
    path = str(path)
    return 'cluster:' + path[len('tptp:'):] if path.startswith('tptp:') else path
