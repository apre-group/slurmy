"""Changes to jobs: Stop, Resume, Start, rename, archive and delete."""
from __future__ import annotations

import base64
import csv
import json
import os
import subprocess
import sys
import threading
import time

from download_records import snapshots as downloaded_snapshots
from flask import abort, jsonify, request
from ssh_transport import ssh_command

from . import json_files, places, prepared_jobs, workflows
from .job_results import display_name, job_name_parts, renamed_job_id
from .page_request import host, safe_job


def add(app, shared):
    @app.post('/api/jobs/<job_id>/name')
    def rename_job(job_id):
        job_id = safe_job(job_id)
        name = display_name((request.get_json() or {}).get('name', ''))
        job = shared.job_snapshot(job_id)
        if job_id.startswith(prepared_jobs.START):
            prepared_jobs.rename(places.STATE, host(), job_id, name)
            return jsonify(id=job_id, name=name, warning='')
        if job.active_records or (job.submission_state == 'submitting' and job.controller_state != 'inactive'):
            abort(409, 'Wait until every SLURM allocation for this job has finished before renaming its directory.')
        with shared.guard:
            if any(op['state'] == 'running' and
                   (op['scope'] == host() + ':' + job_id or op.get('job_id') == job_id)
                   for op in shared.operations.values()):
                abort(409, 'Wait for the active job operation to finish before renaming it.')
        if host()=='local':
            from local_backend import atomic_json, job_path, read_json
            metadata=read_json(job_path(job_id)/'metadata.json');metadata['job_name']=name
            atomic_json(job_path(job_id)/'metadata.json',metadata)
            shared.cache.invalidate()
            return jsonify(id=job_id,name=name,warning='')
        new_id = renamed_job_id(job_id, name)
        local_old = places.REPO / 'job-results' / job_id
        local_new = places.REPO / 'job-results' / new_id
        verbose_old = places.REPO / 'job-results' / 'debug' / job_id
        verbose_new = places.REPO / 'job-results' / 'debug' / new_id
        if local_old.is_symlink() or verbose_old.is_symlink() or (new_id != job_id and
                (local_new.exists() or local_new.is_symlink() or verbose_new.exists() or verbose_new.is_symlink())):
            abort(409, 'The local result directory is a symlink or the new job ID already exists locally.')
        script = (places.REPO / 'implementation/templates/remote_rename_job.sh').read_text(encoding='utf-8')
        encoded = base64.b64encode(name.encode('utf-8')).decode('ascii')
        try:
            result = subprocess.run(ssh_command(host(), 'bash', '-s', '--', job_id, new_id, encoded),
                                    input=script, text=True, capture_output=True, timeout=90, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            abort(503, f'Could not confirm the rename over SSH: {exc}. Refresh jobs before retrying.')
        if result.returncode:
            abort(409, result.stderr.strip() or 'Could not rename the cluster job directory.')
        warning = ''
        try:
            if new_id != job_id:
                shared.move_download_state(job_id, new_id, job)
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
        with shared.guard:
            shared.deleted_jobs.discard((host(), new_id))
            announced = shared.announced_jobs.pop((host(), job_id), None)
            if announced:
                announced.update(id=new_id, name=name)
                shared.announced_jobs[(host(), new_id)] = announced
            shared.cache.invalidate()
        return jsonify(id=new_id, name=name, warning=warning)

    @app.post('/api/jobs/<job_id>/action')
    def job_action(job_id):
        data = request.get_json()
        if data.get('action') == 'sync_verbose':
            data['action'] = 'sync_debug'
        if data.get('action') in {'stop', 'cancel'}:
            shared.recovery_watch.stop(host(), safe_job(job_id))
        elif data.get('action') == 'resume':
            shared.recovery_watch.resume(host(), safe_job(job_id))
        job = shared.job_snapshot(job_id)
        if job_id.startswith(prepared_jobs.START):
            if data.get('action') != 'start':
                raise ValueError('This job has only been prepared. Start it first.')
            return shared.dispatch_action(workflows.existing(job.metadata['workflow_directory'], 'directory').resolve(), 'submit', dict(name=job.job_name))
        if data.get('action') in ('sync', 'sync_debug', 'sync_starexec'):
            kind = {'sync': 'default', 'sync_debug': 'debug', 'sync_starexec': 'starexec'}[data['action']]
            root, destination = shared.download_destination(safe_job(job_id), job, kind)
            shared.remember_job_download_root(safe_job(job_id), root)
            argv = [sys.executable, str(places.REPO/'implementation/slurmy-sync.py'), job_id, '--host', host(),
                    '--root', str(root), '--output', str(destination)]
            if data['action'] == 'sync_debug':
                argv.append('--debug')
            elif data['action'] == 'sync_starexec':
                argv.append('--starexec')
            # Only the results completed (or changed) since the previous download in this format.
            if data.get('incremental') is True and data['action'] != 'sync_debug':
                argv.append('--incremental')
        elif data.get('action') in ('stop', 'resume'):
            argv = [sys.executable, str(places.REPO/'implementation/slurmy-job.py'),
                    data['action'], safe_job(job_id), '--host', host()]
        elif data.get('action') == 'cancel':
            slurm_id = str(data.get('slurm_id', ''))
            if host()=='local':
                valid={record.display_id for record in job.active_records}
                if slurm_id not in valid:raise ValueError('Choose an active local batch.')
                argv=[sys.executable,str(places.REPO/'implementation/local_backend.py'),'cancel-batch',job_id,slurm_id.rsplit('_',1)[-1]]
                return shared.operation(argv,places.REPO,{**os.environ,'SLURMY_HOST':'local'},'cancel','local:'+job_id)
            valid = {r.array_job_id for r in job.active_records}
            if slurm_id not in valid or not slurm_id.isdigit():
                raise ValueError('Choose an active SLURM ID from this job.')
            argv = [sys.executable, str(places.REPO/'implementation/slurmy-cancel.py'), slurm_id, '--host', host()]
        else:
            raise ValueError('Unknown job action.')
        response = shared.operation(argv, places.REPO, {**os.environ, 'SLURMY_HOST': host()}, data['action'], host() + ':' + job_id)
        if '--incremental' in argv:
            # Shown as "Download only new results…" while it runs.
            body = response[0] if isinstance(response, tuple) else response
            shared.operations[body.get_json()['id']]['incremental'] = True
        return response

    # The jobs recovery archive: an archived job is hidden from the job lists, and its cluster
    # files and downloads are kept, until it is restored or permanently deleted. The archive
    # is kept on this computer, per SSH host.
    archive_lock = threading.Lock()

    def read_job_archive():
        return json_files.read(places.STATE / 'archived-jobs.json')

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
            json_files.save(places.STATE / 'archived-jobs.json', value)

    @app.get('/api/jobs/archive')
    def job_archive():
        entries = [dict(id=job_id, name=str(entry.get('name') or job_id), workflow=str(entry.get('workflow') or ''),
                        archived=time.strftime('%Y-%m-%d %H:%M', time.localtime(float(entry.get('archived') or 0))))
                   for job_id, entry in archived_jobs(host()).items() if isinstance(entry, dict)
                   and (not job_id.startswith(prepared_jobs.START) or prepared_jobs.entry(places.STATE, host(), job_id))]
        entries.sort(key=lambda entry: entry['archived'], reverse=True)
        return jsonify(entries=entries)

    @app.post('/api/jobs/<job_id>/archive')
    def archive_job(job_id):
        """Move a job to the recovery archive, stopping it first if it is still running."""
        job_id = safe_job(job_id)
        job = shared.job_snapshot(job_id)
        workflow_directory, workflow_name, name = job_name_parts(job)
        set_job_archived(host(), job_id, dict(name=name, workflow=workflow_name, archived=round(time.time(), 3)))
        if job.state.upper() in shared.ACTIVE_JOB_STATES:
            shared.recovery_watch.stop(host(), job_id)
            argv = [sys.executable, str(places.REPO/'implementation/slurmy-job.py'), 'stop', job_id, '--host', host()]
            return shared.operation(argv, places.REPO, {**os.environ, 'SLURMY_HOST': host()}, 'stop', host() + ':' + job_id)
        return jsonify(archived=True)

    @app.post('/api/jobs/<job_id>/restore')
    def restore_job(job_id):
        set_job_archived(host(), safe_job(job_id), None)
        return jsonify(restored=True)

    @app.post('/api/jobs/<job_id>/delete')
    def delete_job(job_id):
        job_id = safe_job(job_id)
        if job_id.startswith(prepared_jobs.START):
            found = prepared_jobs.entry(places.STATE, host(), job_id)
            with shared.guard:
                if found and any(op['scope'] == found['directory'] and op['state'] == 'running' for op in shared.operations.values()):
                    raise ValueError('Wait for the active workflow operation to finish before deleting this job.')
                prepared_jobs.delete(places.STATE, host(), job_id)
            set_job_archived(host(), job_id, None)
            return jsonify(state='done')
        shared.recovery_watch.stop(host(), job_id)
        # Deletion is an observable background operation: stop, wait, then remove.
        delete_local = bool((request.get_json() or {}).get('delete_local'))
        argv = [sys.executable, str(places.REPO/'implementation/slurmy-job.py'),
                'delete', job_id, '--host', host()]
        if delete_local:
            argv.append('--delete-local')
            root = shared.download_root(job_id)
            if root != shared.default_download_root():
                argv += ['--results-root', str(root)]
        return shared.operation(argv, places.REPO, {**os.environ, 'SLURMY_HOST': host()},
                         'delete', host() + ':' + job_id)

    @app.get('/api/jobs/<job_id>/delete-options')
    def job_delete_options(job_id):
        job_id = safe_job(job_id)
        if job_id.startswith(prepared_jobs.START):
            return jsonify(synced=False, prepared=True, percent_complete=None, updated_at=None)
        local = places.REPO / 'job-results' / job_id
        verbose_local = places.REPO / 'job-results' / 'debug' / job_id
        starexec_local = places.REPO / 'job-results' / 'starexec' / job_id
        # Downloads named after the job (in its chosen top-level folder) replace the older
        # folders named by job ID, when they exist.
        try:
            job = shared.job_snapshot(job_id)
            named_local, named_verbose = (shared.download_destination(job_id, job, kind)[1] for kind in ('default', 'debug'))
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
        chosen = shared.download_root(job_id)
        return jsonify(synced=local.is_dir() or verbose_local.is_dir() or starexec_local.is_dir() or bool(downloaded_snapshots(places.REPO/'job-results', host(), job_id))
                       or (chosen != shared.default_download_root() and bool(downloaded_snapshots(chosen, host(), job_id))), percent_complete=percent,
                       updated_at=summary.get('updated_at'))

    # For the other groups of pages:
    shared.archived_jobs = archived_jobs
    shared.set_job_archived = set_job_archived
