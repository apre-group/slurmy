"""Standalone web pages of a job's results, for keeping and sharing without Slurmy.

Each page is one self-contained HTML file: the job's data is embedded as JSON and
small inline scripts provide the sorting, filtering and paging of the live pages.
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import math
import re
from pathlib import Path

from flask import render_template

import szs

INDEX_PAGE = 'index.html'
SUMMARY_PAGE = 'solver-results-summary.html'
PAIRS_PAGE = 'solver-problem-pairs-table.html'


def short_source(source):
    return 'limiter' if source == 'resource limiter' else source


def limit_name(label, source):
    """A limit found by the resource limiter under its SZS name; any other status as it is."""
    return szs.LIMITS.get(label, label) if source == 'resource limiter' else label


def table_label(label, source):
    """Short status name for column headings, e.g. "THM (solver)" or "TMO (limiter)"."""
    if label == 'Not finished':
        return 'INP'
    name = szs.mnemonic(limit_name(label, source)) or label
    return name + (f' ({short_source(source)})' if source else '')


def full_label(label, source):
    """Long status name, e.g. "Theorem (THM) (solver)"."""
    if label == 'Not finished':
        return 'InProgress (INP)'
    name = limit_name(label, source)
    code = szs.mnemonic(name)
    text = f'{szs.canonical(name)} ({code})' if code and szs.canonical(name) == name else name
    return text + (f' ({short_source(source)})' if source else '')


def is_success(label, source):
    return (not source or source == 'solver') and szs.ontology(label) == 'Success'


def seconds(value):
    return None if value is None or not math.isfinite(value) else round(value, 3)


def summary_data(outcomes):
    """Statuses, solvers, counts and time totals behind the Solver Results Summary."""
    statuses = [dict(label=item['label'], source=item['source'], short=table_label(item['label'], item['source']),
                     name=full_label(item['label'], item['source']), success=is_success(item['label'], item['source']),
                     unfinished=item['label'] == 'Not finished')
                for item in outcomes]
    solvers = sorted({entry['name'] for item in outcomes for entry in item['solvers']}, key=str.casefold)
    entries = [{entry['name']: entry for entry in item['solvers']} for item in outcomes]
    counts = [[(entries[z].get(name) or {}).get('count', 0) for z in range(len(outcomes))] for name in solvers]
    times = [[[round((entries[z].get(name) or {}).get('cpu_sum', 0.0), 3), (entries[z].get(name) or {}).get('cpu_count', 0),
               round((entries[z].get(name) or {}).get('wall_sum', 0.0), 3), (entries[z].get(name) or {}).get('wall_count', 0)]
              for z in range(len(outcomes))] for name in solvers]
    return dict(statuses=statuses, solvers=solvers, counts=counts, times=times)


def matrix_data(matrix, problem_name, problem_path):
    """The Solver-Problem Pairs table: every problem and solver, with cells as [kind index, CPU, WC], followed by
    the postprocessor's display text if it reported one."""
    kinds, index = [], {}
    rows = []
    for path in matrix['problems']:
        row = []
        for solver in matrix['solvers']:
            cell = matrix['cells'].get((path, solver))
            if not cell:
                row.append(None)
                continue
            outcome = tuple(cell['outcome'])
            key = (cell['code'], cell['label'], cell['success'], cell['finished'], outcome, cell.get('state', ''))
            if key not in index:
                index[key] = len(kinds)
                kinds.append(dict(code=cell['code'], label=cell['label'], success=cell['success'],
                                  finished=cell['finished'], outcome=list(outcome), state=cell.get('state', '')))
            row.append([index[key], seconds(cell['cpu']), seconds(cell['wall'])] + ([cell['display']] if 'display' in cell else []))
        rows.append(row)
    outcomes = []
    for kind in kinds:
        if kind['outcome'] not in outcomes:
            outcomes.append(kind['outcome'])
    return dict(problems=[dict(path=problem_path(path), name=problem_name(path)) for path in matrix['problems']],
                solvers=list(matrix['solvers']), added=list(matrix.get('added') or matrix['solvers']), uses=dict(matrix.get('uses') or {}), kinds=kinds, rows=rows,
                outcomes=[dict(label=label, source=source, name=full_label(label, source)) for label, source in outcomes])


def write_pages(directory: Path, job_name, job_id, outcomes, matrix, problem_name, problem_path, counts, running=False, view=None, following=None):
    """Write both pages into DIRECTORY and return their paths."""
    directory.mkdir(parents=True, exist_ok=True)
    directory.chmod(0o755)
    now = datetime.now()
    summary, pairs = {**summary_data(outcomes), 'following': following}, matrix_data(matrix, problem_name, problem_path)
    # The data's fingerprint tells whether anything changed since the last save; if not, the
    # pages keep the earlier "last changed" time, and viewers' pages do not reload.
    digest = hashlib.sha256(json.dumps([summary, pairs, bool(running), job_name, counts], sort_keys=True).encode()).hexdigest()[:24]
    changed = round(now.timestamp(), 3)
    # The tables start sorted as the workflow's results were last sorted in Slurmy (not part of
    # the fingerprint: a new sort order is not new data).
    summary['view'] = pairs['view'] = dict(view or {})
    try:
        previous = (directory / SUMMARY_PAGE).read_text(encoding='utf-8')
        if re.search(r'<meta name="slurmy-data" content="([0-9a-f]+)">', previous).group(1) == digest:
            changed = float(re.search(r'<meta name="slurmy-changed" content="([0-9.]+)">', previous).group(1))
    except (OSError, AttributeError, ValueError):
        pass
    common = dict(job_name=job_name, job_id=job_id, created=now.strftime('%Y-%m-%d %H:%M'), saved_epoch=round(now.timestamp(), 3),
                  changed_epoch=changed, data_digest=digest, job_running=bool(running),
                  solver_count=counts.get('solver_count'), problem_count=counts.get('problem_count'),
                  summary_page=SUMMARY_PAGE, pairs_page=PAIRS_PAGE)
    pages = {INDEX_PAGE: render_template('export/index.html', data={}, **common),
             SUMMARY_PAGE: render_template('export/summary.html', data=summary, **common),
             PAIRS_PAGE: render_template('export/pairs.html', data=pairs, **common)}
    written = []
    for name, html in pages.items():
        target = directory / name
        temporary = target.with_name('.' + name + '.tmp')
        temporary.write_text(html, encoding='utf-8')
        # World-readable (whatever the umask), so a copy on a web server can be served.
        temporary.chmod(0o644)
        temporary.replace(target)
        written.append(target)
    return written
