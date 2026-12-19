#!/usr/bin/env python3
"""Incrementally download a Slurmy job and publish a watchable summary."""

from __future__ import annotations
from ssh_transport import connection_options
import szs


import argparse
from collections import Counter
import csv
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from typing import Any, Sequence

from remote_export import export_names, stream_name

VERSION = "0.2.0"
import site_config
DEFAULT_HOST = site_config.ssh_host()
DEFAULT_INTERVAL = 5.0
JOB_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
TASK_LOG_RE = re.compile(r"(?:^|/)task_(\d+)_[A-Fa-f0-9]+[.]solver[.]log$")
TASK_ERROR_RE = re.compile(r"(?:^|/)task_(\d+)_[A-Fa-f0-9]+[.]solver-stderr[.]log$")
SZS_STATUS_RE = re.compile(szs.STATUS_RE.pattern.encode(), re.IGNORECASE)
SOLVED_SZS_STATUSES = {name.casefold() for name in szs.SUCCESS}
SUMMARY_NAME = "sync-metadata.json"


REMOTE_SELECT_SCRIPT = r"""
set -u

requested=${1:-}
base="$HOME/slurmy/jobs"

if [[ ! -d "$base" ]]; then
    echo "No Slurmy jobs exist under $base" >&2
    exit 1
fi

if [[ -n "$requested" ]]; then
    if [[ ! "$requested" =~ ^[A-Za-z0-9._-]+$ ]]; then
        echo "Invalid Slurmy job ID: $requested" >&2
        exit 2
    fi
    if [[ ! -d "$base/$requested" ]]; then
        echo "Slurmy job does not exist: $requested" >&2
        exit 3
    fi
    printf '%s\n' "$requested"
    exit 0
fi

latest=$(
    for directory in "$base"/*; do
        [[ -d "$directory" ]] || continue
        job=${directory##*/}
        last=${job##*_}
        prefix=${job%_*}
        second_last=${prefix##*_}
        if [[ "$last" =~ ^[0-9]+$ && "$second_last" =~ ^[0-9]{9,}$ ]]; then
            submitted=$second_last
        elif [[ "$last" =~ ^[0-9]{9,}$ ]]; then
            submitted=$last
        else
            submitted=$(stat -c %Y "$directory" 2>/dev/null || printf '0')
        fi
        printf '%s\t%s\n' "$submitted" "$job"
    done | sort -t $'\t' -k1,1nr -k2,2r | awk -F '\t' 'NR == 1 {print $2}'
)
if [[ -z "$latest" ]]; then
    echo "No Slurmy jobs exist under $base" >&2
    exit 1
fi
printf '%s\n' "$latest"
"""


class SyncError(RuntimeError):
    """A user-facing synchronization failure."""


def resolve_job_id(host: str, requested: str | None, timeout: float) -> str:
    if host=='local':
        from local_backend import jobs,job_path
        if requested and job_path(requested).is_dir():return requested
        available=jobs()
        if requested or not available:raise SyncError('Local job not found.')
        return available[0]['id']
    if requested is not None and not JOB_ID_RE.fullmatch(requested):
        raise SyncError("Invalid Slurmy job ID")
    if shutil.which("ssh") is None:
        raise SyncError("ssh is not installed or not on PATH")
    command = [
        "ssh", *connection_options(),
        "-T",
        "-o",
        "BatchMode=yes",
        "-o",
        f"ConnectTimeout={max(1, int(timeout))}",
        "--",
        host,
        shlex.join(["bash", "-s", "--", requested or ""]),
    ]
    try:
        process = subprocess.run(
            command,
            input=REMOTE_SELECT_SCRIPT.encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout + 10,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise SyncError(f"SSH lookup timed out after {timeout + 10:g}s") from exc
    except OSError as exc:
        raise SyncError(f"Could not start SSH lookup: {exc}") from exc
    if process.returncode != 0:
        message = process.stderr.decode("utf-8", "replace").strip()
        raise SyncError(message or f"ssh exited with status {process.returncode}")
    job_id = process.stdout.decode("utf-8", "replace").strip()
    if not JOB_ID_RE.fullmatch(job_id):
        raise SyncError(f"cluster returned an invalid Slurmy job ID: {job_id!r}")
    return job_id


def rsync_job(host: str, job_id: str, destination: Path, timeout: float, *, mirror=False, results_only=False) -> int:
    if host=='local':
        from local_backend import copy_results
        return copy_results(job_id,destination,results_only=results_only)
    if shutil.which("rsync") is None:
        raise SyncError("Debug downloads require rsync. Install rsync, or use the standard download instead.")
    destination.mkdir(parents=True, exist_ok=True)
    remote_shell = (
        shlex.join(["ssh", *connection_options(), "-o", "BatchMode=yes", "-o", f"ConnectTimeout={max(1, int(timeout))}"])
    )
    command = [
        "rsync",
        "--archive",
        "--compress",
        "--partial-dir=.rsync-partial",
        "--delay-updates",
        "--prune-empty-dirs",
        "--omit-dir-times",
        "--itemize-changes",
        "--out-format=%i\t%n%L",
        f"--timeout={max(1, int(timeout + 20))}",
        "--rsh",
        remote_shell,
        "--exclude=/results/.*.tmp",
        "--include=/metadata.json",
        "--include=/allocations.csv",
        "--include=/manifest.jsonl",
        "--include=/submission.csv",
        # Read-only compatibility with jobs created before CSV output.
        "--include=/submission.tsv",
        "--include=/batches/",
        "--include=/batches/***",
        # Read-only compatibility for jobs submitted before the batch rename.
        "--include=/chunks/",
        "--include=/chunks/***",
        "--include=/progress/",
        "--include=/progress/***",
        "--include=/logs/",
        "--include=/logs/***",
        "--include=/results/",
        "--include=/results/***",
        "--exclude=*",
        "--",
        f"{host}:slurmy/jobs/{job_id}/",
        os.fspath(destination) + "/",
    ]
    if results_only:
        command = [arg for arg in command if not arg.startswith(('--include=/allocations', '--include=/submission', '--include=/batches', '--include=/chunks', '--include=/progress', '--include=/logs'))]
    if mirror:
        command.insert(1, '--delete')
    try:
        process = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout + 1200,
            check=False,
            text=True,
        )
    except subprocess.TimeoutExpired as exc:
        raise SyncError(f"rsync timed out after {timeout + 120:g}s") from exc
    if process.returncode != 0:
        message = process.stderr.strip()
        raise SyncError(message or f"rsync exited with status {process.returncode}")
    return sum(1 for line in process.stdout.splitlines() if line.strip())


