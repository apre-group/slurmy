#!/usr/bin/env python3
"""Create the user-facing export inside a remote Slurmy job: four files, or StarExec's two ZIPs."""
from __future__ import annotations

import csv
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tarfile
import tempfile
import szs


RESULT_FIELDS = ('task_id', 'complete', 'status', 'return_code', 'wall_seconds',
                 'cpu_seconds', 'user_seconds', 'system_seconds', 'cpu_usage_percent',
                 'max_virtual_memory_kib', 'max_memory_kib', 'timed_out', 'memory_out',
                 'task_key', 'archive', 'szs_status', 'szs_output', 'postprocess_data',
                 'postprocess_return_code', 'postprocess_error', 'postprocess_status', 'node', 'slurm_id')
EXPORT_FIELDS = ('task_id', 'solver', 'problem', 'command', 'cores', 'threads_per_core',
                 'wc_limit', 'cpu_limit', 'mem_limit', 'complete', 'status',
                 'return_code', 'wall_seconds', 'cpu_seconds', 'user_seconds',
                 'system_seconds', 'cpu_usage_percent', 'max_virtual_memory_kib',
                 'max_memory_kib', 'timed_out', 'memory_out', 'szs_status',
                 'szs_output', 'has_solver_stdout', 'has_solver_stderr', 'szs_status_code', 'szs_output_code', 'execution_status',
                 'postprocess_return_code', 'postprocess_error', 'node', 'slurm_id')
JOB_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]*$')
ARCHIVE = re.compile(r'^[A-Za-z0-9._-]+\.tar\.gz$')
# What the previous download in the destination folder delivered ({task ID: fingerprint}),
# as JSON. The downloader replaces this line in the program it runs on the cluster.
DELIVERED = None  # replaced by the downloader
FINGERPRINTS = '.fingerprints.json'


def safe_name(value: str) -> str:
    return re.sub(r'[^A-Za-z0-9._-]+', '-', value).strip('._-')[:80] or 'job'


def export_names(metadata: dict) -> tuple[str, str, str, str]:
    name = safe_name(str(metadata.get('job_name') or metadata.get('job_id') or 'job'))
    return (f'{name}_results-summary.csv', f'{name}_solver-stdout.tgz',
            f'{name}_solver-stderr.tgz', f'{name}_postprocessing.tgz')


def stream_name(definition: dict, task_id: int, error: bool) -> str:
    solver = str(definition.get('solver') or 'solver').replace('/', '-')
    if solver in {'.', '..'} or '\x00' in solver:
        raise ValueError('Invalid solver configuration name for log export.')
    problem = Path(str(definition.get('problem') or 'problem')).name
    return f'{solver}___{problem}___{task_id:09d}{".stderr" if error else ""}.log'


def postprocess_data(row: dict) -> dict:
    """Only structured result metadata defines custom columns; logs stay opaque."""
    try:
        data = json.loads(row.get('postprocess_data') or '{}')
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def custom_columns(results: dict, fields: tuple) -> dict[str, str]:
    keys = sorted({key for row in results.values() for key in postprocess_data(row)} - {'status'})
    # Reserve original custom names before allocating prefixed collision names.
    reserved = set(fields) | set(RESULT_FIELDS)
    used = reserved | set(keys)
    columns = {}
    for key in keys:
        name = key
        if key in reserved:
            base = 'postprocess.' + key
            name, suffix = base, 2
            while name in used:
                name = f'{base}.{suffix}'
                suffix += 1
        used.add(name)
        columns[key] = name
    return columns


def custom_value(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True) if isinstance(value, (dict, list)) else value


def records(root: Path) -> dict[int, dict[str, str]]:
    found = {}
    for path in sorted((root / 'results').glob('batch_*_task_*.csv')):
        with path.open(newline='', encoding='utf-8') as stream:
            for row in csv.DictReader(stream):
                if row.get('task_id', '').isdigit():
                    found[int(row['task_id'])] = szs.normalize_row(row)
    return found


def load(root: Path):
    """A job's metadata, its solver-problem pairs' definitions and results, and their number."""
    metadata = json.loads((root / 'metadata.json').read_text(encoding='utf-8'))
    definitions = {}
    with (root / 'manifest.jsonl').open(encoding='utf-8') as stream:
        for line in stream:
            item = json.loads(line)
            definitions[int(item['task_id'])] = item
    results = records(root)
    count = max(int(metadata.get('task_count', 0)), max(definitions, default=-1) + 1)
    return metadata, definitions, results, count


