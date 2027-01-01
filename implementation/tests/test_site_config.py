"""Cluster details come from a site file outside the repository, not from the code."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import site_config


class SiteConfigTests(unittest.TestCase):
    def test_missing_file_gives_neutral_defaults_and_local_host(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'SLURMY_SITE': str(Path(folder) / 'none.json')}):
            self.assertEqual(site_config.load(), site_config.DEFAULTS)
            self.assertEqual(site_config.ssh_host(), 'local')
            self.assertIsNone(site_config.get('default_account_submit_limit'))

    def test_file_values_are_typed_and_environment_overrides(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'site.json'
            path.write_text(json.dumps({'ssh_host': 'mycluster', 'partition': 'cpu', 'tptp_root': 7,
                                        'tptp_legacy_roots': ['/old'], 'default_account_submit_limit': 40}))
            with patch.dict(os.environ, {'SLURMY_SITE': str(path)}):
                self.assertEqual(site_config.ssh_host(), 'mycluster')
                self.assertEqual(site_config.get('tptp_root'), '')  # a number is not a path
                self.assertEqual(site_config.get('tptp_legacy_roots'), ['/old'])
                self.assertEqual(site_config.get('default_account_submit_limit'), 40)
                with patch.dict(os.environ, {'SLURMY_PARTITION': 'gpu'}):
                    self.assertEqual(site_config.get('partition'), 'gpu')
                # The command-line form, used by workflow Makefiles.
                output = subprocess.run([sys.executable, site_config.__file__, 'ssh_host'], capture_output=True, text=True,
                                        env={**os.environ, 'SLURMY_SITE': str(path)}).stdout
                self.assertEqual(output.strip(), 'mycluster')

    def test_the_cluster_is_shown_by_its_name_and_used_by_its_alias(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'site.json'
            with patch.dict(os.environ, {'SLURMY_SITE': str(path), 'SLURMY_HOST': ''}):
                path.write_text(json.dumps({'ssh_host': 'mycluster', 'cluster_name': 'MyCluster'}))
                self.assertEqual([site_config.shown(host) for host in ('mycluster', 'other', 'local', '')], ['MyCluster', 'other', 'local', ''])
                self.assertEqual(site_config.ssh_host(), 'mycluster')
                path.write_text(json.dumps({'ssh_host': 'mycluster'}))
                self.assertEqual(site_config.shown('mycluster'), 'mycluster')

    def test_repository_holds_no_site_file(self):
        root = Path(site_config.__file__).resolve().parents[1]
        self.assertFalse((root / 'site.json').exists())
        example = json.loads((root / 'site.example.json').read_text())
        self.assertEqual(set(example), set(site_config.DEFAULTS))


if __name__ == '__main__':
    unittest.main()