def load_job_metadata(destination: Path) -> dict[str, Any]:
    path = destination / "metadata.json"
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def as_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def read_result_records(destination: Path) -> dict[int, dict[str, Any]]:
    records: dict[int, dict[str, Any]] = {}
    results_dir = destination / "results"
    # Load legacy TSV first so a CSV record wins if both formats are present.
    for path in sorted(results_dir.glob("*.tsv")):
        try:
            with path.open(encoding="utf-8", newline="") as source:
                rows = list(csv.reader(source, delimiter="\t"))
        except (OSError, UnicodeError, csv.Error):
            continue
        for fields in rows:
            if len(fields) < 15 or not fields[0].isdigit():
                continue
            task_id = int(fields[0])
            records[task_id] = {
                "task_id": task_id,
                "complete": fields[1].lower() == "true",
                "status": fields[2] or "unknown",
                "return_code": fields[3],
                "wall_seconds": as_float(fields[4]),
                "cpu_seconds": as_float(fields[5]),
                "max_memory_kib": as_float(fields[10]),
                "task_key": fields[13],
                "archive": fields[14],
                "szs_status": fields[15] if len(fields) > 15 else "",
                "szs_output": fields[16] if len(fields) > 16 else "",
                "postprocess_data": fields[17] if len(fields) > 17 else "",
                "postprocess_return_code": fields[18] if len(fields) > 18 else "",
                "postprocess_error": fields[19] if len(fields) > 19 else "",
                "postprocess_status": fields[20] if len(fields) > 20 else "",
                "node": fields[21] if len(fields) > 21 else "",
                "slurm_id": fields[22] if len(fields) > 22 else "",
            }
    for path in sorted(results_dir.glob("*.csv")):
        try:
            with path.open(encoding="utf-8", newline="") as source:
                rows = list(csv.reader(source))
        except (OSError, UnicodeError, csv.Error):
            continue
        for fields in rows:
            if len(fields) < 15 or not fields[0].isdigit():
                continue
            task_id = int(fields[0])
            records[task_id] = {
                "task_id": task_id,
                "complete": fields[1].lower() == "true",
                "status": fields[2] or "unknown",
                "return_code": fields[3],
                "wall_seconds": as_float(fields[4]),
                "cpu_seconds": as_float(fields[5]),
                "max_memory_kib": as_float(fields[10]),
                "task_key": fields[13],
                "archive": fields[14],
                "szs_status": fields[15] if len(fields) > 15 else "",
                "szs_output": fields[16] if len(fields) > 16 else "",
                "postprocess_data": fields[17] if len(fields) > 17 else "",
                "postprocess_return_code": fields[18] if len(fields) > 18 else "",
                "postprocess_error": fields[19] if len(fields) > 19 else "",
                "postprocess_status": fields[20] if len(fields) > 20 else "",
                "node": fields[21] if len(fields) > 21 else "",
                "slurm_id": fields[22] if len(fields) > 22 else "",
            }
    for path in sorted(results_dir.glob("*.jsonl")):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                item = json.loads(line)
                task_id = int(item["task_id"])
            except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                continue
            records[task_id] = {
                "task_id": task_id,
                "complete": bool(item.get("complete")),
                "status": str(item.get("status", "unknown")),
                "return_code": str(item.get("return_code", "")),
                "wall_seconds": as_float(item.get("wall_seconds")),
                "cpu_seconds": as_float(item.get("cpu_seconds")),
                "max_memory_kib": as_float(item.get("max_memory_kib")),
                "task_key": str(item.get("task_key", "")),
                "archive": str(item.get("archive", "")),
                "szs_status": str(item.get("szs_status", "")),
                "szs_output": str(item.get("szs_output", "")),
                "postprocess_data": item.get("postprocess_data", ""),
                "postprocess_return_code": item.get("postprocess_return_code", ""),
                "postprocess_error": item.get("postprocess_error", ""),
                "postprocess_status": item.get("postprocess_status", ""),
                "node": item.get("node", ""),
                "slurm_id": item.get("slurm_id", ""),
            }
    return records


def read_member_edges(member: tarfile.ExFileObject, size: int) -> bytes:
    half = 512 * 1024
    if size <= half * 2:
        return member.read(half * 2)
    beginning = member.read(half)
    try:
        member.seek(max(0, size - half))
        ending = member.read(half)
    except (OSError, tarfile.TarError):
        ending = b""
    return beginning + b"\n" + ending


class ArchiveStatusCache:
    def __init__(self) -> None:
        self._entries: dict[Path, tuple[int, int, dict[int, str]]] = {}

    def scan(self, path: Path) -> tuple[dict[int, str], str | None]:
        try:
            stat = path.stat()
        except OSError as exc:
            return {}, f"{path.name}: {exc}"
        cached = self._entries.get(path)
        fingerprint = (stat.st_size, stat.st_mtime_ns)
        if cached and cached[:2] == fingerprint:
            return dict(cached[2]), None

        statuses: dict[int, str] = {}
        try:
            with tarfile.open(path, "r:gz") as archive:
                for info in archive:
                    if not info.isfile():
                        continue
                    match = (TASK_LOG_RE.search(PurePosixPath(info.name).as_posix()) or
                             TASK_ERROR_RE.search(PurePosixPath(info.name).as_posix()))
                    if not match:
                        continue
                    member = archive.extractfile(info)
                    if member is None:
                        continue
                    found = SZS_STATUS_RE.findall(read_member_edges(member, info.size))
                    if found:
                        statuses[int(match.group(1))] = found[-1].decode(
                            "ascii", "replace"
                        )
        except (OSError, tarfile.TarError) as exc:
            return {}, f"{path.name}: {exc}"
        self._entries[path] = (*fingerprint, statuses)
        return dict(statuses), None


