"""The results of a job, as the job's page and the lists of jobs show them."""
from __future__ import annotations

import math
import re
import time
from collections import Counter
from pathlib import Path

import szs
from flask import abort, request

from . import workflows
from .monitor import ResultRecord, result_status
from .page_request import current_workflow_directory, safe_job
from .slurmy_paths import problem_path, problem_source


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


def outcomes_of(job):
    """outcome_breakdown(job), worked out once for each update from the cluster."""
    if not hasattr(job, '_view_outcomes'):
        job._view_outcomes = outcome_breakdown(job)
    return job._view_outcomes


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


CALL_SORT_FIELDS = {'id', 'solver', 'state', 'cpu', 'wall', 'memory'}


def sorted_call_rows(rows, field, direction):
    if field not in CALL_SORT_FIELDS or direction not in {'asc', 'desc'}:
        abort(400, 'Invalid solver-problem pair sort order.')
    # Keep absent measurements last in either direction, and IDs stable for ties.
    present = [row for row in rows if row[field] is not None and row[field] != '']
    missing = [row for row in rows if row[field] is None or row[field] == '']
    present.sort(key=lambda row: (row[field].casefold() if isinstance(row[field], str) else row[field], row['id']),
                 reverse=direction == 'desc')
    return present + missing


def call_page_args(default_sort='id'):
    try:
        page = int(request.args.get('page', '0'))
        per_page = int(request.args.get('per_page', '100'))
    except ValueError:
        abort(400, 'Page and page size must be numbers.')
    if page < 0 or not 1 <= per_page <= 10000:
        abort(400, 'Page must be nonnegative and page size must be 1–10000.')
    return page, per_page, request.args.get('sort', default_sort), request.args.get('direction', 'asc')