def signature(root: Path, version: str, task_ids: set[int] | None) -> str:
    """Identifies an export's inputs, so that an unchanged one is not made again."""
    source_files = [root / 'metadata.json', root / 'manifest.jsonl',
                    *sorted((root / 'results').glob('batch_*_task_*.csv')),
                    *sorted((root / 'results').glob('*.tar.gz'))]
    return hashlib.sha256((version + repr(sorted(task_ids) if task_ids is not None else None) + szs.REGISTRY_VERSION + repr(
        [(path.name, path.stat().st_size, path.stat().st_mtime_ns) for path in source_files if path.is_file()])).encode()).hexdigest()


def reusable(directory: Path, names, wanted: str) -> bool:
    signature_file = directory / '.signature'
    if not (all((directory / name).is_file() for name in names) and signature_file.is_file()
            and signature_file.read_text(encoding='ascii').strip() == wanted):
        return False
    print('Export unchanged; reusing the existing files.', flush=True)
    print('EXPORT_FILES|' + '|'.join(names), flush=True)
    return True


def publish(staging: Path, directory: Path, names, wanted: str) -> None:
    for name in names:
        os.replace(staging / name, directory / name)
    (staging / '.signature').write_text(wanted + '\n', encoding='ascii')
    os.replace(staging / '.signature', directory / '.signature')


def report(names, results: dict, count: int, task_ids: set[int] | None) -> None:
    if task_ids is None:
        completed = sum(str(result.get('complete', '')).lower() == 'true' for result in results.values())
        print(f'Export ready: {completed}/{count} solver-problem pairs finished'
              + ('; summary includes unfinished pairs' if completed < count else ''), flush=True)
    else:
        print(f'Incremental export ready: {len(task_ids)} newly completed or updated solver-problem pairs; no unfinished rows', flush=True)
    print('EXPORT_FILES|' + '|'.join(names), flush=True)


def progress(done: int, total: int) -> None:
    if done % 1000 == 0 or done == total:
        print(f'Exporting solver-problem pairs and logs: {done}/{total}', flush=True)


def summary_row(task_id: int, definition: dict, result: dict, columns: dict[str, str]) -> dict:
    """A pair's row of the results summary, before its logs have been looked at."""
    row = {field: result.get(field, '') for field in RESULT_FIELDS}
    data = postprocess_data(result)
    row['execution_status'] = result.get('status', '')
    row['status'] = custom_value(data.get('status', result.get('postprocess_status') or result.get('status', '')))
    row.update({name: custom_value(data.get(key, '')) for key, name in columns.items()})
    row.update(task_id=task_id, solver=definition.get('solver', ''),
               problem=definition.get('problem', ''),
               command=definition.get('command', ''),
               cores=definition.get('cores', ''),
               threads_per_core=definition.get('threads_per_core', 1),
               wc_limit=definition.get('wc_limit', ''),
               cpu_limit=definition.get('cpu_limit', ''),
               mem_limit=definition.get('mem_limit', ''),
               has_solver_stdout='false', has_solver_stderr='false',
               szs_status_code=szs.mnemonic(result.get('szs_status')),
               szs_output_code=szs.data_mnemonic(result.get('szs_output')))
    return row


