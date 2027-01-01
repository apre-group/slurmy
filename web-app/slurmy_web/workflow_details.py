"""What the lists of workflows, and the steps that run one, say about a workflow's folder."""
from __future__ import annotations

import json
from datetime import datetime

import solver_inputs

from . import workflows


def created_label(path):
    try:
        value = json.loads(workflows.definition_path(path).read_text()).get('_created_at')
        epoch = float(value) if value is not None else path.stat().st_ctime
        return datetime.fromtimestamp(epoch).astimezone().strftime('%Y-%m-%d %H:%M')
    except (OSError, ValueError, TypeError, OverflowError):
        return datetime.fromtimestamp(path.stat().st_ctime).astimezone().strftime('%Y-%m-%d %H:%M')


def workflow_counts(path):
    """Solver and problem counts from the saved workflow files, without touching the cluster."""
    import csv

    from .workflow_paths import workflow_file

    def rows(name):
        file = workflow_file(path, name)
        if not file.is_file():
            return None
        try:
            with file.open(newline='', encoding='utf-8') as handle:
                return list(csv.DictReader(handle))
        except (OSError, UnicodeError, csv.Error):
            return None
    pairs, solvers = rows('solver-problem-pairs.csv'), rows('solvers.csv')
    if solvers is not None:
        try:
            solver_count = len(solver_inputs.copies(solvers))
        except ValueError:
            solver_count = len(solvers)
    elif pairs is not None:
        solver_count = len({(row.get('solver_name') or row.get('command'), row.get('solver_directory')) for row in pairs})
    else:
        solver_count = None
    problems = {row.get('problem') for row in pairs or [] if row.get('problem')}
    return dict(solvers=solver_count,
                problems=len(problems) if pairs is not None else None)


def builds_only(path, prepared=False):
    """Whether dispatching this workflow (or its prepared files) builds and saves, without creating a job."""
    from slurmy import builds_to_run, read_builds

    from .workflow_paths import workflow_file
    try:
        if prepared:
            return bool(json.loads((path / 'submit.sh.files/metadata.json').read_text(encoding='utf-8')).get('build_only'))
        return builds_to_run(read_builds(workflow_file(path, 'building.json'), check_paths=False))[1]
    except (OSError, ValueError):
        return False


def default_job_name(path):
    return path.name.removeprefix('example-') if path.parent == workflows.USER_RUNS else path.name
