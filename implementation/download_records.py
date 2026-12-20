"""Identify local result snapshots without guessing from human-readable names."""
import hashlib
import json
import os
from pathlib import Path


def snapshots(root, host, job_id):
    """Return only matching, real directories within the local results root."""
    root = Path(root).resolve()
    # Downloads made before the record moved into each folder were listed in TOP/.downloads.
    registry = root / '.downloads'
    found = []
    if registry.is_symlink():
        return found
    for entry in registry.glob('*.json'):
        try:
            if entry.is_symlink():
                continue
            data = json.loads(entry.read_text())
            if not isinstance(data, dict) or (data.get('host'), data.get('job_id')) != (host, job_id):
                continue
            path = Path(data['destination'])
            if path.is_absolute() and path.is_relative_to(root) and path != root and path.is_dir() and path.resolve() == path:
                found.append(path)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    # Each download folder holds its own hidden record (.JOB_downloaded-pairs.json); older
    # downloads kept it beside the folder. Never guess ownership from a display-name prefix.
    parents=[root]+[path for path in root.iterdir() if path.is_dir() and not path.name.startswith('.')] if root.is_dir() and not root.is_symlink() else []
    for parent in parents:
        if parent.is_symlink() or not parent.is_dir():
            continue
        for path in parent.iterdir():
            if path.name.startswith('.') or not path.is_dir() or path.is_symlink() or path.resolve()!=path:
                continue
            identity=parent/('.slurmy-export-identity-'+hashlib.sha256(os.fsencode(path)).hexdigest()+'.json')
            ledgers=sorted(path.glob('.*_downloaded-pairs.json'))
            for metadata, key in (*((ledger,'job_id') for ledger in ledgers),(identity,'job_id'),(path/'sync-metadata.json','slurmy_job_id')):
                try:
                    if metadata.is_symlink():
                        continue
                    data=json.loads(metadata.read_text())
                    if isinstance(data,dict) and (data.get('host'),data.get(key))==(host,job_id):
                        found.append(path)
                        break
                except (OSError,ValueError):
                    continue
    return sorted(set(found))
