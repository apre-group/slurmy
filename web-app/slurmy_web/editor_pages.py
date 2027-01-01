"""The workflow editor: its choices, checks, previews and saving."""
from __future__ import annotations

import json
import queue
import secrets
import threading
import time
from pathlib import Path

from flask import Response, jsonify, request
from slurmy_archives import is_archive

from . import places, workflows
from .job_results import slurm_summary
from .page_request import directory, host, page
from .workflow_details import builds_only, created_label, workflow_counts


class BuilderCancelled(Exception):
    """A local workflow preparation was cancelled before saving began."""


def add(app, shared):
    builder_lock = threading.Lock()
    builder_operations = {}

    @app.get('/new')
    def new():
        existing = sorted(path.name for path in workflows.USER_RUNS.iterdir() if (path / 'Makefile').is_file()) if workflows.USER_RUNS.is_dir() else []
        return page('new.html', base=str(workflows.BASE), initial=None, editing=False,
                    slurm=slurm_summary({}), build_only=False,
                    known_hardware=shared.known_hardware(), existing_names=existing)

    @app.get('/api/solver-configurations')
    def solver_configurations():
        if 'directory' in request.args:
            path = directory()
            return jsonify(configurations=workflows.copyable_solver_configurations(path))
        # In the order of the Workflows page: your workflows, then the examples.
        roots = (('My workflows', workflows.USER_RUNS),
                 ('Example workflows', places.REPO / 'workflows/example-workflows'))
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
                    editing=True, directory=str(path), known_hardware=shared.known_hardware(),
                    name=path.name.removeprefix('example-'), created=created_label(path),
                    slurm=slurm_summary(data), build_only=builds_only(path),
                    counts=workflow_counts(path))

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

    @app.post('/api/browse-cluster')
    def browse_cluster():
        from slurmy_archives import browse_cluster_paths
        data=request.get_json() or {}
        return jsonify(browse_cluster_paths(data.get('directory') or '', workflows.alias(data.get('host') or host())))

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
                with shared.guard:
                    destination, count = workflows.save(data, progress=progress)
                return dict(directory=str(destination), count=count)
            return builder_stream(work)
        with shared.guard:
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
                with shared.guard:
                    destination, count = workflows.rename_and_save(data, path, progress)
                return dict(directory=str(destination), count=count)
            return builder_stream(work)
        with shared.guard:
            destination, count = workflows.rename_and_save(data, path)
        return jsonify(directory=str(destination), count=count)
