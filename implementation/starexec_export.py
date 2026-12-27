"""Write a job's results as StarExec's info and output ZIP files, directly where the job ran.

SZS mnemonics: https://szs.tptp.org/ and https://tptp-manual.tptp.org/ .
The CSV/layout are matched to the user's Job7575_info.zip and output.zip.
"""
from __future__ import annotations

import csv
from decimal import Decimal, InvalidOperation
import fcntl
import hashlib
import io
from pathlib import Path, PurePosixPath
import re
import shutil
import tarfile
import tempfile
import zipfile

import remote_export
import szs

FIELDS = ('benchmark', 'solver', 'configuration', 'status', 'cpu time', 'wallclock time',
          'memory usage', 'result', 'expected', 'SZSResult', 'SZSOutput', 'SZSStatus')
STATUS = {alias.casefold():code for name,code in szs.STATUSES.items() for alias in (name,code)}
OUTPUT = {alias.casefold():code for name,code in szs.DATA_FORMS.items() for alias in (name,code)}
# Logs in a pair's results: everything as it was printed, or stdout and stderr separately.
STREAMS = ('.solver-combined.log', '.solver.log', '.solver-stderr.log')
IN_MEMORY = 16 * 2**20
TIMESTAMP = re.compile(rb'^\d+(?:\.\d+)?/\d+(?:\.\d+)?[ \t]+')


def component(value):
    value = str(value).replace('%', '%25').replace('/', '%2F').replace('\\', '%5C').replace('\x00', '%00')
    return '%2E' + value[1:] if value in {'.', '..'} else value or 'unknown'


def job_number(job_id):
    # Stable numeric alias, also exactly representable by JavaScript consumers.
    return int.from_bytes(hashlib.sha256(job_id.encode()).digest()[:7], 'big') >> 3


def benchmark_paths(rows):
    paths, owners = {}, {}
    for row in rows:
        original = row['problem']
        if original in paths: continue
        if '/Problems/' in original:
            relative = 'Problems/' + original.split('/Problems/', 1)[1]
        else:
            relative = 'Problems/local/' + PurePosixPath(original).name
        parts = PurePosixPath(relative).parts
        relative = '/'.join(component(part) for part in parts if part != '/')
        if relative in owners and owners[relative] != original:
            path = PurePosixPath(relative)
            relative = str(path.parent / hashlib.sha256(original.encode()).hexdigest()[:16] / path.name)
        paths[original] = relative; owners[relative] = original
    return paths


def number(value, multiplier=1):
    try:
        result = Decimal(str(value)) * multiplier
        return str(result) if result.is_finite() and result >= 0 else '0.0'
    except (InvalidOperation, ValueError):
        return '0.0'


def summary_row(row, benchmark):
    row = szs.normalize_row(row)
    complete = row.get('complete', '').lower() == 'true'
    result = row.get('szs_status') or '--'
    if not complete:
        state, mnemonic, output = 'incomplete', '-', '-'
    else:
        state = {'time-limit': 'timeout (cpu)' if result=='CPUTimeout' else 'timeout (wallclock)' if result=='WCTimeout' else 'timeout (cpu)' if Decimal(number(row.get('cpu_seconds'))) >= Decimal(number(row.get('cpu_limit'))) > 0 else 'timeout (wallclock)',
                 'memory-limit': 'memout', 'solver-error': 'error', 'resource-limiter-error': 'error', 'worker-error': 'error', 'interrupted': 'incomplete'}.get((row.get('execution_status') or row.get('status')), 'complete')
        mnemonic = szs.mnemonic(szs.base(result)) or szs.mnemonic({'time-limit':'Timeout', 'memory-limit':'MemoryOut', 'resource-limit':'ResourceOut', 'solver-error':'Error', 'resource-limiter-error':'Error'}.get((row.get('execution_status') or row.get('status')))) or 'UNK'
        output = szs.data_mnemonic(row.get('szs_output')) or 'Non'
    solver = row.get('solver') or 'solver'
    return dict(zip(FIELDS, (benchmark, solver, solver, state,
                number(row.get('cpu_seconds')), number(row.get('wall_seconds')),
                number(row.get('max_memory_kib'), 1024), result,
                row.get('expected') or '--', f'{mnemonic}-{output}' if complete else '-', output, mnemonic)))


def copy_output(source, output, prefix, defer_eof=False):
    # Keep native per-line measurements verbatim. Older untimestamped logs use
    # pair totals as a compatibility fallback, documented outside solver output.
    pending = None
    for line in source:
        if pending is not None:
            output.write(pending if TIMESTAMP.match(pending) else prefix + pending)
            if not pending.endswith(b'\n'): output.write(b'\n')
        pending = line
    if pending is not None:
        if defer_eof and TIMESTAMP.match(pending) and TIMESTAMP.sub(b'', pending, count=1).strip() == b'EOF':
            return pending if pending.endswith(b'\n') else pending+b'\n'
        output.write(pending if TIMESTAMP.match(pending) else prefix + pending)
        if not pending.endswith(b'\n'): output.write(b'\n')
    return None