def collect_szs_statuses(
    destination: Path,
    records: dict[int, dict[str, Any]],
    cache: ArchiveStatusCache,
) -> tuple[dict[int, str], list[str], int]:
    results_dir = destination / "results"
    by_archive: dict[str, dict[int, str]] = {}
    warnings: list[str] = []
    archives = sorted(results_dir.glob("*.tar.gz"))
    for path in archives:
        statuses, warning = cache.scan(path)
        by_archive[path.name] = statuses
        if warning:
            warnings.append(warning)

    selected: dict[int, str] = {}
    for task_id, record in records.items():
        archive_name = str(record.get("archive", ""))
        status = record.get("szs_status") or by_archive.get(archive_name, {}).get(task_id)
        if status:
            selected[task_id] = szs.canonical(status)
    return selected, warnings, len(archives)


def progress_counts(destination: Path) -> dict[str, int]:
    counts: Counter[str] = Counter()
    progress_dir = destination / "progress"
    for path in (*progress_dir.glob("*.tsv"), *progress_dir.glob("*.csv")):
        try:
            if path.suffix == ".csv":
                with path.open(encoding="utf-8", newline="") as source:
                    fields = next(csv.reader(source), [])
                first = fields[0].strip() if fields else ""
            else:
                first = path.read_text(encoding="utf-8").split("\t", 1)[0].strip()
        except (OSError, UnicodeError, csv.Error):
            continue
        if first:
            counts[first] += 1
    return dict(sorted(counts.items()))


def directory_size(destination: Path) -> int:
    total = 0
    for path in destination.rglob("*"):
        if path.is_file() and path.name != SUMMARY_NAME:
            try:
                total += path.stat().st_size
            except OSError:
                pass
    return total


def percentage(numerator: int, denominator: int) -> float:
    return round(100.0 * numerator / denominator, 2) if denominator else 0.0


def build_summary(
    *,
    host: str,
    job_id: str,
    destination: Path,
    changed_paths: int,
    iteration: int,
    cache: ArchiveStatusCache,
) -> dict[str, Any]:
    job_metadata = load_job_metadata(destination)
    records = read_result_records(destination)
    task_count = int(job_metadata.get("task_count", 0) or 0)
    if not task_count and records:
        task_count = max(records) + 1
    completed = sum(bool(record["complete"]) for record in records.values())
    records = {task_id:szs.normalize_row(record) for task_id,record in records.items()}
    execution_counts = Counter(str(record["status"]) for record in records.values())
    szs_by_task, warnings, archive_count = collect_szs_statuses(
        destination, records, cache
    )
    szs_counts = Counter(szs_by_task.values())
    solved = sum(
        szs.successful(status) and bool(records.get(task_id, {}).get('complete'))
        for task_id,status in szs_by_task.items()
    )
    wall_times = [
        value
        for record in records.values()
        if (value := record.get("wall_seconds")) is not None
    ]
    cpu_times = [
        value
        for record in records.values()
        if (value := record.get("cpu_seconds")) is not None
    ]
    memory_values = [
        value
        for record in records.values()
        if (value := record.get("max_memory_kib")) is not None
    ]
    now = datetime.now().astimezone()
    return {
        "schema_version": 1,
        "slurmy_job_id": job_id,
        "host": host,
        "remote_directory": f"$HOME/slurmy/jobs/{job_id}",
        "local_directory": os.fspath(destination.resolve()),
        "updated_at": now.isoformat(timespec="seconds"),
        "updated_epoch": now.timestamp(),
        "sync_iteration": iteration,
        "changed_paths_last_sync": changed_paths,
        "downloaded_bytes": directory_size(destination),
        "downloaded_archives": archive_count,
        "task_count": task_count,
        "recorded_tasks": len(records),
        "completed_tasks": completed,
        "remaining_tasks": max(0, task_count - completed),
        "percent_complete": percentage(completed, task_count),
        "solved_tasks": solved,
        "percent_solved": percentage(solved, task_count),
        "total_wall_seconds": round(sum(wall_times), 9),
        "total_cpu_seconds": round(sum(cpu_times), 9),
        "longest_wall_seconds": max(wall_times, default=0.0),
        "largest_memory_kib": max(memory_values, default=0.0),
        "execution_status_counts": dict(sorted(execution_counts.items())),
        "szs_status_counts": dict(sorted(szs_counts.items())),
        "progress_state_counts": progress_counts(destination),
        "all_tasks_complete": bool(task_count and completed >= task_count),
        "solved_szs_statuses": sorted(SOLVED_SZS_STATUSES),
        "warnings": warnings,
    }


def write_summary(destination: Path, summary: dict[str, Any]) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / SUMMARY_NAME
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{SUMMARY_NAME}.", suffix=".tmp", dir=destination
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            json.dump(summary, output, indent=2, sort_keys=True)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary_name, target)
    except Exception:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise
    return target


