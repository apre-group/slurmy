"""Slurmy's small settings files survive damage and are never half written."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
from pathlib import Path
import re
import tempfile
import unittest

import szs
from slurmy_web import json_files
from slurmy_web.web_pages import full_label, table_label


class JsonFilesTests(unittest.TestCase):
    def test_save_and_read(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'new folder/settings.json'
            self.assertEqual(json_files.read(path), {})
            json_files.save(path, {'b': 1, 'a': 'é'}); self.assertEqual(json_files.read(path), {'a': 'é', 'b': 1})
            with self.assertRaises(TypeError): json_files.save(path, {'c': object()})
            self.assertEqual(json_files.read(path), {'a': 'é', 'b': 1})  # A failure leaves the file as it was.
            for damaged in ('{"a": ', '[1]', 'null', ''):
                path.write_text(damaged); self.assertEqual(json_files.read(path), {})


class LimitNameTests(unittest.TestCase):
    def test_limits_have_the_same_names_everywhere(self):
        source = (Path(json_files.__file__).parent / 'static/app.js').read_text()
        self.assertEqual(dict(re.findall(r"'([^']+)':'([^']+)'", re.search(r'const LIMITS=\{(.*?)\};', source)[1])), szs.LIMITS)
        self.assertEqual((table_label('Time limit', 'resource limiter'), full_label('Memory limit', 'resource limiter')), ('TMO (limiter)', 'MemoryOut (MMO) (limiter)'))
        self.assertEqual((table_label('Timeout', 'solver'), table_label('Time limit', 'solver')), ('TMO (solver)', 'Time limit (solver)'))


if __name__ == '__main__':
    unittest.main()
