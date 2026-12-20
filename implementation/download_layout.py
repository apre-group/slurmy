"""Where a job's downloads go, the same for the web app and web-app/download.py.

Downloads go to TOP/TYPE/JOB. TOP is the job's top-level download folder (job-results
unless another one was chosen), TYPE is standard, debug, starexec or web-pages, and
JOB is the job's name: the latest download has no date, and an earlier
download is renamed JOB_DATE (when it was downloaded) once a later one brings new results.
Each download folder holds a small hidden record of the pairs it delivered
(.JOB_downloaded-pairs.json), from which "only new results" works.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import time

from remote_export import safe_name

REPO = Path(__file__).resolve().parents[1]
DEFAULT_ROOT = REPO / 'job-results'
# The web app's record of chosen top-level folders, per job and per workflow.
ROOTS_FILE = Path(os.environ.get('SLURMY_STATE_DIR') or REPO / 'web-app' / '.state') / 'download-roots.json'
TYPES = {'default': 'standard', 'debug': 'debug', 'starexec': 'starexec', 'web-pages': 'web-pages'}


def folder_name(name: str, dispatched_epoch: float = 0) -> str:
    """The latest download's folder: the job's name, without a date. (An earlier download
    is renamed NAME_DATE when a later one brings new results; see slurmy-sync.py.)"""
    return safe_name(name or 'job')


def destination(root: Path, kind: str, folder: str) -> Path:
    return Path(root) / TYPES[kind] / folder


def read_roots(path: Path | None = None) -> dict:
    try:
        value = json.loads(Path(path or ROOTS_FILE).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def job_key(host: str, job_id: str) -> str:
    return 'job:' + host + '\0' + job_id


def workflow_key(workflow: str) -> str:
    return 'workflow:' + workflow


def chosen_root(values: dict, host: str, job_id: str, workflow: str | None = None) -> Path:
    """The job's own top-level folder, else its workflow's, else job-results."""
    chosen = values.get(job_key(host, job_id))
    if not isinstance(chosen, str) and workflow:
        chosen = values.get(workflow_key(workflow))
    return Path(chosen) if isinstance(chosen, str) and Path(chosen).is_absolute() else DEFAULT_ROOT
