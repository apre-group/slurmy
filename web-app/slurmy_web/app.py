"""Flask routes for the single-user, loopback-only web application."""
from __future__ import annotations
from ssh_transport import connection_options
import slurm_api
from download_records import snapshots as downloaded_snapshots
import szs


from dataclasses import asdict
from collections import Counter, defaultdict
import base64
import hashlib
import csv
import io
import json
import math
import os
from pathlib import Path, PurePosixPath
import queue
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import tarfile
from datetime import datetime

from flask import Flask, Request, Response, abort, g, jsonify, redirect, render_template, request, session, send_file, url_for
from werkzeug.exceptions import HTTPException
from slurmy_archives import is_archive, TPTP_DEFAULT_VERSION, TPTP_DEFAULT_ROOT, TPTP_ROOT
import site_config
import solver_inputs

from .monitor import RemoteCollector, summarize_results, ResultRecord, result_status
from .cluster import fetch_status
from .launcher import web_version
from . import prepared_jobs, slurmy_paths, submission_progress, workflows
from .slurmy_paths import download_path, problem_path, problem_source
from .local_runtime import python_environment, workflow_environment
from .recovery_watch import RecoveryWatch
from .snapshot_cache import SnapshotCache

REPO = workflows.REPO
# The app's own records (operations, caches, settings); tests point it elsewhere.
STATE = Path(os.environ.get('SLURMY_STATE_DIR') or REPO / 'web-app/.state')


class SlurmyRequest(Request):
    @property
    def max_content_length(self):
        # Flask 3.0 exposes this as read-only. Select the upload limit here
        # instead of mutating the request or shared application configuration.
        if self.path == '/api/workflows/import':
            return 10 * 1024**3
        if self.path == '/api/workflows/files/replace':
            return 64 * 1024**2
        return super().max_content_length


class BuilderCancelled(Exception):
    """A local workflow preparation was cancelled before saving began."""


def safe_job(value):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', value):
        raise ValueError('Invalid job ID.')
    return value


def display_name(value):
    if not isinstance(value, str):
        raise ValueError('Job name must be text.')
    value = value.strip()
    if not value or len(value) > 100 or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError('Job name must be 1–100 characters with no control characters.')
    return value


def renamed_job_id(old_id, name):
    prefix = re.sub(r'[^A-Za-z0-9_.-]', '-', display_name(name)).lstrip('._-')[:48] or 'job'
    suffix = re.search(r'(_[0-9]{9,}(?:_[0-9]+)?)$', old_id)
    return safe_job(prefix + (suffix.group(1) if suffix else '_' + old_id))


def naive_eta_seconds(job):
    """Project average finished-pair wall time at the current batch parallelism."""
    running = {(record.array_job_id, record.array_task_id)
               for record in job.active_records if record.state.upper() == 'RUNNING'}
    remaining = job.task_count - job.effective_completed
    if not running or not job.completed or remaining <= 0 or not math.isfinite(job.wall_sum) or job.wall_sum <= 0:
        return None
    estimate = remaining * (job.wall_sum / job.completed) / len(running)
    return estimate if math.isfinite(estimate) else None


def job_name_parts(job):
    workflow_directory = current_workflow_directory(job.metadata.get('workflow_directory', ''))
    workflow_name = Path(workflow_directory).name if workflow_directory else ''
    if workflow_name.startswith('example-') and Path(workflow_directory).parent == workflows.USER_RUNS:
        workflow_name = workflow_name.removeprefix('example-')
    return workflow_directory, workflow_name, job.metadata.get('job_name') or workflow_name or job.job_name


def max_tasks_label(data):
    """A workflow's maximum submitted SLURM tasks, for display (0 means no maximum)."""
    value = str(data.get('max_outstanding', '')).strip()
    return 'No maximum' if value == '0' else value


def slurm_summary(data):
    """A workflow's SLURM settings, shown under Prepare & dispatch job."""
    return dict(partition=data.get('partition') or '', max_tasks=max_tasks_label(data),
                account=data.get('account') or '', reservation=data.get('reservation') or '')


def summary(job):
    workflow_directory, workflow_name, name = job_name_parts(job)
    outcomes = history_outcomes(job)
    return dict(id=job.job_id, name=name, state=job.state,
                total=job.task_count, completed=job.effective_completed,
                percent=job.percent, issues=job.issue_count, created=job.created_epoch,
                directory=workflow_directory, workflow_name=workflow_name,
                outcomes=outcomes,
                # Their order in the job's overview, as in its Results Overview.
                outcome_order=sorted(range(len(outcomes)), key=lambda index: outcome_rank(outcomes[index]['label'], outcomes[index]['source'])),
                attention=job.attention, can_resume=job.can_resume,
                controller_log=job.controller_log,
                submission_state=job.submission_state, submitted_batches=job.submission_count,
                batch_count=job.batch_count, eta_seconds=naive_eta_seconds(job),
                statuses=job.status_counts)


def current_workflow_directory(value):
    """Keep jobs submitted before the repository move linked to their workflow."""
    if not value:
        return ''
    old_root = str(REPO)
    for old, new in (('ExampleRuns', 'workflows/example-workflows'),
                     ('YourRuns', 'workflows/my-workflows')):
        prefix = old_root + '/' + old + '/'
        if str(value).startswith(prefix):
            return old_root + '/' + new + '/' + str(value)[len(prefix):]
    return str(value)


def call_outcome(result):
    """Return the same display label and source used by the pie chart and call filter."""
    fallback = {'ok': 'Unknown', 'solver-error': 'Unknown', 'time-limit': 'Time limit',
                'counter-satisfiable': 'CounterSatisfiable',
                'memory-limit': 'Memory limit'}
    if result is None:
        return 'Not finished', ''
    answer = result_status(result)
    if answer:
        return answer, 'solver'
    if result.status == 'interrupted':
        return 'Stopped', 'controller'   # SZS Stopped (STP)
    label = fallback.get(result.status, result.status.replace('-', ' ').capitalize())
    source = ('resource limiter' if result.status in
              {'time-limit', 'memory-limit', 'resource-limiter-error'} else
              'controller' if result.status in {'worker-error', 'interrupted'} else
              'execution')
    return label, source



LIMITER_CODES = {'Time limit': 'TMO', 'Memory limit': 'MMO'}


def job_outcomes(job):
    """call_outcome for every result of a job snapshot, worked out once per snapshot."""
    cached = getattr(job, '_call_outcomes', None)
    if cached is None or len(cached) != len(job.results):
        cached = {task_id: call_outcome(result) for task_id, result in job.results.items()}
        try:
            job._call_outcomes = cached
        except AttributeError:
            pass
    return cached


def job_dimensions(job):
    """Number of distinct solvers and problems in the job's solver-problem pairs."""
    cached = getattr(job, '_dimensions', None)
    if cached is None:
        definitions = [definition for definition in job.tasks.values() if definition]
        cached = dict(solver_count=len({d.solver for d in definitions}) if definitions else None,
                      problem_count=len({d.problem for d in definitions}) if definitions else None)
        try:
            job._dimensions = cached
        except AttributeError:
            pass
    return cached


def add_success_times(totals, cpu, wall):
    if cpu is not None and math.isfinite(cpu):
        totals[0] += cpu; totals[1] += 1
    if wall is not None and math.isfinite(wall):
        totals[2] += wall; totals[3] += 1


def average_success_times(totals):
    """Average CPU and WC seconds over successful pairs (None when there are none)."""
    cpu_sum, cpu_count, wall_sum, wall_count = totals or (0.0, 0, 0.0, 0)
    return dict(success_cpu=cpu_sum / cpu_count if cpu_count else None,
                success_wall=wall_sum / wall_count if wall_count else None)


def pair_matrix(job):
    """Problems × solvers: each solver-problem pair's status code, CPU and wall time.

    Problems keep the order in which the workflow lists them (first appearance in
    pair order). A pair counts as Success when its solver-reported status is in
    the SZS Success ontology, as in the Results Overview."""
    problems, cells, success, solvers, uses = {}, {}, Counter(), {}, {}
    no_success, solver_problems = Counter(), Counter()
    outcomes, shown = job_outcomes(job), {}
    success_times = defaultdict(lambda: [0.0, 0, 0.0, 0])  # per solver: CPU sum, count, WC sum, count
    batch_records = None
    for task_id in sorted(set(job.tasks) | set(job.results)):
        definition = job.tasks.get(task_id)
        if not definition:
            continue
        solvers.setdefault(definition.solver, None)
        for used in getattr(definition, 'uses', ()):
            uses.setdefault(definition.solver, {})[used] = None
        problem = problem_source(definition)
        problems.setdefault(problem, len(problems))
        key = (problem, definition.solver)
        if key in cells:
            continue
        solver_problems[definition.solver] += 1
        result = job.results.get(task_id)
        if result is None:
            progress = job.call_progress.get(task_id)
            # Not finished yet: the SZS status InProgress (INP), with the pair's own state
            # (queued, pending, running, …) shown where finished pairs show their times.
            progress = job.call_progress.get(task_id)
            try:
                if batch_records is None:
                    batch_records = batch_allocations(job)
                state = unfinished_call(job, task_id, progress, batch_records)[0]
            except (AttributeError, KeyError, TypeError, ValueError):
                state = 'running' if progress and progress.state == 'running' else 'pending'
            cells[key] = dict(id=task_id, code='INP', label='InProgress (INP)', state=state, cpu=None, wall=None, success=False, finished=False,
                              outcome=['Not finished', ''])
            continue
        label, source = outcomes.get(task_id) or call_outcome(result)
        if (label, source) not in shown:
            if source == 'solver':
                code = szs.mnemonic(label) or label
            elif source == 'resource limiter':
                code = LIMITER_CODES.get(label, label)
            elif szs.mnemonic(label):
                code = szs.mnemonic(label)
            else:
                code = label
            shown_source = 'limiter' if source == 'resource limiter' else source
            shown[(label, source)] = (code, label + (f' ({shown_source})' if shown_source else ''),
                                      source == 'solver' and szs.ontology(label) == 'Success', [label, source])
        code, text, is_success, outcome = shown[(label, source)]
        if is_success:
            add_success_times(success_times[definition.solver], result.cpu_seconds, result.wall_seconds)
            success[definition.solver] += 1
        else:
            no_success[definition.solver] += 1
        cells[key] = dict(id=task_id, code=code, label=text,
                          cpu=result.cpu_seconds, wall=result.wall_seconds, success=is_success, finished=True,
                          outcome=outcome)
        # A postprocessor's short text for the table (SZS data display=...).
        display = result.postprocess_data.get('display')
        if isinstance(display, str) and display.strip():
            cells[key]['display'] = display.strip()[:60]
    ordered_solvers = sorted(solvers, key=lambda name: (-success[name], name.casefold()))
    return dict(problems=sorted(problems, key=problems.get), solvers=ordered_solvers,
                success=[success[name] for name in ordered_solvers], cells=cells,
                added=list(solvers), uses={name: list(used) for name, used in uses.items()},
                summary=[dict(success=success[name], no_success=no_success[name], problems=solver_problems[name],
                              **average_success_times(success_times.get(name))) for name in ordered_solvers])


def selected_outcomes():
    """Statuses chosen in the Results Overview, as (label, source) pairs (as for the pairs list)."""
    outcomes, origins = request.args.getlist('outcome'), request.args.getlist('origin')
    if outcomes and not origins:
        origins = [''] * len(outcomes)
    if len(outcomes) != len(origins) or any(not label or len(label) > 100 or len(source) > 40 for label, source in zip(outcomes, origins)):
        abort(400, 'Invalid outcome filter.')
    return set(zip(outcomes, origins))


SOLVER_ORDERS = ('added', 'name', 'dependency-name', 'dependency-added')


def natural_name(name):
    """Alphabetical, ignoring letter case, with numbers by value (3.5 before 3.10), as in the workflow editor."""
    return [(1, int(part), '') if part.isdigit() else (0, 0, part) for part in re.findall(r'\d+|\D+', name.casefold())], name


def ordered_solvers(matrix):
    """Solvers by decreasing Success count; equal counts by increasing average CPU or WC time
    of their successful pairs (the tie query argument), then by name. The columns argument asks for one of the
    workflow editor's orders instead: added, name, dependency-added or dependency-name."""
    columns = request.args.get('columns')
    if columns in SOLVER_ORDERS:
        order = matrix['added'] if columns.endswith('added') else sorted(matrix['solvers'], key=natural_name)
        return solver_inputs.by_dependency(order, matrix['uses']) if columns.startswith('dependency-') else order
    which = 'wall' if request.args.get('tie') == 'wall' else 'cpu'
    summary = dict(zip(matrix['solvers'], matrix['summary']))
    def key(solver):
        average = summary[solver].get('success_' + which)
        return (-summary[solver]['success'], math.inf if average is None else average, solver.casefold())
    return sorted(matrix['solvers'], key=key)


def selected_solvers(matrix):
    """Solvers chosen in the Solver Results Summary (all of them when none are chosen), in table order."""
    chosen = set(request.args.getlist('solver'))
    return [solver for solver in ordered_solvers(matrix) if not chosen or solver in chosen]


def matching_problems(matrix, problems, selected, solvers=None):
    """Problems where at least one (shown) solver's pair has one of the selected statuses."""
    if not selected:
        return problems
    wanted = wanted_outcomes(selected)
    def matches(cell):
        return bool(cell) and tuple(cell['outcome']) in wanted
    return [path for path in problems if any(matches(matrix['cells'].get((path, solver))) for solver in (solvers or matrix['solvers']))]


def searched_problems(problems):
    """Problems whose shown path (and so name) contains the search query argument, ignoring case."""
    text = request.args.get('search', '').strip().casefold()
    if len(text) > 500:
        abort(400, 'Search text is too long.')
    return [path for path in problems if text in problem_path(path).casefold()] if text else problems


def following_problems(matrix, problems):
    """Problems of a count chosen in the table of solutions and following solvers: those that the solver "solved"
    solved, and, with "by", to which that following solver gave the status "bylabel" ("byorigin")."""
    root, name = request.args.get('solved'), request.args.get('by')
    if not root:
        return problems
    from .following import chosen_problems
    return chosen_problems(matrix, problems, root, name, (request.args.get('bylabel', ''), request.args.get('byorigin', '')))


def wanted_outcomes(selected):
    return selected | {(szs.canonical(label), source) for label, source in selected if source == 'solver'}


def filtered_summary(matrix, problems, selected, solvers=None):
    """Summary per solver of the displayed PROBLEMS (those left by the search and the selected statuses,
    on all pages). With statuses selected, Successes/NoSuccesses count only pairs with a selected status."""
    solvers = solvers or matrix['solvers']
    if not selected and len(problems) == len(matrix['problems']):
        base = dict(zip(matrix['solvers'], matrix['summary']))
        return [base[solver] for solver in solvers]
    wanted = wanted_outcomes(selected)
    summary = []
    for solver in solvers:
        cells = [cell for cell in (matrix['cells'].get((path, solver)) for path in problems) if cell]
        chosen = [cell for cell in cells if not selected or tuple(cell['outcome']) in wanted]
        totals = [0.0, 0, 0.0, 0]
        for cell in chosen:
            if cell['success']:
                add_success_times(totals, cell['cpu'], cell['wall'])
        summary.append(dict(success=sum(cell['success'] for cell in chosen),
                            no_success=sum(cell['finished'] and not cell['success'] for cell in chosen),
                            problems=len(cells), **average_success_times(totals)))
    return summary


def problem_name(path):
    return PurePosixPath(str(path).removeprefix('tptp:')).name or str(path)


# The order of the statuses in a job's Results Overview, and in its overview on the Jobs page.
OUTCOME_PRIORITY = {('theorem', 'solver'): 0,
                    ('contradictoryaxioms', 'solver'): 1,
                    ('countersatisfiable', 'solver'): 2,
                    ('unsatisfiable', 'solver'): 3,
                    ('satisfiable', 'solver'): 4,
                    ('timeout', 'solver'): 5,
                    ('unknown', 'execution'): 6,
                    ('time limit', 'resource limiter'): 7,
                    ('memory limit', 'resource limiter'): 8,
                    ('resource limiter error', 'resource limiter'): 9,
                    ('not finished', ''): 11}


def outcome_rank(label, source):
    return OUTCOME_PRIORITY.get((label.casefold(), source), 10), label.casefold(), source


