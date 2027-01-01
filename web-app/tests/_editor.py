"""The source of the workflow editor, for the tests that run a part of it on its own."""
from pathlib import Path
import re

STATIC = Path(__file__).resolve().parents[1] / 'slurmy_web/static'


def part(name):
    """One file of the editor, without its imports and exports."""
    return re.sub(r'^(?:import|export) \{[^}]*\}(?: from [^;]*)?;\n', '', (STATIC / f'{name}.js').read_text(), flags=re.M)


def source():
    """All the parts of the editor, one after another in the order in which they are started."""
    names = re.findall(r"from './(editor-[\w-]+)\.js'", (STATIC / 'builder.js').read_text())
    return '\n'.join(map(part, names + sorted(path.stem for path in STATIC.glob('editor-*.js') if path.stem not in names)))
