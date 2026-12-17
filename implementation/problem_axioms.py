"""Give staged problems an adjacent Axioms directory for StarExec wrappers.

Only job-owned mirrored directories are changed. Original inputs, existing
neighbors and cluster-local problem directories are never modified.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys


def prepare(job: Path, default_root=None):
    job=job.resolve()
    metadata=json.loads((job/'metadata.json').read_text())
    custom=job/'rootfs/.slurmy-tptp/Axioms'
    default=default_root or metadata.get('default_axiom_root') or metadata.get('shared_axiom_root') or ''
    axioms=custom if custom.is_dir() else Path(default)/'Axioms' if default else None
    if axioms is None or not axioms.is_dir():return 0
    mirror=(job/'rootfs').resolve()
    if not mirror.is_relative_to(job):raise ValueError('Job input mirror is outside its job directory.')
    parents=set();created=0
    with (job/'manifest.jsonl').open() as stream:
        for line in stream:
            task=json.loads(line)
            if task.get('remote_problem'):continue
            original=Path(task['problem'])
            if not original.is_absolute() or '..' in original.parts:
                raise ValueError('Invalid staged problem path.')
            parent=mirror/str(original.parent).lstrip('/')
            if parent in parents:continue
            parents.add(parent)
            if not parent.is_dir() or not parent.resolve().is_relative_to(mirror):continue
            target=parent/'Axioms'
            # Never replace an input directory or an existing (even broken) link.
            if target.exists() or target.is_symlink():continue
            try:target.symlink_to(axioms.resolve(),target_is_directory=True)
            except FileExistsError:continue  # Another preparation already linked it.
            created+=1
    if created:print(f'Prepared adjacent Axioms links for {created} staged problem directories',flush=True)
    return created


if __name__=='__main__':
    try:prepare(Path(sys.argv[1]))
    except (OSError,ValueError,KeyError) as error:
        print(f'Could not prepare adjacent problem axioms: {error}',file=sys.stderr)
        raise SystemExit(1)
