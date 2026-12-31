"""Slurmy's own small files of settings, each a JSON object."""
import json


def read(path):
    """The object in PATH; empty if there is no such file, or it is damaged."""
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def save(path, value):
    """Replace PATH in one step, so that it is never half written. Callers that change a value hold a lock."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, indent=1, sort_keys=True), encoding='utf-8')
    temporary.replace(path)