def consolidate_solver_streams(destination: Path, records: dict[int, dict[str, Any]]) -> None:
    """Atomically publish separate stdout/stderr archives from saved solver-problem pair archives."""
    sources = []
    for task_id, record in sorted(records.items()):
        name = str(record.get('archive', ''))
        if not re.fullmatch(r'[A-Za-z0-9._-]+\.tar\.gz', name):
            continue
        path = destination / 'results' / name
        if path.is_file():
            stat = path.stat()
            sources.append((task_id, path, stat.st_size, stat.st_mtime_ns))
    fingerprint = hashlib.sha256(('postprocessing-v1' + repr([(task_id, path.name, size, mtime)
                                       for task_id, path, size, mtime in sources])).encode()).hexdigest()
    marker = destination / 'solver-streams.json'
    try:
        metadata = json.loads((destination / 'metadata.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        metadata = {}
    names = export_names({**metadata, 'job_name': metadata.get('job_name') or destination.name})
    outputs = tuple(destination / name for name in names[1:])
    try:
        definitions = {int(item['task_id']): item for item in
                       (json.loads(line) for line in (destination / 'manifest.jsonl').read_text(encoding='utf-8').splitlines())}
    except (OSError, ValueError, KeyError):
        definitions = {}
    if all(path.is_file() for path in outputs) and marker.is_file():
        try:
            if json.loads(marker.read_text(encoding='utf-8')).get('fingerprint') == fingerprint:
                return
        except (OSError, ValueError):
            pass
    temporary = []
    try:
        for target in outputs:
            fd, name = tempfile.mkstemp(prefix=f'.{target.name}.', suffix='.tmp', dir=destination)
            os.close(fd)
            temporary.append(Path(name))
        with tarfile.open(temporary[0], 'w:gz') as stdout_tar, tarfile.open(temporary[1], 'w:gz') as stderr_tar, \
             tarfile.open(temporary[2], 'w:gz') as postprocess_tar:
            for archive, target in ((stdout_tar, outputs[0]), (stderr_tar, outputs[1]), (postprocess_tar, outputs[2])):
                directory_info = tarfile.TarInfo(target.name.removesuffix('.tgz') + '/')
                directory_info.type = tarfile.DIRTYPE
                directory_info.mode = 0o700
                archive.addfile(directory_info)
            for index, (task_id, source, _, _) in enumerate(sources, 1):
                with tarfile.open(source, 'r:gz') as call_tar:
                    for member in call_tar:
                        if not member.isfile():
                            continue
                        stdout = TASK_LOG_RE.search(member.name)
                        stderr = TASK_ERROR_RE.search(member.name)
                        postprocess = member.name.endswith(('.postprocessor.log', '.postprocessor-stderr.log'))
                        if not stdout and not stderr and not postprocess:
                            continue
                        stream = call_tar.extractfile(member)
                        if stream is None:
                            continue
                        definition = definitions.get(task_id, {})
                        archive_root = outputs[2 if postprocess else 0 if stdout else 1].name.removesuffix('.tgz')
                        is_error = member.name.endswith('.postprocessor-stderr.log') if postprocess else not stdout
                        info = tarfile.TarInfo(f'{archive_root}/{stream_name(definition, task_id, is_error)}')
                        info.size = member.size
                        info.mode = 0o600
                        (postprocess_tar if postprocess else stdout_tar if stdout else stderr_tar).addfile(info, stream)
                if index % 1000 == 0 or index == len(sources):
                    print(f'Consolidating solver logs: {index}/{len(sources)} solver-problem pair archives', flush=True)
        for source, target in zip(temporary, outputs):
            os.replace(source, target)
        fd, marker_name = tempfile.mkstemp(prefix='.solver-streams.', suffix='.tmp', dir=destination)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump({'fingerprint': fingerprint, 'archives': len(sources)}, stream)
                stream.write('\n')
            os.replace(marker_name, marker)
        finally:
            Path(marker_name).unlink(missing_ok=True)
    finally:
        for path in temporary:
            path.unlink(missing_ok=True)


def publish_verbose_pairs(destination: Path, raw: Path) -> None:
    """Publish readable latest-result archives without rewriting the raw mirror."""
    definitions = {int(item['task_id']): item for item in
                   (json.loads(line) for line in (raw / 'manifest.jsonl').read_text().splitlines())}
    records = read_result_records(raw)
    pairs = destination / 'solver-problem-pairs'
    pairs.mkdir(exist_ok=True)
    index_path = pairs / '.archive-index.json'
    try:
        previous = json.loads(index_path.read_text())
    except (OSError, ValueError):
        previous = {}
    current = {}
    for task_id, record in sorted(records.items()):
        original = str(record.get('archive', ''))
        if not re.fullmatch(r'[A-Za-z0-9._-]+\.tar\.gz', original):
            continue
        source = raw / 'results' / original
        if not source.is_file():
            continue
        definition = definitions.get(task_id, {})
        stem = stream_name(definition, task_id, False).removesuffix('.log')
        name = stem + '.tgz'
        target = pairs / name
        stat = source.stat()
        signature = [original, stat.st_size, stat.st_mtime_ns]
        current[name] = signature
        if previous.get(name) == signature and target.is_file():
            continue
        fd, temporary = tempfile.mkstemp(prefix='.pair-', suffix='.tmp', dir=pairs)
        os.close(fd)
        try:
            with tarfile.open(source, 'r:gz') as archive, tarfile.open(temporary, 'w:gz') as output:
                folder = tarfile.TarInfo(stem + '/')
                folder.type, folder.mode = tarfile.DIRTYPE, 0o700
                output.addfile(folder)
                for member in archive:
                    if not member.isfile():
                        continue  # Original archive, including links, remains in diagnostics.
                    relative = PurePosixPath(member.name)
                    if relative.is_absolute() or '..' in relative.parts:
                        raise SyncError(f'Unsafe archive member: {member.name}')
                    basename = relative.name
                    if basename.endswith('.solver.log'):
                        relative = PurePosixPath(stem + '.log')
                    elif basename.endswith('.solver-stderr.log'):
                        relative = PurePosixPath(stem + '.stderr.log')
                    elif basename.startswith('task_') and '.' in basename:
                        relative = PurePosixPath(stem + '.' + basename.split('.', 1)[1])
                    info = tarfile.TarInfo(f'{stem}/{relative}')
                    info.size, info.mode = member.size, 0o600
                    content = archive.extractfile(member)
                    if content is not None:
                        output.addfile(info, content)
            os.replace(temporary, target)
        finally:
            Path(temporary).unlink(missing_ok=True)
    # Remove only previously generated files, never unrelated user files.
    for name in previous.keys() - current.keys():
        if Path(name).name == name and name.endswith('.tgz'):
            (pairs / name).unlink(missing_ok=True)
    temporary_index = index_path.with_suffix('.tmp')
    temporary_index.write_text(json.dumps(current))
    temporary_index.replace(index_path)
    (destination / 'CONTENTS.txt').write_text(
        'Complete Slurmy download\n\n'
        'solver-problem-pairs/: latest downloaded result for each solver-problem pair,\n'
        'named solver___original-problem-filename___pair-id.tgz. Each extracts into\n'
        'a matching directory and includes solver stdout/stderr and diagnostic files.\n'
        'diagnostics/: unchanged cluster files, original archives (including retries),\n'
        'SLURM logs, batch plans, manifests and result indexes. Archive references in\n'
        'these indexes are relative to diagnostics/results/.\n'
        '*_solver-stdout.tgz and *_solver-stderr.tgz: consolidated solver streams.\n'
        '*_postprocessing.tgz: original postprocessor stdout and stderr.\n'
        'sync-metadata.json: download completeness, statistics and warnings.\n'
        'Unfinished solver-problem pairs may have no archive yet.\n')


def sync_loop(args: argparse.Namespace, resolved_job_id=None) -> int:
    job_id = resolved_job_id or resolve_job_id(args.host, args.job_id, args.ssh_timeout)
    destination = (
        Path(args.output).expanduser()
        if args.output
        else Path.cwd() / "job-results" / "debug" / job_id
    )
    if destination.exists() and not destination.is_dir():
        raise SyncError(f"output path is not a directory: {destination}")

    print(f"Slurmy job: {job_id}")
    print(f"Local directory: {destination.resolve()}")
    destination.mkdir(parents=True, exist_ok=True)
    raw = destination / 'diagnostics'
    raw.mkdir(exist_ok=True)
    # Upgrade an existing verbose download without discarding its raw data.
    for name in ('metadata.json', 'allocations.csv', 'manifest.jsonl', 'submission.csv',
                 'submission.tsv', 'batches', 'chunks', 'progress', 'logs', 'results'):
        old = destination / name
        if old.exists() and not (raw / name).exists():
            old.rename(raw / name)
    cache = ArchiveStatusCache()
    iteration = 0
    while True:
        iteration += 1
        changed_paths = rsync_job(args.host, job_id, raw, args.ssh_timeout, mirror=True)
        summary = build_summary(
            host=args.host,
            job_id=job_id,
            destination=raw,
            changed_paths=changed_paths,
            iteration=iteration,
            cache=cache,
        )
        if not args.follow or summary['all_tasks_complete']:
            consolidate_solver_streams(raw, read_result_records(raw))
            names = export_names({**load_job_metadata(raw), 'job_name': load_job_metadata(raw).get('job_name') or job_id})
            for name in names[1:]:
                shutil.copy2(raw / name, destination / name)
            publish_verbose_pairs(destination, raw)
            summary['downloaded_bytes'] = directory_size(destination)
        summary['local_directory'] = os.fspath(destination.resolve())
        summary_path = write_summary(destination, summary)
        print(
            f"[{summary['updated_at']}] "
            f"{summary['completed_tasks']}/{summary['task_count']} complete "
            f"({summary['percent_complete']:.2f}%), "
            f"{summary['solved_tasks']} solved "
            f"({summary['percent_solved']:.2f}%), "
            f"{changed_paths} paths updated"
        )
        if not args.follow or summary["all_tasks_complete"]:
            print(f"Metadata: {summary_path.resolve()}")
            return 0
        time.sleep(args.interval)


def compact_sync_loop(args: argparse.Namespace, resolved_job_id=None) -> int:
    """Download only the cluster-built CSV and three stream archives."""
    job_id = resolved_job_id or resolve_job_id(args.host, args.job_id, args.ssh_timeout)
    destination = Path(args.output).expanduser() if args.output else Path.cwd() / 'job-results' / job_id
    if destination.is_symlink() or (destination.exists() and not destination.is_dir()):
        raise SyncError(f'output path is not a normal directory: {destination}')
    exporter = Path(__file__).with_name('remote_export.py')
    if shutil.which('ssh') is None:
        raise SyncError('SSH is required to download results. Install OpenSSH and retry.')
    if shutil.which('rsync') is None and shutil.which('scp') is None:
        raise SyncError('Downloads require rsync or scp. Install OpenSSH (which includes scp) and retry.')
    # Keep ownership outside the four-file export, keyed by its absolute path.
    identity_path = destination.parent / ('.slurmy-export-identity-' + hashlib.sha256(
        os.fsencode(destination.resolve())).hexdigest() + '.json')
    try:
        identity = json.loads(identity_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        identity = {}
    if not isinstance(identity, dict):
        identity = {}
    if identity and (identity.get('host'), identity.get('job_id')) != (args.host, job_id):
        raise SyncError('This output directory belongs to a different host or job.')
    while True:
        print(f'Preparing four-file export for {job_id} on {args.host}…', flush=True)
        expected = None
        command = ['ssh', *connection_options(), '-T', '-o', 'BatchMode=yes', '-o',
                   f'ConnectTimeout={max(1, int(args.ssh_timeout))}', '-o',
                   'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
                   '--', args.host, 'python3', '-u', '-', job_id]
        if getattr(args, 'combined_solver_output', False):
            command.append('--combined')
        try:
            with tempfile.TemporaryFile() as script:
                script.write(szs.remote_program(exporter.read_text()))
                script.seek(0)
                process = subprocess.Popen(command, stdin=script, stdout=subprocess.PIPE,
                                           stderr=subprocess.STDOUT, text=True)
                assert process.stdout is not None
                for line in process.stdout:
                    print(line, end='', flush=True)
                    if line.startswith('EXPORT_FILES|'):
                        candidate = line.strip().split('|')[1:]
                        if (len(candidate) in (3, 4) and
                                all(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', name) for name in candidate) and
                                candidate[0].endswith('.csv') and all(name.endswith('.tgz') for name in candidate[1:])):
                            expected = tuple(candidate)
                code = process.wait()
        except OSError as exc:
            raise SyncError(f'Could not prepare remote export over SSH: {exc}') from exc
        if code:
            raise SyncError(f'Remote export failed (SSH exit {code}); existing local files were kept.')
        if expected is None:
            raise SyncError('Remote export did not report its output filenames.')
        published = list(expected)
        if getattr(args, 'timestamp_csv', False):
            stamp = datetime.now().strftime('_%Y-%m-%d_%H-%M-%S.%f')
            published[0] = expected[0].removesuffix('_results-summary.csv') + stamp + '_results-summary.csv'
        # A previous concise download uses the old three filenames. Keep it
        # until the replacement download succeeds, rather than treating it as
        # a verbose result directory that must be moved out of the way.
        job_name = expected[0].removesuffix('_results-summary.csv')
        old_names = {f'{job_name}.csv', f'{job_name}_logs.tgz', f'{job_name}_errors.tgz'}
        previous_names = identity.get('files', [])
        if (isinstance(previous_names, list) and len(previous_names) in (3, 4) and
                all(isinstance(name, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', name)
                    for name in previous_names)):
            old_names.update(previous_names)
        old_names.difference_update(expected)
        old_files = ([item for item in destination.iterdir() if item.name in old_names and item.is_file()]
                     if destination.is_dir() else [])
        allowed_names = set(expected) | {item.name for item in old_files}
        if destination.is_dir() and any(item.name not in allowed_names for item in destination.iterdir()):
            if args.output:
                raise SyncError('This output directory contains verbose files; choose an empty directory for the four-file download.')
            legacy = Path.cwd() / 'job-results' / 'verbose' / job_id
            if legacy.exists():
                raise SyncError(f'Both concise and verbose result directories exist; move the old files from {destination} manually before syncing.')
            legacy.parent.mkdir(parents=True, exist_ok=True)
            destination.rename(legacy)
            print(f'Moved older detailed results to {legacy}; no files were deleted.', flush=True)
        destination.mkdir(parents=True, exist_ok=True)
        remote = f'{args.host}:slurmy/jobs/{job_id}/exports/'
        if getattr(args, 'combined_solver_output', False):
            remote += 'starexec/'
        # Stage all files first: failed transfers must keep the previous export.
        with tempfile.TemporaryDirectory(prefix='.slurmy-download-', dir=destination.parent) as temporary:
            stage = Path(temporary)
            if shutil.which('rsync'):
                transfer = ['rsync', '--archive', '--compress', '--delay-updates',
                            '--copy-dest=' + str(destination.resolve()),
                            '--partial-dir=.rsync-partial', '--timeout=120', '--rsh',
                            shlex.join(['ssh', *connection_options(), '-o', 'BatchMode=yes', '-o', f'ConnectTimeout={max(1, int(args.ssh_timeout))}']),
                            '--', *(remote + name for name in sorted(expected)), str(stage) + '/']
            else:
                print('Downloading with SCP (rsync is optional for standard downloads).', flush=True)
                transfer = ['scp', *connection_options(), '-o', 'BatchMode=yes', '-o',
                            f'ConnectTimeout={max(1, int(args.ssh_timeout))}', '--',
                            *(remote + name for name in sorted(expected)), str(stage) + '/']
            try:
                result = subprocess.run(transfer, capture_output=True, text=True, timeout=3600, check=False)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise SyncError(f'Could not transfer the export files: {exc}') from exc
            if result.returncode:
                raise SyncError(result.stderr.strip() or f'{transfer[0]} exited with status {result.returncode}')
            if not all((stage / name).is_file() and not (stage / name).is_symlink() for name in expected):
                raise SyncError('The cluster export was incomplete; previous downloads were kept.')
            for name, local_name in zip(expected, published):
                os.replace(stage / name, destination / local_name)
        with (destination / published[0]).open(newline='', encoding='utf-8') as source:
            completed = total = 0
            for row in csv.DictReader(source):
                total += 1
                completed += row.get('complete', '').lower() == 'true'
        identity = {'host': args.host, 'job_id': job_id, 'files': published}
        fd, identity_temporary = tempfile.mkstemp(prefix='.export-identity-', dir=destination.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump(identity, stream)
            os.replace(identity_temporary, identity_path)
        finally:
            Path(identity_temporary).unlink(missing_ok=True)
        for path in old_files:
            path.unlink(missing_ok=True)
        print(f'Downloaded {completed}/{total} solver-problem pairs ({percentage(completed, total):.1f}%) to {destination}', flush=True)
        if not args.follow or (total and completed == total):
            return 0
        time.sleep(max(15, args.interval))


def starexec_sync_loop(args):
    from starexec_export import export
    job_id = resolve_job_id(args.host, args.job_id, args.ssh_timeout)
    destination = Path(args.output).expanduser() if args.output else Path.cwd() / 'job-results' / 'starexec' / job_id
    if destination.is_symlink() or (destination.exists() and not destination.is_dir()):
        raise SyncError(f'output path is not a normal directory: {destination}')
    while True:
        with tempfile.TemporaryDirectory(prefix='slurmy-starexec-') as folder:
            compact = Path(folder) / 'compact'
            download = argparse.Namespace(**{**vars(args), 'job_id': job_id, 'output': str(compact), 'follow': False,
                                             'combined_solver_output': True})
            compact_sync_loop(download, resolved_job_id=job_id)
            print('Converting summary and solver output to StarExec-compatible ZIPs…', flush=True)
            names, completed, total = export(compact, destination, job_id, csv_suffix=(datetime.now().strftime('_%Y-%m-%d_%H-%M-%S.%f') if getattr(args, 'timestamp_csv', False) else ''))
        print(f'Downloaded StarExec-compatible results: {completed}/{total} complete to {destination}', flush=True)
        for name in names:
            print(destination / name, flush=True)
        if not args.follow or (total and completed == total):
            return 0
        time.sleep(max(15, args.interval))


def keep_previous_download(destination: Path) -> Path | None:
    """Each download gets the plain folder name; an earlier download in that folder is kept
    by renaming it to NAME_DATE, DATE being when that folder was created."""
    if not destination.is_dir() or destination.is_symlink() or not any(destination.iterdir()):
        return None
    status = destination.stat()
    created = getattr(status, 'st_birthtime', None) or status.st_mtime
    stem = destination.name + '_' + datetime.fromtimestamp(created).strftime('%Y-%m-%d_%H-%M-%S')
    kept, number = destination.with_name(stem), 0
    while kept.exists() or kept.is_symlink():
        number += 1
        kept = destination.with_name(f'{stem}_{number}')
    destination.rename(kept)
    print(f'Kept the previous download as {kept}', flush=True)
    return kept


def cached_sync_loop(args):
    """Reuse transferred files for every download; incremental exports are deltas."""
    import fcntl
    from download_records import record
    from remote_export import export, records, ARCHIVE
    from starexec_export import export as export_starexec
    debug = getattr(args, 'debug', False) or getattr(args, 'verbose', False)
    if debug and args.incremental:
        raise SyncError('Debug downloads cannot be combined with --incremental.')
    if args.incremental and args.follow:
        raise SyncError('--incremental cannot be combined with --follow.')
    if args.host!='local' and shutil.which('rsync') is None:
        if args.incremental or debug:
            raise SyncError('Debug and incremental downloads require rsync. Install rsync and retry.')
        # Keep standard downloads usable on machines with only OpenSSH.
        fallback = argparse.Namespace(**{**vars(args), 'timestamp_csv': False})
        if args.output:
            keep_previous_download(Path(args.output).expanduser().absolute())
        return starexec_sync_loop(fallback) if args.starexec else compact_sync_loop(fallback)
    job_id = resolve_job_id(args.host, args.job_id, args.ssh_timeout)
    # The download folder's top level holds the job's local cache: choosing another
    # top level starts a new cache, so its first download is a full one.
    root = Path(args.root).expanduser().absolute() if getattr(args, 'root', None) else Path.cwd()/'job-results'
    root.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256((args.host+'\0'+job_id).encode()).hexdigest()
    cache = root/'.download-cache'/key
    if cache.is_symlink() or cache.parent.is_symlink():
        raise SyncError('Download cache must not be a symlink.')
    cache.mkdir(parents=True, exist_ok=True)
    record(root, cache, args.host, job_id)
    mode = 'debug' if debug else 'starexec' if args.starexec else 'default'
    destination = Path(args.output).expanduser().absolute() if args.output else root/(mode if mode!='default' else '')/job_id
    if destination.is_symlink() or destination == cache or destination.is_relative_to(cache) or cache.is_relative_to(destination):
        raise SyncError('Choose a download directory outside the download cache.')
    identity_path = destination.parent/('.slurmy-export-identity-'+hashlib.sha256(os.fsencode(destination.resolve())).hexdigest()+'.json')
    try:
        identity = json.loads(identity_path.read_text())
    except (OSError, ValueError):
        identity = {}
    if not isinstance(identity,dict):
        raise SyncError('Invalid download identity metadata.')
    if destination.exists() and (not destination.is_dir() or any(path.is_symlink() for path in destination.rglob('*'))):
        raise SyncError('Download destination must be a normal directory without symlinks.')
    if identity and (identity.get('host'),identity.get('job_id')) != (args.host,job_id):
        # Another job with the same name already downloads here: use a name with this job's ID.
        taken, destination = destination, destination.with_name(destination.name+'_'+re.sub(r'[^A-Za-z0-9._-]','_',job_id))
        print(f'{taken} belongs to another job of the same name; using {destination}',flush=True)
        identity_path = destination.parent/('.slurmy-export-identity-'+hashlib.sha256(os.fsencode(destination.resolve())).hexdigest()+'.json')
        try:
            identity = json.loads(identity_path.read_text())
        except (OSError, ValueError):
            identity = {}
        if not isinstance(identity,dict) or (identity and (identity.get('host'),identity.get('job_id')) != (args.host,job_id)):
            raise SyncError('This output directory belongs to a different host or job.')
    def keep_earlier():
        """The latest download keeps the plain name; the earlier one becomes NAME_DATE."""
        nonlocal identity
        kept = keep_previous_download(destination)
        if kept is not None:
            # The kept folder keeps its identity, so deleting the job with its downloads finds it.
            if identity:
                kept_identity = kept.parent/('.slurmy-export-identity-'+hashlib.sha256(os.fsencode(kept.resolve())).hexdigest()+'.json')
                kept_identity.write_text(json.dumps(identity))
                identity_path.unlink(missing_ok=True)
            identity = {}
            record(root, kept, args.host, job_id)
    first = True
    while True:
        with (cache/'.lock').open('a+') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            debug_directory = cache/'debug'
            raw = debug_directory/'diagnostics'
            # Reuse caches created before verbose was renamed to debug.
            legacy = cache/'verbose'
            if legacy.is_dir() and not debug_directory.exists():
                legacy.rename(debug_directory)
            raw.mkdir(parents=True,exist_ok=True)
            print('Updating local cache; unchanged result files will not be downloaded again…',flush=True)
            if debug:
                sync_loop(argparse.Namespace(**{**vars(args),'output':str(debug_directory),'job_id':job_id,'follow':False}), resolved_job_id=job_id)
                source = debug_directory
                names = [path.name for path in source.iterdir()]
                current = {}
            else:
                changed = rsync_job(args.host,job_id,raw,args.ssh_timeout,mirror=True,results_only=True)
                print(f'{changed} paths updated in the local cache',flush=True)
                current = {}
                for task_id, result in records(raw).items():
                    archive = str(result.get('archive') or '')
                    if str(result.get('complete','')).lower() != 'true' or not ARCHIVE.fullmatch(archive):
                        continue
                    path = raw/'results'/archive
                    if not path.is_file():
                        continue
                    stat = path.stat()
                    current[str(task_id)] = hashlib.sha256((json.dumps(result,sort_keys=True)+repr((stat.st_size,stat.st_mtime_ns))).encode()).hexdigest()
                ledger = cache/(mode+'-delivered.json')
                try:
                    delivered = json.loads(ledger.read_text())
                except FileNotFoundError:
                    delivered = {}
                if not isinstance(delivered,dict):
                    raise SyncError('Invalid incremental download history; existing history was kept.')
                selected = {int(key) for key,value in current.items() if delivered.get(key)!=value} if args.incremental else None
                export(raw,combined=args.starexec,task_ids=selected)
                source = raw/'exports'/('starexec' if args.starexec else '')
                if selected is not None:
                    source = source/'incremental'
                names = list(export_names(load_job_metadata(raw)))
                if args.starexec:
                    # StarExec's own names: JobNNNN_info.zip holds JobNNNN/JobNNNN_info.csv, and
                    # JobNNNN_output.zip holds JobNNNN_output/. Each download replaces the last.
                    converted = cache/'starexec'
                    names, _, _ = export_starexec(source,converted,job_id)
                    source = converted
            # Nothing new since the previous download into this folder: it stays as it is, with
            # its plain name (a full download repeats only an earlier full download).
            unchanged = not debug and not args.follow and (
                (args.incremental and not selected) or
                (not args.incremental and identity.get('complete') is True and current == delivered and destination.is_dir()))
            if unchanged:
                print(f'No new results since the previous download; {destination} is unchanged.',flush=True)
                return 0
            if first:
                keep_earlier()
                first = False
            destination.mkdir(parents=True,exist_ok=True)
            published = []
            with tempfile.TemporaryDirectory(prefix='.download-',dir=destination.parent) as folder:
                stage = Path(folder)
                for name in names:
                    # Fixed names, without the download time: each download replaces the last.
                    published_name = name
                    original,target = source/name,stage/published_name
                    if original.is_dir():
                        shutil.copytree(original,target,ignore=lambda directory,entries: {'exports'} if Path(directory)==raw else set())
                    else:
                        shutil.copy2(original,target)
                    published.append(published_name)
                for name in published:
                    if (stage/name).is_dir():
                        shutil.copytree(stage/name,destination/name,dirs_exist_ok=True)
                    else:
                        os.replace(stage/name,destination/name)
            for name in identity.get('files',[]):
                if isinstance(name,str) and Path(name).name==name and name not in published and (destination/name).is_file():
                    (destination/name).unlink()
            identity_path.write_text(json.dumps(dict(host=args.host,job_id=job_id,files=published,complete=not args.incremental and not debug)))
            record(root,destination,args.host,job_id)
            if not debug:
                # Full snapshots also establish a baseline for later deltas. Advance
                # only after conversion, publication and recording all succeed.
                fd, temporary = tempfile.mkstemp(prefix='.delivered-',dir=cache)
                try:
                    with os.fdopen(fd,'w') as stream:
                        json.dump(current,stream)
                    os.replace(temporary,ledger)
                finally:
                    Path(temporary).unlink(missing_ok=True)
            print(f'{"Incremental results" if args.incremental else "Complete snapshot"} saved to {destination}',flush=True)
            total = int(load_job_metadata(raw).get('task_count',0))
            if not args.follow or (total and (len(current)>=total if not debug else sum(str(row.get('complete','')).lower()=='true' for row in records(raw).values())>=total)):
                return 0
        time.sleep(max(15,args.interval))


# Retained as an internal entry point for older callers.
incremental_sync_loop = cached_sync_loop


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="slurmy-sync.py",
        description=(
            "Incrementally download a Slurmy job's results and write live summary metadata."
        ),
    )
    parser.add_argument("--version", action="version", version=f"Slurmy download {VERSION}")
    parser.add_argument(
        "job_id",
        nargs="?",
        metavar="SLURMY_ID",
        help="Slurmy job ID; the latest remote job is used when omitted",
    )
    parser.add_argument(
        "--host",
        default=DEFAULT_HOST,
        help="SSH host alias (default: $SLURMY_HOST, or ssh_host in the Slurmy site file)",
    )
    parser.add_argument(
        "--output",
        metavar="DIRECTORY",
        help="local job directory (default: ./job-results/<Slurmy-ID>)",
    )
    parser.add_argument(
        "--root",
        metavar="DIRECTORY",
        help="top-level download folder, which also holds the local download cache (default: ./job-results)",
    )
    parser.add_argument(
        "--follow",
        action="store_true",
        help="keep downloading until every planned task has a complete result",
    )
    parser.add_argument('--incremental', action='store_true', help='export only newly completed results; incompatible with --debug')
    formats = parser.add_mutually_exclusive_group()
    formats.add_argument('--debug', action='store_true',
                        help='download all raw per-solver-problem pair archives, SLURM logs, plans, and metadata')
    formats.add_argument('--verbose', dest='debug', action='store_true', help=argparse.SUPPRESS)
    formats.add_argument('--starexec', action='store_true',
                         help='download StarExec-compatible info and output ZIPs')
    parser.add_argument(
        "--interval",
        type=float,
        default=DEFAULT_INTERVAL,
        metavar="SECONDS",
        help=f"seconds between --follow syncs (default: {DEFAULT_INTERVAL:g})",
    )
    parser.add_argument(
        "--ssh-timeout",
        type=float,
        default=10.0,
        metavar="SECONDS",
        help="SSH connection timeout (default: 10)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    args.host=args.host or 'local'
    if args.interval < 1:
        raise SystemExit("--interval must be at least 1 second")
    if args.ssh_timeout <= 0:
        raise SystemExit("--ssh-timeout must be greater than zero")
    try:
        return cached_sync_loop(args)
    except KeyboardInterrupt:
        print("\nSlurmy download stopped; already downloaded files were kept.", file=sys.stderr)
        return 130
    except (OSError, ValueError, tarfile.TarError, SyncError) as exc:
        print(f"Slurmy download: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
