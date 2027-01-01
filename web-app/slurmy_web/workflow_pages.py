"""The pages of workflows, and changes to whole workflows: files, names, copies, exports and deletion."""
from __future__ import annotations

import json
import os
import tarfile
import time
import urllib.parse
from pathlib import Path

from flask import Response, abort, jsonify, redirect, request, send_file, url_for

from . import places, prepared_jobs, slurmy_paths, workflows
from .job_results import call_page_args, job_name_parts, max_tasks_label, slurm_summary
from .page_request import current_workflow_directory, directory, host, page
from .workflow_details import builds_only, created_label, workflow_counts


def add(app, shared):
    @app.get('/workflows')
    def workflow_list():
        def entries(root):
            return [dict(name=(path.name.removeprefix('example-') if root == workflows.USER_RUNS else path.name),
                         directory=str(path.resolve()), created=created_label(path)) for path in workflows.workflow_folders(root)]
        return page('experiments.html', user_workflows=entries(workflows.USER_RUNS),
                    example_workflows=entries(places.REPO / 'workflows/example-workflows'))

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
        value = shared.without_deleted(host(), shared.cache.peek((host(), None)))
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

    def prepared_plan():
        from .prepared_batches import snapshot as prepared_snapshot
        path=directory()
        with shared.guard:
            if any(op['scope']==str(path) and op['state']=='running' for op in shared.operations.values()):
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

    @app.get('/api/workflows/files/download')
    def download_workflow_file():
        from .workflow_files import canonical_name, definition_file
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
        with shared.guard:
            if any(op['scope'] == str(path) and op['state'] == 'running' for op in shared.operations.values()):
                abort(409, 'Wait for the active workflow operation to finish before replacing its files.')
            destination, count = replace(path, request.form.get('file', ''), content)
        return jsonify(directory=str(destination), count=count)

    @app.post('/api/workflows/name')
    def rename_workflow():
        path=directory()
        with shared.guard:
            if any(op['scope']==str(path) and op['state']=='running' for op in shared.operations.values()):
                abort(409,'Wait for the active workflow operation to finish before renaming it.')
            destination=workflows.rename_workflow(path,(request.get_json() or {}).get('name'))
        prepared_jobs.move(places.STATE, path, destination)
        return jsonify(directory=str(destination),name=destination.name)

    @app.post('/api/workflows/duplicate')
    def duplicate_workflow():
        source = directory()
        with shared.guard:
            destination = workflows.duplicate(source, (request.get_json() or {}).get('name'))
        return jsonify(directory=str(destination)), 201

    @app.post('/api/workflows/export')
    def export_workflow():
        from .portable import export_bundle
        path = directory()
        with shared.guard:
            if any(op['scope'] == str(path) and op['state'] == 'running' for op in shared.operations.values()):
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
        with shared.guard:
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
        with shared.guard:
            if any(op['scope'] == str(path) and op['state'] == 'running' for op in shared.operations.values()):
                raise ValueError('Wait for the active workflow operation to finish before deleting it.')
            archived = workflows.delete_workflow(path, permanent=options.get('permanent', False))
        return jsonify(deleted=expected, permanent=options.get('permanent', False),
                       archived=str(archived) if archived else None)