def solver_output(archive: Path):
    """A pair's solver output, from its results: the one stream with every line timestamped as it
    was printed, or stdout and then stderr when the limiter did not record that. Returns the
    streams in order, and whether they are separate with some stderr."""
    found = {}
    with tarfile.open(archive, 'r:gz') as source:
        for member in source:
            kind = next((kind for kind in STREAMS if member.name.endswith(kind)), None)
            if kind is None or kind in found or not member.isfile():
                continue
            content = source.extractfile(member)
            if member.size <= IN_MEMORY:
                found[kind] = io.BytesIO(content.read())
            else:
                spool = tempfile.TemporaryFile()
                shutil.copyfileobj(content, spool, 1 << 20)
                spool.seek(0)
                found[kind] = spool
    combined, stdout, stderr = (found.get(kind) for kind in STREAMS)
    if combined is not None:
        return [combined], False
    return [stream for stream in (stdout, stderr) if stream is not None], stderr is not None


def export(root: Path, task_ids: set[int] | None = None):
    """Write the job's two ZIP files directly from its results, where the job ran. TASK_IDS
    limits them to those pairs. Returns their directory and names."""
    directory = root / 'exports' / 'starexec'
    if task_ids is not None:
        directory = directory / 'incremental'
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = f'Job{job_number(root.name)}'
    names = (name + '_info.zip', name + '_output.zip')
    with (directory / '.lock').open('a+') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        wanted = remote_export.signature(root, 'starexec-zip-v2', task_ids)
        if remote_export.reusable(directory, names, wanted):
            return directory, names
        metadata, definitions, results, count = remote_export.load(root)
        selected = range(count) if task_ids is None else sorted(task_ids)
        rows = [remote_export.summary_row(task_id, definitions.get(task_id, {}), results.get(task_id, {}), {}) for task_id in selected]
        benchmarks = benchmark_paths(rows)
        separate = 0
        with tempfile.TemporaryDirectory(prefix='.export-', dir=directory) as folder:
            stage = Path(folder)
            with zipfile.ZipFile(stage / names[0], 'w', zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
                with archive.open(f'{name}/{name}_info.csv', 'w', force_zip64=True) as member:
                    with io.TextIOWrapper(member, encoding='utf-8', newline='') as text:
                        writer = csv.DictWriter(text, fieldnames=FIELDS); writer.writeheader()
                        writer.writerows(summary_row(row, benchmarks[row['problem']]) for row in rows)
            with zipfile.ZipFile(stage / names[1], 'w', zipfile.ZIP_DEFLATED, allowZip64=True) as output_zip:
                for done, row in enumerate(rows, 1):
                    archive = root / 'results' / row['archive']
                    if remote_export.ARCHIVE.fullmatch(row['archive']) and archive.is_file():
                        streams, has_stderr = solver_output(archive)
                        separate += has_stderr
                        if streams:
                            benchmark = PurePosixPath(benchmarks[row['problem']])
                            solver = component(row.get('solver') or 'solver')
                            path = f"{name}_output/{benchmark.parent}/{solver}___{solver}/{benchmark.name}/{row['task_id']}.txt"
                            prefix = f"{number(row.get('cpu_seconds'))}/{number(row.get('wall_seconds'))}\t".encode()
                            # Compressing larger pieces at a time is much faster than line by line.
                            with io.BufferedWriter(output_zip.open(path, 'w', force_zip64=True), 1 << 20) as output:
                                native_eof = None
                                for index, stream in enumerate(streams):
                                    with stream:
                                        eof = copy_output(stream, output, prefix, defer_eof=len(streams) > 1 and index == 0)
                                    native_eof = eof if eof is not None else native_eof
                                if native_eof is not None: output.write(native_eof)
                    remote_export.progress(done, len(rows))
            # Both ZIPs must be complete before replacing any previous ones.
            remote_export.publish(stage, directory, names, wanted)
        # Files of the earlier two-step export, which the download then converted.
        for old in remote_export.export_names(metadata):
            (directory / old).unlink(missing_ok=True)
        if separate:
            print(f'Warning: {separate} solver-problem pairs have separate stdout and stderr logs; '
                  'the original timing/order of stderr was not recorded. Untimestamped lines '
                  'use final pair totals in the StarExec compatibility fallback.', flush=True)
        remote_export.report(names, results, count, task_ids)
        return directory, names


def counts(info_zip: Path):
    """How many pairs an info ZIP lists as completed, and in all."""
    with zipfile.ZipFile(info_zip) as archive:
        with archive.open(archive.namelist()[0]) as member, io.TextIOWrapper(member, encoding='utf-8', newline='') as text:
            statuses = [row['SZSStatus'] for row in csv.DictReader(text)]
    return sum(status != '-' for status in statuses), len(statuses)
