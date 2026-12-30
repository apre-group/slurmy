"""Expand local archives and cluster file sources into workflow inputs."""
from __future__ import annotations
from ssh_transport import connection_options

import glob
import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import zipfile

ARCHIVE_SUFFIXES = ('.zip', '.tar', '.tar.gz', '.tgz', '.tar.bz2', '.tbz2', '.tar.xz', '.txz')
# Problem and axiom files may have any name: every file a source matches is used.
PROBLEM_SUFFIXES = ()
AXIOM_SUFFIXES = ()
# The files of the ZIP and tar archives used as problem or axiom sources, one folder per archive (ARCHIVE_NAME-CODE).
UNCOMPRESSED = Path(__file__).resolve().parents[1] / 'workflows/uncompressed-problems'
import site_config
# The cluster's shared TPTP collection (folders TPTP-vX.Y.Z), from the site file; empty
# when the site has none. Older locations still found in saved job paths are legacy roots.
TPTP_ROOT = str(site_config.get('tptp_root')).rstrip('/')
TPTP_DEFAULT_VERSION = 'TPTP-v10.0.0'
TPTP_DEFAULT_ROOT = TPTP_ROOT + '/' + TPTP_DEFAULT_VERSION if TPTP_ROOT else ''
TPTP_COLLECTION_BASES = tuple(base.rstrip('/') for base in [TPTP_ROOT, *site_config.get('tptp_legacy_roots')] if base)


def tptp_collection_root(problem: str) -> str | None:
    """Find a shared problem's versioned include root, including saved old paths."""
    path = PurePosixPath(problem)
    if '..' in path.parts:
        return None
    for base in TPTP_COLLECTION_BASES:
        try:
            parts = path.relative_to(base).parts
        except ValueError:
            continue
        if len(parts) >= 3 and parts[0].startswith('TPTP-') and parts[1] == 'Problems':
            return str(PurePosixPath(base) / parts[0])
        # A legacy root can also be a single collection, with Problems/ directly below it.
        if len(parts) >= 2 and parts[0] == 'Problems':
            return base
    return None


def tptp_relative(pattern: str) -> str:
    if not isinstance(pattern, str) or not pattern.startswith('tptp://'):
        raise ValueError('Expected a tptp:// path.')
    relative = pattern[len('tptp://'):].strip('/')
    if '..' in PurePosixPath(relative).parts or '\\' in relative or any(ord(c) < 32 for c in relative):
        raise ValueError('Enter a TPTP path without parent-directory components or control characters.')
    # Preserve older saved workflows, which omitted the collection version.
    if relative and not relative.startswith('TPTP-'):
        relative = TPTP_DEFAULT_VERSION + '/' + (relative if relative.startswith(('Problems/', 'Axioms/')) else 'Problems/' + relative)
    return relative


