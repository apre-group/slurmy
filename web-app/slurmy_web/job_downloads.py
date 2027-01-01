"""Where a job's results are downloaded to, its web pages, and publishing them."""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from pathlib import Path

from download_records import snapshots as downloaded_snapshots
from flask import jsonify, request

from . import json_files, places, slurmy_paths
from .job_results import job_dimensions, job_name_parts, outcomes_of
from .page_request import host, safe_job
from .pairs_table import SOLVER_ORDERS, matrix_of, problem_name
from .slurmy_paths import download_path


def add(app, shared):
    # Downloads go to TOP/TYPE/JOB: TOP is the job's top-level download folder (job-results
    # unless the user chose another one), TYPE is standard, debug, starexec or web-pages, and JOB
    # is the job's name. Each download folder holds a hidden record of what it holds, so
    # choosing another TOP starts with a full download.
    def default_download_root():
        return places.REPO / 'job-results'

    def download_folder_name(job):
        from download_layout import folder_name
        try:
            name = job_name_parts(job)[2]
        except AttributeError:
            name = getattr(job, 'job_id', '') or 'job'
        return folder_name(name, getattr(job, 'created_epoch', 0) or 0)

    def read_download_roots():
        return json_files.read(places.STATE / 'download-roots.json')

    def download_root(job_id, job=None):
        """The job's top-level download folder: its own choice, else the one last chosen
        for its workflow, else job-results."""
        values = read_download_roots()
        from download_layout import DEFAULT_ROOT, chosen_root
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
            json_files.save(places.STATE / 'download-roots.json', values)

    def remember_job_download_root(job_id, root):
        # Recorded per job, so that web-app/download.py uses the same folder.
        with publishers_lock:
            values = read_download_roots()
            if values.get('job:' + host() + '\0' + job_id) == str(root):
                return
            values['job:' + host() + '\0' + job_id] = str(root)
            json_files.save(places.STATE / 'download-roots.json', values)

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
                json_files.save(places.STATE / 'download-roots.json', values)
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
        job = shared.job_snapshot(job_id)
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
        job = shared.job_snapshot(job_id)
        save_download_root(job_id, job, root)
        return jsonify(root=str(root), folder=download_folder_name(job))

    ACTIVE_JOB_STATES = {'RUNNING', 'PENDING', 'SUBMITTED', 'SUBMITTING', 'DISPATCHING'}
    MINIMUM_PUBLISH_INTERVAL = 60

    def export_web_pages(job, job_id):
        """Write the job's standalone web pages; returns (folder, written paths)."""
        from .web_pages import write_pages
        directory = web_pages_directory(job)
        written = write_pages(directory, job_name_parts(job)[2], job_id, outcomes_of(job), matrix_of(job),
                              problem_name, download_path, job_dimensions(job), following=shared.following(job), running=job.state.upper() in ACTIVE_JOB_STATES,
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
                    job = shared.job_snapshot(job_id, force=True)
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
        value = json_files.read(places.STATE / 'publish-commands.json').get(publish_key(job), '')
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
            values = json_files.read(places.STATE / 'publish-commands.json')
            values[publish_key(job)] = dict(command=command, repeat=repeat)
            json_files.save(places.STATE / 'publish-commands.json', values)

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
        return clean_view_settings(json_files.read(places.STATE / 'view-settings.json').get(publish_key(job)))

    @app.post('/api/jobs/<job_id>/view')
    def save_job_view(job_id):
        changes = clean_view_settings(request.get_json(silent=True))
        job = shared.job_snapshot(job_id)
        with publishers_lock:
            values = json_files.read(places.STATE / 'view-settings.json')
            key = publish_key(job)
            values[key] = {**clean_view_settings(values.get(key)), **changes}
            json_files.save(places.STATE / 'view-settings.json', values)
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
        job = shared.job_snapshot(job_id, force=True)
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
        job = shared.job_snapshot(job_id)
        directory, written = export_web_pages(job, job_id)
        command, repeat = saved_publish_settings(job)
        return jsonify(directory=str(directory), relative=str(directory.relative_to(places.REPO)) if directory.is_relative_to(places.REPO) else str(directory), files=[path.name for path in written],
                       repeating=publisher_status(host(), job_id), publish_command=command, publish_repeat=repeat)

    # For the other groups of pages:
    shared.ACTIVE_JOB_STATES = ACTIVE_JOB_STATES
    shared.default_download_root = default_download_root
    shared.download_destination = download_destination
    shared.download_root = download_root
    shared.move_download_state = move_download_state
    shared.publisher_status = publisher_status
    shared.remember_job_download_root = remember_job_download_root
    shared.saved_view_settings = saved_view_settings
