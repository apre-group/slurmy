"""Move the files of uncompressed problem and axiom archives from the hidden folder of Slurmy 1.1.0 and earlier,
workflows/my-workflows/.problem-archives/CODE, to workflows/uncompressed-problems/ARCHIVE_NAME-CODE."""
from __future__ import annotations

import glob
import io
import os
from pathlib import Path
import re
import shutil
import sys
import tarfile

import slurmy_archives
from . import workflows

LEGACY = workflows.REPO / 'workflows/my-workflows/.problem-archives'
_LEGACY_PATH = re.compile(rb'workflows/my-workflows/\.problem-archives/([0-9a-f]{20})(?![0-9a-f])')
_TEXT = {'.json', '.jsonl', '.csv', '.txt', '.mk', '.sh'}


def _workflow_folders():
    for root in (workflows.USER_RUNS, workflows.DELETED):
        if root.is_dir():
            yield from (path for path in sorted(root.iterdir()) if path.is_dir() and not path.is_symlink()
                        and (path / 'Makefile').is_file())


def _new_names(codes, folders):
    """The new folder name for each of the CODES; the archives' names come from the workflows' sources."""
    names = {}
    for folder in folders:
        try:
            data = workflows.decisions(folder, check_paths=False)
        except Exception:  # noqa: BLE001 -- an unreadable workflow only costs its archives' names
            continue
        for source in [*(data.get('globs') or []), *(data.get('axiom_globs') or [])]:
            if not isinstance(source, str) or source.startswith(('cluster:', 'tptp:')):
                continue
            for path in map(Path, glob.glob(os.path.expanduser(source), recursive=False)):
                if not slurmy_archives.is_archive(path):
                    continue
                for suffixes, label in ((slurmy_archives.PROBLEM_SUFFIXES, 'Problem'), (slurmy_archives.AXIOM_SUFFIXES, 'Axiom')):
                    code = slurmy_archives.uncompressed_code(path, suffixes, label)
                    if code[:20] in codes:
                        names[code[:20]] = slurmy_archives.uncompressed_name(path, code)
    return {code: names.get(code, 'earlier-' + code[:8]) for code in codes}


def _replace(path, body):
    """Write BODY to PATH, keeping its times: the contents mean the same, so nothing has to be made again."""
    before = path.stat()
    temporary = path.with_name('.' + path.name + '.slurmy-new')
    temporary.write_bytes(body)
    shutil.copymode(path, temporary)
    os.utime(temporary, ns=(before.st_atime_ns, before.st_mtime_ns))
    temporary.replace(path)


def _update_workflow(folder, rewrite):
    files = [path for path in folder.iterdir() if path.name == 'Makefile' or path.suffix in _TEXT]
    assets = folder / 'submit.sh.files'
    if assets.is_dir() and not assets.is_symlink():
        for root, folders, names in os.walk(assets, followlinks=False):
            folders[:] = [name for name in folders if not (Path(root) / name).is_symlink()]
            files.extend(Path(root) / name for name in names if Path(name).suffix in _TEXT)
    for path in files:
        if path.is_symlink() or not path.is_file():
            continue
        body = path.read_bytes()
        changed = rewrite(body)
        if changed != body:
            _replace(path, changed)
    # The bundles hold the prepared commands of the same pairs.
    for path in sorted((assets / 'call-bundles').glob('*.tar.gz')) if assets.is_dir() else []:
        output, different = io.BytesIO(), False
        with tarfile.open(path, 'r:gz') as source, tarfile.open(fileobj=output, mode='w:gz', compresslevel=1) as target:
            for member in source:
                if not member.isfile():
                    target.addfile(member)
                    continue
                body = source.extractfile(member).read()
                changed = rewrite(body)
                different |= changed != body
                member.size = len(changed)
                target.addfile(member, io.BytesIO(changed))
        if different:
            _replace(path, output.getvalue())


def migrate():
    """Move the folders and update the workflows, also the archived ones. The workflows are updated first, with names
    that do not change, so that an interrupted move is completed at the next start."""
    if not LEGACY.is_dir():
        return
    try:
        moving = {path.name: path for path in LEGACY.iterdir() if path.is_dir() and re.fullmatch(r'[0-9a-f]{20}', path.name)}
        folders = list(_workflow_folders())
        names = _new_names(set(moving), folders)
        rewrite = lambda body: _LEGACY_PATH.sub(
            lambda match: b'workflows/uncompressed-problems/' + names[match[1].decode()].encode() if match[1].decode() in names else match[0], body)
        for folder in folders:
            _update_workflow(folder, rewrite)
        slurmy_archives.UNCOMPRESSED.mkdir(parents=True, exist_ok=True)
        for code, path in moving.items():
            target = slurmy_archives.UNCOMPRESSED / names[code]
            if not target.exists():
                path.rename(target)
        for path in LEGACY.iterdir():  # Left by an interrupted extraction, or a second copy.
            if path.is_dir() and (path.name.startswith('.extract-') or path.name in moving):
                shutil.rmtree(path)
        (LEGACY / '.DS_Store').unlink(missing_ok=True)
        if not any(LEGACY.iterdir()):
            LEGACY.rmdir()
        print(f'Moved {len(moving)} uncompressed archives to {slurmy_archives.UNCOMPRESSED}', flush=True)
    except (OSError, ValueError, tarfile.TarError) as error:
        print(f'Could not move the uncompressed archives from {LEGACY}: {error}', file=sys.stderr, flush=True)