def remote_tptp(host: str, relative: str, browse: bool = False, grouped: bool = False, axioms: bool = False):
    script = r'''import base64, glob, json, os, sys
root = sys.argv[1]
relative = '' if sys.argv[2] == '-' else base64.b64decode(sys.argv[2]).decode()
mode = sys.argv[3]
def contained(path):
    return os.path.realpath(path).startswith(os.path.realpath(root) + '/')
if mode == 'browse':
    path = os.path.join(root, relative)
    if not (os.path.realpath(path) == os.path.realpath(root) or contained(path)) or not os.path.isdir(path):
        raise SystemExit('TPTP directory is missing or outside ' + root + '.')
    entries = []
    for entry in os.scandir(path):
        if entry.name.startswith('.') or not contained(entry.path): continue
        directory = entry.is_dir()
        if directory or entry.is_file():
            entries.append(dict(name=entry.name, path='tptp://' + os.path.relpath(entry.path, root), directory=directory))
    entries.sort(key=lambda item: (not item['directory'], item['name'].casefold()))
    current = 'tptp://' + relative
    parent = 'tptp://' + (os.path.dirname(relative) if relative else '')
    print(json.dumps(dict(directory=current, parent=parent, items=entries[:1000], truncated=len(entries)>1000)))
else:
    patterns = json.loads(relative) if mode in {'globs','axiom_globs'} else [relative]
    axiom_mode = mode in {'axioms','axiom_globs'}
    matches = {}
    for pattern in patterns:
        files = []
        for path in sorted(glob.iglob(os.path.join(root, pattern), recursive=True)):
            rel = os.path.relpath(path, root).split(os.sep)
            if len(rel) >= 3 and rel[1] == ('Axioms' if axiom_mode else 'Problems') and os.path.isfile(path) and contained(path):
                files.append(path)
        matches[pattern] = files
        if mode not in {'globs','axiom_globs'}:
            for path in files: sys.stdout.buffer.write(path.encode() + b'\0')
    if mode in {'globs','axiom_globs'}: print(json.dumps(matches))
'''
    if host == 'local':
        from local_backend import settings
        local_root = Path(settings()['tptp_root'])
        if not local_root.is_dir():
            raise ValueError('Local TPTP directory is missing. Set it under Connection on the Local Status page, or browse local problem/axiom files.')
        arguments = ['python3','-',str(local_root),base64.b64encode(relative.encode()).decode() or '-',
                     'browse' if browse else ('axiom_globs' if grouped else 'axioms') if axioms else 'globs' if grouped else 'glob']
        result = subprocess.run(arguments,input=script.encode(),capture_output=True,timeout=120)
        if result.returncode:raise ValueError(result.stderr.decode(errors='replace').strip())
        return result.stdout
    if not TPTP_ROOT:
        raise ValueError('No shared TPTP collection is configured for the cluster: set tptp_root in your Slurmy site file.')
    try:
        result = subprocess.run(['ssh', *connection_options(), '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '--', host,
                                 'python3', '-', TPTP_ROOT, base64.b64encode(relative.encode()).decode() or '-',
                                 'browse' if browse else ('axiom_globs' if grouped else 'axioms') if axioms else 'globs' if grouped else 'glob'],
                                input=script.encode(), capture_output=True, timeout=120, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError(f'Could not access cluster TPTP collection: {error}') from error
    if result.returncode:
        raise ValueError(result.stderr.decode(errors='replace').strip() or 'Could not access cluster TPTP collection.')
    return result.stdout


def browse_cluster_tptp(pattern: str, host: str) -> dict:
    relative = tptp_relative(pattern)
    if any(char in relative for char in '*?['):
        raise ValueError('Browse a directory; add a glob after selecting it.')
    return json.loads(remote_tptp(host, relative, browse=True))


def expand_cluster_tptp(pattern: str, host: str) -> list[str]:
    relative = tptp_relative(pattern)
    if not relative:
        raise ValueError('Select a TPTP version and Problems glob.')
    files = [('' if host=='local' else 'tptp:') + path.decode() for path in remote_tptp(host, relative).split(b'\0') if path]
    if not files:
        raise ValueError(f'No TPTP problems matched {pattern} on {host}.')
    return files


def expand_cluster_tptp_many(patterns: list[str], host: str) -> dict[str, list[str]]:
    """Resolve all selected cluster globs in one SSH request, with no stale cache."""
    unique=list(dict.fromkeys(patterns))
    if not unique:return {}
    if len(unique)==1:return {unique[0]:expand_cluster_tptp(unique[0],host)}
    relative=[tptp_relative(pattern) for pattern in unique]
    if any(not item for item in relative):raise ValueError('Select a TPTP version and Problems glob.')
    matches=json.loads(remote_tptp(host,json.dumps(relative),grouped=True))
    result={}
    for pattern,key in zip(unique,relative):
        files=[('' if host=='local' else 'tptp:')+name for name in matches.get(key,[])]
        if not files:raise ValueError(f'No TPTP problems matched {pattern} on {host}.')
        result[pattern]=files
    return result


def expand_axiom_source(pattern: str, host: str = '', materialize=True, progress=None):
    host = host or site_config.ssh_host()
    if pattern.startswith('cluster:'):
        absolute=cluster_path(pattern)
        paths=remote_paths(host,absolute,axioms=True).get(absolute,[])
        if not paths:raise ValueError('No cluster axioms matched '+absolute)
        output=[]
        for value in paths:
            path=Path(value);parts=path.parts
            relative=Path(*parts[parts.index('Axioms')+1:]) if 'Axioms' in parts else Path(path.name)
            output.append((path if host=='local' else Path('tptp:'+value),relative))
        return output
    if not pattern.startswith('tptp://'):
        return expand_axiom_pattern(pattern, materialize=materialize, progress=progress)
    relative = tptp_relative(pattern)
    if not relative:
        raise ValueError('Select a TPTP version and Axioms glob.')
    paths = [Path(value.decode()) for value in remote_tptp(host, relative, axioms=True).split(b'\0') if value]
    if not paths:
        raise ValueError(f'No TPTP axioms matched {pattern} on {host}.')
    return [(path if host=='local' else Path('tptp:'+str(path)), Path(*path.parts[path.parts.index('Axioms')+1:])) for path in paths]


def is_archive(path: Path) -> bool:
    return path.name.lower().endswith(ARCHIVE_SUFFIXES)


def _matching_files(pattern: str, progress=None) -> list[Path]:
    files = set()
    if progress:
        progress('scanning', pattern, 0, 0)
    for name in glob.iglob(os.path.expanduser(pattern), recursive=True):
        path = Path(name)
        if path.is_file():
            files.add(Path(os.path.abspath(name)))
            if progress and len(files) % 250 == 0:
                progress('scanning', pattern, len(files), 0)
    if progress:
        progress('indexed', pattern, len(files), 0)
    return sorted(files)


def _safe_name(value: str, suffixes=PROBLEM_SUFFIXES) -> PurePosixPath | None:
    path = PurePosixPath(value)
    if path.is_absolute() or not path.parts or any(part in {'', '.', '..'} for part in path.parts):
        return None
    # Hidden files and macOS archive metadata (__MACOSX, ._name) are not problems or axioms.
    if any(part.startswith('.') or part == '__MACOSX' for part in path.parts):
        return None
    return path if not suffixes or path.name.lower().endswith(suffixes) else None


def _members(path: Path, suffixes=PROBLEM_SUFFIXES):
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            for member in archive.infolist():
                name = _safe_name(member.filename, suffixes)
                mode = member.external_attr >> 16
                if name and not member.is_dir() and not stat.S_ISLNK(mode):
                    yield name, member.file_size, lambda m=member: archive.open(m)
    elif tarfile.is_tarfile(path):
        with tarfile.open(path, 'r:*') as archive:
            for member in archive:
                name = _safe_name(member.name, suffixes)
                if name and member.isfile():
                    yield name, member.size, lambda m=member: archive.extractfile(m)
    else:
        raise ValueError(f'Not a supported ZIP or tar archive: {path}')


def uncompressed_code(path: Path, suffixes: tuple[str, ...], label: str) -> str:
    """Identifies this version of an archive: a changed archive is unpacked again, into another folder."""
    # The accepted names are part of the identity, so archives unpacked under older rules are read again.
    identity = f'{label}:{",".join(suffixes) or "any"}:{path.resolve()}:{path.stat().st_size}:{path.stat().st_mtime_ns}'
    return hashlib.sha256(identity.encode()).hexdigest()


def uncompressed_name(path: Path, code: str) -> str:
    name = path.name
    for suffix in sorted(ARCHIVE_SUFFIXES, key=len, reverse=True):
        if name.lower().endswith(suffix):
            name = name[:-len(suffix)]
            break
    return (re.sub(r'[^A-Za-z0-9._-]+', '_', name).strip('._-')[:60] or 'archive') + '-' + code[:8]


def uncompressed_folder(path: Path, suffixes: tuple[str, ...], label: str) -> Path:
    code = uncompressed_code(path, suffixes, label)
    folder = UNCOMPRESSED / uncompressed_name(path, code)
    # One moved from the older hidden folder may have got another name, as only its code was known.
    return folder if folder.exists() else next(iter(UNCOMPRESSED.glob(f'*-{code[:8]}')), folder)


def _archive_files(path: Path, materialize: bool, suffixes: tuple[str, ...], label: str,
                   progress=None) -> list[Path]:
    destination = uncompressed_folder(path, suffixes, label)
    index = destination / '.members.json'
    if (destination / '.complete').is_file() and index.is_file():
        try:
            cached = json.loads(index.read_text(encoding='utf-8'))
            if isinstance(cached, list) and cached and all(isinstance(item, str) and
                    _safe_name(item, suffixes) is not None and (destination / item).is_file()
                    for item in cached):
                return [destination / item for item in cached]
        except (OSError, ValueError, TypeError):
            pass
    names, total_bytes = [], 0
    if progress:
        progress('scanning', str(path), 0, 0)
    for name, member_size, _ in _members(path, suffixes):
        names.append(name)
        total_bytes += member_size
        if progress and len(names) % 250 == 0:
            progress('scanning', str(path), len(names), 0)
    if progress:
        progress('indexed', str(path), len(names), 0)
    if not names:
        raise ValueError(f'Archive contains no {label.lower()} files' + (f' ({", ".join(suffixes)})' if suffixes else '') + f': {path}')
    if len(names) != len(set(names)):
        raise ValueError(f'Archive contains duplicate {label.lower()} paths: {path}')
    if materialize and not (destination / '.complete').is_file():
        UNCOMPRESSED.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix='.extract-', dir=UNCOMPRESSED))
        try:
            completed_bytes = 0
            if progress:
                progress('extracting', str(path), completed_bytes, total_bytes)
            for name, _, opener in _members(path, suffixes):
                target = temporary.joinpath(*name.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with opener() as source, target.open('wb') as output:
                    while chunk := source.read(1024 * 1024):
                        output.write(chunk)
                        completed_bytes += len(chunk)
                        if progress:
                            progress('extracting', str(path), completed_bytes, total_bytes)
            (temporary / '.complete').write_text('')
            (temporary / '.members.json').write_text(json.dumps([str(name) for name in names]), encoding='utf-8')
            if destination.exists():
                if not (destination / '.complete').is_file():
                    raise ValueError(f'Incomplete uncompressed archive: {destination}')
                shutil.rmtree(temporary)
            else:
                temporary.rename(destination)
            if progress:
                progress('extracted', str(path), total_bytes, total_bytes)
        except Exception:
            shutil.rmtree(temporary)
            raise
    elif materialize and (destination / '.complete').is_file() and not index.is_file():
        # Older caches predate the member index. Their contents were already extracted.
        index.write_text(json.dumps([str(name) for name in names]), encoding='utf-8')
    return [destination.joinpath(*name.parts) for name in names]


def archive_problems(path: Path, materialize: bool = True, progress=None) -> list[Path]:
    return _archive_files(path, materialize, PROBLEM_SUFFIXES, 'Problem', progress)


def archive_axioms(path: Path, materialize: bool = True, progress=None) -> list[Path]:
    return _archive_files(path, materialize, AXIOM_SUFFIXES, 'Axiom', progress)


def expand_axiom_pattern(pattern: str, materialize: bool = True, progress=None) -> list[tuple[Path, Path]]:
    """Return source files and their paths relative to the job-local Axioms/."""
    files = _matching_files(pattern, progress)
    if not files:
        raise ValueError(f'No axiom files matched {pattern}')
    result = []
    for path in files:
        if is_archive(path):
            for source in archive_axioms(path, materialize, progress):
                # The cache key is the first directory below CACHE.
                member = source.relative_to(CACHE / source.relative_to(CACHE).parts[0])
                parts = member.parts
                relative = Path(*parts[parts.index('Axioms') + 1:]) if 'Axioms' in parts else member
                result.append((source, relative))
        else:
            parts = path.parts
            relative = Path(*parts[parts.index('Axioms') + 1:]) if 'Axioms' in parts else Path(path.name)
            result.append((path, relative))
    return result


def expand_problem_pattern(pattern: str, materialize: bool = True, progress=None) -> list[Path]:
    files = _matching_files(pattern, progress)
    if not files:
        raise ValueError(f'No files matched {pattern}')
    problems = []
    for path in files:
        problems.extend(archive_problems(path, materialize, progress) if is_archive(path) else [path])
    return sorted(set(problems))


def cluster_path(value):
    """Absolute remote path; cluster: is a storage tag, not part of the filename."""
    if not isinstance(value,str):raise ValueError('Enter an absolute cluster path.')
    value = value.removeprefix('cluster:')
    if not value.startswith('/') or any(ord(c)<32 or ord(c)==127 for c in value):
        raise ValueError('Enter an absolute cluster path without control characters.')
    return value


def remote_paths(host, value, browse=False, axioms=False):
    script = r'''import base64,glob,json,os,sys
value=json.loads(base64.b64decode(sys.argv[1]));browse=value['browse'];paths=value['paths']
if browse:
 path=os.path.normpath(paths[0])
 if not os.path.isdir(path):raise SystemExit('Cluster directory does not exist: '+path)
 items=[]
 try:
  for entry in os.scandir(path):
   try:
    directory=entry.is_dir()
    if entry.name.startswith('.'):continue
    if directory or entry.is_file():
     items.append(dict(name=entry.name,path=entry.path,directory=directory))
   except OSError:continue
 except OSError as error:raise SystemExit(str(error))
 items.sort(key=lambda item:(not item['directory'],item['name'].casefold()))
 print(json.dumps(dict(directory=path,parent=os.path.dirname(path),items=items[:1000],truncated=len(items)>1000)))
else:
 result={}
 for pattern in paths:
  result[pattern]=sorted(set(path for path in glob.iglob(pattern,recursive=True) if os.path.isfile(path) and os.access(path,os.R_OK) and (not value['suffixes'] or path.endswith(tuple(value['suffixes'])))))
 print(json.dumps(result))
'''
    paths=[cluster_path(path) for path in (value if isinstance(value,list) else [value])]
    payload=base64.b64encode(json.dumps(dict(paths=paths,browse=browse,suffixes=AXIOM_SUFFIXES if axioms else PROBLEM_SUFFIXES)).encode()).decode()
    command=['python3','-',payload]
    if host!='local':command=['ssh',*connection_options(),'-T','-o','BatchMode=yes','-o','ConnectTimeout=10','--',host,*command]
    try:result=subprocess.run(command,input=script.encode(),capture_output=True,timeout=120,check=False)
    except (OSError,subprocess.TimeoutExpired) as error:raise ValueError(f'Could not access cluster paths: {error}') from error
    if result.returncode:raise ValueError(result.stderr.decode(errors='replace').strip() or 'Could not access cluster paths.')
    return json.loads(result.stdout)


def browse_cluster_paths(directory,host):
    if not directory:
        if host=='local':
            from local_backend import settings
            directory=str(Path(settings()['tptp_root'])/TPTP_DEFAULT_VERSION)
        else:directory=TPTP_DEFAULT_ROOT or '~'
    directory=cluster_path(directory)
    if any(c in directory for c in '*?['):raise ValueError('Browse a directory; add a glob after selecting it.')
    return remote_paths(host,directory,browse=True)


def expand_cluster_paths_many(patterns,host):
    unique=list(dict.fromkeys(patterns))
    if not unique:return {}
    result=remote_paths(host,unique)
    output={}
    for pattern in unique:
        paths=result.get(cluster_path(pattern),[])
        if not paths:raise ValueError('No cluster problems matched '+cluster_path(pattern))
        output[pattern]=[('' if host=='local' else 'tptp:')+path for path in paths]
    return output