def history_outcomes(job):
    """Use compact final-result counts; live progress has no published answer yet."""
    counts = Counter()
    outcomes = getattr(job, 'outcome_counts', {})
    if outcomes:
        for (status, szs), count in outcomes.items():
            if count > 0:
                counts[call_outcome(ResultRecord(0, True, status, postprocess_status=szs))] += count
    elif job.results:
        outcomes = job_outcomes(job)
        for task_id, result in job.results.items():
            if result.complete:
                counts[outcomes[task_id]] += 1
    else:
        for status, count in job.status_counts.items():
            counts[call_outcome(ResultRecord(0, True, status))] += count
    published = sum(counts.values())
    live_finished = max(0, job.effective_completed - published)
    if live_finished:
        counts[('Finished · outcome pending', 'controller')] += live_finished
    unfinished = max(0, job.task_count - sum(counts.values()))
    if unfinished:
        counts[('Not finished', '')] += unfinished
    return [dict(label=label, source=source, count=count) for (label, source), count in
            sorted(counts.items(), key=lambda item: (item[0][0] != 'Not finished', item[0])) if count > 0]


def outcome_breakdown(job):
    """Count final SZS answers or fallback execution outcomes across all calls."""
    counts = Counter()
    by_solver = Counter()
    # CPU and WC time totals per status and solver, with how many pairs reported each.
    times = {}
    solver_names = {definition.solver or 'Unknown solver' for definition in job.tasks.values()}
    outcomes = job_outcomes(job)
    for task_id, result in job.results.items():
        label, source = outcomes[task_id]
        counts[(label, source)] += 1
        solver = job.tasks.get(task_id)
        key = (label, source, solver.solver if solver and solver.solver else 'Unknown solver')
        by_solver[key] += 1
        total_times = times.setdefault(key, [0.0, 0, 0.0, 0])
        if result.cpu_seconds is not None and math.isfinite(result.cpu_seconds):
            total_times[0] += result.cpu_seconds; total_times[1] += 1
        if result.wall_seconds is not None and math.isfinite(result.wall_seconds):
            total_times[2] += result.wall_seconds; total_times[3] += 1
    total = max(job.task_count, len(job.tasks), len(job.results))
    unfinished = max(0, total - len(job.results))
    if unfinished:
        counts[('Not finished', '')] += unfinished
        for task_id, definition in job.tasks.items():
            if task_id not in job.results:
                by_solver[('Not finished', '', definition.solver or 'Unknown solver')] += 1
        untracked = unfinished - sum(count for (label, source, _), count in by_solver.items() if label == 'Not finished')
        if untracked > 0:
            by_solver[('Not finished', '', 'Unknown solver')] += untracked
    return [{'label': label, 'source': source, 'count': count,
             'solvers': [{'name': name, 'count': by_solver[(label, source, name)],
                          **dict(zip(('cpu_sum', 'cpu_count', 'wall_sum', 'wall_count'), times.get((label, source, name), (0.0, 0, 0.0, 0))))}
                         for name in sorted(solver_names | {name for (outcome, origin, name) in by_solver
                                                           if (outcome, origin) == (label, source)}, key=str.casefold)]}
            for (label, source), count in sorted(
                counts.items(), key=lambda item: outcome_rank(*item[0]))]


PREPARING = {'prepare SLURM submission', 'prepare local batches'}


def prepared_outcome(directory):
    """What Prepare only made, for the title of the progress window."""
    try:
        count = len(json.loads((directory / 'submit.sh.files/metadata.json').read_text(encoding='utf-8'))['planned_batch_tasks'])
    except (OSError, ValueError, KeyError, TypeError):
        count = 0
    return (f"Prepared {count:,} batch{'' if count == 1 else 'es'}." if count else 'Preparation finished.') + ' Nothing has been submitted.'


def unfinished_call(job, task_id, progress, batch_records=None):
    """Explain a missing result using this solver-problem pair's actual SLURM batch."""
    if job.submission_state == 'prepared':
        return 'prepared', 'After Start', 'This job has been prepared but not submitted. Start submits it.', ''
    if job.submission_state == 'stopped':
        return 'stopped', 'After resume', 'This job was stopped. Resume it to run this unfinished solver-problem pair.', ''
    if job.metadata.get('backend')=='local':
        if job.controller_state=='active':
            return ('running','Now','Running on this computer.','') if progress and progress.state in {'running','postprocessing'} else ('queued','Yes','Waiting for local CPU and memory capacity, or for the pairs whose results it uses.','')
        return 'not running','After resume','Resume this local job to retry unfinished solver-problem pairs.',''
    batch_id = job.task_batches.get(task_id)
    if batch_id is None and progress:
        batch_id = progress.batch_id
    if batch_id is None:
        batch_id = task_id // job.batch_size
    if batch_records is None:
        batch_records=batch_allocations(job)
    record=batch_records.get(batch_id)
    log = ''
    if record:
        log = job.logs.get(f'slurm_{record.array_job_id}_{record.array_task_id}.out', '')
    excerpt = next((line.strip() for line in reversed(log.splitlines()) if line.strip()), '')[:240]
    suffix = f' Last SLURM log line: {excerpt}' if excerpt else ''
    if record and record.source == 'queue':
        code = record.state.upper().split()[0]
        if code in {'RUNNING', 'COMPLETING'}:
            if progress and progress.state == 'postprocessing':
                return 'postprocessing', 'Postprocessing', 'The solver finished; its postprocessor is reading stdout and stderr before the result is published.', log
            if progress and progress.state == 'running':
                return 'running', 'Running', f'Solver-problem pair started in SLURM batch {batch_id}; no result saved yet.', log
            return 'batch starting', 'Yes', f'SLURM batch {batch_id} is {code.lower()}, but this solver-problem pair has not recorded a start yet.{suffix}', log
        sources = (job.metadata.get('batch_dependencies') or {}) and job.metadata['batch_dependencies'][batch_id]
        if sources and 'Dependency' in record.location:
            return 'queued', 'Yes', f"SLURM batch {batch_id} uses results of batch{'es' if len(sources) > 1 else ''} {', '.join(map(str, sources))}, and starts after {'them' if len(sources) > 1 else 'it'}.", log
        # SLURM's reason is None until its scheduler has looked at a new batch, or at one that has just been released.
        waiting = '' if record.location.strip('()') in {'', 'None'} else ': ' + record.location
        return 'queued', 'Yes', f'SLURM batch {batch_id} is {code.lower()}{waiting}.{suffix}', log
    if record:
        code = record.state.upper().split()[0].rstrip('+')
        label = {'COMPLETED': 'result missing', 'TIMEOUT': 'batch timed out',
                 'OUT_OF_MEMORY': 'batch out of memory', 'NODE_FAIL': 'node failed',
                 'CANCELLED': 'batch cancelled', 'FAILED': 'batch failed',
                 'PREEMPTED': 'batch preempted'}.get(code, 'batch ' + code.lower())
        reason = (f'SLURM batch {batch_id} ended as {code.replace("_", " ").capitalize()}, but this solver-problem pair has no saved result.'
                  f'{suffix} See its batch log for details.')
        return label, 'No', reason, log
    if progress and progress.state != 'running':
        return 'result missing', 'No', f'Solver-problem pair recorded {progress.state}, but no result was saved. SLURM no longer reports batch {batch_id}.', log
    if batch_id not in job.submitted_batches and job.submitted_batches:
        if job.submission_state == 'submitting' and job.controller_state != 'inactive':
            return 'awaiting submission', 'Yes', f'Batch {batch_id} is waiting for a free SLURM submission slot.', log
        return 'not submitted', 'No', f'Batch {batch_id} was planned but has no SLURM submission. Submission may have stopped partway through.', log
    if not job.submission_offsets and not job.slurm:
        recent = time.time() - job.created_epoch < 180
        return ('preparing submission', 'Unknown', 'No SLURM submission recorded yet; preparation may still be underway.', log) if recent else (
            'not submitted', 'No', 'No SLURM submission was recorded for this job.', log)
    return 'scheduler status unknown', 'Unknown', f'No current or historical SLURM record is available for batch {batch_id}; cannot tell whether it will run.', log


def batch_allocations(job):
    cached=getattr(job,"_batch_allocations",None)
    if cached is not None:return cached
    batch_records={}
    attempts={parent:index for index,parent in enumerate(job.submission_offsets)}
    for record in sorted(job.slurm,key=lambda item:(item.source!='queue',-attempts.get(item.array_job_id,-1))):
        if record.array_task_id.isdigit():
            batch=job.submission_offsets.get(record.array_job_id,0)+int(record.array_task_id)
            batch_records.setdefault(batch,record)
    job._batch_allocations=batch_records
    return batch_records


