"""Long-running work, such as dispatching and downloading, and what its progress window shows."""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import site_config
from flask import abort, jsonify, request

from . import places, prepared_jobs, submission_progress
from .job_results import display_name
from .local_runtime import python_environment, workflow_environment
from .page_request import directory, host
from .workflow_details import builds_only, default_job_name

PREPARING = {'prepare SLURM submission', 'prepare local batches'}


def prepared_outcome(directory):
    """What Prepare only made, for the title of the progress window."""
    try:
        count = len(json.loads((directory / 'submit.sh.files/metadata.json').read_text(encoding='utf-8'))['planned_batch_tasks'])
    except (OSError, ValueError, KeyError, TypeError):
        count = 0
    return (f"Prepared {count:,} batch{'' if count == 1 else 'es'}." if count else 'Preparation finished.') + ' Nothing has been submitted.'


def add(app, shared):
    operations, announced_jobs = {}, {}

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
            shared.recovery_watch.resume(environment['SLURMY_HOST'], job_id)
        operation['preparation_complete'] = True
        details = dispatch_metadata(operation, cwd)
        directory = str(details.get('workflow_directory', cwd))
        with shared.guard:
            provisional = operation.get('provisional_job_id')
            if provisional:
                announced_jobs.pop((environment['SLURMY_HOST'], provisional), None)
            announced_jobs[(environment['SLURMY_HOST'], job_id)] = dict(
                id=job_id, name=operation.get('requested_name') or Path(directory).name, state='SUBMITTED',
                total=int(details.get('task_count', 0) or 0), completed=0,
                percent=0.0, issues=0, created=time.time(), directory=directory,
                workflow_name=Path(directory).name, statuses={}, provisional=False)
            operation['job_id'] = job_id
        shared.set_job_archived(environment['SLURMY_HOST'], prepared_jobs.identifier(cwd), None)
        prepared_jobs.started(places.STATE, environment['SLURMY_HOST'], cwd, job_id)

    def announce_dispatching(operation, cwd, environment):
        """Show a dispatching row while submit.sh is still running."""
        details = dispatch_metadata(operation, cwd)
        provisional = f"dispatching-{operation['id']}"
        directory = str(details.get('workflow_directory', cwd))
        operation['provisional_job_id'] = provisional
        with shared.guard:
            announced_jobs[(environment['SLURMY_HOST'], provisional)] = dict(
                id=provisional, name=operation.get('requested_name') or Path(directory).name, state='DISPATCHING',
                total=int(details.get('task_count', 0) or 0), completed=0,
                percent=0.0, issues=0, created=time.time(), directory=directory,
                workflow_name=Path(directory).name, statuses={}, provisional=True)

    def clear_dispatching(operation):
        provisional = operation.get('provisional_job_id')
        if not provisional:
            return
        with shared.guard:
            announced_jobs.pop((operation['operation_host'], provisional), None)

    def operation(argv, cwd, environment, label, scope, requested_name=None):
        with shared.guard:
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
            places.STATE.mkdir(exist_ok=True)
            log = places.STATE / (key + '.log')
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
                    operations[key]['prepared_job'] = prepared_jobs.record(places.STATE, environment['SLURMY_HOST'], cwd, requested_name or default_job_name(cwd))
                    shared.set_job_archived(environment['SLURMY_HOST'], prepared_jobs.identifier(cwd), None)
                if label == 'delete' and code == 0:
                    shared.deleted_jobs.add((environment['SLURMY_HOST'], scope.split(':', 1)[1]))  # Before anyone sees that it is done.
                operations[key].update(state='done' if code == 0 else 'failed', code=code)
                if label == 'delete' and code == 0:
                    with shared.guard:
                        announced_jobs.pop((environment['SLURMY_HOST'], scope.split(':', 1)[1]), None)
                    shared.set_job_archived(environment['SLURMY_HOST'], scope.split(':', 1)[1], None)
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
            with shared.guard:
                shared.cache.invalidate()
        threading.Thread(target=run, daemon=True).start()
        return jsonify(operations[key]), 202

    @app.post('/api/workflow/action')
    @app.post('/api/experiment/action')
    def experiment_action():
        data = request.get_json() or {}
        return dispatch_action(directory(), data.get('action'), data)

    def dispatch_action(path, action, data):
        if action not in {'all', 'prepare', 'prepare-submit', 'submit'}:
            raise ValueError('Unknown workflow action.')
        environment = workflow_environment({**os.environ, 'SLURMY_HOST': host(), 'SLURMY_PYTHON': sys.executable,
                       'PATH': str(Path(sys.executable).parent) + os.pathsep + os.environ.get('PATH', '')})
        if host()=='local':
            target='prepare' if action in {'all','prepare'} else action
            command='dispatch' if target=='submit' else target
            argv=[sys.executable,str(places.REPO/'implementation/local_backend.py'),command,str(path)]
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

    @app.get('/api/operations/<key>')
    def operation_state(key):
        if key not in operations:
            abort(404, 'Operation not found (the web app may have restarted).')
        log = places.STATE / (key + '.log')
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
        with shared.guard:
            active = [op for op in operations.values()
                      if op['scope'] == str(path) and op['state'] == 'running'
                      and op['operation_host'] == host()]
            latest = max(active, key=lambda op: op['started']) if active else None
        return jsonify(operation=latest['id'] if latest else None)

    # For the other groups of pages:
    shared.announce_operation_job = announce_operation_job
    shared.announced_jobs = announced_jobs
    shared.dispatch_action = dispatch_action
    shared.dispatch_metadata = dispatch_metadata
    shared.operation = operation
    shared.operations = operations
