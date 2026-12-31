"""Jobs made by "Prepare only": listed as PREPARED until they are started.

The prepared files stay in the workflow's folder (submit.sh and submit.sh.files), so a workflow has at most one
prepared job. prepared-jobs.json in the state folder says which preparations are jobs, for each SSH host. An entry
counts only while the workflow's files are the ones that were prepared then: preparing again replaces the job, and
saving changes to the workflow, or dispatching it, removes it.
"""
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import shutil
import threading
import time

from . import prepared_batches

START = 'prepared-'
_lock = threading.Lock()


def identifier(directory):
    return START + hashlib.sha256(str(Path(directory).resolve()).encode()).hexdigest()[:16]


def _read(state):
    try:
        value = json.loads((state / 'prepared-jobs.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _change(state, host, job_id, entry):
    with _lock:
        value = _read(state)
        entries = value.setdefault(host, {})
        if entry is None:
            entries.pop(job_id, None)
        else:
            entries[job_id] = entry
        state.mkdir(parents=True, exist_ok=True)
        temporary = state / 'prepared-jobs.tmp'
        temporary.write_text(json.dumps(value, indent=1, sort_keys=True), encoding='utf-8')
        temporary.replace(state / 'prepared-jobs.json')


def _stamp(directory):
    """Identifies a preparation, or None if there is none (any more)."""
    try:
        (directory / 'submit.sh').stat()
        return str((directory / 'submit.sh.files/metadata.json').stat().st_mtime_ns)
    except OSError:
        return None


def record(state, host, directory, name):
    """The workflow in DIRECTORY has just been prepared: it is a job, called NAME. Returns its ID."""
    stamp = _stamp(directory)
    if stamp is None:
        return None
    job_id = identifier(directory)
    _change(state, host, job_id, dict(directory=str(directory), name=name, stamp=stamp, created=round(time.time(), 3)))
    return job_id


def entry(state, host, job_id):
    value = (_read(state).get(host) or {}).get(job_id)
    if not value or value.get('started') or _stamp(Path(value['directory'])) != value['stamp']:
        return None
    return value


def ids(state, host):
    return [job_id for job_id in _read(state).get(host) or {} if entry(state, host, job_id)]


def job(state, host, job_id):
    """The prepared job as the job pages show it, or None."""
    found = entry(state, host, job_id)
    if not found:
        return None
    try:
        plan, freshness = prepared_batches.snapshot(Path(found['directory']))
    except (OSError, ValueError, KeyError):
        return None
    metadata = {**plan.metadata, 'workflow_directory': found['directory'], 'job_name': found['name']}
    batches = {task: batch for batch, ids in enumerate(metadata['planned_batch_tasks']) for task in ids}
    return replace(plan, job_id=job_id, created_epoch=found['created'], metadata=metadata, task_batches=batches,
                   submission_state='prepared', changed_since=freshness['stale'])


def started(state, host, directory, job_id):
    """The workflow's prepared files have become the job JOB_ID."""
    prepared = identifier(directory)
    value = (_read(state).get(host) or {}).get(prepared)
    if value and not value.get('started'):
        _change(state, host, prepared, {**value, 'started': job_id})


def started_as(state, host, job_id):
    return ((_read(state).get(host) or {}).get(job_id) or {}).get('started')


def rename(state, host, job_id, name):
    _change(state, host, job_id, {**entry(state, host, job_id), 'name': name})


def move(state, old, new):
    """The workflow's folder was renamed; its prepared jobs keep their names."""
    for host, entries in _read(state).items():
        if identifier(old) in entries:
            value = entries[identifier(old)]
            _change(state, host, identifier(old), None)
            _change(state, host, identifier(new), {**value, 'directory': str(new)})


def delete(state, host, job_id):
    """Remove the prepared files. The workflow stays as it is."""
    found = entry(state, host, job_id)
    if found:
        (Path(found['directory']) / 'submit.sh').unlink(missing_ok=True)
        shutil.rmtree(Path(found['directory']) / 'submit.sh.files', ignore_errors=True)
    _change(state, host, job_id, None)