def task_rows(job,task_ids=None):
    batch_records=batch_allocations(job)
    if not hasattr(job,'_execution_records'):
        job._execution_records={}
        job._execution_attempts={}
        for record in job.slurm:
            if record.array_task_id.isdigit() and record.array_job_id in job.submission_offsets:
                batch=job.submission_offsets[record.array_job_id]+int(record.array_task_id)
                job._execution_attempts.setdefault(batch,set()).add(record.display_id)
            for identifier in (record.display_id,getattr(record,'raw_id','')):
                if identifier:job._execution_records[identifier]=record
    for task_id in (sorted(set(job.tasks) | set(job.results)) if task_ids is None else task_ids):
        definition = job.tasks.get(task_id)
        result = job.results.get(task_id)
        progress = job.call_progress.get(task_id)
        state = 'pending'
        will_run = ''
        reason = ''
        diagnostic = ''
        wall = None
        batch_id = job.task_batches.get(task_id, task_id // job.batch_size)
        allocation=batch_records.get(batch_id)
        execution_id=result.slurm_id if result else ''
        if result and not execution_id:
            legacy=re.search(r'_(\d+)_\d+\.tar\.gz$',result.archive)
            if legacy:execution_id=legacy[1]
        if result and execution_id:
            # A finished pair may belong to an earlier attempt of this batch.
            # Never attribute it to whichever retry happens to be running now.
            allocation=job._execution_records.get(execution_id)
        elif result and len(job._execution_attempts.get(batch_id,set()))>1:
            allocation=None
        historical_node=(result.node if result else '') or (allocation.location if allocation and
                         not allocation.state.upper().startswith(('PENDING','PD')) and (result or allocation.state.upper().startswith(('RUNNING','COMPLETING'))) and allocation.location not in {'—','Unknown','(null)'} else '')
        if result:
            state, wall = result_status(result) or ('Unknown' if result.status == 'unknown' else result.status.replace('-', ' ')), result.wall_seconds
            if not result_status(result) and result.status == 'interrupted':
                state = 'Stopped'   # SZS Stopped (STP)
            elif not result_status(result) and result.status in {'resource-limiter-error', 'worker-error'}:
                state = result.status.replace('-', ' ')
            elif result.status == 'error' and not result_status(result):
                state = 'execution error'
        else:
            if not progress:
                # Historical sequential-batch jobs remain inspectable.
                legacy = job.progress.get(task_id // job.batch_size)
                if legacy and legacy.task_id == task_id:
                    progress = legacy
            state, will_run, reason, diagnostic = unfinished_call(job, task_id, progress,batch_records)
            if progress and progress.state == 'running' and state == 'running':
                wall = max(0, time.time() - progress.started_epoch) if progress.started_epoch else None
        yield dict(id=task_id,finished=bool(result and result.complete), solver=definition.solver if definition else '',
                   problem=problem_path(problem_source(definition)) if definition else '',
                   command=definition.command if definition else '',
                   limiter_command=definition.limiter_command if definition else '',
                   directory=definition.solver_root if definition else '',
                   state=state, wall=wall, cpu=result.cpu_seconds if result else None,
                   memory=result.max_memory_kib * 1024 if result and result.max_memory_kib is not None else None,
                   return_code=result.return_code if result else '',
                   execution_status=result.status if result else '',
                   postprocess_data=result.postprocess_data if result else {},
                   postprocess_status=result.postprocess_status if result else '',
                   postprocess_return_code=result.postprocess_return_code if result else '',
                   postprocess_error=result.postprocess_error if result else '',
                   szs_status=szs.canonical(result.szs_status) if result else '',
                   szs_code=szs.mnemonic(result.szs_status) if result else '',
                   szs_ontology=szs.ontology(result.szs_status) if result else '',
                   szs_output=szs.data_form(result.szs_output) if result else '',
                   szs_output_code=szs.data_mnemonic(result.szs_output) if result else '',
                   will_run=will_run, reason=reason, diagnostic=diagnostic,
                   diagnostic_available=bool(not result and allocation),
                   node=historical_node, node_historical=bool(result),
                   slurm_id=execution_id or (allocation.display_id if allocation else ''),
                   output=bool(result and result.archive))


CALL_SORT_FIELDS = {'id', 'solver', 'problem', 'state', 'will_run', 'node', 'reason', 'cpu', 'wall', 'memory'}


def sorted_call_rows(rows, field, direction):
    if field not in CALL_SORT_FIELDS or direction not in {'asc', 'desc'}:
        abort(400, 'Invalid solver-problem pair sort order.')
    # Keep absent measurements last in either direction, and IDs stable for ties.
    present = [row for row in rows if row[field] is not None and row[field] != '']
    missing = [row for row in rows if row[field] is None or row[field] == '']
    present.sort(key=lambda row: (row[field].casefold() if isinstance(row[field], str) else row[field], row['id']),
                 reverse=direction == 'desc')
    return present + missing


def task_page(job,page,per_page,field,direction,query='',outcomes=None,task_ids=None):
    """Only build rich display rows for the page unless search/sort requires them."""
    if field not in CALL_SORT_FIELDS or direction not in {'asc','desc'}:
        abort(400,'Invalid solver-problem pair sort order.')
    if task_ids is None:
        if not hasattr(job,'_view_ids'):job._view_ids=sorted(set(job.tasks)|set(job.results))
        ids=job._view_ids
    else:ids=sorted(task_ids)
    candidate=query.strip()
    if len(candidate)==3 and szs.mnemonic(candidate)==candidate.upper():
        answer=szs.canonical(candidate)
        ids=[task_id for task_id in ids if szs.base(getattr(job.results.get(task_id),'szs_status',''))==answer or (task_id in job.results and (job.results[task_id].postprocess_status or job.results[task_id].postprocess_data.get('status')) == candidate)]
        query=''
    if outcomes:outcomes=set(outcomes)
    if outcomes:
        def matches_outcome(task_id):
            result = job.results.get(task_id)
            outcome = call_outcome(result)
            if outcome in outcomes:
                return True
            if result and (result.postprocess_status or result.postprocess_data.get('status')):
                return False
            return outcome in {(szs.canonical(label) if source == 'solver' else label, source) for label, source in outcomes}
        ids=[task_id for task_id in ids if matches_outcome(task_id)]
    start=page*per_page;end=start+per_page
    if query or field in {'state','will_run','node','reason'}:
        # These fields include derived scheduler diagnostics. Searching all
        # displayed fields or globally sorting diagnostics genuinely needs them.
        rows=[row for row in task_rows(job,ids) if not query or query in ' '.join(str(v) for v in row.values()).lower()]
        return sorted_call_rows(rows,field,direction)[start:end],len(rows)
    if field=='id':
        ordered=ids if direction=='asc' else list(reversed(ids))
    else:
        def value(task_id):
            definition=job.tasks.get(task_id);result=job.results.get(task_id)
            if field in {'solver','problem'}:return getattr(definition,field,'')
            if field=='cpu':return result.cpu_seconds if result else None
            if field=='memory':return result.max_memory_kib*1024 if result and result.max_memory_kib is not None else None
            if result:return result.wall_seconds
            progress=job.call_progress.get(task_id) or job.progress.get(task_id//job.batch_size)
            if progress and progress.task_id==task_id and progress.state=='running':
                return next(task_rows(job,[task_id]))['wall']
            return None
        keys={task_id:value(task_id) for task_id in ids}
        present=[task_id for task_id in ids if keys[task_id] is not None and keys[task_id]!='']
        missing=[task_id for task_id in ids if keys[task_id] is None or keys[task_id]=='']
        present.sort(key=lambda task_id:(keys[task_id].casefold() if isinstance(keys[task_id],str) else keys[task_id],task_id),reverse=direction=='desc')
        ordered=present+missing
    return list(task_rows(job,ordered[start:end])),len(ids)


def call_page_args(default_sort='id'):
    try:
        page = int(request.args.get('page', '0'))
        per_page = int(request.args.get('per_page', '100'))
    except ValueError:
        abort(400, 'Page and page size must be numbers.')
    if page < 0 or not 1 <= per_page <= 10000:
        abort(400, 'Page must be nonnegative and page size must be 1–10000.')
    return page, per_page, request.args.get('sort', default_sort), request.args.get('direction', 'asc')


def create_app():
    workflows.migrate_user_runs()
    app = Flask(__name__)
    app.request_class = SlurmyRequest
    startup_web_version = web_version()
    # A new id per server process lets open tabs notice a restart; tab check-ins tell
    # the launcher whether a browser tab is already open before it opens another.
    boot_id = secrets.token_hex(8)
    last_tab_check = [None]
    app.config.update(TEMPLATES_AUTO_RELOAD=True, SECRET_KEY=secrets.token_hex(32), MAX_CONTENT_LENGTH=2 * 1024 * 1024,
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Strict',
                      TRUSTED_HOSTS=['127.0.0.1', 'localhost'])
    cache = SnapshotCache()
    operations, announced_jobs = {}, {}
    recovery_watch = RecoveryWatch()
    recovery_operations = {}
    app.config['RECOVERY_WATCH'] = recovery_watch
    cluster_cache = {}
    problem_text_cache = {}
    guard = threading.Lock()
    builder_lock = threading.Lock()
    builder_operations = {}

    @app.before_request
    def local_only():
        if request.remote_addr not in {'127.0.0.1', '::1', None}:
            abort(403)
        if request.headers.get('Sec-Fetch-Site') == 'cross-site' and (
                request.method != 'GET' or request.path.startswith('/api/')):
            abort(403)
        origin = request.headers.get('Origin')
        if origin and origin != request.host_url.rstrip('/'):
            abort(403)
        if request.method == 'POST':
            token = session.get('csrf')
            if not token or not secrets.compare_digest(token, request.headers.get('X-CSRF-Token', '')):
                abort(403, 'Reload the page before making changes.')

    @app.after_request
    def headers(response):
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        if request.path == '/about':  # Only this page asks GitHub, for the release's title.
            response.headers['Content-Security-Policy'] += "; connect-src 'self' https://api.github.com"
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'same-origin'
        response.headers['Cache-Control'] = 'no-store'
        return response

    app.add_template_filter(slurmy_paths.contract_path, 'slurmy_path')

    @app.errorhandler(Exception)
    def error(exc):
        if isinstance(exc, HTTPException):
            code, message = exc.code, exc.description
        elif isinstance(exc, (ValueError, OSError, RuntimeError, KeyError, TypeError)):
            code, message = 400, str(exc)
        else:
            app.logger.exception('Request failed')
            code, message = 500, 'Unexpected error. See web-app/.state/server.log.'
        if request.path.startswith('/api/'):
            return jsonify(error=slurmy_paths.contract_text(str(message))), code
        selected_host = (request.args.get('host') or 'local') if 'host' in request.args else site_config.ssh_host()
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', selected_host):
            selected_host = 'local'
        session.setdefault('csrf', secrets.token_hex(32))
        return render_template('error.html', message=message, host=selected_host, csrf=session['csrf']), code

    # Compute-node hardware does not change: it is looked up once per cluster
    # partition and shared by every workflow. The values are kept on disk, so a
    # restart has them immediately; at startup they are refreshed in the
    # background. Failures are not remembered, so a later check retries. The
    # local backend is always asked, because its core budget is a setting.
    hardware, hardware_lock, hardware_pending = {}, threading.Lock(), {}
    hardware_file = STATE / 'hardware.json'

    def save_hardware():
        with hardware_lock:
            data = {'|'.join(key): list(value) if isinstance(value, tuple) else value for key, value in hardware.items()}
        try:
            STATE.mkdir(parents=True, exist_ok=True)
            temporary = hardware_file.with_suffix('.tmp')
            temporary.write_text(json.dumps(data, indent=1, sort_keys=True), encoding='utf-8')
            temporary.replace(hardware_file)
        except OSError:
            pass

    def lookup_hardware(kind, selected_host, partition, compute, refresh=False):
        if selected_host == 'local':
            return compute()
        key = (kind, selected_host, partition)
        while True:
            with hardware_lock:
                if key in hardware and not refresh:
                    return hardware[key]
                waiting = hardware_pending.get(key)
                if waiting is None:
                    hardware_pending[key] = threading.Event()
                    break
            waiting.wait(60)  # another request is already asking the cluster
            refresh = False
        try:
            value = compute()
            with hardware_lock:
                hardware[key] = value
            save_hardware()
            return value
        finally:
            with hardware_lock:
                hardware_pending.pop(key).set()

    def supported_threads(selected_host, partition, refresh=False):
        import check_threads
        return lookup_hardware('threads', selected_host, partition,
                               lambda: check_threads.check_requested(selected_host, partition, 1), refresh)

    def core_topology(selected_host, partition, refresh=False):
        import check_threads
        return lookup_hardware('topology', selected_host, partition,
                               lambda: tuple(check_threads.dedicated_core_topology(selected_host, partition)), refresh)

    def prefetch_hardware():
        """At startup: load remembered hardware for all workflows, then refresh it in the background."""
        try:
            stored = json.loads(hardware_file.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            stored = {}
        targets = set()
        for text_key, value in stored.items() if isinstance(stored, dict) else ():
            parts = text_key.split('|')
            if len(parts) == 3 and parts[0] in ('threads', 'topology') and parts[1] != 'local':
                with hardware_lock:
                    hardware[tuple(parts)] = tuple(value) if parts[0] == 'topology' else value
                targets.add((parts[1], parts[2]))
        selected_host = site_config.ssh_host()
        partitions = {site_config.get('partition')} - {''}
        for manifest in workflows.USER_RUNS.glob('*/workflow.json'):
            try:
                value = json.loads(manifest.read_text(encoding='utf-8')).get('partition')
            except (OSError, ValueError):
                continue
            if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', value):
                partitions.add(value)
        if selected_host != 'local' and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', selected_host):
            targets.update((selected_host, partition) for partition in partitions)
        def run():
            for target_host, partition in sorted(targets):
                try:
                    threads = supported_threads(target_host, partition, refresh=True)
                    sockets, per_socket = core_topology(target_host, partition, refresh=True)
                    print(f'Compute-node hardware for {target_host}/{partition}: {threads} thread(s) per core, '
                          f'{sockets} socket(s) × {per_socket} cores.', flush=True)
                except Exception as exc:
                    print(f'Could not look up compute-node hardware for {target_host}/{partition}: {exc}', flush=True)
        threading.Thread(target=run, name='slurmy-hardware-prefetch', daemon=True).start()

    app.config['PREFETCH_HARDWARE'] = prefetch_hardware

    def known_hardware():
        """Remembered hardware for the builder page, so it needs no request for it."""
        with hardware_lock:
            items = list(hardware.items())
        known = {}
        for (kind, selected_host, partition), value in items:
            entry = known.setdefault(f'{selected_host}|{partition}', {})
            if kind == 'threads':
                entry['threads'] = value
            else:
                entry['sockets'], entry['cores_per_socket'] = value
        return known

    def host():
        return workflows.alias((request.args.get('host') or 'local') if 'host' in request.args else site_config.ssh_host())

    def consider_recovery(value, selected_host):
        if selected_host=='local' or request.method != 'GET' or app.config.get('SHUTTING_DOWN'):
            return
        with guard:
            busy = {scope for op in operations.values() if op['state'] == 'running' for scope in (op['scope'], op['operation_host']+':'+str(op.get('job_id', '')))}
        candidates = recovery_watch.observe(selected_host, getattr(value, 'jobs', []), busy)
        for job in candidates:
            try:
                response, _ = operation(
                    [sys.executable, str(REPO/'implementation/slurmy-job.py'), 'resume', job.job_id, '--host', selected_host, '--if-idle'],
                    REPO, {**os.environ, 'SLURMY_HOST': selected_host}, 'resume', selected_host + ':' + job.job_id)
                key = response.get_json()['id']
                operations[key]['automatic'] = True
                recovery_operations[(selected_host, job.job_id)] = key
            except HTTPException as exc:
                if exc.code != 409:
                    raise

    def monitored_summary(job):
        result = summary(job)
        key = recovery_operations.get((host(), job.job_id))
        op = operations.get(key, {})
        result['recovery_operation'] = key if (op.get('state') == 'running' or
                                               time.time() - op.get('started', 0) < 120) else None
        result['recovery_started'] = op.get('started', 0)
        return result

    # Jobs deleted since Slurmy started. The saved data, or an update that was already on its way when a job was
    # deleted, may still have it; without this it would come back into the lists until the next update.
    deleted_jobs = set()

    def without_deleted(selected_host, value):
        if deleted_jobs and value is not None and any((selected_host, job.job_id) in deleted_jobs for job in value.jobs):
            value.jobs = [job for job in value.jobs if (selected_host, job.job_id) not in deleted_jobs]
        return value

    def snapshot(detail=None, force=False, retry_now=False):
        selected_host = host()
        key = (selected_host, detail)
        previous_value = cache.peek(key)
        previous = previous_value.find_job(detail) if previous_value and detail else None
        ttl = 1 if selected_host=='local' else 30 if detail is None or (previous and previous.task_count > 10000) else 10
        def load():
            # Background workers need their own request context for host selection
            # and automatic-recovery operations; no browser request is kept open.
            with app.test_request_context('/api/jobs', query_string={'host': selected_host}):
                prior = cache.peek(key)
                old = prior.find_job(detail) if prior and detail else None
                since = (max(0, prior.fetched_epoch - 60)
                         if old and old.task_count > 10000 and old.tasks else None)
                value = app.config.get('COLLECTOR', RemoteCollector)(selected_host, 10).fetch(detail, since)
                if since is not None:
                    current = value.find_job(detail)
                    if current:
                        if not current.metadata:
                            current.metadata = old.metadata
                            current.task_batches = old.task_batches
                        current.tasks = old.tasks
                        current.logs = {**old.logs, **current.logs}
                        current.results = {**old.results, **current.results}
                        summarize_results(current, current.results)
                consider_recovery(value, selected_host)
                return value
        value = without_deleted(selected_host, cache.get(key, ttl, load, force or retry_now, retry_now=retry_now))
        g.snapshot_refresh = cache.status(key, value)
        return value

    def check_idle_jobs():
        # A running job needs only a scheduler heartbeat, not a history scan.
        for selected_host in recovery_watch.hosts():
            targets=recovery_watch.targets(selected_host)
            if not targets:
                continue
            try:
                value=cache.try_host_call(selected_host,lambda:app.config.get('COLLECTOR',RemoteCollector)(selected_host,10).fetch_activity(targets),skip_if_recent=20)
                if value is None:
                    continue
                with guard:
                    busy={scope for op in operations.values() if op['state']=='running' for scope in (op['scope'], op['operation_host']+':'+str(op.get('job_id', '')))}
                candidates=recovery_watch.idle_candidates(selected_host,value,busy)
                for job_id in candidates:
                    with app.test_request_context('/api/jobs',query_string={'host':selected_host}):
                        # Only a new full observation can trigger recovery. Cached
                        # data returned while it loads is never fed to the watch.
                        snapshot(job_id,force=True)
            except (OSError,RuntimeError,ValueError):
                app.logger.info('Automatic recovery deferred: cluster status unavailable',exc_info=True)

    app.config['CHECK_IDLE_JOBS'] = check_idle_jobs

    def prepared_job(job_id):
        if not safe_job(job_id).startswith(prepared_jobs.START):
            return None
        return prepared_jobs.job(STATE, host(), job_id) or abort(404, 'This prepared job no longer exists: its workflow has been changed, prepared again or dispatched.')

    def job_snapshot(job_id, force=False, retry_now=False):
        if prepared := prepared_job(job_id):
            g.snapshot_refresh = dict(updated=time.time(), age_seconds=0, stale=False, refreshing=False, error='', retry_in=0)
            return prepared
        job = snapshot(safe_job(job_id), force=force, retry_now=retry_now).find_job(job_id)
        if not job:
            abort(404, 'Job not found on this SSH host.')
        return job

    def directory():
        requested = current_workflow_directory(request.args.get('directory'))
        if requested:
            old = workflows.path_at(requested, workflows.BASE)
            if old.parent == workflows.LEGACY_RUNS and (workflows.USER_RUNS / old.name).is_dir():
                requested = str(workflows.USER_RUNS / old.name)
        path = workflows.existing(requested, 'directory').resolve()
        allowed = [REPO / 'workflows/example-workflows', workflows.USER_RUNS]
        if not any(path.is_relative_to(root.resolve()) and path != root.resolve() for root in allowed):
            raise ValueError('Choose a workflow under workflows/example-workflows or workflows/my-workflows.')
        if not (path / 'Makefile').is_file():
            raise ValueError('Choose a directory containing a workflow Makefile.')
        return path

    def page(template, **kwargs):
        session.setdefault('csrf', secrets.token_hex(32))
        return render_template(template, host=host(), csrf=session['csrf'], repo=str(REPO), local_platform=__import__('platform').system(),
                               tptp_version=TPTP_DEFAULT_VERSION, tptp_default_root=TPTP_DEFAULT_ROOT,
                               site_partition=site_config.get('partition'), site_rest_url=site_config.get('rest_url'),
                               site_rest_version=site_config.get('rest_api_version'),
                               tptp_base_root=__import__('local_backend').settings()['tptp_root'] if host()=='local' else TPTP_ROOT,
                               szs_catalog={alias: dict(name=name, code=code, ontology=szs.ontology(name), category=szs.execution_status(name))
                                            for name,code in szs.STATUSES.items() for alias in (name,code)}, **kwargs)

    @app.get('/api/connection')
    def connection_settings():
        if host()=='local':
            from local_backend import settings
            return jsonify(settings())
        return jsonify(slurm_api.settings(host()))

    @app.post('/api/connection')
    def save_connection_settings():
        with guard:
            if any(op['state'] == 'running' for op in operations.values()):
                raise ValueError('Wait for current operations to finish before changing the scheduler connection.')
        if host()=='local':
            from local_backend import save_settings
            value=save_settings(request.get_json() or {})
        else:
            value = slurm_api.save_settings(host(), request.get_json() or {})
        with guard:
            cluster_cache.clear()
            cache.invalidate()
        return jsonify(value)

    @app.post('/api/connection/test')
    def test_connection_settings():
        if host()=='local':
            from local_backend import require_tools
            require_tools()
            return jsonify(message='Local backend ready. No SSH or SLURM is used.')
        if not slurm_api.enabled(host()):
            result = subprocess.run(['ssh', *connection_options(), '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '--', host(), 'true'], capture_output=True, timeout=20)
            if result.returncode:
                raise ValueError('SSH connection test failed. Check the SSH host and VPN connection.')
            return jsonify(message='SSH connected. Scheduler commands and file access use this host.')
        jobs = slurm_api.request(host(), 'jobs/state')
        return jsonify(message=f"SLURM API connected as {slurm_api.credentials(host())['user']}; {len(jobs.get('jobs', []))} tasks visible. Tokens stay in local server memory.")

    @app.get('/health')
    def health():
        if request.args.get('tab'):
            last_tab_check[0] = time.monotonic()
        tab_age = None if last_tab_check[0] is None else round(time.monotonic() - last_tab_check[0], 1)
        return jsonify(app='slurmy-web', repository=str(REPO), pid=os.getpid(),
                       web_version=startup_web_version, boot=boot_id, tab_age=tab_age)

    @app.get('/')
    def index():
        return page('jobs.html')

    @app.get('/cluster')
    def cluster_page():
        return page('local_status.html') if host()=='local' else page('cluster.html')

    @app.get('/api/local-status')
    def local_status():
        from local_backend import jobs,job_path,read_json,alive,settings
        value=settings();tasks=[]
        for job in jobs():
            directory=job_path(job['id'])
            if not alive(read_json(directory/'controller.json')):continue
            for batch,state in read_json(directory/'local-state.json').get('active',{}).items():
                tasks.append(dict(id=job['id'],name=job['name'],batch=batch,cores=state['cores'],memory=state['memory']))
        return jsonify(**value,tasks=tasks,running=len(tasks),allocated_cores=len({core for task in tasks for core in task['cores']}))

    @app.get('/api/cluster')
    def cluster_status():
        if host()=='local':return local_status()
        partition = request.args.get('partition') or site_config.get('partition')
        key = (host(), partition)
        with guard:
            cached = cluster_cache.get(key)
            if cached and request.args.get('fresh') != '1' and time.monotonic() - cached[0] < 10:
                return jsonify(cached[1])
        value = app.config.get('CLUSTER_COLLECTOR', fetch_status)(*key)
        with guard:
            cluster_cache[key] = (time.monotonic(), value)
            if len(cluster_cache) > 16:
                cluster_cache.pop(next(iter(cluster_cache)))
        return jsonify(value)

    @app.get('/api/cluster/node')
    def cluster_node_jobs():
        if host()=='local':return jsonify(node=__import__('platform').node(),partition='local',updated=time.time(),jobs=[])
        partition = request.args.get('partition') or site_config.get('partition')
        node = request.args.get('node', '')
        value = app.config.get('CLUSTER_NODE_COLLECTOR', fetch_status)(
            host(), partition, node=node)
        return jsonify(node=node, partition=partition, updated=value['updated'],
                       jobs=[job for job in value['jobs'] if job['state'].upper().startswith(('RUNNING', 'COMPLETING'))])

    @app.get('/jobs/<job_id>')
    def job_page(job_id):
        if submitted := prepared_jobs.started_as(STATE, host(), safe_job(job_id)):
            return redirect(url_for('job_page', job_id=submitted, host=host()))
        return page('job.html', job_id=safe_job(job_id))

    @app.get('/jobs/<job_id>/problems/<int:task_id>')
    def problem_page(job_id, task_id):
        return page('problem.html', job_id=safe_job(job_id), task_id=task_id)

    def created_label(path):
        try:
            value = json.loads(workflows.definition_path(path).read_text()).get('_created_at')
            epoch = float(value) if value is not None else path.stat().st_ctime
            return datetime.fromtimestamp(epoch).astimezone().strftime('%Y-%m-%d %H:%M')
        except (OSError, ValueError, TypeError, OverflowError):
            return datetime.fromtimestamp(path.stat().st_ctime).astimezone().strftime('%Y-%m-%d %H:%M')

    @app.get('/workflows')
    def workflow_list():
        def entries(root):
            return [dict(name=(path.name.removeprefix('example-') if root == workflows.USER_RUNS else path.name),
                         directory=str(path.resolve()), created=created_label(path)) for path in workflows.workflow_folders(root)]
        return page('experiments.html', user_workflows=entries(workflows.USER_RUNS),
                    example_workflows=entries(REPO / 'workflows/example-workflows'))

    @app.get('/experiments')
    def legacy_experiments():
        return redirect(url_for('workflow_list', host=host()))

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

    @app.get('/api/workflows/summary')
    def workflow_summary():
        """A quick overview of a workflow for the Workflows page, from its saved files and the
        jobs list as last fetched (never a new cluster query)."""
        path = directory()
        data = workflows.decisions(path, check_paths=False)
        counts = workflow_counts(path)
        def limits(row):
            return dict(name=row.get('solver_name') or Path(str(row.get('command', '')).split(' ')[0]).name,
                        wc=row.get('wc_limit'), cpu=row.get('cpu_limit'), memory=row.get('mem_limit'), cores=row.get('cores'))
        limiter = str(data.get('limiter') or '')
        limiter_name = Path(limiter.split(' ')[0].strip("'\"")).name if limiter else ''
        jobs = []
        value = without_deleted(host(), cache.peek((host(), None)))
        if value is not None:
            linked = {str(path), *json.loads((workflows.definition_path(path)).read_text(encoding='utf-8')).get('_previous_directories', [])} \
                if workflows.definition_path(path).is_file() else {str(path)}
            for job in value.jobs:
                if current_workflow_directory(job.metadata.get('workflow_directory', '')) in linked:
                    jobs.append(dict(name=job_name_parts(job)[2], state=job.state, percent=round(job.percent or 0, 1),
                                     created=time.strftime('%Y-%m-%d %H:%M', time.localtime(job.created_epoch)) if job.created_epoch else ''))
        jobs.sort(key=lambda job: job['created'], reverse=True)
        from problem_selection import names as selected_names
        globs, selections = list(data.get('globs') or []), list(data.get('problem_selections') or [])
        name_files, modes = list(data.get('problem_selection_files') or []), list(data.get('problem_selection_modes') or [])
        def problem_source(index, source):
            try:
                chosen = selected_names(selections[index]) if index < len(selections) else []
            except ValueError:
                chosen = []
            files = [str(part.get('name') or Path(part.get('path', '')).name) for part in (name_files[index] if index < len(name_files) and isinstance(name_files[index], list) else [])
                     if isinstance(part, dict)] if index < len(modes) and modes[index] == 'files' else []
            return dict(source=slurmy_paths.contract_path(source), selected=len(chosen), name_files=[name for name in files if name and name != 'Saved names'])
        return jsonify(name=path.name.removeprefix('example-') if path.parent == workflows.USER_RUNS else path.name,
                       example=path.parent != workflows.USER_RUNS, created=created_label(path),
                       solver_count=counts.get('solvers'), problem_count=counts.get('problems'),
                       solvers=[limits(row) for row in data.get('configurations') or []][:12],
                       more_solvers=max(0, len(data.get('configurations') or []) - 12),
                       problems=[problem_source(index, source) for index, source in enumerate(globs[:6])], more_problems=max(0, len(globs) - 6),
                       explicit_pairs=data.get('mode') == 'jobpairs',
                       axioms=slurmy_paths.contract({'axiom_globs': list(data.get('axiom_globs') or [])[:4]})['axiom_globs'],
                       limiter=limiter_name, partition=data.get('partition') or '', max_tasks=max_tasks_label(data),
                       account=data.get('account') or '', reservation=data.get('reservation') or '',
                       batch_size=data.get('batch_size') or '', pair_order=data.get('pair_order') or '',
                       jobs_known=value is not None, job_count=len(jobs), latest_job=jobs[0] if jobs else None,
                       url='/workflow?' + urllib.parse.urlencode(dict(directory=str(path), host=host())))

    @app.get('/api/workflow/reservation-check')
    def workflow_reservation_check():
        """Before dispatching: does the workflow's SLURM reservation exist, and may this user use it now?"""
        path = directory()
        data = workflows.decisions(path, check_paths=False)
        reservation = data.get('reservation') or ''
        if not reservation or host() == 'local':
            return jsonify(reservation='', errors=[], warnings=[])
        import reservations
        try:
            result = reservations.check(host(), reservation, data.get('account') or '', data.get('partition') or '')
        except RuntimeError as exc:
            return jsonify(reservation=reservation, errors=[], warnings=[], unavailable=str(exc))
        return jsonify(reservation=reservation, **result)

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

    @app.get('/workflow')
    def workflow():
        path = directory()
        from .workflow_files import FILES
        from .workflow_paths import workflow_file
        files = {name: workflow_file(path, name).read_text() for name in
                 FILES if workflow_file(path, name).is_file()}
        name = path.name.removeprefix('example-') if path.parent == workflows.USER_RUNS else path.name
        created = created_label(path)
        # The SLURM settings, summarised under Prepare & dispatch job.
        try:
            slurm = slurm_summary(workflows.decisions(path, check_paths=False))
        except Exception:
            slurm = None
        return page('experiment.html', directory=str(path), name=name, created=created, files=files,
                    counts=workflow_counts(path), slurm=slurm, build_only=builds_only(path),
                    base=str(workflows.USER_RUNS.resolve()) + os.sep,
                    prepared=(path / 'submit.sh').is_file())

    @app.get('/experiment')
    def legacy_experiment():
        return redirect(url_for('workflow', host=host(), directory=request.args.get('directory', '')))

    @app.get('/new')
    def new():
        existing = sorted(path.name for path in workflows.USER_RUNS.iterdir() if (path / 'Makefile').is_file()) if workflows.USER_RUNS.is_dir() else []
        return page('new.html', base=str(workflows.BASE), initial=None, editing=False,
                    slurm=slurm_summary({}), build_only=False,
                    known_hardware=known_hardware(), existing_names=existing)

    @app.get('/api/solver-configurations')
    def solver_configurations():
        if 'directory' in request.args:
            path = directory()
            return jsonify(configurations=workflows.copyable_solver_configurations(path))
        # In the order of the Workflows page: your workflows, then the examples.
        roots = (('My workflows', workflows.USER_RUNS),
                 ('Example workflows', REPO / 'workflows/example-workflows'))
        items = [dict(group=group, name=path.name, directory=str(path.resolve()))
                 for group, root in roots for path in workflows.workflow_folders(root)]
        return jsonify(workflows=items)

    @app.get('/api/problem-sources')
    def problem_sources():
        path = directory()
        data = workflows.decisions(path, check_paths=False)
        globs = list(data.get('globs') or [])
        if not globs and workflows.workflow_file(path, 'solver-problem-pairs.csv').is_file():
            for row in workflows.imported_rows(workflows.workflow_file(path, 'solver-problem-pairs.csv'), check_paths=False):
                value = row['problem']
                if value.startswith('tptp:'):
                    from slurmy_archives import tptp_collection_root
                    collection = tptp_collection_root(value[5:])
                    if collection:
                        version = Path(collection).name if Path(collection).name.startswith('TPTP-') else 'TPTP-v9.2.1'
                        value = 'tptp://' + version + '/' + str(Path(value[5:]).relative_to(collection))
                    else:value = 'cluster:'+value[5:]
                globs.append(value)
        from problem_selection import names
        selections = data.get('problem_selections') or []
        sources = {}; modes = {}
        for index, glob in enumerate(globs):
            selection = names(selections[index] if index < len(selections) else '')
            key=(glob, tuple(selection))
            sources.setdefault(key, selection)
            saved_modes=data.get('problem_selection_modes') or []
            modes.setdefault(key,saved_modes[index] if index<len(saved_modes) else ('names' if selection else 'disabled'))
        return jsonify(globs=[key[0] for key in sources], problem_selections=list(sources.values()), problem_selection_modes=list(modes.values()))

    @app.get('/api/axiom-sources')
    def axiom_sources():
        data = workflows.decisions(directory(), check_paths=False)
        globs = data.get('axiom_globs') or []
        return jsonify(globs=list(dict.fromkeys(globs)))

    @app.get('/api/limiter-configuration')
    def limiter_configuration():
        return jsonify(workflows.copyable_limiter_configuration(directory()))

    @app.get('/workflow/edit')
    def edit_workflow():
        path = directory()
        if path.parent != workflows.USER_RUNS.resolve():
            raise ValueError('Copy an example before editing it.')
        data = workflows.decisions(path)
        if data.get('limiter_mode') == 'existing':
            data['limiter'] = workflows.copyable_limiter_configuration(path)['invocation']
            data['limiter_mode'] = 'inline'
            data['limiter_file'] = ''
        return page('new.html', base=str(workflows.BASE), initial=data,
                    editing=True, directory=str(path), known_hardware=known_hardware(),
                    name=path.name.removeprefix('example-'), created=created_label(path),
                    slurm=slurm_summary(data), build_only=builds_only(path),
                    counts=workflow_counts(path))

    @app.get('/about')
    def about():
        import version
        return page('about.html', version=version.label(), revision=version.revision(), release_tag=version.tag())

    @app.get('/logo.svg')
    def logo():
        return send_file(REPO / 'implementation/logo.svg')

    @app.get('/api/jobs')
    def jobs():
        # Update submission records before copying them: preparation may have
        # replaced metadata, and remote submission may already have printed its ID.
        with guard:
            dispatching = [op for op in operations.values()
                           if op.get('provisional_job_id') and not op.get('job_id') and op['state'] == 'running']
        for operation in dispatching:
            log_path = STATE / (operation['id'] + '.log')
            log = log_path.read_text(encoding='utf-8', errors='replace') if log_path.is_file() else ''
            if 'Submission phase:' in log or re.search(r'^bash ./submit.sh$', log, re.MULTILINE):
                operation['preparation_complete'] = True
            match = re.search(r'^Slurmy job ID: ([A-Za-z0-9._-]+)$', log, re.MULTILINE)
            if match and not operation.get('job_id'):
                announce_operation_job(operation, match.group(1), Path(operation['operation_cwd']),
                                       {'SLURMY_HOST': operation['operation_host']})
            with guard:
                item = announced_jobs.get((operation['operation_host'], operation['provisional_job_id']))
                if item:
                    details = dispatch_metadata(operation, Path(operation['operation_cwd']))
                    item['total'] = int(details.get('task_count', 0) or 0)
                    item['phase'] = submission_progress.text(submission_progress.current(log[-16384:]))
                    item['state'] = 'DISPATCHING' if operation['state'] == 'running' else operation['state'].upper()
        with guard:
            local = [item.copy() for (item_host, _), item in announced_jobs.items() if item_host == host()]
        # fresh=1 (the Refresh button) asks the cluster now, even during the back-off after a failure.
        value = snapshot(retry_now=request.args.get('fresh') == '1')
        folder = request.args.get('directory')
        linked = {folder} if folder else None
        if folder:
            manifest = workflows.definition_path(Path(folder))
            if manifest.is_file():
                linked.update(json.loads(manifest.read_text(encoding='utf-8')).get('_previous_directories', []))
        # A workflow view needs no progress/ETA/outcome calculations for jobs
        # belonging to other workflows. Keep collection shared, filter first.
        selected = (job for job in value.jobs if linked is None or
                    current_workflow_directory(job.metadata.get('workflow_directory', '')) in linked)
        items = [monitored_summary(job) for job in selected]
        updated = value.fetched_epoch
        remote_ids = {item['id'] for item in items}
        items.extend(item for item in local if item['id'] not in remote_ids and
                     (linked is None or item['directory'] in linked))
        # Jobs that were only prepared. While one is being dispatched or prepared again, that is listed instead.
        with guard:
            busy = {op['scope'] for op in operations.values() if op['state'] == 'running' and op['operation_host'] == host()}
        for job_id in prepared_jobs.ids(STATE, host()):
            job = prepared_jobs.job(STATE, host(), job_id)
            if job and job.metadata['workflow_directory'] not in busy and (linked is None or job.metadata['workflow_directory'] in linked):
                items.append(monitored_summary(job))
        # Archived jobs are listed only in the Jobs page's recovery archive.
        archived = archived_jobs(host())
        items = [item for item in items if item['id'] not in archived]
        extra = {}
        if folder:
            from job_names import unused_job_name
            path = Path(folder)
            base = path.name.removeprefix('example-') if path.parent == workflows.USER_RUNS else path.name
            names = {job_name_parts(job)[2] for job in value.jobs} | {item.get('name') for item in local}
            try:
                extra['default_name'] = unused_job_name(base, names)
            except ValueError:
                pass
        return jsonify(jobs=items, updated=updated, refresh=g.snapshot_refresh, **extra)

    @app.get('/api/jobs/<job_id>')
    def job_data(job_id):
        job = job_snapshot(job_id, retry_now=request.args.get('fresh') == '1')
        query = request.args.get('q', '').lower()
        outcomes = request.args.getlist('outcome')
        origins = request.args.getlist('origin')
        if outcomes and not origins:
            origins = [''] * len(outcomes)
        if len(outcomes) != len(origins) or any(
            not label or len(label) > 100 or len(source) > 40
            for label, source in zip(outcomes, origins)
        ):
            abort(400, 'Invalid outcome filter.')
        selected_outcomes = set(zip(outcomes, origins))
        page_number,per_page,sort,direction=call_page_args()
        rows,matched=task_page(job,page_number,per_page,sort,direction,query,selected_outcomes)
        if not hasattr(job,'_view_outcomes'):job._view_outcomes=outcome_breakdown(job)
        return jsonify(**{**monitored_summary(job),"outcomes":job._view_outcomes},following=following(job),tasks=rows,matched=matched, refresh=g.snapshot_refresh, publishing=publisher_status(host(), job_id),
                       view=saved_view_settings(job), archived=job_id in archived_jobs(host()),
                       git_versions=job.metadata.get('git_versions') or [], **job_dimensions(job))

    def following(job):
        """The solutions of solvers that others follow; only then is the (larger) pairs table needed here."""
        if not hasattr(job, '_following'):
            job._following = None
            if any(getattr(definition, 'uses', ()) for definition in job.tasks.values()):
                from .following import following_table
                if not hasattr(job, '_pair_matrix'):
                    job._pair_matrix = pair_matrix(job)
                job._following = following_table(job._pair_matrix)
        return job._following

    @app.post('/api/name-file')
    def name_file():
        """Read a local file of problem names chosen by path (it is read again at save and dispatch)."""
        import problem_selection
        value = (request.get_json() or {}).get('path')
        if not isinstance(value, str) or not value.startswith('/'):
            raise ValueError('Choose a file of problem names by its full path.')
        path = Path(value)
        if path.is_file() and path.stat().st_size > 20 * 2**20:
            raise ValueError('That file is too large to be a list of problem names (over 20 MB).')
        return jsonify(name=path.name, path=str(path), content=problem_selection.read_part({'path': str(path)}))

    @app.post('/api/native-pick')
    def native_pick():
        # The server runs on the user's own computer, so it can show the system's file dialog.
        from .native_picker import pick
        data = request.get_json() or {}
        return jsonify(pick(data.get('kind'), data.get('start', ''), data.get('title', '')))

    @app.get('/api/jobs/<job_id>/tasks/<int:task_id>')
    def job_task(job_id, task_id):
        job = job_snapshot(job_id)
        if task_id not in job.tasks and task_id not in job.results:
            abort(404, 'No such solver-problem pair.')
        return jsonify(next(task_rows(job, [task_id])))

    @app.get('/api/jobs/<job_id>/matrix')
    def job_matrix(job_id):
        job = job_snapshot(job_id)
        order = request.args.get('order', 'workflow')
        if order not in {'workflow', 'name'}:
            abort(400, 'Order must be workflow or name.')
        page_number, per_page, _, _ = call_page_args()
        if not hasattr(job, '_pair_matrix'):
            job._pair_matrix = pair_matrix(job)
        matrix = job._pair_matrix
        problems = matrix['problems']
        if order == 'name':
            problems = sorted(problems, key=lambda path: (problem_name(path).casefold(), path))
        all_problems = len(problems)
        selected = selected_outcomes()
        solvers = selected_solvers(matrix)
        problems = matching_problems(matrix, following_problems(matrix, searched_problems(problems)), selected, solvers)
        summary = filtered_summary(matrix, problems, selected, solvers)
        page = problems[page_number * per_page:(page_number + 1) * per_page]
        rows = [dict(problem=problem_path(path), name=problem_name(path),
                     cells=[matrix['cells'].get((path, solver)) for solver in solvers]) for path in page]
        return jsonify(solvers=solvers, headings=solver_inputs.headings(solvers, matrix['uses']), success=[counts['success'] for counts in summary], summary=summary, rows=rows,
                       all_solvers=len(matrix['solvers']), linked=bool(matrix['uses']),
                       total_problems=len(problems), all_problems=all_problems, page=page_number, per_page=per_page, order=order)

    # Downloads go to TOP/TYPE/JOB: TOP is the job's top-level download folder (job-results
    # unless the user chose another one), TYPE is standard, debug, starexec or web-pages, and JOB
    # is the job's name. Each download folder holds a hidden record of what it holds, so
    # choosing another TOP starts with a full download.
    def default_download_root():
        return REPO / 'job-results'

    def download_folder_name(job):
        from download_layout import folder_name
        try:
            name = job_name_parts(job)[2]
        except AttributeError:
            name = getattr(job, 'job_id', '') or 'job'
        return folder_name(name, getattr(job, 'created_epoch', 0) or 0)

    def read_download_roots():
        try:
            value = json.loads((STATE / 'download-roots.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    def download_root(job_id, job=None):
        """The job's top-level download folder: its own choice, else the one last chosen
        for its workflow, else job-results."""
        values = read_download_roots()
        from download_layout import chosen_root, DEFAULT_ROOT
        workflow = None
        if job is not None:
            try:
                workflow = publish_key(job)
            except AttributeError:
                pass
        root = chosen_root(values, host(), job_id, workflow)
        return default_download_root() if root == DEFAULT_ROOT else root

    def save_download_root(job_id, job, root):
        with publishers_lock:
            values = read_download_roots()
            values['job:' + host() + '\0' + job_id] = str(root)
            values['workflow:' + publish_key(job)] = str(root)
            STATE.mkdir(parents=True, exist_ok=True)
            temporary = STATE / 'download-roots.tmp'
            temporary.write_text(json.dumps(values, indent=1, sort_keys=True), encoding='utf-8')
            temporary.replace(STATE / 'download-roots.json')

    def remember_job_download_root(job_id, root):
        # Recorded per job, so that web-app/download.py uses the same folder.
        with publishers_lock:
            values = read_download_roots()
            if values.get('job:' + host() + '\0' + job_id) == str(root):
                return
            values['job:' + host() + '\0' + job_id] = str(root)
            STATE.mkdir(parents=True, exist_ok=True)
            temporary = STATE / 'download-roots.tmp'
            temporary.write_text(json.dumps(values, indent=1, sort_keys=True), encoding='utf-8')
            temporary.replace(STATE / 'download-roots.json')

    def download_destination(job_id, job, kind):
        from download_layout import destination
        root = download_root(job_id, job)
        return root, destination(root, kind, download_folder_name(job))

    def web_pages_directory(job):
        # One folder per job, so each download replaces the previous one.
        return download_destination(job.job_id, job, 'web-pages')[1]

    def move_download_state(old_id, new_id, job):
        """A renamed job keeps its chosen download folder and its downloads."""
        root = download_root(old_id, job)
        with publishers_lock:
            values = read_download_roots()
            chosen = values.pop('job:' + host() + '\0' + old_id, None)
            if chosen is not None:
                values['job:' + host() + '\0' + new_id] = chosen
                temporary = STATE / 'download-roots.tmp'
                temporary.write_text(json.dumps(values, indent=1, sort_keys=True), encoding='utf-8')
                temporary.replace(STATE / 'download-roots.json')
        # Each download's hidden record names the job, so "only new results" keeps working.
        for folder in downloaded_snapshots(root, host(), old_id):
            for ledger in folder.glob('.*_downloaded-pairs.json'):
                try:
                    data = json.loads(ledger.read_text(encoding='utf-8'))
                except (OSError, ValueError):
                    continue
                if isinstance(data, dict) and data.get('job_id') == old_id:
                    data['job_id'] = new_id
                    ledger.write_text(json.dumps(data), encoding='utf-8')

    @app.get('/api/jobs/<job_id>/download-folder')
    def job_download_folder(job_id):
        job_id = safe_job(job_id)
        job = job_snapshot(job_id)
        return jsonify(root=str(download_root(job_id, job)), default=str(default_download_root()), folder=download_folder_name(job))

    @app.post('/api/jobs/<job_id>/download-folder')
    def set_job_download_folder(job_id):
        job_id = safe_job(job_id)
        value = (request.get_json(silent=True) or {}).get('root')
        if not isinstance(value, str) or not value.strip() or '\x00' in value or len(value) > 4096:
            raise ValueError('Enter a folder for the downloads.')
        root = Path(slurmy_paths.expand_path(value.strip())).expanduser()
        if not root.is_absolute():
            raise ValueError('Enter an absolute path (starting with / or ~), or a slurmy: path.')
        if root.exists() and not root.is_dir():
            raise ValueError(f'{root} is a file, not a folder.')
        job = job_snapshot(job_id)
        save_download_root(job_id, job, root)
        return jsonify(root=str(root), folder=download_folder_name(job))

    ACTIVE_JOB_STATES = {'RUNNING', 'PENDING', 'SUBMITTED', 'SUBMITTING', 'DISPATCHING'}
    MINIMUM_PUBLISH_INTERVAL = 60

    def export_web_pages(job, job_id):
        """Write the job's standalone web pages; returns (folder, written paths)."""
        from .web_pages import write_pages
        if not hasattr(job, '_view_outcomes'):
            job._view_outcomes = outcome_breakdown(job)
        if not hasattr(job, '_pair_matrix'):
            job._pair_matrix = pair_matrix(job)
        directory = web_pages_directory(job)
        written = write_pages(directory, job_name_parts(job)[2], job_id, job._view_outcomes, job._pair_matrix,
                              problem_name, download_path, job_dimensions(job), following=following(job), running=job.state.upper() in ACTIVE_JOB_STATES,
                              view=saved_view_settings(job))
        return directory, written

    def run_publish_command(directory, command):
        """Run the user's own publish command (e.g. scp * user@server:public_html/results) in the
        job's web-pages folder, through their shell so that aliases, globs and PATH work as typed."""
        shell = os.environ.get('SHELL') if os.path.isabs(os.environ.get('SHELL') or '') and os.access(os.environ['SHELL'], os.X_OK) else '/bin/sh'
        try:
            # No keyboard input, so a password prompt fails at once instead of hanging.
            result = subprocess.run([shell, '-c', command], cwd=directory, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace', timeout=120)
        except subprocess.TimeoutExpired as exc:
            output = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout or b'').decode(errors='replace')
            return dict(ok=False, code=None, output=(output or '')[-4000:], message='The publish command did not finish within 2 minutes and was stopped.')
        return dict(ok=result.returncode == 0, code=result.returncode, output=result.stdout[-4000:],
                    message='Published.' if result.returncode == 0 else f'The publish command failed (exit status {result.returncode}).')

    # Repeated export and publish, one schedule per job, run by the server so that closing the
    # browser does not stop it. It ends after publishing the finished job's final pages, when
    # the user sets the repeat time to 0, or when the app stops.
    publishers, publishers_lock = {}, threading.Lock()
    app.config['PUBLISHERS'] = publishers

    def publisher_status(selected_host, job_id):
        with publishers_lock:
            entry = publishers.get((selected_host, job_id))
            return None if entry is None else {key: entry[key] for key in ('interval', 'last', 'ok', 'message', 'next')}

    def publish_loop(selected_host, job_id, entry):
        while not entry['stop'].is_set():
            if time.time() < entry['next']:
                entry['stop'].wait(min(1.0, entry['next'] - time.time()))
                continue
            finished = False
            with app.test_request_context('/api/jobs', query_string={'host': selected_host}):
                try:
                    job = job_snapshot(job_id, force=True)
                    finished = job.state.upper() not in ACTIVE_JOB_STATES
                    directory, _ = export_web_pages(job, job_id)
                    result = run_publish_command(directory, entry['command'])
                    entry.update(ok=result['ok'], message=result['message'] + (' ' + result['output'].strip().splitlines()[-1] if not result['ok'] and result['output'].strip() else ''))
                except Exception as exc:  # keep trying at the next interval
                    entry.update(ok=False, message=f'Could not export and publish: {exc}')
            entry.update(last=time.time(), next=time.time() + entry['interval'])
            if finished:
                entry['message'] = 'Job finished; final pages published.' if entry['ok'] else entry['message']
                break
        with publishers_lock:
            if publishers.get((selected_host, job_id)) is entry:
                del publishers[(selected_host, job_id)]

    def schedule_publishing(selected_host, job_id, command, interval):
        with publishers_lock:
            old = publishers.pop((selected_host, job_id), None)
            if old:
                old['stop'].set()
            if not interval:
                return None
            entry = dict(command=command, interval=interval, last=time.time(), ok=True, message='Published.',
                         next=time.time() + interval, stop=threading.Event())
            publishers[(selected_host, job_id)] = entry
        threading.Thread(target=publish_loop, args=(selected_host, job_id, entry), name=f'slurmy-publish-{job_id}', daemon=True).start()
        return entry

    # Publish commands are kept on disk per workflow (or per job name for jobs without one),
    # so they survive restarts of the app and are offered again for the workflow's next jobs.

    def publish_key(job):
        workflow_directory, _, name = job_name_parts(job)
        return workflow_directory or 'job:' + name

    def saved_publish_settings(job):
        """The publish command and repeat time last used for the job's workflow (older
        entries hold only the command)."""
        try:
            value = json.loads((STATE / 'publish-commands.json').read_text(encoding='utf-8')).get(publish_key(job), '')
        except (OSError, ValueError, AttributeError):
            value = ''
        if isinstance(value, str):
            return value, 0
        if not isinstance(value, dict):
            return '', 0
        command, repeat = value.get('command', ''), value.get('repeat', 0)
        command = command if isinstance(command, str) else ''
        valid = isinstance(repeat, int) and not isinstance(repeat, bool) and (repeat == 0 or repeat >= MINIMUM_PUBLISH_INTERVAL)
        return command, repeat if valid else 0

    def save_publish_settings(job, command, repeat):
        with publishers_lock:
            try:
                values = json.loads((STATE / 'publish-commands.json').read_text(encoding='utf-8'))
                values = values if isinstance(values, dict) else {}
            except (OSError, ValueError):
                values = {}
            values[publish_key(job)] = dict(command=command, repeat=repeat)
            STATE.mkdir(parents=True, exist_ok=True)
            temporary = STATE / 'publish-commands.tmp'
            temporary.write_text(json.dumps(values, indent=1, sort_keys=True), encoding='utf-8')
            temporary.replace(STATE / 'publish-commands.json')

    # How the results tables were last sorted for a workflow (in the app or the saved pages),
    # so that the workflow's next jobs and their web pages start the same way.
    VIEW_CHOICES = {'summaryTie': ('cpu', 'wall'), 'matrixTie': ('cpu', 'wall'),
                    'matrixSolvers': ('successes', *SOLVER_ORDERS), 'matrixProblems': ('workflow', 'name')}

    def clean_view_settings(value):
        value = value if isinstance(value, dict) else {}
        clean = {key: value[key] for key, choices in VIEW_CHOICES.items() if value.get(key) in choices}
        sort = value.get('summarySort')
        if isinstance(sort, dict) and sort.get('direction') in ('asc', 'desc'):
            status = sort.get('status')
            if isinstance(status, str) and len(status) <= 500:
                clean['summarySort'] = dict(status=status, direction=sort['direction'])
            elif sort.get('key') in ('solver', 'success', 'nosuccess', 'unfinished', 'total'):
                clean['summarySort'] = dict(key=sort['key'], direction=sort['direction'])
        return clean

    def saved_view_settings(job):
        try:
            value = json.loads((STATE / 'view-settings.json').read_text(encoding='utf-8')).get(publish_key(job))
        except (OSError, ValueError, AttributeError):
            value = None
        return clean_view_settings(value)

    @app.post('/api/jobs/<job_id>/view')
    def save_job_view(job_id):
        changes = clean_view_settings(request.get_json(silent=True))
        job = job_snapshot(job_id)
        with publishers_lock:
            try:
                values = json.loads((STATE / 'view-settings.json').read_text(encoding='utf-8'))
                values = values if isinstance(values, dict) else {}
            except (OSError, ValueError):
                values = {}
            key = publish_key(job)
            values[key] = {**clean_view_settings(values.get(key)), **changes}
            STATE.mkdir(parents=True, exist_ok=True)
            temporary = STATE / 'view-settings.tmp'
            temporary.write_text(json.dumps(values, indent=1, sort_keys=True), encoding='utf-8')
            temporary.replace(STATE / 'view-settings.json')
        return jsonify(view=values[key])

    @app.post('/api/jobs/<job_id>/web-pages/publish')
    def publish_job_web_pages(job_id):
        """Publish the downloaded pages now with the user's command, and set or stop repeating
        the export and publish every REPEAT seconds while the job runs (0: no repeat)."""
        data = request.get_json() or {}
        command, repeat = data.get('command'), data.get('repeat', 0)
        if not isinstance(command, str) or not command.strip() or len(command) > 1000 or '\x00' in command:
            raise ValueError('Enter a publish command of at most 1,000 characters.')
        if isinstance(repeat, bool) or not isinstance(repeat, int) or repeat < 0 or 0 < repeat < MINIMUM_PUBLISH_INTERVAL:
            raise ValueError(f'Repeat every 0 seconds (no repeat) or at least {MINIMUM_PUBLISH_INTERVAL} seconds.')
        # Export again from the latest results right before publishing: the pages saved when the
        # dialog opened may be minutes old by the time Publish is pressed.
        job = job_snapshot(job_id, force=True)
        directory, _ = export_web_pages(job, job_id)
        save_publish_settings(job, command, repeat)
        result = run_publish_command(directory, command)
        running = job.state.upper() in ACTIVE_JOB_STATES
        schedule_publishing(host(), job_id, command, repeat if running else 0)
        return jsonify(**result, repeating=publisher_status(host(), job_id), running=running)

    @app.post('/api/jobs/<job_id>/web-pages/stop')
    def stop_publishing_job_web_pages(job_id):
        schedule_publishing(host(), job_id, '', 0)
        return jsonify(stopped=True)

    @app.post('/api/jobs/<job_id>/web-pages')
    def job_web_pages(job_id):
        # Standalone copies of the Solver Results Summary and the Solver-Problem Pairs table.
        job = job_snapshot(job_id)
        directory, written = export_web_pages(job, job_id)
        command, repeat = saved_publish_settings(job)
        return jsonify(directory=str(directory), relative=str(directory.relative_to(REPO)) if directory.is_relative_to(REPO) else str(directory), files=[path.name for path in written],
                       repeating=publisher_status(host(), job_id), publish_command=command, publish_repeat=repeat)

    @app.get('/api/jobs/<job_id>/matrix.csv')
    def job_matrix_csv(job_id):
        # The whole Solver-Problem Pairs table (every problem, in the chosen order) as CSV.
        job = job_snapshot(job_id)
        order = request.args.get('order', 'workflow')
        if order not in {'workflow', 'name'}:
            abort(400, 'Order must be workflow or name.')
        if not hasattr(job, '_pair_matrix'):
            job._pair_matrix = pair_matrix(job)
        matrix = job._pair_matrix
        problems = matrix['problems']
        if order == 'name':
            problems = sorted(problems, key=lambda path: (problem_name(path).casefold(), path))
        all_problems = len(problems)
        selected = selected_outcomes()
        solvers = selected_solvers(matrix)
        problems = matching_problems(matrix, following_problems(matrix, searched_problems(problems)), selected, solvers)
        summary = filtered_summary(matrix, problems, selected, solvers)
        stream = io.StringIO(newline='')
        writer = csv.writer(stream)
        # A display column per solver only when a postprocessor reported display texts.
        displays = any('display' in cell for cell in matrix['cells'].values())
        header = ['Problem', 'Path']
        for solver in solvers:
            header += [f'{solver} status'] + ([f'{solver} display'] if displays else []) + [f'{solver} CPU (s)', f'{solver} WC (s)']
        writer.writerow(header)
        padding = [''] if displays else []
        summary_row = ['Summary', 'Successes/NoSuccesses/problems']
        for counts in summary:
            summary_row += [f"{counts['success']}/{counts['no_success']}/{counts['problems']}", *padding, '', '']
        writer.writerow(summary_row)
        number = lambda value: '' if value is None else f'{value:.3f}'.rstrip('0').rstrip('.')
        times_row = ['Success CPU/WC', 'Average CPU and WC seconds of successful pairs']
        for counts in summary:
            times_row += ['', *padding, number(counts.get('success_cpu')), number(counts.get('success_wall'))]
        writer.writerow(times_row)
        for path in problems:
            row = [problem_name(path), download_path(path)]
            for solver in solvers:
                cell = matrix['cells'].get((path, solver))
                shown = [cell.get('display', '')] if displays and cell else padding
                row += [cell['code'], *shown, number(cell['cpu']), number(cell['wall'])] if cell else ['', *padding, '', '']
            writer.writerow(row)
        filename = re.sub(r'[^A-Za-z0-9._-]+', '_', job_id) + '-solver-problem-pairs.csv'
        return Response(stream.getvalue(), mimetype='text/csv',
                        headers={'Content-Disposition': f'attachment; filename="{filename}"'})

    @app.post('/api/jobs/<job_id>/name')
    def rename_job(job_id):
        job_id = safe_job(job_id)
        name = display_name((request.get_json() or {}).get('name', ''))
        job = job_snapshot(job_id)
        if job_id.startswith(prepared_jobs.START):
            prepared_jobs.rename(STATE, host(), job_id, name)
            return jsonify(id=job_id, name=name, warning='')
        if job.active_records or (job.submission_state == 'submitting' and job.controller_state != 'inactive'):
            abort(409, 'Wait until every SLURM allocation for this job has finished before renaming its directory.')
        with guard:
            if any(op['state'] == 'running' and
                   (op['scope'] == host() + ':' + job_id or op.get('job_id') == job_id)
                   for op in operations.values()):
                abort(409, 'Wait for the active job operation to finish before renaming it.')
        if host()=='local':
            from local_backend import job_path,read_json,atomic_json
            metadata=read_json(job_path(job_id)/'metadata.json');metadata['job_name']=name
            atomic_json(job_path(job_id)/'metadata.json',metadata)
            cache.invalidate()
            return jsonify(id=job_id,name=name,warning='')
        new_id = renamed_job_id(job_id, name)
        local_old = REPO / 'job-results' / job_id
        local_new = REPO / 'job-results' / new_id
        verbose_old = REPO / 'job-results' / 'debug' / job_id
        verbose_new = REPO / 'job-results' / 'debug' / new_id
        if local_old.is_symlink() or verbose_old.is_symlink() or (new_id != job_id and
                (local_new.exists() or local_new.is_symlink() or verbose_new.exists() or verbose_new.is_symlink())):
            abort(409, 'The local result directory is a symlink or the new job ID already exists locally.')
        script = (REPO / 'implementation/templates/remote_rename_job.sh').read_text(encoding='utf-8')
        encoded = base64.b64encode(name.encode('utf-8')).decode('ascii')
        try:
            result = subprocess.run(['ssh', *connection_options(), '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '--', host(),
                                     'bash', '-s', '--', job_id, new_id, encoded],
                                    input=script, text=True, capture_output=True, timeout=90, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            abort(503, f'Could not confirm the rename over SSH: {exc}. Refresh jobs before retrying.')
        if result.returncode:
            abort(409, result.stderr.strip() or 'Could not rename the cluster job directory.')
        warning = ''
        try:
            if new_id != job_id:
                move_download_state(job_id, new_id, job)
                for old, new in ((local_old, local_new), (verbose_old, verbose_new)):
                    if old.is_dir():
                        old.rename(new)
            for local in (local_new, verbose_new) if new_id != job_id else (local_old, verbose_old):
                if not local.is_dir():
                    continue
                for filename in ('metadata.json', 'diagnostics/metadata.json', 'sync-metadata.json'):
                    path = local / filename
                    if not path.is_file():
                        continue
                    data = json.loads(path.read_text(encoding='utf-8'))
                    if path.name == 'metadata.json':
                        history = data.get('previous_job_ids', [])
                        if job_id != new_id and job_id not in history:
                            history.append(job_id)
                        data.update(job_id=new_id, job_name=name, previous_job_ids=history)
                    else:
                        data.update(slurmy_job_id=new_id, remote_directory=f'$HOME/slurmy/jobs/{new_id}',
                                    local_directory=str(local.resolve()))
                    temporary = path.with_suffix(path.suffix + '.tmp')
                    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
                    temporary.replace(path)
        except (OSError, ValueError, TypeError) as exc:
            warning = f'Cluster job renamed, but local downloaded results need attention: {exc}'
        with guard:
            deleted_jobs.discard((host(), new_id))
            announced = announced_jobs.pop((host(), job_id), None)
            if announced:
                announced.update(id=new_id, name=name)
                announced_jobs[(host(), new_id)] = announced
            cache.invalidate()
        return jsonify(id=new_id, name=name, warning=warning)

    @app.get('/api/jobs/<job_id>/diagnostic/<int:task_id>')
    def batch_diagnostic(job_id, task_id):
        job = job_snapshot(job_id)
        if not 0 <= task_id < job.task_count:
            abort(404, 'Solver-problem pair not found.')
        batch_id = job.task_batches.get(task_id, task_id // job.batch_size)
        allocation = batch_allocations(job).get(batch_id)
        if not allocation:
            return jsonify(text='No SLURM allocation is recorded for this batch.')
        slurm_id = allocation.array_job_id + '_' + (allocation.array_task_id or '0')
        content = app.config.get('COLLECTOR', RemoteCollector)(host(), 10).fetch_batch_log(job_id, slurm_id)
        return jsonify(text=content or 'No SLURM log is available for this batch yet.')

    def prepared_plan():
        from .prepared_batches import snapshot as prepared_snapshot
        path=directory()
        with guard:
            if any(op['scope']==str(path) and op['state']=='running' for op in operations.values()):
                raise ValueError('A workflow operation is running. Wait for it to finish before inspecting the prepared plan.')
        return prepared_snapshot(path)

    @app.get('/api/workflow/prepared-batches')
    def prepared_batches():
        from .prepared_batches import summaries
        job,freshness=prepared_plan()
        page_number,size,_,_=call_page_args()
        return jsonify(**summaries(job,page_number,size),page=page_number,refresh=freshness)

    @app.get('/api/workflow/prepared-batches/<int:batch_id>')
    def prepared_batch(batch_id):
        from .prepared_batches import pairs
        job,freshness=prepared_plan()
        page_number,size,_,_=call_page_args()
        return jsonify(**pairs(job,batch_id,page_number,size),refresh=freshness)

    @app.get('/api/workflow/prepared-batches/download')
    def download_prepared_batches():
        from .prepared_batches import csv_rows
        job,_=prepared_plan()
        return Response(csv_rows(job),mimetype='text/csv',headers={'Content-Disposition':'attachment; filename="prepared-batches.csv"'})

    @app.get('/api/jobs/<job_id>/batches')
    def job_batches(job_id):
        from .batches import batch_summaries, batch_members
        job = job_snapshot(job_id)
        page_number, per_page, _, _ = call_page_args()
        if request.args.get('batch') is not None:
            target = request.args.get('batch', type=int)
            ids = sorted(batch_members(job)[0])
            if target not in ids:
                abort(404, 'Batch not found in this job.')
            page_number = ids.index(target) // per_page
        return jsonify(**batch_summaries(job, batch_allocations(job), page_number, per_page),
                       page=page_number, refresh=g.snapshot_refresh)

    @app.get('/api/jobs/<job_id>/batches/<int:batch_id>')
    def job_batch(job_id, batch_id):
        from .batches import batch_members
        job = job_snapshot(job_id)
        groups, estimated = batch_members(job)
        if batch_id not in groups:
            abort(404, 'Batch not found in this job.')
        page_number, per_page, _, _ = call_page_args()
        ids = groups[batch_id]
        start = page_number * per_page
        rows = list(task_rows(job, ids[start:start + per_page]))
        for position, row in enumerate(rows, start + 1):
            row['position'] = position
        return jsonify(id=batch_id, tasks=rows, total=len(ids), membership_estimated=estimated,
                       refresh=g.snapshot_refresh)

    @app.get('/api/jobs/<job_id>/output/<int:task_id>')
    def output(job_id, task_id):
        job = job_snapshot(job_id)
        result = job.results.get(task_id)
        if not result or not result.archive:
            abort(404, 'Output is available after this solver-problem pair saves its result archive.')
        value = app.config.get('COLLECTOR', RemoteCollector)(host(), 10).fetch_task_output(job_id, result)
        payload = asdict(value)
        command = job.tasks.get(task_id).limiter_command if task_id in job.tasks else ''
        expected = {
            'solver': ('${SOLVER_LOG}', '--solver-data'),
            'watcher': ('${WATCHER_LOG}', '--watcher-data'),
            'variables': ('${VAR_FILE}', '--var'),
        }
        for kind, stream in payload['streams'].items():
            if kind == 'solver_combined':
                stream['explanation'] = ('Native runsolver output, including stdout and stderr; --timestamp supplies the per-line timestamps.'
                                         if stream['exists'] else 'No native combined output was saved for this pair; choose Solver stdout (raw) or Solver stderr.')
                continue
            if kind == 'solver' and stream['exists']:
                stream['explanation'] = 'Separate raw stdout copy. For native runsolver timestamps, choose Runsolver output (stdout + stderr).'
                continue
            if stream['exists']:
                stream['explanation'] = ('Saved, but empty. This can be normal if nothing was written.'
                                         if not stream['size'] else 'Saved output.')
            elif kind in expected:
                destination, option = expected[kind]
                if not command:
                    stream['explanation'] = 'Not saved. The limiter command is unavailable for this older job, so its cause cannot be determined.'
                elif destination not in command or option not in command:
                    stream['explanation'] = f'Not captured: the configured limiter command does not direct {option} to {destination}. Check the workflow invocation.'
                else:
                    stream['explanation'] = 'Expected but missing: the limiter may have failed before writing this file. Inspect controller diagnostics; if those show no cause, this may be a capture bug.'
            else:
                stream['explanation'] = 'Unexpectedly missing from the saved result archive. This stream is captured by Slurmy; inspect controller diagnostics or report a capture bug.'
        return jsonify(payload)

    def prepared_problem_text(definition):
        """A prepared job's problems are still where the workflow finds them."""
        path=Path(definition.problem)
        if definition.remote_problem or not path.is_file():
            return 'The text of this problem is shown once the job has started.',False
        with path.open(encoding='utf-8',errors='replace') as stream:
            content=stream.read(2**20+1)
        return content[:2**20],len(content)>2**20

    @app.get('/api/jobs/<job_id>/problems/<int:task_id>')
    def problem_data(job_id, task_id):
        job = job_snapshot(job_id, retry_now=request.args.get('fresh') == '1')
        definition = job.tasks.get(task_id)
        if not definition:
            abort(404, 'Solver-problem pair not found in this job.')
        path = definition.problem
        ids=[task_id for task_id,definition in job.tasks.items() if definition.problem==path]
        page_number,per_page,sort,direction=call_page_args('wall')
        rows,matched=task_page(job,page_number,per_page,sort,direction,task_ids=ids)
        key=(host(),job_id,path)
        cached=problem_text_cache.get(key)
        if job_id.startswith(prepared_jobs.START):
            content,truncated=prepared_problem_text(definition)
        elif cached and request.args.get('fresh')!='1' and time.monotonic()-cached[0]<300:
            content,truncated=cached[1:]
        else:
            content,truncated=app.config.get('COLLECTOR',RemoteCollector)(host(),10).fetch_problem_text(job_id,path)
            problem_text_cache[key]=(time.monotonic(),content,truncated)
            if len(problem_text_cache)>32:problem_text_cache.pop(next(iter(problem_text_cache)))
        return jsonify(problem=problem_path(problem_source(definition)),text=content,truncated=truncated,total=job.task_count,percent=job.percent,tasks=rows,matched=matched, refresh=g.snapshot_refresh)

    @app.post('/api/validate-path')
    def validate_path():
        data = request.get_json()
        if data.get('kind') == 'glob':
            if data.get('role') == 'axiom':
                value = data.get('value', '')
                pattern = value if value.startswith(('tptp://','cluster:')) else str(workflows.path_at(value, workflows.BASE))
                from slurmy_archives import expand_axiom_source
                matches = [str(path) for path, _ in expand_axiom_source(pattern, host(), materialize=False)]
            else:
                pattern, matches = workflows.problem_glob(data.get('value'), materialize=False, host=host())
                matches=workflows.problem_selection.select(matches,data.get('selection') or '')
            return jsonify(path=pattern, count=len(matches), sample=matches[:5])
        if data.get('kind')=='build-script':
            value, arguments=workflows.build_script(data.get('value'))
            return jsonify(path=str(value),arguments=list(arguments))
        value = workflows.existing(data.get('value'), data.get('kind'))
        return jsonify(path=str(value))

    @app.post('/api/validate-threads')
    def validate_threads():
        data = request.get_json() or {}
        requested = data.get('threads_per_core')
        if isinstance(requested, bool) or not str(requested).isdecimal() or int(requested) < 1:
            raise ValueError('Threads per core must be a positive whole number.')
        selected_host, partition = workflows.alias(data.get('host') or host()), workflows.alias(data.get('partition'))
        supported = supported_threads(selected_host, partition)
        if int(requested) > supported:
            raise ValueError(f'{int(requested)} threads per core requested, but partition {partition} on {selected_host} supports {supported}.')
        return jsonify(supported=supported)

    @app.post('/api/suggest-batch-size')
    def suggest_batch_size():
        from .batch_suggestion import suggest
        data = dict(request.get_json() or {})
        data['host'] = workflows.alias(request.args.get('host') or data.get('host') or host())
        return jsonify(suggest(data))

    @app.post('/api/validate-solver-environment')
    def validate_solver_environment():
        from solver_environment import parse
        values = parse((request.get_json() or {}).get('environment'))
        return jsonify(count=len(values),message=f'{len(values)} environment variable(s) ready.' if values else 'No additional environment variables.')

    @app.post('/api/validate-postprocessor')
    def validate_postprocessor():
        data = request.get_json() or {}
        return jsonify(workflows.validate_postprocessor_command(data.get('command'), data.get('directory'),
                                                                 allowed_roots=data.get('allowed_roots', [])))

    @app.post('/api/validate-solver-command')
    def validate_solver_command():
        data = request.get_json() or {}
        return jsonify(workflows.validate_solver_command(data.get('command'), data.get('directory'),
                                                         data.get('build_on_cluster') is True, host()))

    @app.post('/api/validate-solver-cores')
    def validate_solver_cores():
        from check_threads import check_cores
        data = request.get_json() or {}
        requested = data.get('cores')
        if isinstance(requested, bool) or not str(requested).isdecimal() or int(requested) < 1:
            raise ValueError('Physical cores must be a positive whole number.')
        selected_host = str(data.get('host') or host())
        selected_partition = str(data.get('partition') or '')
        supported = check_cores(selected_host, selected_partition, int(requested))
        return jsonify(max_cores=supported)

    @app.get('/api/slurm-accounts')
    def slurm_accounts():
        from .accounts import memberships
        return jsonify(memberships(host()))

    @app.post('/api/partition-core-topology')
    def partition_core_topology():
        data = request.get_json() or {}
        selected_host = workflows.alias(data.get('host') or host())
        partition = workflows.alias(data.get('partition'))
        try:
            sockets, per_socket = core_topology(selected_host, partition)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError(f'Cannot inspect compute-node topology: {exc}') from exc
        return jsonify(sockets=sockets, cores_per_socket=per_socket)

    @app.post('/api/browse-cluster')
    def browse_cluster():
        from slurmy_archives import browse_cluster_paths
        data=request.get_json() or {}
        return jsonify(browse_cluster_paths(data.get('directory') or '', workflows.alias(data.get('host') or host())))

    @app.post('/api/browse-tptp')
    def browse_tptp():
        from slurmy_archives import browse_cluster_tptp
        data = request.get_json() or {}
        selected_host = workflows.alias(data.get('host') or host())
        return jsonify(browse_cluster_tptp(data.get('directory') or 'tptp://', selected_host))

    @app.post('/api/browse-path')
    def browse_path():
        data = request.get_json() or {}
        path = workflows.path_at(str(data.get('directory') or workflows.BASE), workflows.BASE).resolve()
        if not path.is_dir():
            raise ValueError(f'Not an existing directory: {path}')
        try:
            children = sorted((item for item in path.iterdir() if not item.name.startswith('.')),
                              key=lambda item: (not item.is_dir(), not is_archive(item), item.name.casefold()))
        except PermissionError:
            raise ValueError(f'Permission denied: {path}')
        items = []
        for item in children[:1000]:
            try:
                if item.is_dir() or item.is_file():
                    items.append(dict(name=item.name, path=str(item), directory=item.is_dir()))
            except OSError:
                continue
        return jsonify(directory=str(path), parent=str(path.parent), items=items,
                       truncated=len(children) > 1000)

    def builder_stream(work):
        """Stream local builder progress without blocking its HTTP response."""
        events = queue.Queue()
        last_update = [0.0]
        operation_id = secrets.token_urlsafe(18)
        operation = {'cancel': threading.Event(), 'committing': False}
        with builder_lock:
            builder_operations[operation_id] = operation
        events.put(dict(type='started', id=operation_id))

        def progress(phase, path, completed, total):
            with builder_lock:
                if operation['cancel'].is_set():
                    raise BuilderCancelled()
                if phase == 'committing':
                    operation['committing'] = True
            now = time.monotonic()
            if phase in ('extracting', 'scanning') and completed not in (0, total) and now - last_update[0] < 0.15:
                return
            last_update[0] = now
            events.put(dict(type='progress', phase=phase, path=path,
                            completed=completed, total=total))

        def run():
            try:
                events.put(dict(type='result', **work(progress)))
            except BuilderCancelled:
                events.put(dict(type='cancelled'))
            except Exception as exc:
                events.put(dict(type='error', error=str(exc)))
            finally:
                with builder_lock:
                    builder_operations.pop(operation_id, None)

        threading.Thread(target=run, daemon=True).start()

        def output():
            try:
                while True:
                    try:
                        event = events.get(timeout=15)
                    except queue.Empty:
                        yield json.dumps({'type': 'heartbeat'}) + '\n'
                        continue
                    yield json.dumps(event) + '\n'
                    if event['type'] in ('result', 'error', 'cancelled'):
                        break
            finally:
                operation['cancel'].set()

        return Response(output(), mimetype='application/x-ndjson',
                        headers={'X-Accel-Buffering': 'no'})

    @app.post('/api/builder/cancel')
    def cancel_builder():
        operation_id = (request.get_json() or {}).get('id')
        if not isinstance(operation_id, str):
            raise ValueError('Choose a workflow preparation to cancel.')
        with builder_lock:
            operation = builder_operations.get(operation_id)
            if not operation or operation['committing']:
                return jsonify(cancelled=False)
            operation['cancel'].set()
        return jsonify(cancelled=True)

    def preview_files(data, target, progress=None):
        destination, files, count = workflows.specification(data, target, progress)
        preview_limit = 40_000
        visible = {name: body if len(body) <= preview_limit else
                   body[:preview_limit] + '\n… Preview truncated; the complete file will be saved.\n'
                   for name, body in files.items()}
        return dict(directory=str(destination), count=count, files=visible)

    @app.post('/api/preview')
    def preview():
        target = directory() if request.args.get('directory') else None
        data = request.get_json()
        if request.args.get('stream') == '1':
            return builder_stream(lambda progress: preview_files(data, target, progress))
        return jsonify(preview_files(data, target))

    @app.post('/api/workflows')
    @app.post('/api/experiments')
    def save():
        data = request.get_json()
        if request.args.get('stream') == '1':
            def work(progress):
                with guard:
                    destination, count = workflows.save(data, progress=progress)
                return dict(directory=str(destination), count=count)
            return builder_stream(work)
        with guard:
            destination, count = workflows.save(data)
        return jsonify(directory=str(destination), count=count), 201

    @app.post('/api/workflows/update')
    def update_workflow():
        path = directory()
        if path.parent != workflows.USER_RUNS.resolve():
            raise ValueError('Copy an example before editing it.')
        data = request.get_json() or {}
        if request.args.get('stream') == '1':
            def work(progress):
                with guard:
                    destination, count = workflows.rename_and_save(data, path, progress)
                return dict(directory=str(destination), count=count)
            return builder_stream(work)
        with guard:
            destination, count = workflows.rename_and_save(data, path)
        return jsonify(directory=str(destination), count=count)

    @app.get('/api/workflows/files/download')
    def download_workflow_file():
        from .workflow_files import definition_file, canonical_name
        name = canonical_name(request.args.get('file', ''))
        path = definition_file(directory(), name)
        return send_file(path, as_attachment=True, download_name=name, mimetype='text/plain')

    @app.post('/api/workflows/files/replace')
    def replace_workflow_file():
        from .workflow_files import replace
        path = directory()
        upload = request.files.get('replacement')
        if upload is None:
            raise ValueError('Choose a replacement text file.')
        try:
            content = upload.read().decode('utf-8-sig')
        except UnicodeError as exc:
            raise ValueError('Choose a UTF-8 text file.') from exc
        with guard:
            if any(op['scope'] == str(path) and op['state'] == 'running' for op in operations.values()):
                abort(409, 'Wait for the active workflow operation to finish before replacing its files.')
            destination, count = replace(path, request.form.get('file', ''), content)
        return jsonify(directory=str(destination), count=count)

    @app.post('/api/workflows/name')
    def rename_workflow():
        path=directory()
        with guard:
            if any(op['scope']==str(path) and op['state']=='running' for op in operations.values()):
                abort(409,'Wait for the active workflow operation to finish before renaming it.')
            destination=workflows.rename_workflow(path,(request.get_json() or {}).get('name'))
        prepared_jobs.move(STATE, path, destination)
        return jsonify(directory=str(destination),name=destination.name)

    @app.post('/api/workflows/duplicate')
    def duplicate_workflow():
        source = directory()
        with guard:
            destination = workflows.duplicate(source, (request.get_json() or {}).get('name'))
        return jsonify(directory=str(destination)), 201

    @app.post('/api/workflows/export')
    def export_workflow():
        from .portable import export_bundle
        path = directory()
        with guard:
            if any(op['scope'] == str(path) and op['state'] == 'running' for op in operations.values()):
                abort(409, 'Wait for the active workflow operation to finish before downloading it.')
        bundle = export_bundle(path, host())
        response = send_file(bundle, mimetype='application/gzip', as_attachment=True,
                             download_name=path.name + '.slurmy.tgz')
        response.call_on_close(bundle.close)
        return response

    @app.post('/api/workflows/import')
    def import_workflow():
        from .portable import import_bundle
        upload = request.files.get('workflow')
        if upload is None:
            raise ValueError('Choose a portable workflow .tgz file.')
        try:
            destination, count = import_bundle(upload.stream, request.form.get('name', ''), selected_host=host())
        except (tarfile.TarError, UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError('Invalid portable workflow archive.') from exc
        return jsonify(directory=str(destination), count=count), 201

    @app.get('/api/workflows/recovery')
    def recovery_list():
        from . import recovery
        return jsonify(entries=recovery.entries())

    @app.get('/api/workflows/recovery/<archive_id>')
    def recovery_inspect(archive_id):
        from . import recovery
        return jsonify(recovery.inspect(archive_id))

    @app.post('/api/workflows/recovery/<archive_id>')
    def recovery_action(archive_id):
        from . import recovery
        options=request.get_json() or {}
        with guard:
            _,item=recovery.entry(archive_id)
            if options.get('action')=='restore':
                destination=recovery.restore(archive_id)
                return jsonify(directory=str(destination),name=item['name'])
            if options.get('action')=='remove' and options.get('name')==item['name']:
                recovery.remove(archive_id)
                return jsonify(removed=item['name'])
            raise ValueError('Choose Restore or confirm the archived workflow name for permanent removal.')

    @app.post('/api/workflows/delete')
    def delete_workflow():
        path = directory()
        if path.parent != workflows.USER_RUNS.resolve():
            raise ValueError('Example workflows cannot be deleted. Copy one to customize it.')
        expected = path.name.removeprefix('example-')
        options = request.get_json() or {}
        if not isinstance(options.get('permanent', False), bool):
            raise ValueError('Permanent deletion must be true or false.')
        if options.get('name') != expected:
            raise ValueError('Workflow name does not match the workflow being deleted.')
        with guard:
            if any(op['scope'] == str(path) and op['state'] == 'running' for op in operations.values()):
                raise ValueError('Wait for the active workflow operation to finish before deleting it.')
            archived = workflows.delete_workflow(path, permanent=options.get('permanent', False))
        return jsonify(deleted=expected, permanent=options.get('permanent', False),
                       archived=str(archived) if archived else None)

    def dispatch_metadata(operation, cwd):
        """Never show a previous preparation's count for a newly prepared job."""
        metadata = cwd / 'submit.sh.files' / 'metadata.json'
        try:
            if (operation['label'] == 'prepare and dispatch SLURM job'
                    and not operation.get('preparation_complete')
                    and metadata.stat().st_mtime < operation['started']):
                return {}
            return json.loads(metadata.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError):
            return {}

    def announce_operation_job(operation, job_id, cwd, environment):
        """Expose a dispatched job as soon as its ID appears in the operation log.

        The remote collector may not see the new job directory/metadata until a
        later poll.  Keeping this short-lived local record makes the submission
        visible immediately in both Job history and the originating workflow.
        """
        if operation.get('job_id') != job_id:
            recovery_watch.resume(environment['SLURMY_HOST'], job_id)
        operation['preparation_complete'] = True
        details = dispatch_metadata(operation, cwd)
        directory = str(details.get('workflow_directory', cwd))
        with guard:
            provisional = operation.get('provisional_job_id')
            if provisional:
                announced_jobs.pop((environment['SLURMY_HOST'], provisional), None)
            announced_jobs[(environment['SLURMY_HOST'], job_id)] = dict(
                id=job_id, name=operation.get('requested_name') or Path(directory).name, state='SUBMITTED',
                total=int(details.get('task_count', 0) or 0), completed=0,
                percent=0.0, issues=0, created=time.time(), directory=directory,
                workflow_name=Path(directory).name, statuses={}, provisional=False)
            operation['job_id'] = job_id
        set_job_archived(environment['SLURMY_HOST'], prepared_jobs.identifier(cwd), None)
        prepared_jobs.started(STATE, environment['SLURMY_HOST'], cwd, job_id)

    def announce_dispatching(operation, cwd, environment):
        """Show a dispatching row while submit.sh is still running."""
        details = dispatch_metadata(operation, cwd)
        provisional = f"dispatching-{operation['id']}"
        directory = str(details.get('workflow_directory', cwd))
        operation['provisional_job_id'] = provisional
        with guard:
            announced_jobs[(environment['SLURMY_HOST'], provisional)] = dict(
                id=provisional, name=operation.get('requested_name') or Path(directory).name, state='DISPATCHING',
                total=int(details.get('task_count', 0) or 0), completed=0,
                percent=0.0, issues=0, created=time.time(), directory=directory,
                workflow_name=Path(directory).name, statuses={}, provisional=True)

    def clear_dispatching(operation):
        provisional = operation.get('provisional_job_id')
        if not provisional:
            return
        with guard:
            announced_jobs.pop((operation['operation_host'], provisional), None)

    def operation(argv, cwd, environment, label, scope, requested_name=None):
        with guard:
            if app.config.get('SHUTTING_DOWN'):
                abort(409, 'The server is stopping. Reopen the app to continue.')
            active = [op for op in operations.values()
                      if op['scope'] == scope and op['state'] == 'running']
            if label == 'delete':
                deleting = next((op for op in active if op['label'] == 'delete'), None)
                if deleting:
                    return jsonify(deleting), 202
                # Resume now keeps SSH open while submitting. Stop/delete must
                # interrupt it rather than wait for the submission window.
                dependencies = [op for op in active if op['label'] != 'resume']
                active = []
            else:
                dependencies = []
            if label == 'stop':
                # Double clicks and requests from other tabs must join the
                # existing stop, rather than report it as a conflicting action.
                stopping = next((op for op in active if op['label'] == 'stop'), None)
                if stopping:
                    return jsonify(stopping), 202
                active = [op for op in active if op['label'] not in {'sync', 'sync_debug', 'sync_starexec', 'resume'}]
            if active:
                active_label = {'sync': 'download', 'sync_debug': 'download for debugging', 'sync_starexec': 'StarExec-format download'}.get(active[0]['label'], active[0]['label'])
                abort(409, f"Wait for the active {active_label} operation to finish.")
            key = secrets.token_hex(12)
            STATE.mkdir(exist_ok=True)
            log = STATE / (key + '.log')
            operations[key] = dict(id=key, label=label, scope=scope, state='running',
                                   code=None, started=time.time(), operation_cwd=str(cwd),
                                   operation_host=environment.get('SLURMY_HOST') or site_config.ssh_host(),
                                   requested_name=requested_name)
            show_dispatching = label in {'prepare and dispatch SLURM job', 'dispatch prepared SLURM job'}
        if show_dispatching:
            announce_dispatching(operations[key], cwd, environment)
        def run():
            try:
                with log.open('w') as stream:
                    for previous in dependencies:
                        stream.write(f"Waiting for {previous['label']} to finish before stopping and deleting…\n")
                        stream.flush()
                        deadline = time.monotonic() + 300
                        while previous['state'] == 'running':
                            if time.monotonic() >= deadline:
                                raise RuntimeError('The previous operation has not finished; job was kept. Retry Delete when it completes.')
                            time.sleep(0.2)
                    with python_environment(environment) as child_environment:
                        code = subprocess.run(argv, cwd=cwd, env=child_environment, stdout=stream, stderr=subprocess.STDOUT).returncode
                if code == 0 and label in PREPARING and not builds_only(cwd, prepared=True):
                    operations[key]['prepared_job'] = prepared_jobs.record(STATE, environment['SLURMY_HOST'], cwd, requested_name or default_job_name(cwd))
                    set_job_archived(environment['SLURMY_HOST'], prepared_jobs.identifier(cwd), None)
                if label == 'delete' and code == 0:
                    deleted_jobs.add((environment['SLURMY_HOST'], scope.split(':', 1)[1]))  # Before anyone sees that it is done.
                operations[key].update(state='done' if code == 0 else 'failed', code=code)
                if label == 'delete' and code == 0:
                    with guard:
                        announced_jobs.pop((environment['SLURMY_HOST'], scope.split(':', 1)[1]), None)
                    set_job_archived(environment['SLURMY_HOST'], scope.split(':', 1)[1], None)
                match = re.search(r'^Slurmy job ID: ([A-Za-z0-9._-]+)$', log.read_text(encoding='utf-8', errors='replace'), re.MULTILINE)
                if match and show_dispatching:
                    announce_operation_job(operations[key], match.group(1), cwd, environment)
                else:
                    clear_dispatching(operations[key])
            except Exception as exc:
                with log.open('a') as stream:
                    stream.write(f'\nOperation error: {exc}\n')
                operations[key].update(state='failed', code=-1)
                clear_dispatching(operations[key])
            with guard:
                cache.invalidate()
        threading.Thread(target=run, daemon=True).start()
        return jsonify(operations[key]), 202

    @app.post('/api/workflow/action')
    @app.post('/api/experiment/action')
    def experiment_action():
        data = request.get_json() or {}
        return dispatch_action(directory(), data.get('action'), data)

    def default_job_name(path):
        return path.name.removeprefix('example-') if path.parent == workflows.USER_RUNS else path.name

    def dispatch_action(path, action, data):
        if action not in {'all', 'prepare', 'prepare-submit', 'submit'}:
            raise ValueError('Unknown workflow action.')
        environment = workflow_environment({**os.environ, 'SLURMY_HOST': host(), 'SLURMY_PYTHON': sys.executable,
                       'PATH': str(Path(sys.executable).parent) + os.pathsep + os.environ.get('PATH', '')})
        if host()=='local':
            target='prepare' if action in {'all','prepare'} else action
            command='dispatch' if target=='submit' else target
            argv=[sys.executable,str(REPO/'implementation/local_backend.py'),command,str(path)]
            requested_name=display_name(data['name']) if data.get('name','').strip() else None
            if requested_name and command!='prepare':argv+=['--name',requested_name]
            label={'prepare':'prepare local batches','prepare-submit':'prepare and dispatch SLURM job','dispatch':'dispatch prepared SLURM job'}[command]
            if command!='prepare' and builds_only(path,prepared=command=='dispatch'):label='build and save'
            return operation(argv,path,environment,label,str(path),requested_name)
        missing = [tool for tool in ('make', 'bash', 'ssh', 'scp', 'tar')
                   if shutil.which(tool) is None]
        if missing:
            raise ValueError('Missing local tools: ' + ', '.join(missing) +
                             '. Install them and retry; macOS provides make through its command-line tools.')
        # Makefiles are trusted user workflows; only this explicit click executes them.
        target = 'prepare' if action == 'all' else action
        label = {'prepare': 'prepare SLURM submission',
                 'prepare-submit': 'prepare and dispatch SLURM job',
                 'submit': 'dispatch prepared SLURM job'}[target]
        if target != 'prepare' and builds_only(path, prepared=target == 'submit'):
            label = 'build and save'  # no job: nothing to list as dispatching
        requested_name = display_name(data['name']) if data.get('name', '').strip() else None
        if target=='submit' and (path/'submit.sh.files/metadata.json').is_file() and json.loads((path/'submit.sh.files/metadata.json').read_text()).get('backend')=='local':
            raise ValueError('These batches were prepared for the local backend. Use Prepare & dispatch job to prepare them for the cluster.')
        if target == 'submit' and not (path/'submit.sh.files/local_dispatch.py').is_file():
            raise ValueError('Prepared submission files use an archived submitter. Use Prepare & dispatch job to refresh them.')
        if requested_name and target == 'submit' and (path / 'submit.sh').is_file() and \
                'JOB_NAME_B64' not in (path / 'submit.sh').read_text(encoding='utf-8'):
            raise ValueError('Prepared submission files predate job naming. Use Prepare & dispatch job to refresh them.')
        if requested_name and target != 'prepare':
            environment['SLURMY_JOB_NAME'] = requested_name
        else:
            environment.pop('SLURMY_JOB_NAME', None)
        return operation(['make', target, 'SLURMY_HOST=' + host()], path, environment, label, str(path), requested_name)

    @app.post('/api/jobs/<job_id>/action')
    def job_action(job_id):
        data = request.get_json()
        if data.get('action') == 'sync_verbose':
            data['action'] = 'sync_debug'
        if data.get('action') in {'stop', 'cancel'}:
            recovery_watch.stop(host(), safe_job(job_id))
        elif data.get('action') == 'resume':
            recovery_watch.resume(host(), safe_job(job_id))
        job = job_snapshot(job_id)
        if job_id.startswith(prepared_jobs.START):
            if data.get('action') != 'start':
                raise ValueError('This job has only been prepared. Start it first.')
            return dispatch_action(workflows.existing(job.metadata['workflow_directory'], 'directory').resolve(), 'submit', dict(name=job.job_name))
        if data.get('action') in ('sync', 'sync_debug', 'sync_starexec'):
            kind = {'sync': 'default', 'sync_debug': 'debug', 'sync_starexec': 'starexec'}[data['action']]
            root, destination = download_destination(safe_job(job_id), job, kind)
            remember_job_download_root(safe_job(job_id), root)
            argv = [sys.executable, str(REPO/'implementation/slurmy-sync.py'), job_id, '--host', host(),
                    '--root', str(root), '--output', str(destination)]
            if data['action'] == 'sync_debug':
                argv.append('--debug')
            elif data['action'] == 'sync_starexec':
                argv.append('--starexec')
            # Only the results completed (or changed) since the previous download in this format.
            if data.get('incremental') is True and data['action'] != 'sync_debug':
                argv.append('--incremental')
        elif data.get('action') in ('stop', 'resume'):
            argv = [sys.executable, str(REPO/'implementation/slurmy-job.py'),
                    data['action'], safe_job(job_id), '--host', host()]
        elif data.get('action') == 'cancel':
            slurm_id = str(data.get('slurm_id', ''))
            if host()=='local':
                valid={record.display_id for record in job.active_records}
                if slurm_id not in valid:raise ValueError('Choose an active local batch.')
                argv=[sys.executable,str(REPO/'implementation/local_backend.py'),'cancel-batch',job_id,slurm_id.rsplit('_',1)[-1]]
                return operation(argv,REPO,{**os.environ,'SLURMY_HOST':'local'},'cancel','local:'+job_id)
            valid = {r.array_job_id for r in job.active_records}
            if slurm_id not in valid or not slurm_id.isdigit():
                raise ValueError('Choose an active SLURM ID from this job.')
            argv = [sys.executable, str(REPO/'implementation/slurmy-cancel.py'), slurm_id, '--host', host()]
        else:
            raise ValueError('Unknown job action.')
        response = operation(argv, REPO, {**os.environ, 'SLURMY_HOST': host()}, data['action'], host() + ':' + job_id)
        if '--incremental' in argv:
            # Shown as "Download only new results…" while it runs.
            body = response[0] if isinstance(response, tuple) else response
            operations[body.get_json()['id']]['incremental'] = True
        return response

    # The jobs recovery archive: an archived job is hidden from the job lists, and its cluster
    # files and downloads are kept, until it is restored or permanently deleted. The archive
    # is kept on this computer, per SSH host.
    archive_lock = threading.Lock()

    def read_job_archive():
        try:
            value = json.loads((STATE / 'archived-jobs.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    def archived_jobs(selected_host):
        entries = read_job_archive().get(selected_host)
        return entries if isinstance(entries, dict) else {}

    def set_job_archived(selected_host, job_id, entry):
        with archive_lock:
            value = read_job_archive()
            entries = value.get(selected_host) if isinstance(value.get(selected_host), dict) else {}
            if entry is None:
                if job_id not in entries:
                    return
                entries.pop(job_id)
            else:
                entries[job_id] = entry
            value[selected_host] = entries
            STATE.mkdir(parents=True, exist_ok=True)
            temporary = STATE / 'archived-jobs.tmp'
            temporary.write_text(json.dumps(value, indent=1, sort_keys=True), encoding='utf-8')
            temporary.replace(STATE / 'archived-jobs.json')

    @app.get('/api/jobs/archive')
    def job_archive():
        entries = [dict(id=job_id, name=str(entry.get('name') or job_id), workflow=str(entry.get('workflow') or ''),
                        archived=time.strftime('%Y-%m-%d %H:%M', time.localtime(float(entry.get('archived') or 0))))
                   for job_id, entry in archived_jobs(host()).items() if isinstance(entry, dict)
                   and (not job_id.startswith(prepared_jobs.START) or prepared_jobs.entry(STATE, host(), job_id))]
        entries.sort(key=lambda entry: entry['archived'], reverse=True)
        return jsonify(entries=entries)

    @app.post('/api/jobs/<job_id>/archive')
    def archive_job(job_id):
        """Move a job to the recovery archive, stopping it first if it is still running."""
        job_id = safe_job(job_id)
        job = job_snapshot(job_id)
        workflow_directory, workflow_name, name = job_name_parts(job)
        set_job_archived(host(), job_id, dict(name=name, workflow=workflow_name, archived=round(time.time(), 3)))
        if job.state.upper() in ACTIVE_JOB_STATES:
            recovery_watch.stop(host(), job_id)
            argv = [sys.executable, str(REPO/'implementation/slurmy-job.py'), 'stop', job_id, '--host', host()]
            return operation(argv, REPO, {**os.environ, 'SLURMY_HOST': host()}, 'stop', host() + ':' + job_id)
        return jsonify(archived=True)

    @app.post('/api/jobs/<job_id>/restore')
    def restore_job(job_id):
        set_job_archived(host(), safe_job(job_id), None)
        return jsonify(restored=True)

    @app.post('/api/jobs/<job_id>/delete')
    def delete_job(job_id):
        job_id = safe_job(job_id)
        if job_id.startswith(prepared_jobs.START):
            found = prepared_jobs.entry(STATE, host(), job_id)
            with guard:
                if found and any(op['scope'] == found['directory'] and op['state'] == 'running' for op in operations.values()):
                    raise ValueError('Wait for the active workflow operation to finish before deleting this job.')
                prepared_jobs.delete(STATE, host(), job_id)
            set_job_archived(host(), job_id, None)
            return jsonify(state='done')
        recovery_watch.stop(host(), job_id)
        # Deletion is an observable background operation: stop, wait, then remove.
        delete_local = bool((request.get_json() or {}).get('delete_local'))
        argv = [sys.executable, str(REPO/'implementation/slurmy-job.py'),
                'delete', job_id, '--host', host()]
        if delete_local:
            argv.append('--delete-local')
            root = download_root(job_id)
            if root != default_download_root():
                argv += ['--results-root', str(root)]
        return operation(argv, REPO, {**os.environ, 'SLURMY_HOST': host()},
                         'delete', host() + ':' + job_id)

    @app.get('/api/jobs/<job_id>/delete-options')
    def job_delete_options(job_id):
        job_id = safe_job(job_id)
        if job_id.startswith(prepared_jobs.START):
            return jsonify(synced=False, prepared=True, percent_complete=None, updated_at=None)
        local = REPO / 'job-results' / job_id
        verbose_local = REPO / 'job-results' / 'debug' / job_id
        starexec_local = REPO / 'job-results' / 'starexec' / job_id
        # Downloads named after the job (in its chosen top-level folder) replace the older
        # folders named by job ID, when they exist.
        try:
            job = job_snapshot(job_id)
            named_local, named_verbose = (download_destination(job_id, job, kind)[1] for kind in ('default', 'debug'))
            if named_local.is_dir() or not local.is_dir():
                local = named_local
            if named_verbose.is_dir() or not verbose_local.is_dir():
                verbose_local = named_verbose
        except Exception:
            pass
        if local.is_symlink() or verbose_local.is_symlink() or starexec_local.is_symlink():
            abort(409, 'The local result directory is a symlink; remove it manually.')
        metadata = verbose_local / 'sync-metadata.json'
        if not metadata.is_file():
            metadata = local / 'sync-metadata.json'
        summary = {}
        if metadata.is_file():
            try:
                summary = json.loads(metadata.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                pass
        percent = summary.get('percent_complete')
        calls = next(iter(sorted(local.glob('*.csv'))), local / 'calls.csv')
        if calls.is_file():
            try:
                with calls.open(newline='', encoding='utf-8') as stream:
                    done = total = 0
                    for row in csv.DictReader(stream):
                        total += 1
                        done += row.get('complete', '').lower() == 'true'
                percent = 100 * done / total if total else 0
            except (OSError, UnicodeError, csv.Error):
                pass
        chosen = download_root(job_id)
        return jsonify(synced=local.is_dir() or verbose_local.is_dir() or starexec_local.is_dir() or bool(downloaded_snapshots(REPO/'job-results', host(), job_id))
                       or (chosen != default_download_root() and bool(downloaded_snapshots(chosen, host(), job_id))), percent_complete=percent,
                       updated_at=summary.get('updated_at'))

    @app.get('/api/operations/<key>')
    def operation_state(key):
        if key not in operations:
            abort(404, 'Operation not found (the web app may have restarted).')
        log = STATE / (key + '.log')
        content = ''
        if log.exists():
            with log.open('rb') as stream:
                stream.seek(max(0, log.stat().st_size - 128*1024))
                content = stream.read().decode('utf-8', 'replace')
        # `make submit` can still be building/fetching resources after sbatch
        # has already accepted the job. Register that ID during polling rather
        # than waiting for the whole operation to finish.
        match = re.search(r'^Slurmy job ID: ([A-Za-z0-9._-]+)$', content, re.MULTILINE)
        if match and operations[key].get('provisional_job_id'):
            operation = operations[key]
            if operation.get('job_id') != match.group(1):
                announce_operation_job(operation, match.group(1), Path(operation['operation_cwd']),
                                       {'SLURMY_HOST': operation['operation_host']})
        op = operations[key]
        incremental = op.get('incremental')
        phase = ({'sync': 'Download only new results' if incremental else 'Download all results',
                  'sync_debug': 'Download details for debugging',
                  'sync_starexec': 'Download only new results, in StarExec format' if incremental else 'Download all results, in StarExec format',
                  'stop': 'Stop job', 'resume': 'Resume unfinished solver-problem pairs',
                  'delete': 'Stop and delete job', 'cancel': 'Cancel SLURM task'}.get(op['label'])
                 or None)
        progress = None
        if phase is None:
            step = submission_progress.current(content)
            if op.get('operation_host')=='local':step.update(name=step['name'].replace('SLURM','local'),detail=step['detail'].replace('SLURM','local'))
            phase = submission_progress.text(step)
            if op['state'] == 'running':
                progress = submission_progress.follow(operations[key], step)
        outcome = None
        if op['label'] in PREPARING and op['state'] == 'done':
            outcome = prepared_outcome(Path(op['operation_cwd']))
        return jsonify(**op, outcome=outcome, progress=progress, log=submission_progress.shorter(content), phase='Automatically resuming idle job' if op.get('automatic') else phase)

    @app.get('/api/workflow/active-operation')
    def active_workflow_operation():
        path = directory()
        with guard:
            active = [op for op in operations.values()
                      if op['scope'] == str(path) and op['state'] == 'running'
                      and op['operation_host'] == host()]
            latest = max(active, key=lambda op: op['started']) if active else None
        return jsonify(operation=latest['id'] if latest else None)

    @app.post('/api/shutdown')
    def shutdown():
        callback = app.config.get('SHUTDOWN')
        if not callback:
            abort(409, 'This server is managed externally.')
        with guard:
            if any(op['state'] == 'running' for op in operations.values()):
                abort(409, 'Wait for active build/submit/download operations before stopping the app.')
            app.config['SHUTTING_DOWN'] = True
        threading.Timer(0.3, callback).start()
        return jsonify(stopped=True)

    return app
