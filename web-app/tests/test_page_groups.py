"""The groups of pages that make up the web application fit together."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
from pathlib import Path
import re
import unittest

from slurmy_web import app


class PageGroupTests(unittest.TestCase):
    def test_everything_shared_is_provided_by_exactly_one_group(self):
        folder = Path(app.__file__).parent
        used, provided = set(), ['guard']
        for path in folder.glob('*.py'):
            source = path.read_text()
            if path.name != 'app.py' and 'def add(app, shared):' not in source:
                continue
            provided += re.findall(r'^    shared\.(\w+) = ', source, re.M)
            used |= set(re.findall(r'\bshared\.(\w+)\b(?! = )', source))
        self.assertEqual(sorted(used), sorted(provided))


if __name__ == '__main__':
    unittest.main()
