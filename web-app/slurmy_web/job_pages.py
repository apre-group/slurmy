"""The pages of jobs and of their problems, and the data that they show."""
from __future__ import annotations

import csv
import io
import json
import os
import re
import sys
import time
from dataclasses import asdict
from pathlib import Path

import solver_inputs
from flask import Response, abort, g, jsonify, redirect, request, url_for
from werkzeug.exceptions import HTTPException

from . import places, prepared_jobs, submission_progress, workflows
from .job_results import (
    batch_allocations,
    call_page_args,
    job_dimensions,
    job_name_parts,
    outcomes_of,
    sorted_call_rows,
    summary,
    task_rows,
)
from .monitor import RemoteCollector, summarize_results
from .page_request import current_workflow_directory, host, page, safe_job
from .pairs_table import matrix_of, problem_name, requested_pairs
from .recovery_watch import RecoveryWatch
from .slurmy_paths import download_path, problem_path, problem_source
from .snapshot_cache import SnapshotCache


def add(app, shared):
    cache = SnapshotCache()
    recovery_watch = RecoveryWatch()
    recovery_operations = {}
    app.config['RECOVERY_WATCH'] = recovery_watch
    problem_text_cache = {}

    def consider_recovery(value, selected_host):
        if selected_host=='local' or request.method != 'GET' or app.config.get('SHUTTING_DOWN'):
            return
        with shared.guard:
            busy = {scope for op in shared.operations.values() if op['state'] == 'running' for scope in (op['scope'], op['operation_host']+':'+str(op.get('job_id', '')))}
        candidates = recovery_watch.observe(selected_host, getattr(value, 'jobs', []), busy)
        for job in candidates:
            try:
                response, _ = shared.operation(
                    [sys.executable, str(places.REPO/'implementation/slurmy-job.py'), 'resume', job.job_id, '--host', selected_host, '--if-idle'],
                    places.REPO, {**os.environ, 'SLURMY_HOST': selected_host}, 'resume', selected_host + ':' + job.job_id)
                key = response.get_json()['id']
                shared.operations[key]['automatic'] = True
                recovery_operations[(selected_host, job.job_id)] = key
            except HTTPException as exc:
                if exc.code != 409:
                    raise

    def monitored_summary(job):
        result = summary(job)
        key = recovery_operations.get((host(), job.job_id))
        op = shared.operations.get(key, {})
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
                with shared.guard:
                    busy={scope for op in shared.operations.values() if op['state']=='running' for scope in (op['scope'], op['operation_host']+':'+str(op.get('job_id', '')))}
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
        return prepared_jobs.job(places.STATE, host(), job_id) or abort(404, 'This prepared job no longer exists: its workflow has been changed, prepared again or dispatched.')

    def job_snapshot(job_id, force=False, retry_now=False):
        if prepared := prepared_job(job_id):
            g.snapshot_refresh = dict(updated=time.time(), age_seconds=0, stale=False, refreshing=False, error='', retry_in=0)
            return prepared
        job = snapshot(safe_job(job_id), force=force, retry_now=retry_now).find_job(job_id)
        if not job:
            abort(404, 'Job not found on this SSH host.')
        return job

    @app.get('/')
    def index():
        return page('jobs.html')

    @app.get('/jobs/<job_id>')
    def job_page(job_id):
        if submitted := prepared_jobs.started_as(places.STATE, host(), safe_job(job_id)):
            return redirect(url_for('job_page', job_id=submitted, host=host()))
        return page('job.html', job_id=safe_job(job_id))

    @app.get('/jobs/<job_id>/problems/<int:task_id>')
    def problem_page(job_id, task_id):
        return page('problem.html', job_id=safe_job(job_id), task_id=task_id)

    @app.get('/api/jobs')
    def jobs():
        # Update submission records before copying them: preparation may have
        # replaced metadata, and remote submission may already have printed its ID.
        with shared.guard:
            dispatching = [op for op in shared.operations.values()
                           if op.get('provisional_job_id') and not op.get('job_id') and op['state'] == 'running']
        for operation in dispatching:
            log_path = places.STATE / (operation['id'] + '.log')
            log = log_path.read_text(encoding='utf-8', errors='replace') if log_path.is_file() else ''
            if 'Submission phase:' in log or re.search(r'^bash ./submit.sh$', log, re.MULTILINE):
                operation['preparation_complete'] = True
            match = re.search(r'^Slurmy job ID: ([A-Za-z0-9._-]+)$', log, re.MULTILINE)
            if match and not operation.get('job_id'):
                shared.announce_operation_job(operation, match.group(1), Path(operation['operation_cwd']),
                                       {'SLURMY_HOST': operation['operation_host']})
            with shared.guard:
                item = shared.announced_jobs.get((operation['operation_host'], operation['provisional_job_id']))
                if item:
                    details = shared.dispatch_metadata(operation, Path(operation['operation_cwd']))
                    item['total'] = int(details.get('task_count', 0) or 0)
                    item['phase'] = submission_progress.text(submission_progress.current(log[-16384:]))
                    item['state'] = 'DISPATCHING' if operation['state'] == 'running' else operation['state'].upper()
        with shared.guard:
            local = [item.copy() for (item_host, _), item in shared.announced_jobs.items() if item_host == host()]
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
        with shared.guard:
            busy = {op['scope'] for op in shared.operations.values() if op['state'] == 'running' and op['operation_host'] == host()}
        for job_id in prepared_jobs.ids(places.STATE, host()):
            job = prepared_jobs.job(places.STATE, host(), job_id)
            if job and job.metadata['workflow_directory'] not in busy and (linked is None or job.metadata['workflow_directory'] in linked):
                items.append(monitored_summary(job))
        # Archived jobs are listed only in the Jobs page's recovery archive.
        archived = shared.archived_jobs(host())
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
        return jsonify(**{**monitored_summary(job),"outcomes":outcomes_of(job)},following=following(job), refresh=g.snapshot_refresh, publishing=shared.publisher_status(host(), job_id),
                       view=shared.saved_view_settings(job), archived=job_id in shared.archived_jobs(host()),
                       git_versions=job.metadata.get('git_versions') or [], **job_dimensions(job))

    def following(job):
        """The solutions of solvers that others follow; only then is the (larger) pairs table needed here."""
        if not hasattr(job, '_following'):
            job._following = None
            if any(getattr(definition, 'uses', ()) for definition in job.tasks.values()):
                from .following import following_table
                job._following = following_table(matrix_of(job))
        return job._following

    @app.get('/api/jobs/<job_id>/tasks/<int:task_id>')
    def job_task(job_id, task_id):
        job = job_snapshot(job_id)
        if task_id not in job.tasks and task_id not in job.results:
            abort(404, 'No such solver-problem pair.')
        return jsonify(next(task_rows(job, [task_id])))

    @app.get('/api/jobs/<job_id>/matrix')
    def job_matrix(job_id):
        job = job_snapshot(job_id)
        page_number, per_page, _, _ = call_page_args()
        matrix, order, solvers, problems, summary = requested_pairs(job)
        page = problems[page_number * per_page:(page_number + 1) * per_page]
        rows = [dict(problem=problem_path(path), name=problem_name(path),
                     cells=[matrix['cells'].get((path, solver)) for solver in solvers]) for path in page]
        return jsonify(solvers=solvers, headings=solver_inputs.headings(solvers, matrix['uses']), success=[counts['success'] for counts in summary], summary=summary, rows=rows,
                       all_solvers=len(matrix['solvers']), linked=bool(matrix['uses']),
                       total_problems=len(problems), all_problems=len(matrix['problems']), page=page_number, per_page=per_page, order=order)

    @app.get('/api/jobs/<job_id>/matrix.csv')
    def job_matrix_csv(job_id):
        # The whole Solver-Problem Pairs table (every problem, in the chosen order) as CSV.
        job = job_snapshot(job_id)
        matrix, _, solvers, problems, summary = requested_pairs(job)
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

    @app.get('/api/jobs/<job_id>/batches')
    def job_batches(job_id):
        from .batches import batch_members, batch_summaries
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
        rows=sorted_call_rows(list(task_rows(job,ids)),sort,direction)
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
        return jsonify(problem=problem_path(problem_source(definition)),text=content,truncated=truncated,total=job.task_count,percent=job.percent,tasks=rows[page_number*per_page:(page_number+1)*per_page],matched=len(rows), refresh=g.snapshot_refresh)

    # For the other groups of pages:
    shared.cache = cache
    shared.deleted_jobs = deleted_jobs
    shared.following = following
    shared.job_snapshot = job_snapshot
    shared.recovery_watch = recovery_watch
    shared.without_deleted = without_deleted
