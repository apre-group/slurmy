"""The files that make up the workflow editor fit together; a mistake there would stop the whole editor."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import _editor
import re
import unittest


class EditorPartTests(unittest.TestCase):
    def test_every_import_is_exported_and_every_part_is_started(self):
        names = lambda text: set(re.split(r'[\s,]+', text.strip()))
        sources = {path.name: path.read_text() for path in [_editor.STATIC / 'builder.js', *_editor.STATIC.glob('editor-*.js')]}
        exported = {name: names(re.search(r'^export \{([^}]*)\};', source, re.M)[1]) for name, source in sources.items() if name != 'builder.js'}
        imported = {name: set() for name in exported}
        for name, source in sources.items():
            for wanted, target in re.findall(r"^import \{([^}]*)\} from '\./([\w.-]+)';", source, re.M):
                with self.subTest(file=name, target=target):
                    self.assertLessEqual(names(wanted), exported[target])
                imported[target] |= names(wanted)
        self.assertEqual(imported, exported)
        starts = {start for source in sources.values() for start in re.findall(r'^function (\w+)\(\)\{$', source, re.M)}
        self.assertEqual(sorted(re.findall(r'^(\w+)\(\);$', sources['builder.js'], re.M)), sorted(starts))


if __name__ == '__main__':
    unittest.main()
