import io
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import slurmy_archives


class AxiomArchiveTests(unittest.TestCase):
    def test_axioms_from_an_archive_keep_their_path_below_axioms(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / 'Some-Axioms.tgz'
            with tarfile.open(archive, 'w:gz') as target:
                for name in ('Axioms/SET001-0.ax', 'Axioms/SET007/SET007+1.ax', 'local.ax'):
                    member = tarfile.TarInfo(name)
                    member.size = 1
                    target.addfile(member, io.BytesIO(b'%'))
            with patch.object(slurmy_archives, 'UNCOMPRESSED', Path(folder) / 'uncompressed'):
                for materialize in (False, True):
                    found = slurmy_archives.expand_axiom_source(str(archive), 'local', materialize=materialize)
                    self.assertEqual(sorted(str(relative) for _, relative in found),
                                     ['SET001-0.ax', 'SET007/SET007+1.ax', 'local.ax'])
                    self.assertEqual({source.is_file() for source, _ in found}, {materialize})


if __name__ == '__main__':
    unittest.main()
