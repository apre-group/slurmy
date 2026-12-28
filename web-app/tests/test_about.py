"""About credits and version information need no cluster connection or git install."""
import _bootstrap  # noqa: F401
from pathlib import Path
import unittest
from unittest.mock import patch
import version
from slurmy_web.app import create_app


class AboutTests(unittest.TestCase):
    def setUp(self):
        with patch('slurmy_web.workflows.migrate_user_runs'):
            self.client=create_app().test_client()

    def test_about_uses_logo_and_declared_version_and_neutral_credits(self):
        with patch('git_versions._output',side_effect=lambda top,command,*rest:'v1.1.0' if command=='describe' else 'abc1234'):
            response=self.client.get('/about?host=testcluster')
        self.assertEqual(response.status_code,200)
        html=response.text
        for value in ('<code>1.1.0</code>','abc1234','Jack McKeown','TU Wien dataLAB','FORSYTE','APRe','<span>About</span>','/logo.svg'):
            self.assertIn(value,html)
        self.assertIn('<section class="panel" data-collapsible-ready="true">',html)
        self.assertNotIn('<summary>Slurmy</summary>',html)
        self.assertNotIn('<h2>Slurmy</h2>',html)
        self.assertNotIn('paid for',html)
        self.assertIn('aria-current="page"',html)

    def test_about_is_available_without_git(self):
        with patch('git_versions.subprocess.run',side_effect=FileNotFoundError('git')):
            response=self.client.get('/about')
        self.assertEqual(response.status_code,200)
        self.assertIn('unreleased',response.text)
        self.assertNotIn('revision <code>',response.text)

    def test_version_is_the_latest_release_and_counts_later_commits(self):
        for tag,shown in [('v1.1.0','1.1.0'),('v1.1.0-1-ga6f1e32','1.1.0 + 1 commit'),('v2.0.0-rc1-12-ga6f1e32','2.0.0-rc1 + 12 commits'),('','unreleased')]:
            with patch('git_versions._output',return_value=tag):self.assertEqual(version.label(),shown)

    def test_archive_from_github_has_its_version_without_git(self):
        with patch('git_versions._output',side_effect=AssertionError),patch.object(version,'ARCHIVE_VERSION','v1.1.0'),patch.object(version,'ARCHIVE_REVISION','a6f1e32'):
            self.assertEqual((version.label(),version.revision()),('1.1.0','a6f1e32'))
        with patch('git_versions._output',return_value=''),patch.object(version,'ARCHIVE_VERSION','%(describe:tags=true)'):self.assertEqual(version.label(),'unreleased')
        attributes=(Path(version.__file__).parents[1]/'.gitattributes').read_text()
        self.assertIn('implementation/version.py export-subst',attributes)

