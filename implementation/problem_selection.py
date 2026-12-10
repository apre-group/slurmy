"""Apply explicit filename filtering without losing a user's requested order.

A saved selection (one per problem source) is either the text of the names, one
per line, or an object {"names": TEXT, "files": [PART, ...]} for names that came
from files. Each PART is {"path": FILE} for a file that is read again when the
workflow is saved and when a job is dispatched, or {"content": TEXT} for names
whose file could not be named (copied once). TEXT is the parts' contents joined
by newlines, as last read.
"""
from pathlib import Path, PurePosixPath


def read_part(part):
    """Contents of one part of a names selection; a path is read from disk now."""
    if isinstance(part, dict) and part.get('path'):
        path = Path(part['path'])
        if not path.is_file():
            raise ValueError(f'File of problem names not found: {path}')
        return path.read_text(encoding='utf-8', errors='replace').lstrip('\ufeff')
    return part.get('content', '') if isinstance(part, dict) else ''


def entry_text(value, reread=False):
    """The names text of a saved selection; with reread, files are read again."""
    if isinstance(value, dict):
        parts = value.get('files') or []
        if reread and any(isinstance(part, dict) and part.get('path') for part in parts):
            return '\n'.join(read_part(part) for part in parts)
        return value.get('names', '')
    return value


def names(value):
    value=entry_text(value)
    if isinstance(value,str):return list(dict.fromkeys(line.strip() for line in value.splitlines() if line.strip()))
    if isinstance(value,list) and all(isinstance(name,str) for name in value):return list(dict.fromkeys(value))
    raise ValueError('Problem filenames must be a list or one filename per line.')


def select(matches, selection=''):
    requested=names(selection)
    files=sorted(map(str,matches))
    if not requested:return files
    by_name={};by_path={}
    for path in files:
        by_name.setdefault(PurePosixPath(path).name,[]).append(path)
        by_path.setdefault(path,[]).append(path)
        if path.startswith('tptp:'):by_path.setdefault(path[5:],[]).append(path)
    selected=[]
    for name in requested:
        if PurePosixPath(name).is_absolute() or name.startswith('tptp:'):
            found=by_path.get(name,[])
        else:
            found=by_name.get(PurePosixPath(name).name,[])
        if not found:raise ValueError('Selected problem filename was not found in this source: '+name)
        if len(found)!=1:raise ValueError('Selected filename is ambiguous; narrow the problem source: '+name)
        selected.append(found[0])
    return selected


def merge(sources,selections):
    choices=list(selections or [])
    if len(choices)>len(sources):raise ValueError('There are more problem selections than sources.')
    ordered=[]
    for index,matches in enumerate(sources):ordered.extend(select(matches,choices[index] if index<len(choices) else ''))
    unique=list(dict.fromkeys(ordered))
    return unique if any(names(choice) for choice in choices) else sorted(unique)