def export(root: Path, task_ids: set[int] | None = None):
    """The standard download: a results summary and three archives of logs. (StarExec's ZIP
    files are made by starexec_export.py.) Returns their directory and names."""
    directory = root / 'exports'
    if task_ids is not None:
        directory = directory / 'incremental'
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (directory / '.lock').open('a+') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        wanted = signature(root, 'streams-v6', task_ids)
        names = export_names(json.loads((root / 'metadata.json').read_text(encoding='utf-8')))
        if reusable(directory, names, wanted):
            return directory, names
        _, definitions, results, count = load(root)
        selected = range(count) if task_ids is None else sorted(task_ids)
        with tempfile.TemporaryDirectory(prefix='.export-', dir=directory) as staging_name:
            staging = Path(staging_name)
            with tarfile.open(staging / names[1], 'w:gz') as stdout_tar, \
                 tarfile.open(staging / names[2], 'w:gz') as stderr_tar, \
                 tarfile.open(staging / names[3], 'w:gz') as postprocess_tar, \
                 (staging / names[0]).open('w', newline='', encoding='utf-8') as csv_file:
                for archive, filename in ((stdout_tar, names[1]), (stderr_tar, names[2]), (postprocess_tar, names[3])):
                    directory_info = tarfile.TarInfo(filename.removesuffix('.tgz') + '/')
                    directory_info.type = tarfile.DIRTYPE
                    directory_info.mode = 0o700
                    archive.addfile(directory_info)
                columns = custom_columns(results, EXPORT_FIELDS)
                fields = (*EXPORT_FIELDS, *columns.values())
                writer = csv.DictWriter(csv_file, fieldnames=fields)
                writer.writeheader()
                for done, task_id in enumerate(selected, 1):
                    definition, result = definitions.get(task_id, {}), results.get(task_id, {})
                    row = summary_row(task_id, definition, result, columns)
                    name = result.get('archive', '')
                    if ARCHIVE.fullmatch(name) and (root / 'results' / name).is_file():
                        with tarfile.open(root / 'results' / name, 'r:gz') as source:
                            for member in source:
                                if not member.isfile():
                                    continue
                                if member.name.endswith(('.postprocessor.log', '.postprocessor-stderr.log')):
                                    target, field = postprocess_tar, None
                                elif member.name.endswith('.solver.log'):
                                    target, field = stdout_tar, 'has_solver_stdout'
                                elif member.name.endswith('.solver-stderr.log'):
                                    target, field = stderr_tar, 'has_solver_stderr'
                                else:
                                    continue
                                content = source.extractfile(member)
                                if content is None:
                                    continue
                                archive_root = names[3 if target is postprocess_tar else 2 if target is stderr_tar else 1].removesuffix('.tgz')
                                is_error = (member.name.endswith('.postprocessor-stderr.log')
                                            if target is postprocess_tar else target is stderr_tar)
                                info = tarfile.TarInfo(f'{archive_root}/{stream_name(definition, task_id, is_error)}')
                                info.size = member.size
                                info.mode = 0o600
                                target.addfile(info, content)
                                if field is not None:
                                    row[field] = 'true'
                    # Jobs record a problem on the cluster as tptp:/…; everything the user sees says cluster:/….
                    if str(row['problem']).startswith('tptp:/'):
                        row['problem'] = 'cluster:' + row['problem'][len('tptp:'):]
                    writer.writerow({field: row.get(field, '') for field in fields})
                    progress(done, len(selected))
            publish(staging, directory, names, wanted)
        report(names, results, count, task_ids)
        return directory, names


def fingerprints(root: Path, results: dict | None = None) -> dict[str, str]:
    """A short fingerprint of each completed pair's result, to tell later what is new or changed."""
    found = {}
    for task_id, result in (records(root) if results is None else results).items():
        archive = str(result.get('archive') or '')
        path = root / 'results' / archive
        if str(result.get('complete', '')).lower() != 'true' or not ARCHIVE.fullmatch(archive) or not path.is_file():
            continue
        status = path.stat()
        found[str(task_id)] = hashlib.sha256((json.dumps(result, sort_keys=True) + repr((status.st_size, status.st_mtime_ns))).encode()).hexdigest()[:20]
    return found


def run(root: Path, starexec: bool = False, incremental: bool = False, delivered: dict | None = None,
        skip_unchanged: bool = False):
    """Export for a download: with incremental, only pairs that are new or changed since DELIVERED;
    with skip_unchanged, nothing when nothing changed. Returns (directory, names, fingerprints),
    or None when there is nothing new."""
    delivered = delivered if isinstance(delivered, dict) else {}
    current = fingerprints(root)
    selected = None
    if incremental:
        selected = {int(key) for key, value in current.items() if delivered.get(key) != value}
        if not selected:
            return None
    elif skip_unchanged and current == delivered:
        return None
    if starexec:
        from starexec_export import export as export_starexec
        directory, names = export_starexec(root, selected)
    else:
        directory, names = export(root, selected)
    temporary = directory / (FINGERPRINTS + '.tmp')
    temporary.write_text(json.dumps(current), encoding='utf-8')
    os.replace(temporary, directory / FINGERPRINTS)
    return directory, names, current


def main() -> int:
    options = sys.argv[2:]
    if len(sys.argv) < 2 or not JOB_ID.fullmatch(sys.argv[1]) or not set(options) <= {'--starexec', '--incremental', '--skip-unchanged'}:
        raise SystemExit('Expected a Slurmy job ID.')
    root = Path.home() / 'slurmy' / 'jobs' / sys.argv[1]
    if not root.is_dir() or root.is_symlink():
        raise SystemExit('Job directory not found or is a symlink.')
    result = run(root, starexec='--starexec' in options, incremental='--incremental' in options,
                 delivered=json.loads(DELIVERED) if DELIVERED else {}, skip_unchanged='--skip-unchanged' in options)
    if result is None:
        print('NOTHING_NEW', flush=True)
    else:
        print('EXPORT_DIRECTORY|' + result[0].relative_to(root).as_posix(), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
