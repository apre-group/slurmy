"""Validate browser input and write the same portable specifications as the CLI."""
from __future__ import annotations

from slurmy_archives import expand_cluster_tptp_many, expand_cluster_paths_many
import problem_selection
import solver_inputs
from . import slurmy_paths
from .workflow_paths import ALIASES, workflow_file

import csv
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import time

from slurmy import COLUMNS, PAIR_ORDERS, SLURMY_PREFIX, generate, nonnegative, order_jobpairs, path_at, positive, read_builds, read_pairs
from slurmy_archives import expand_axiom_pattern, expand_axiom_source, expand_problem_pattern, expand_cluster_tptp
from check_threads import check_requested

REPO = Path(__file__).resolve().parents[2]
USER_RUNS = REPO / 'workflows/my-workflows'
# Workflow names are folder names: letters, digits, hyphens and underscores, as typed.
WORKFLOW_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]*')
WORKFLOW_NAME_RULE = 'Workflow name: use letters, numbers, hyphens and underscores, starting with a letter or number (up to 100 characters).'


def check_workflow_name(name):
    if not isinstance(name, str) or len(name) > 100 or not WORKFLOW_NAME.fullmatch(name):
        raise ValueError(WORKFLOW_NAME_RULE)
    return name


def move_folder(source, destination):
    """Rename a folder, also when only the letter case changes (which a case-insensitive
    disk may ignore if done in one step)."""
    source, destination = Path(source), Path(destination)
    if source.name != destination.name and source.name.casefold() == destination.name.casefold():
        temporary = source.with_name('.renaming-' + source.name)
        source.rename(temporary)
        try:
            temporary.rename(destination)
        except BaseException:
            temporary.rename(source)
            raise
    else:
        source.rename(destination)


def workflow_folders(root):
    """The workflows in ROOT, alphabetically and ignoring letter case, as every list shows them."""
    if not root.is_dir():
        return []
    return sorted((path for path in root.iterdir() if path.is_dir() and (path / 'Makefile').is_file()),
                  key=lambda path: (path.name.casefold(), path.name))


def workflow_name_taken(name, source=None):
    """Another of your workflows with this name, ignoring letter case (macOS folders
    ignore case, so Demo and demo would be the same folder)."""
    if not USER_RUNS.is_dir():
        return None
    for path in USER_RUNS.iterdir():
        if path.name.casefold() == name.casefold() and (source is None or path.resolve() != Path(source).resolve()):
            return path
    return None
BASE = USER_RUNS
LEGACY_RUNS = USER_RUNS / 'GENERATED'
DELETED = REPO / 'workflows/my-workflows/.deleted-workflows'


def alias(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', value):
        raise ValueError('Use an SSH alias/partition containing letters, numbers, dots, underscores or hyphens.')
    return value


def existing(value, kind='file', base=None):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('Enter an existing local path.')
    path = path_at(value.strip(), base or BASE)
    if not (path.is_dir() if kind == 'directory' else path.is_file()):
        raise ValueError(f'Not an existing {kind}: {path}')
    return path


def expand_repo_root(value):
    """Resolve Make-style repository references saved by older workflows."""
    text = str(value).strip()
    match = re.search(r'\$\((?:REPO_ROOT)\)|\$\{(?:REPO_ROOT)\}', text)
    if match:
        suffix = text[match.end():].lstrip('/\\')
        return REPO / suffix
    return None


def problem_glob(value, materialize=True, progress=None, host=''):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('Enter a problem path or glob.')
    host = host or __import__('site_config').ssh_host()
    if value.startswith('cluster:'):
        return value, expand_cluster_paths_many([value],host)[value]
    if value.startswith('tptp://'):
        return value, expand_cluster_tptp(value, host)
    pattern = str(expand_repo_root(value.strip()) or path_at(value.strip(), BASE))
    files = [str(path) for path in expand_problem_pattern(pattern, materialize, progress)]
    return pattern, files


def csv_text(rows, columns=COLUMNS):
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=columns)
    writer.writeheader()
    writer.writerows([{key: row.get(key, '') for key in columns} for row in rows])
    return stream.getvalue()


def imported_rows(filename, configurations=False, check_paths=True):
    with filename.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        expected = set(COLUMNS) - ({'problem'} if configurations else set())
        if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames) or set(reader.fieldnames) - expected:
            raise ValueError('Unexpected or duplicate CSV columns.')
        rows = list(reader)
    if not rows:
        raise ValueError('The CSV contains no rows.')
    for row in rows:
        if None in row:
            raise ValueError('Malformed CSV row.')
        row['solver_directory'] = str(existing(row.get('solver_directory'), 'directory', filename.parent)
                                      if check_paths else path_at(row.get('solver_directory', ''), filename.parent))
        explicit_postprocessor=any(row.get(key) not in (None,'') for key in POSTPROCESSOR_DEFAULTS)
        row.update(postprocessor_settings(row, filename.parent, check_paths))
        row['postprocessor_override'] = explicit_postprocessor
        if not configurations:
            if str(row.get('problem') or '').startswith('tptp:'):
                row['problem'] = str(row['problem'])
            else:
                row['problem'] = str(existing(row.get('problem'), base=filename.parent)
                                     if check_paths else path_at(row.get('problem', ''), filename.parent))
    return rows


def build_script(value, base=None):
    """Parse a script path plus literal shell-quoted arguments."""
    if not isinstance(value,str) or not value.strip(): raise ValueError('Enter a build script and optional arguments.')
    if path_at(value,base or BASE).is_file(): return path_at(value,base or BASE), ()
    words=shlex.split(value)
    if not words: raise ValueError('Enter a build script.')
    return existing(words[0],base=base), tuple(words[1:])


CLUSTER_PREFIX = 'cluster:'
_LEADING_WORDS = re.compile(r'^((?:\s*(?:[A-Za-z_][A-Za-z0-9_]*=\S*|exec)\s+)*\s*)')


def mark_cluster_executable(command):
    """Put the cluster: prefix on the command's executable (after any VAR=value or exec words)."""
    lead = _LEADING_WORDS.match(command).group(1)
    rest = command[len(lead):]
    return command if rest.startswith(CLUSTER_PREFIX) else lead + CLUSTER_PREFIX + rest


# Checking an executable on the cluster is an SSH round trip, and opening a workflow
# checks every solver's executable at once. So checks are collected for a moment and
# sent together as one SSH command, and executables that were found are remembered
# for a while. A missing executable or an unreachable cluster is remembered only for
# a few seconds, so installing the executable and checking again works almost at once.
CLUSTER_EXECUTABLE_TTL, CLUSTER_EXECUTABLE_MISS_TTL, CLUSTER_EXECUTABLE_GATHER = 600, 5, 0.05
_cluster_executables = {}          # (host, executable) -> (expiry, path, None or OSError)
_cluster_batches = {}              # host -> batch being gathered
_cluster_executables_lock = threading.Lock()


def check_cluster_executable(executable, host):
    """Look for an executable on the cluster's login node without running it.
    Returns the resolved path, None when it is not there, or raises OSError when
    the cluster cannot be reached."""
    key = (host, executable)
    with _cluster_executables_lock:
        cached = _cluster_executables.get(key)
        if cached and time.monotonic() < cached[0]:
            if isinstance(cached[1], OSError):
                raise cached[1]
            return cached[1]
        batch = _cluster_batches.get(host)
        leader = batch is None
        if leader:
            batch = _cluster_batches[host] = {'executables': [], 'done': threading.Event(), 'results': {}}
        if executable not in batch['executables']:
            batch['executables'].append(executable)
    if leader:
        time.sleep(CLUSTER_EXECUTABLE_GATHER)  # let the other solvers' checks join this batch
        with _cluster_executables_lock:
            _cluster_batches.pop(host, None)
        try:
            results = lookup_cluster_executables(batch['executables'], host)
        except OSError as error:
            results = {name: error for name in batch['executables']}
        now = time.monotonic()
        with _cluster_executables_lock:
            for name in batch['executables']:
                found = results.get(name)
                batch['results'][name] = found
                _cluster_executables[(host, name)] = (now + (CLUSTER_EXECUTABLE_TTL if isinstance(found, str) else CLUSTER_EXECUTABLE_MISS_TTL), found)
        batch['done'].set()
    elif not batch['done'].wait(60):
        raise OSError('timed out checking executables on ' + host)
    found = batch['results'].get(executable)
    if isinstance(found, OSError):
        raise found
    return found


def lookup_cluster_executables(executables, host):
    """One SSH command checking several executables; returns {executable: path or None}."""
    from ssh_transport import connection_options, run_ssh
    lines = []
    for index, executable in enumerate(executables):
        if executable.startswith('~/'):
            target = '"$HOME"/' + shlex.quote(executable[2:])
        elif executable.startswith('/'):
            target = shlex.quote(executable)
        else:
            target = None
        if target:
            lines.append(f"p={target}; test -f \"$p\" && test -x \"$p\" && printf '%s\\t%s\\n' {index} \"$p\"")
        else:
            lines.append(f"p=$(command -v -- {shlex.quote(executable)}) && printf '%s\\t%s\\n' {index} \"$p\"")
    remote = '\n'.join(lines) + '\ntrue\n'
    result = run_ssh(['ssh', *connection_options(), '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '--', host, remote],
                     capture_output=True, text=True, timeout=25, check=False)
    if result.returncode == 255:
        raise OSError('cannot reach ' + host)
    found = {}
    for line in result.stdout.splitlines():
        index, _, path = line.partition('\t')
        if index.isdigit() and int(index) < len(executables) and path:
            found.setdefault(executables[int(index)], path)
    return {executable: found.get(executable) for executable in executables}


def validate_solver_command(command, directory, build_on_cluster=False, host='local'):
    """Check the executable without executing user-supplied command text.

    An executable written as cluster:PATH (or cluster:NAME, cluster:~/PATH) lives
    on the cluster and is checked there. One that is not found on this computer is
    also looked for on the cluster; when found, the returned command carries the
    cluster: prefix so the builder can show where it runs."""
    root = existing(directory, 'directory')
    words = shlex.split(solver_inputs.substitute(command or ''))  # Other solvers' names may contain any character.
    while words and (re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*=.*', words[0]) or words[0] == 'exec'):
        words.pop(0)
    if not words:
        raise ValueError('Enter a solver executable in the command.')
    executable = words[0]
    on_cluster = executable.startswith(CLUSTER_PREFIX)
    if executable.startswith(SLURMY_PREFIX):
        raise ValueError('slurmy: is for folders and files, not for the executable: write it relative to the folder above, for example ./solver.')
    if on_cluster:
        executable = executable[len(CLUSTER_PREFIX):]
        if not executable:
            raise ValueError('Put the executable path or name right after cluster:, for example cluster:/home/me/bin/solver.')
    if '{{' in executable or '$' in executable or '`' in executable:
        raise ValueError('Use an explicit executable path at the start of the solver command.')
    if on_cluster:
        if host == 'local':
            raise ValueError('cluster: executables need a cluster; this workflow runs on this computer.')
        if build_on_cluster:
            raise ValueError('A cluster: executable already exists on the cluster, so it cannot also be built from the solver root.')
        cluster_style = executable.startswith(('/', '~/')) or '/' not in executable
        if not cluster_style:
            raise ValueError('After cluster:, give an absolute path (/…), a path in your cluster home (~/…), or a command name.')
        try:
            found = check_cluster_executable(executable, host)
        except (OSError, subprocess.TimeoutExpired):
            return dict(path=executable, command=command, cluster=True,
                        message=f'Could not reach {host} to check {executable}; it is assumed to exist on the cluster.')
        if not found:
            raise ValueError(f'Not found on the cluster ({host}), or not executable: {executable}')
        return dict(path=found, command=command, cluster=True, message='Found on the cluster: ' + found)
    path = path_at(executable, root)
    if not path.is_file() and '/' not in executable and not build_on_cluster:
        system = shutil.which(executable)
        if system:
            path = Path(system)
    if not path.exists():
        if build_on_cluster and path.is_relative_to(root):
            return dict(path=str(path), message='Executable will be produced by the cluster build: '+str(path))
        # Not on this computer: an absolute path, ~/ path or command name may be on the cluster.
        if host != 'local' and not build_on_cluster and (executable.startswith(('/', '~/')) or '/' not in executable):
            try:
                found = check_cluster_executable(executable, host)
            except (OSError, subprocess.TimeoutExpired):
                found = None
            if found:
                return dict(path=found, command=mark_cluster_executable(command), cluster=True,
                            message='Found on the cluster, so marked cluster: ' + found)
            raise ValueError(f'Solver executable not found on this computer or on the cluster ({host}): {executable}. '
                             'Write cluster: before it if it exists only on the cluster.')
        raise ValueError('Solver executable does not exist: '+str(path))
    if not path.is_file():
        raise ValueError('Solver executable is not a file: '+str(path))
    if not os.access(path, os.X_OK):
        if build_on_cluster and path.is_relative_to(root):
            return dict(path=str(path), message='Executable permissions will be checked after the cluster build: '+str(path))
        raise ValueError('Solver file is not executable: '+str(path))
    return dict(path=str(path), message='Found executable: '+str(path))


POSTPROCESSOR_DEFAULTS = dict(postprocessor_mode='default', postprocessor_directory='',
                              postprocessor_command='', postprocessor_timeout=30)


def postprocessor_settings(row, base=None, check_paths=True):
    """Normalize optional CSV/editor fields, preserving legacy built-in behavior."""
    mode = row.get('postprocessor_mode') or 'default'
    if mode not in {'default', 'custom', 'none'}:
        raise ValueError('Choose default, custom, or none for postprocessing.')
    timeout = str(row.get('postprocessor_timeout') if row.get('postprocessor_timeout') not in (None, '') else 30)
    if not timeout.isdecimal() or not 1 <= int(timeout) <= 600:
        raise ValueError('Postprocessor timeout must be a whole number from 1 to 600 seconds.')
    result = dict(POSTPROCESSOR_DEFAULTS, postprocessor_mode=mode, postprocessor_timeout=int(timeout))
    if mode == 'custom':
        directory = row.get('postprocessor_directory') or ''
        if not directory.strip():
            raise ValueError('Choose a custom postprocessor folder.')
        root = existing(directory, 'directory', base) if check_paths else path_at(directory, base or BASE)
        command = row.get('postprocessor_command') or ''
        if not command.strip():
            raise ValueError('Enter a custom postprocessor command.')
        if check_paths:
            validate_postprocessor_command(command, str(root), allow_external=True)
        result.update(postprocessor_directory=str(root), postprocessor_command=command)
    return result


def workflow_postprocessor(data, base=None, check_paths=True):
    settings = data.get('postprocessor') or {}
    if not isinstance(settings, dict):
        raise ValueError('Workflow postprocessor must be an object.')
    normalized = postprocessor_settings({'postprocessor_' + key: value for key, value in settings.items()}, base, check_paths)
    return {key.removeprefix('postprocessor_'): value for key, value in normalized.items()}


def effective_postprocessor(row, data, base=None, check_paths=False):
    # Legacy rows with explicit postprocessor fields retain their own settings.
    override = row.get('postprocessor_override', any(key in row for key in POSTPROCESSOR_DEFAULTS))
    if not isinstance(override, bool):
        raise ValueError('Postprocessor override must be true or false.')
    mode_inherit = row.get('postprocessor_mode_inherit', not override or row.get('postprocessor_mode') == 'workflow')
    timeout_inherit = row.get('postprocessor_timeout_inherit', not override or row.get('postprocessor_timeout') == '')
    if not isinstance(mode_inherit, bool) or not isinstance(timeout_inherit, bool):
        raise ValueError('Postprocessor inheritance settings must be true or false.')
    inherited = {'postprocessor_' + key: value for key, value in workflow_postprocessor(data, base, check_paths).items()}
    source = dict(inherited if mode_inherit else row)
    source['postprocessor_timeout'] = inherited['postprocessor_timeout'] if timeout_inherit else row.get('postprocessor_timeout', 30)
    result = {**postprocessor_settings(source, base, check_paths),
              'postprocessor_override': not (mode_inherit and timeout_inherit)}
    if row.get('postprocessor_mode') == 'workflow' or row.get('postprocessor_timeout') == '' or any(key in row for key in ('postprocessor_mode_inherit', 'postprocessor_timeout_inherit')):
        result.update(postprocessor_mode_inherit=mode_inherit, postprocessor_timeout_inherit=timeout_inherit)
    return result



def validate_postprocessor_command(command, directory, allowed_roots=(), allow_external=False):
    """Inspect executable and interpreter script paths without running them."""
    from slurmy import render
    render(command or '', {key:'value' for key in ('stdout','stderr','solver','problem','cpu_limit','wc_limit','cores','cpus','mem_limit','mem_limit_mib')})
    result = validate_solver_command(command, directory)
    directory = slurmy_paths.expand_path(directory)
    root = Path(directory).resolve()
    if not isinstance(allowed_roots, (list, tuple)):
        raise ValueError('Postprocessor runtime resources must be a list of directories.')
    allowed_roots = [existing(str(item), 'directory') for item in allowed_roots]
    def contained(value):
        path = Path(value).resolve()
        if not allow_external and not any(path.is_relative_to(base) for base in [root, *(Path(item).resolve() for item in allowed_roots)]):
            raise ValueError('Keep the postprocessor entrypoint and script inside its folder (or a declared runtime resource).')
    words = shlex.split(command or '')
    while words and (re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*=.*', words[0]) or words[0] == 'exec'):
        words.pop(0)
    if words and Path(words[0]).name in {'python', 'python3', 'bash', 'sh', 'zsh', 'perl', 'ruby'}:
        args = words[1:]
        if args and args[0] in {'-c', '-m'}:
            return result
        script = next((word for word in args if not word.startswith('-')), None)
        if script:
            contained(existing(script, base=Path(directory)))
    else:
        contained(result['path'])
    return result


def path_backed_files(data, index):
    """The name-file parts of problem source INDEX when any of them has a path (else None)."""
    files, modes = data.get('problem_selection_files') or [], data.get('problem_selection_modes') or []
    parts = files[index] if index < len(files) and isinstance(files[index], list) else []
    if (index < len(modes) and modes[index] != 'files') or not any(isinstance(part, dict) and part.get('path') for part in parts):
        return None
    return [part for part in parts if isinstance(part, dict)]


def refresh_name_files(data):
    """Read files of problem names again (at save), so the saved names match the files on disk."""
    selections = list(data.get('problem_selections') or [])
    for index in range(len(data.get('problem_selection_files') or [])):
        parts = path_backed_files(data, index)
        if parts is None:
            continue
        for part in parts:
            if part.get('path'):
                part['content'] = problem_selection.read_part(part)
        selections += [''] * (index + 1 - len(selections))
        selections[index] = '\n'.join(part.get('content', '') for part in parts)
    data['problem_selections'] = selections


def saved_selections(data):
    """problem-selection.json: plain names, or names plus the files to read again at dispatch."""
    result = []
    for index, text in enumerate(data.get('problem_selections') or []):
        parts = path_backed_files(data, index)
        result.append(text if parts is None else
                      {'names': text, 'files': [{'path': part['path']} if part.get('path') else {'content': part.get('content', '')} for part in parts]})
    return result


def linked_solvers(rows):
    """The groups of ROWS (as indexes) that share a batch because their commands use each other's results, and the
    stage of each row: those in later stages wait for others with different core settings. The rows are solvers, or
    pairs when they have a problem. An impossible combination is a ValueError."""
    groups, stages = solver_inputs.link([dict(
        task_id=index, solver=str(row.get('solver_name') or ''), command=row.get('command') or '', problem=str(row.get('problem') or ''),
        remote_problem=False, cores=str(row.get('cores') or 1), threads_per_core=str(row.get('threads_per_core') or 1), cpus='',
        exclusive_cpu=str(row.get('exclusive_cpu') or False).lower(), exclusive_node=str(row.get('exclusive_node') or False).lower())
        for index, row in enumerate(rows)])
    return [[task['task_id'] for task in group] for group in groups], stages


def specification(data, destination_override=None, progress=None):
    data = slurmy_paths.expand(dict(data))
    if not isinstance(data.get('get_computer_info', True), bool):
        raise ValueError('Computer information setting must be true or false.')
    data.setdefault('get_computer_info', True)
    data['postprocessor'] = workflow_postprocessor(data)
    post_roots = [item.get('root') for item in data.get('resources', []) if item.get('root')]
    if data.get('building_mode') == 'existing' and data.get('building_file'):
        post_roots.extend(build.root for build in read_builds(existing(data['building_file'])))
    def validate_post(row):
        if row['postprocessor_mode'] == 'custom':
            validate_postprocessor_command(row['postprocessor_command'], row['postprocessor_directory'], allowed_roots=post_roots)
    validate_post({'postprocessor_' + key: value for key, value in data['postprocessor'].items()})
    data['resources'] = [{**entry, 'role': 'solver' if entry.get('role') == 'prover' else entry.get('role')}
                         for entry in data.get('resources', [])]
    name = check_workflow_name(data.get('name', ''))
    destination = destination_override or USER_RUNS / name
    if destination_override is None and (destination.exists() or workflow_name_taken(name)):
        raise ValueError(f'Workflow already exists: {workflow_name_taken(name) or destination}')
    from flask import has_request_context, request
    selected_host=(request.args.get('host') or 'local') if has_request_context() and 'host' in request.args else data.get('host') or __import__('site_config').ssh_host()
    host, partition = alias(selected_host), alias(data.get('partition'))
    data['host']=host
    reservation = alias(data['reservation'].strip()) if data.get('reservation', '').strip() else ''
    data['reservation'] = reservation
    account = alias(data['account'].strip()) if data.get('account', '').strip() else ''
    data['account'] = account
    batch_size = positive(str(data.get('batch_size') or 1), 'solver-problem pairs per SLURM task')
    max_outstanding = nonnegative(str(data.get('max_outstanding', 50)), 'maximum submitted SLURM tasks')
    pair_order = data.get('pair_order') or 'solver-major'
    if pair_order not in PAIR_ORDERS:
        raise ValueError('Choose Problem Major, Solver Major, or random solver-problem pair order.')
    mode = data.get('mode')
    configs, written, patterns = [], [], []
    if mode == 'jobpairs':
        filename = existing(data.get('jobpairs'))
        read_pairs(filename,host,partition)
        rows = imported_rows(filename)
        for row in rows:
            row.update(effective_postprocessor(row,data,filename.parent,check_paths=True))
            validate_post(row)
    elif mode in {'interactive', 'configurations'}:
        if mode == 'configurations':
            configs = imported_rows(existing(data.get('configurations_file')), True)
        else:
            configs = data.get('configurations', [])
            if not isinstance(configs, list) or not configs:
                raise ValueError('Add at least one solver configuration.')
            configs = [dict(row) for row in configs]
            for row in configs:
                row['solver_directory'] = str(existing(row.get('solver_directory'), 'directory'))
                row['cpus'] = 'auto'
                solver_name = str(row.get('solver_name') or '').strip()
                if not solver_name:
                    raise ValueError('Give each solver configuration a name.')
                if any(ord(char) < 32 or ord(char) == 127 for char in solver_name) or len(solver_name) > 80:
                    raise ValueError('Solver configuration names must be at most 80 characters and contain no control characters.')
                row['solver_name'] = solver_name
            names = [row['solver_name'].casefold() for row in configs]
            if len(names) != len(set(names)):
                raise ValueError('Give each solver configuration a distinct name.')
        for row in configs:
            row.update(effective_postprocessor(row, data, check_paths=True))
            validate_post(row)
        if mode == 'interactive':
            data['configurations'] = configs
        # Saved as written; the pairs are made for the copies of a solver that is written for several others.
        written, configs = configs, solver_inputs.copies(configs)
        # Solvers that use each other's results, as if on one problem, before expanding large archives.
        linked_solvers(configs)
        # Validate against the selected cluster before expanding large archives
        # or constructing the Cartesian product of configurations and problems.
        maximum = max(positive(str(row.get('threads_per_core') or 1), 'threads per core')
                      for row in configs)
        if progress:
            progress('phase', 'Checking selected partition’s thread topology', 0, 0)
        check_requested(host, partition, maximum)
        problem_sources = []
        if progress:
            progress('phase', 'Finding selected problems and inspecting archives', 0, 0)
        selected_globs=data.get('globs', [])
        cluster_matches=expand_cluster_tptp_many([value for value in selected_globs if isinstance(value,str) and value.startswith('tptp://')],host) if sum(isinstance(value,str) and value.startswith('tptp://') for value in selected_globs)>1 else {}
        cluster_matches.update(expand_cluster_paths_many([value for value in selected_globs if isinstance(value,str) and value.startswith('cluster:')],host))
        for value in selected_globs:
            pattern, matches = ((value,cluster_matches[value]) if isinstance(value,str) and value in cluster_matches else problem_glob(value, progress=progress, host=host))
            patterns.append(pattern)
            problem_sources.append(matches)
        refresh_name_files(data)
        problems=problem_selection.merge(problem_sources,data.get('problem_selections',[]))
        if any(problem_selection.names(choice) for choice in data.get('problem_selections',[])):data['_problem_order']=problems
        else:data.pop('_problem_order',None)
        if not problems:
            raise ValueError('Add at least one problem glob.')
        rows = [{**row, 'problem': problem} for row in configs for problem in problems]
    else:
        raise ValueError('Choose how to define solver/problem calls.')
    if mode == 'jobpairs':
        maximum = max(positive(str(row.get('threads_per_core') or 1), 'threads per core')
                      for row in rows)
        if progress:
            progress('phase', 'Checking selected partition’s thread topology', 0, 0)
        check_requested(host, partition, maximum)
    rows = order_jobpairs(rows, pair_order)
    axiom_patterns = []
    for value in data.get('axiom_globs', []):
        if not isinstance(value, str) or not value.strip():
            raise ValueError('Enter an axiom path or glob.')
        pattern = value.strip() if value.strip().startswith(('tptp://','cluster:')) else str(expand_repo_root(value.strip()) or path_at(value.strip(), BASE))
        expand_axiom_source(pattern, host, materialize=False)
        axiom_patterns.append(pattern)
    recipes = {}
    if data.get('building_mode') == 'existing':
        builds = read_builds(existing(data.get('building_file')))
    elif data.get('building_mode') == 'create':
        builds = []
        for index, entry in enumerate(data.get('resources', [])):
            root = existing(entry.get('root'), 'directory')
            if any(root == previous.root for previous in builds):
                raise ValueError(f'Duplicate resource root: {root}')
            choice = entry.get('mode')
            arguments=()
            if choice == 'none':
                recipe = None
            elif choice == 'script':
                recipe, arguments = build_script(entry.get('script'))
            elif choice == 'commands':
                commands = entry.get('commands', '').strip()
                if not commands:
                    raise ValueError('Enter the remote build commands.')
                recipe = destination / f'build-resource-{index}.sh'
                recipes[recipe.name] = '#!/usr/bin/env bash\nset -euo pipefail\n' + commands + '\n'
            else:
                raise ValueError('Choose whether and how to build each resource.')
            source = existing(entry.get('source'), 'directory') if entry.get('source', '').strip() and recipe else None
            if mode == 'interactive' and choice == 'script' and entry.get('role') == 'solver' and source is None:
                source = root
            artifact = entry.get('artifact', '').strip() if recipe else ''
            if mode == 'interactive' and choice == 'script' and entry.get('role') == 'solver':
                matching = [row for row in configs if path_at(row['solver_directory'], BASE) == root]
                if not matching:
                    raise ValueError(f'No solver configuration uses build root {root}')
                candidates = set()
                for row in matching:
                    words = shlex.split(solver_inputs.substitute(row['command']))
                    if not words:
                        raise ValueError('Solver command is empty.')
                    executable = path_at(words[0], root)
                    if not executable.is_relative_to(root) or executable == root:
                        raise ValueError('A built solver command must start with an executable inside its solver root.')
                    candidates.add(str(executable.relative_to(root)))
                if len(candidates) != 1:
                    raise ValueError(f'Solver configurations using {root} must use the same executable.')
                artifact = candidates.pop()
            artifact_path = PurePosixPath(artifact) if artifact else None
            if artifact_path and (artifact_path.is_absolute() or not artifact_path.parts or '..' in artifact_path.parts or '\n' in artifact):
                raise ValueError('Expected executable must be a relative path inside the solver root.')
            from slurmy import BUILD_POLICIES, BuildSpec
            policy = entry.get("build_policy", "always")
            if policy not in BUILD_POLICIES:
                raise ValueError("Choose a valid build policy.")
            builds.append(BuildSpec(root, recipe, source or (root if recipe and not artifact else None), artifact or None, policy, arguments,
                                    entry.get('build_parallel') is not False))
    else:
        raise ValueError('Choose how to define resource builds.')
    if data.get('limiter_mode') == 'existing':
        file = existing(data.get('limiter_file'))
        limiter, base = file.read_text().strip(), file.parent
    elif data.get('limiter_mode') == 'inline':
        limiter, base = data.get('limiter', '').strip(), BASE
    else:
        raise ValueError('Choose an existing limiter template or enter one.')
    lexer = shlex.shlex(limiter, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ''
    executable_word = lexer.get_token()
    if not executable_word:
        raise ValueError('The limiter template is empty.')
    executable = path_at(executable_word, base)
    limiter = shlex.quote(str(executable)) + ' ' + limiter[lexer.instream.tell():]
    files = {'solver-problem-pairs.csv': csv_text(rows), 'resource-limiter.txt': limiter + '\n', **recipes}
    if axiom_patterns:
        files['axiom-globs.txt'] = '\n'.join(axiom_patterns) + '\n'
    def building_text(staged=None):
        return json.dumps([{'root': str(build.root), 'source': str(build.source) if build.source else '',
                            'recipe': str(staged / build.recipe.name) if staged and build.recipe and build.recipe.name in recipes and build.recipe.parent == destination else str(build.recipe) if build.recipe else '',
                            'artifact': build.artifact or '', 'arguments': list(build.arguments), 'build_policy': build.build_policy, **build.options(), 'legacy': bool(build.recipe and not build.artifact)} for build in builds], indent=2) + '\n'
    files['building.json'] = building_text()
    # Reuse the core validator/planner. Preview never builds, submits or keeps files.
    with tempfile.TemporaryDirectory(prefix='slurmy-preview-') as folder:
        staging = Path(folder)
        for filename, body in files.items():
            (staging / filename).write_text(body, encoding='utf-8')
        (staging / 'building.json').write_text(building_text(staging))
        if progress:
            progress('phase', 'Checking solver-problem pairs and generating submission scripts', 0, 0)
        generate(staging / 'solver-problem-pairs.csv', staging / 'building.json', staging / 'resource-limiter.txt',
                 staging / 'axiom-globs.txt' if axiom_patterns else None, batch_size, progress=progress,
                 max_outstanding=max_outstanding, pair_order=pair_order,materialize_calls=False,host=host,partition=partition,
                 get_computer_info=data['get_computer_info'])
    if progress:
        progress('phase', 'Preparing workflow preview', 0, 0)
    files['Makefile'] = (f'REPO_ROOT := ../../..\nBATCH_SIZE := {batch_size}\nSLURMY_MAX_OUTSTANDING := {max_outstanding}\n'
                         + f'PAIR_ORDER := {pair_order}\nGET_COMPUTER_INFO := {str(data["get_computer_info"]).lower()}\n' +
                         f'SLURMY_PARTITION := {partition}\nSLURMY_RESERVATION := {reservation}\nSLURMY_ACCOUNT := {account}\ninclude $(REPO_ROOT)/implementation/templates/workflow.mk\n')
    if axiom_patterns:
        files['Makefile'] = 'AXIOMS := axiom-globs.txt\n' + files['Makefile']
    if written:
        files['solvers.csv'] = csv_text(written, tuple(c for c in COLUMNS if c != 'problem'))
        files['problem-globs.txt'] = '\n'.join(patterns) + '\n'
        selections=data.get('problem_selections') or []
        selection_flag=''
        if any(problem_selection.names(choice) for choice in selections):
            files['problem-selection.json']=json.dumps(saved_selections(data),indent=2)+'\n'
            selection_flag=' --problem-selection-file problem-selection.json'

        files['Makefile'] += ('\n.PHONY: pairs refresh-problems\npairs: solver-problem-pairs.csv\n\n'
                             'solver-problem-pairs.csv: solvers.csv problem-globs.txt refresh-problems\n'
                             '\t"$(SLURMY_PYTHON)" "$(REPO_ROOT)/implementation/slurmy-pairs.py" --configurations solvers.csv '
                             '--problem-globs-file problem-globs.txt'+selection_flag+' --order "$(PAIR_ORDER)" --output $@\n')
    canonicalize_file_references(data, destination, files)
    files['workflow.json'] = json.dumps({key:value for key,value in data.items() if key!='host'}, indent=2, sort_keys=True) + '\n'
    return destination, files, len(rows)


def canonicalize_file_references(data, directory, files=ALIASES):
    """Keep editor sources attached to their renamed managed definitions."""
    for field in ('jobpairs', 'configurations_file', 'building_file', 'limiter_file'):
        value = data.get(field)
        if not value:
            continue
        for current, old in ALIASES.items():
            if current in files and path_at(value, directory) == (directory / old).resolve():
                data[field] = str(directory / current)


def write_definitions(source, files, destination=None):
    """Publish staged definitions, restoring originals on a failed save or rename."""
    destination = destination or source
    obsolete = (set(ALIASES.values()) | {'solvers.csv', 'problem-globs.txt', 'axiom-globs.txt', 'problem-selection.json', 'submit.sh'}) - files.keys()
    changed = set(files) | obsolete
    if source.is_symlink():
        raise ValueError('Workflow directory must not be a symlink.')
    # Stage every write and retain originals before moving the directory. A failed
    # commit must restore definitions as well as the original directory name.
    with tempfile.TemporaryDirectory(prefix='.workflow-write-', dir=source.parent) as folder:
        stage = Path(folder) / 'new'; stage.mkdir()
        backup = Path(folder) / 'old'; backup.mkdir()
        existing_files = set()
        for filename in changed:
            original = source / filename
            if original.is_symlink() or (original.exists() and not original.is_file()):
                raise ValueError(f'Cannot replace a symbolic link or non-file: {filename}')
            if original.exists():
                shutil.copy2(original, backup / filename)
                existing_files.add(filename)
        for filename, body in files.items():
            original = source / filename
            prepared = stage / filename
            prepared.write_text(slurmy_paths.contract_file(filename, body), encoding='utf-8')
            if original.exists(): shutil.copymode(original, prepared)
            if prepared.suffix == '.sh': prepared.chmod(0o755)
        if destination != source:
            move_folder(source, destination)
        try:
            for filename in files:
                (stage / filename).replace(destination / filename)
            for filename in obsolete:
                (destination / filename).unlink(missing_ok=True)
        except BaseException:
            for filename in changed:
                target = destination / filename
                if filename in existing_files: shutil.copy2(backup / filename, target)
                else: target.unlink(missing_ok=True)
            if destination != source:
                move_folder(destination, source)
            raise


def save(data, destination=None, progress=None):
    data = slurmy_paths.expand(dict(data))
    if '_created_at' not in data:
        data['_created_at'] = time.time()
    destination, files, count = specification(data, destination, progress)
    if progress:
        progress('committing', 'Saving workflow files', 0, 0)
    created = not destination.exists()
    if created:
        destination.mkdir(parents=True)  # Atomic refusal if another request created it.
    try:
        write_definitions(destination, files)
    except BaseException:
        if created:
            shutil.rmtree(destination)
        raise
    return destination, count


def relocate_paths(value, source, destination):
    """Relocate a directory at path/token boundaries, including serialized fields."""
    if isinstance(value, str):
        pattern = re.compile(r"(?<![^\s\x22\x27=;|&(),])" + re.escape(str(source))
                             + r"(?=[/\s\x22\x27;|&(),]|$)")
        return pattern.sub(lambda _: str(destination), value)
    if isinstance(value, list):
        return [relocate_paths(item, source, destination) for item in value]
    if isinstance(value, dict):
        return {key: relocate_paths(item, source, destination) for key, item in value.items()}
    return value


def rename_and_save(data, source, progress=None):
    """Validate, rename, and update a workflow while retaining its former paths."""
    data = slurmy_paths.expand(dict(data))
    manifest = definition_path(source)
    saved = json.loads(manifest.read_text(encoding='utf-8')) if manifest.is_file() else {}
    data['_created_at'] = saved.get('_created_at', source.stat().st_ctime)
    previous = saved.get('_previous_directories', [])
    name = check_workflow_name(data.get('name', ''))
    destination = USER_RUNS / name
    if destination == source:
        if previous:
            data['_previous_directories'] = previous
        return save(data, source, progress)
    if workflow_name_taken(name, source) or destination.is_symlink():
        raise ValueError(f'Workflow already exists: {workflow_name_taken(name, source) or destination}')

    _, files, count = specification(data, source, progress)
    if progress:
        progress('committing', 'Saving workflow files', 0, 0)
    data = relocate_paths(data, source, destination)
    data['_previous_directories'] = [*previous, str(source)]
    files = {filename: relocate_paths(body, source, destination) for filename, body in files.items()}
    files['workflow.json'] = json.dumps({key:value for key,value in data.items() if key!='host'}, indent=2, sort_keys=True) + '\n'

    write_definitions(source, files, destination)
    return destination, count


def rename_workflow(source,name):
    """Rename locally, retaining job links and relocatable prepared submissions."""
    if source.parent!=USER_RUNS.resolve() or source.is_symlink():
        raise ValueError('Only your own workflows can be renamed.')
    check_workflow_name(name)
    destination=USER_RUNS/name
    if destination==source:return source
    # Changing only the letter case is allowed: the "other" folder is then this workflow.
    if workflow_name_taken(name,source) or destination.is_symlink():raise ValueError('A workflow with that name already exists.')
    data=decisions(source,check_paths=False)
    old,new=str(source),str(destination)
    full_pattern=re.compile(re.escape(old)+r'''(?=[/\s\x22\x27]|$)''')
    def remap(value):
        if isinstance(value,str):return full_pattern.sub(lambda _:new,value)
        if isinstance(value,list):return [remap(item) for item in value]
        if isinstance(value,dict):return {key:remap(item) for key,item in value.items()}
        return value
    data=remap(data);data['name']=name
    data['_previous_directories']=list(dict.fromkeys([*data.get('_previous_directories',[]),old]))
    path_pattern=re.compile(re.escape(old.lstrip('/').encode())+rb'''(?=[/\x00\s\x22\x27]|$)''')
    inside_pattern=re.compile(re.escape(slurmy_paths.contract_path(old).encode())+rb'''(?=[/\x00\s\x22\x27]|$)''')
    def rewrite(body):
        body=path_pattern.sub(lambda _:new.lstrip('/').encode(),body)
        return inside_pattern.sub(lambda _:slurmy_paths.contract_path(new).encode(),body)
    candidates=[path for path in source.iterdir() if path.is_file() and not path.is_symlink()
                and (path.name=='Makefile' or path.suffix in {'.json','.jsonl','.csv','.txt','.mk','.sh'})]
    assets=source/'submit.sh.files'
    if assets.is_dir() and not assets.is_symlink():
        for folder,dirs,files in os.walk(assets,followlinks=False):
            dirs[:]=[item for item in dirs if not (Path(folder)/item).is_symlink()]
            candidates.extend(Path(folder)/item for item in files if Path(item).suffix in {'.json','.jsonl','.csv','.txt','.mk','.sh'} and not (Path(folder)/item).is_symlink())
    updates={}
    for path in candidates:
        body=path.read_bytes();changed=rewrite(body)
        if changed!=body:updates[path.relative_to(source)]=(body,changed)
    manifest=source/'workflow.json'
    updates[Path('workflow.json')]=(manifest.read_bytes() if manifest.is_file() else None,(json.dumps(slurmy_paths.contract({key:value for key,value in data.items() if key!='host'}),indent=2,sort_keys=True)+'\n').encode())
    # Bundles contain the same shell files as calls/, and must move with them.
    import io
    import tarfile
    if (assets/'call-bundles').is_dir():
        for path in (assets/'call-bundles').glob('*.tar.gz'):
            if path.is_symlink():continue
            original=path.read_bytes();output=io.BytesIO();changed=False
            with tarfile.open(fileobj=io.BytesIO(original),mode='r:gz') as archive,tarfile.open(fileobj=output,mode='w:gz',compresslevel=1) as target:
                for member in archive:
                    if member.isfile():
                        body=archive.extractfile(member).read();updated=rewrite(body);changed|=body!=updated
                        member.size=len(updated);target.addfile(member,io.BytesIO(updated))
                    else:target.addfile(member)
            if changed:updates[path.relative_to(source)]=(original,output.getvalue())
    move_folder(source,destination)
    written=[]
    try:
        for relative,(before,after) in updates.items():
            path=destination/relative;temporary=path.with_name('.'+path.name+'.rename-tmp')
            temporary.write_bytes(after)
            if path.exists():shutil.copymode(path,temporary)
            temporary.replace(path);written.append(relative)
    except Exception:
        for relative in reversed(written):
            before=updates[relative][0];path=destination/relative
            if before is None:path.unlink(missing_ok=True)
            else:path.write_bytes(before)
        move_folder(destination,source)
        raise
    return destination


def delete_workflow(source, permanent=False):
    """Remove only the selected local workflow, preserving submitted cluster jobs."""
    if source.parent != USER_RUNS.resolve():
        raise ValueError('Only user workflows can be deleted.')
    if source.is_symlink():
        raise ValueError('Workflow directory must not be a symlink.')
    if permanent:
        shutil.rmtree(source)
        return None
    DELETED.mkdir(parents=True, exist_ok=True)
    archived = DELETED / f'{source.name}-{time.time_ns()}'
    source.rename(archived)
    return archived


def migrate_user_runs():
    """Move older workflows up one directory, retaining their job-history links."""
    if not LEGACY_RUNS.is_dir():
        return
    sources = [path for path in sorted(LEGACY_RUNS.iterdir())
               if path.is_dir() and (path / 'Makefile').is_file()]
    for source in sources:
        if (USER_RUNS / source.name).exists():
            raise ValueError(f'Cannot migrate {source}: {USER_RUNS / source.name} already exists.')
    mappings = {str(source): str(USER_RUNS / source.name) for source in sources}
    for migrated in USER_RUNS.iterdir():
        manifest = definition_path(migrated)
        if migrated.is_dir() and manifest.is_file():
            for old in json.loads(manifest.read_text()).get('_previous_directories', []):
                if Path(old).parent == LEGACY_RUNS:
                    mappings[old] = str(migrated)
    def remap(value):
        if isinstance(value, str):
            for old, new in sorted(mappings.items(), key=lambda item: len(item[0]), reverse=True):
                value = value.replace(old, new)
            return value
        if isinstance(value, list):
            return [remap(item) for item in value]
        if isinstance(value, dict):
            return {key: remap(item) for key, item in value.items()}
        return value
    old_base = USER_RUNS / 'example-generator'
    plans = []
    for source in sources:
        manifest = definition_path(source)
        data = json.loads(manifest.read_text()) if manifest.is_file() else decisions(source, check_paths=False)
        data['name'] = source.name
        data.setdefault('_created_at', source.stat().st_ctime)
        # Saved browser decisions may retain paths relative to the former
        # generator directory. Normalize them before changing the form's base.
        for key in ('jobpairs', 'configurations_file', 'building_file', 'limiter_file'):
            if data.get(key):
                data[key] = str(path_at(data[key], old_base))
        for config in data.get('configurations', []):
            config['solver_directory'] = str(path_at(config['solver_directory'], old_base))
        for resource in data.get('resources', []):
            if resource.get('root'):
                resource['root'] = str(path_at(resource['root'], old_base))
            if resource.get('script'):
                recipe, arguments = build_script(resource['script'], old_base)
                resource['script'] = shlex.join([str(recipe), *arguments])
        data['globs'] = [value if value.startswith(('tptp://','cluster:')) else str(expand_repo_root(value) or path_at(value, old_base))
                         for value in data.get('globs', [])]
        data['axiom_globs'] = [value if value.startswith(('tptp://','cluster:')) else str(expand_repo_root(value) or path_at(value, old_base))
                                for value in data.get('axiom_globs', [])]
        if data.get('limiter_mode') == 'inline':
            invocation = data.get('limiter', '')
            lexer = shlex.shlex(invocation, posix=True)
            lexer.whitespace_split = True
            lexer.commenters = ''
            executable = lexer.get_token()
            if executable:
                data['limiter'] = shlex.quote(str(path_at(executable, old_base))) + ' ' + invocation[lexer.instream.tell():]
        destination = USER_RUNS / source.name
        previous = data.get('_previous_directories', [])
        data = remap(data)
        data['_previous_directories'] = [*previous, str(source)]
        files = {}
        # Relocate definitions without validating resources: a workflow with a
        # Missing solver/problem inputs must still migrate and remain editable.
        for filename in ('solver-problem-pairs.csv', 'solvers.csv'):
            file = workflow_file(source, filename)
            if not file.is_file():
                continue
            with file.open(encoding='utf-8-sig', newline='') as stream:
                reader = csv.DictReader(stream)
                columns, rows = reader.fieldnames, list(reader)
            for row in rows:
                for key in ('solver_directory', 'problem'):
                    if row.get(key):
                        row[key] = str(path_at(row[key], source))
            files[filename] = remap(csv_text(rows, columns))
        file = workflow_file(source, 'building.json')
        files['building.json'] = json.dumps(remap([dict(root=str(build.root), source=str(build.source) if build.source else '',
            recipe=str(build.recipe) if build.recipe else '', artifact=build.artifact or '',
            arguments=list(build.arguments), build_policy=build.build_policy, **build.options(),
            legacy=bool(build.recipe and not build.artifact)) for build in read_builds(file, check_paths=False)]), indent=2) + '\n'
        file = workflow_file(source, 'resource-limiter.txt')
        invocation = file.read_text().strip()
        lexer = shlex.shlex(invocation, posix=True)
        lexer.whitespace_split = True
        lexer.commenters = ''
        executable = lexer.get_token()
        if executable:
            invocation = shlex.quote(str(path_at(executable, source))) + ' ' + invocation[lexer.instream.tell():]
        files['resource-limiter.txt'] = remap(invocation) + '\n'
        file = source / 'problem-globs.txt'
        if file.is_file():
            files[file.name] = remap(''.join(str(expand_repo_root(line) or path_at(line, source)) + '\n'
                                            for line in file.read_text().splitlines() if line.strip()))
        file = source / 'axiom-globs.txt'
        if file.is_file():
            files[file.name] = remap(''.join(str(expand_repo_root(line) or path_at(line, source)) + '\n'
                                            for line in file.read_text().splitlines() if line.strip()))
        files['Makefile'] = re.sub(r'(?m)^REPO_ROOT\s*:?=.*$', 'REPO_ROOT := ../../..',
                                   remap((source / 'Makefile').read_text()), count=1)
        for current, old in ALIASES.items():
            files['Makefile'] = files['Makefile'].replace(old, current)
        for recipe in source.glob('build-resource-*.sh'):
            files[recipe.name] = remap(recipe.read_text())
        canonicalize_file_references(data, destination, files)
        files['workflow.json'] = json.dumps({key:value for key,value in data.items() if key!='host'}, indent=2, sort_keys=True) + '\n'
        plans.append((source, destination, files))
    for source, destination, files in plans:
        source.rename(destination)
        for filename, body in files.items():
            target = destination / filename
            temporary = target.with_name('.' + target.name + '.slurmy-new')
            temporary.write_text(body, encoding='utf-8')
            temporary.replace(target)
            if target.suffix == '.sh':
                target.chmod(0o755)
    # Unknown files are left intact rather than silently discarded.
    if not any(LEGACY_RUNS.iterdir()):
        LEGACY_RUNS.rmdir()


def resource_roles(data):
    """Place legacy build declarations next to the command they support."""
    data = dict(data)
    limiter_path = None
    try:
        if data.get('limiter_mode') == 'existing':
            template = path_at(data.get('limiter_file', ''), BASE)
            invocation, base = template.read_text(), template.parent
        else:
            invocation, base = data.get('limiter', ''), BASE
        words = shlex.split(invocation)
        if words:
            limiter_path = path_at(words[0], base)
    except (OSError, ValueError):
        # An unavailable template must remain editable so its path can be fixed.
        pass
    resources = []
    for entry in data.get('resources', []):
        entry = dict(entry)
        root = path_at(entry.get('root', ''), BASE)
        if entry.get('role') == 'prover':
            entry['role'] = 'solver'
        if entry.get('role') not in {'solver', 'limiter'}:
            entry['role'] = 'limiter' if limiter_path and limiter_path.is_relative_to(root) else 'solver'
        if entry['role'] == 'solver' and entry.get('mode') == 'script' and not entry.get('source'):
            entry['source'] = str(root)
        if entry.get('mode') in {'script', 'commands'} and not entry.get('artifact'):
            executable = limiter_path if entry['role'] == 'limiter' else None
            if executable is None:
                for config in data.get('configurations', []):
                    if path_at(config.get('solver_directory', ''), BASE) != root:
                        continue
                    words = shlex.split(solver_inputs.substitute(config.get('command', '')))
                    if words:
                        executable = path_at(words[0], root)
                        break
            if executable and executable.is_relative_to(root):
                entry['artifact'] = str(executable.relative_to(root))
        resources.append(entry)
    data['resources'] = resources
    return data


def definition_path(directory):
    current=directory/'workflow.json'
    legacy=directory/'.slurmy-workflow.json'
    return legacy if not current.is_file() and legacy.is_file() else current


PAIR_RESOURCE_FIELDS = ('wc_limit', 'omit_wc_limit', 'cpu_limit', 'omit_cpu_limit', 'mem_limit', 'omit_mem_limit',
                        'exclusive_node', 'exclusive_cpu', 'cores', 'threads_per_core')


def decisions(directory, check_paths=True):
    """Load saved builder decisions, reconstructing older workflows when necessary."""
    manifest = definition_path(directory)
    if manifest.is_file():
        data = slurmy_paths.expand(json.loads(manifest.read_text(encoding='utf-8')))
        data['name'] = directory.name
        data['postprocessor'] = workflow_postprocessor(data, directory, check_paths=False)
        for row in data.get('configurations', []):
            row.update(effective_postprocessor(row, data, directory))
        data = resource_roles(data)
        if any(item.get('role') == 'solver' and item.get('mode') == 'commands' for item in data.get('resources', [])):
            builds = {build.root: build for build in read_builds(workflow_file(directory, 'building.json'), check_paths=False)}
            for item in data['resources']:
                if item.get('role') == 'solver' and item.get('mode') == 'commands':
                    build = builds.get(path_at(item['root'], BASE))
                    if build and build.recipe:
                        item.update(mode='script', script=str(build.recipe), source=item.get('source') or str(build.root))
        return data
    makefile = (directory / 'Makefile').read_text(encoding='utf-8')
    def setting(name, default):
        match = re.search(rf'(?m)^{name}\s*(?:\?|:)?=\s*(\S+)', makefile)
        return match.group(1) if match else default
    config_file, globs_file = workflow_file(directory, 'solvers.csv'), directory / 'problem-globs.txt'
    axiom_file = directory / 'axiom-globs.txt'
    axiom_globs = [line if line.startswith(('tptp://','cluster:')) else str(expand_repo_root(line) or path_at(line, directory))
                   for line in axiom_file.read_text().splitlines() if line.strip()] if axiom_file.is_file() else []
    glob_values = [line.strip() for line in globs_file.read_text().splitlines() if line.strip()] if globs_file.is_file() else []
    if not glob_values:
        match = re.search(r'--problems\s+(.+?)\s+--(?:order|output)(?:\s|$)', makefile)
        if match:
            glob_values = shlex.split(match.group(1))
    if config_file.is_file() and glob_values:
        configs = imported_rows(config_file, True, check_paths)
        mode = 'interactive'
        globs = [value if value.startswith(('tptp://','cluster:')) else str(expand_repo_root(value) or path_at(value, directory))
                 for value in glob_values]
        jobpairs = ''
    else:
        configs, globs, mode, jobpairs = [], [], 'jobpairs', str(workflow_file(directory, 'solver-problem-pairs.csv'))
    builds = read_builds(workflow_file(directory, 'building.json'), check_paths=check_paths)
    resources = [dict(root=str(build.root), mode='script' if build.recipe else 'none',
                      script=shlex.join([str(build.recipe),*build.arguments]) if build.recipe else '', commands='',
                      source=str(build.source) if build.source else '', artifact=build.artifact or '', build_policy=build.build_policy, **build.options()) for build in builds]
    limiter = (workflow_file(directory, 'resource-limiter.txt')).read_text(encoding='utf-8').strip()
    lexer = shlex.shlex(limiter, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ''
    executable_word = lexer.get_token()
    if executable_word:
        limiter = shlex.quote(str(path_at(executable_word, directory))) + ' ' + limiter[lexer.instream.tell():]
    # Without a saved workflow.json, the workflow defaults are the resources
    # that all solvers share, so a copied example starts with matching defaults.
    shared = {}
    for field in PAIR_RESOURCE_FIELDS:
        values = {str(row.get(field)) for row in configs if row.get(field) not in (None, '')}
        if len(values) == 1 and all(row.get(field) not in (None, '') for row in configs):
            shared[field] = values.pop()
    pair_resources = dict(shared, cpu_auto=False) if configs and shared else None
    return resource_roles(dict(name=directory.name, host=setting('SLURMY_HOST', __import__('site_config').ssh_host()),
                reservation=setting('SLURMY_RESERVATION', ''), account=setting('SLURMY_ACCOUNT', ''),
                partition=setting('SLURMY_PARTITION', __import__('site_config').get('partition')), batch_size=setting('BATCH_SIZE', '1'),
                max_outstanding=setting('SLURMY_MAX_OUTSTANDING', '50'),
                pair_order=setting('PAIR_ORDER', 'solver-major'),
                get_computer_info=setting('GET_COMPUTER_INFO', 'true').lower() not in {'false', '0', 'no'},
                mode=mode, jobpairs=jobpairs, configurations_file='', configurations=configs,
                globs=globs, problem_selections=[problem_selection.entry_text(entry) for entry in json.loads((directory/'problem-selection.json').read_text())] if (directory/'problem-selection.json').is_file() else [], axiom_globs=axiom_globs, axiom_mode='custom' if axiom_globs else 'cluster', building_mode='create', building_file='', resources=resources,
                limiter_mode='inline', limiter_file='', limiter=limiter,
                **({'pair_resources': pair_resources} if pair_resources else {})))


def copyable_solver_configurations(directory):
    """Return editable solver cards from a saved workflow, including build settings."""
    data = decisions(directory, check_paths=False)
    configs = data.get('configurations') or []
    if not configs and (workflow_file(directory, 'solver-problem-pairs.csv')).is_file():
        configs = imported_rows(workflow_file(directory, 'solver-problem-pairs.csv'), check_paths=False)
    resources = {str(path_at(item.get('root', ''), BASE)): item
                 for item in data.get('resources', []) if item.get('role') == 'solver'}
    fields = ('solver_name', 'solver_directory', 'command', 'wc_limit', 'cpu_limit', 'mem_limit',
              'cores', 'threads_per_core', 'exclusive_cpu', 'exclusive_node', 'omit_cpu_limit', 'omit_wc_limit', 'omit_mem_limit', 'environment', *POSTPROCESSOR_DEFAULTS)
    seen = set()
    result = []
    for config in configs:
        config = {**config, **effective_postprocessor(config, data, directory)}
        card = {name: str(config.get(name) if config.get(name) is not None else ('false' if name in {'exclusive_cpu', 'exclusive_node', 'omit_cpu_limit', 'omit_wc_limit', 'omit_mem_limit'} else ''))
                for name in fields}
        card['postprocessor_override'] = True
        card['threads_per_core'] = card['threads_per_core'] or '1'
        if not card['solver_name']:
            card['solver_name'] = Path(shlex.split(solver_inputs.substitute(card['command']))[0].removeprefix(CLUSTER_PREFIX)).name if card['command'].strip() else 'Solver'
        card['solver_directory'] = str(path_at(card['solver_directory'], directory))
        key = tuple(card.values())
        if key in seen:
            continue
        seen.add(key)
        build = resources.get(card['solver_directory'])
        card.update(build_mode='script' if build and build.get('mode') == 'script' else 'none',
                    build_source=str(build.get('source') or '') if build else '',
                    build_script=str(build.get('script') or '') if build else '',
                    build_policy=build.get('build_policy', 'always') if build else 'always',
                    build_parallel=not build or build.get('build_parallel') is not False)
        result.append(card)
    return result


def copyable_limiter_configuration(directory):
    """Return one editable limiter invocation with the resource that supplies it."""
    data = decisions(directory, check_paths=False)
    invocation = str(data.get('limiter') or '').strip()
    base = BASE
    if data.get('limiter_mode') == 'existing':
        template = expand_repo_root(data.get('limiter_file', '')) or path_at(data.get('limiter_file', ''), directory)
        invocation = template.read_text(encoding='utf-8').strip()
        base = template.parent
    lexer = shlex.shlex(invocation, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ''
    executable = lexer.get_token()
    if not executable:
        raise ValueError('This workflow has no limiter invocation to copy.')
    limiter_path = expand_repo_root(executable) or path_at(executable, base)
    invocation = shlex.quote(str(limiter_path)) + ' ' + invocation[lexer.instream.tell():].lstrip()
    matches = []
    for entry in data.get('resources', []):
        root = expand_repo_root(entry.get('root', '')) or path_at(entry.get('root', ''), BASE)
        if limiter_path.is_relative_to(root):
            matches.append((entry.get('role') == 'limiter', len(root.parts), entry, root))
    if not matches:
        raise ValueError('This workflow has no build resource containing its limiter executable.')
    _, _, entry, root = max(matches, key=lambda item: item[:2])
    resource = {key: str(entry.get(key) or '') for key in ('mode', 'script', 'commands', 'source', 'artifact', 'build_policy')}
    resource['root'] = str(root)
    if resource['source']:
        resource['source'] = str(expand_repo_root(resource['source']) or path_at(resource['source'], BASE))
    if resource['script']:
        recipe, arguments = build_script(resource['script'])
        resource['script'] = shlex.join([str(recipe), *arguments])
    resource['build_policy'] = resource.get('build_policy') or 'always'
    resource['build_parallel'] = entry.get('build_parallel') is not False
    if resource['mode'] in {'script', 'commands'} and not resource['artifact']:
        resource['artifact'] = str(limiter_path.relative_to(root))
    return {'invocation': invocation, 'resource': resource}


def duplicate(source, name):
    """Copy a workflow definition without stale submission output."""
    check_workflow_name(name)
    source_data = decisions(source, check_paths=False)
    destination = USER_RUNS / name
    if destination.exists() or workflow_name_taken(name):
        raise ValueError(f'Workflow already exists: {workflow_name_taken(name) or destination}')
    destination.mkdir(parents=True)
    try:
        copied = 0
        for path in source.iterdir():
            if path.name in {'submit.sh', 'submit.sh.files'} or (path.name.startswith('.') and path.name != 'workflow.json'):
                continue
            if path.is_file():
                shutil.copy2(path, destination / path.name)
                copied += 1
            elif path.is_dir():
                shutil.copytree(path, destination / path.name)
                copied += 1
        if not copied or not (destination / 'Makefile').is_file():
            raise ValueError('The source does not contain a duplicable workflow definition.')
        makefile = destination / 'Makefile'
        makefile.write_text(re.sub(r'(?m)^REPO_ROOT\s*:?=.*$', 'REPO_ROOT := ../../..',
                                   makefile.read_text(encoding='utf-8'), count=1), encoding='utf-8')
        def remap(value):
            return relocate_paths(value, source, destination)
        data = remap(source_data)
        if data.get('building_mode') == 'existing':
            definition = existing(source_data.get('building_file'), base=source)
            data['resources'] = [dict(root=str(build.root), source=str(build.source) if build.source else '',
                                      mode='script' if build.recipe else 'none',
                                      script=shlex.join([str(build.recipe),*build.arguments]) if build.recipe else '',
                                      artifact=build.artifact or '', build_policy=build.build_policy, **build.options())
                                 for build in read_builds(definition, check_paths=False)]
            data['resources'] = remap(data['resources'])
            data['building_file'] = str(destination / 'building.json')
        data['name'] = name
        canonicalize_file_references(data, destination)
        data['_created_at'] = time.time()
        data.pop('_previous_directories', None)
        (destination / 'workflow.json').write_text(
            json.dumps({key:value for key,value in data.items() if key!='host'}, indent=2, sort_keys=True) + '\n', encoding='utf-8')
        builds=[]
        recipes=[]
        for index,item in enumerate(data['resources']):
            arguments = ()
            recipe=(item.get('script','') if item['mode']=='script' else
                    str(destination/f'build-resource-{index}.sh') if item['mode']=='commands' else '')
            if item['mode']=='script' and recipe:
                recipe, arguments = build_script(recipe, destination)
                recipe = str(recipe)
            if item['mode']=='commands':
                (destination/f'build-resource-{index}.sh').write_text(item.get('commands',''),encoding='utf-8')
            if recipe:recipes.append(recipe)
            builds.append(dict(root=item['root'],source=item.get('source',''),recipe=recipe,arguments=list(arguments),
                               artifact=item.get('artifact',''),build_policy=item.get('build_policy','always'),
                               **({'build_parallel': False} if item.get('build_parallel') is False else {}),
                               legacy=bool(recipe and not item.get('artifact'))))
        (destination/'building.json').write_text(json.dumps(builds,indent=2)+'\n',encoding='utf-8')
        text=makefile.read_text()
        for current, old in ALIASES.items():
            text=text.replace(old, current)
        text=re.sub(r'(?m)^BUILD_RECIPES\s*:?=.*$',lambda _: 'BUILD_RECIPES := '+' '.join(path.replace(' ','\\ ') for path in recipes),text)
        makefile.write_text(text,encoding='utf-8')
        (destination / 'resource-limiter.txt').write_text(remap(data['limiter']).rstrip() + '\n', encoding='utf-8')
        for filename,configurations in [('solvers.csv',True),('solver-problem-pairs.csv',False)]:
            if workflow_file(source, filename).is_file():
                rows=remap(imported_rows(workflow_file(source, filename),configurations,check_paths=False))
                (destination/filename).write_text(csv_text(rows,tuple(c for c in COLUMNS if not configurations or c!='problem')),encoding='utf-8')
        for filename,key in [('problem-globs.txt','globs'),('axiom-globs.txt','axiom_globs')]:
            if workflow_file(source, filename).is_file():
                (destination/filename).write_text('\n'.join(data.get(key,[]))+'\n',encoding='utf-8')
        slurmy_paths.contract_files(destination)
    except Exception:
        shutil.rmtree(destination)
        raise
    return destination
