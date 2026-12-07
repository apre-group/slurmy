"""Restarting Slurmy reuses an open browser tab instead of opening another."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
from pathlib import Path
import unittest
from unittest.mock import patch

from slurmy_web import launcher
from slurmy_web.app import create_app


class TabReuseTests(unittest.TestCase):
    def setUp(self):
        migrate = patch('slurmy_web.workflows.migrate_user_runs'); migrate.start(); self.addCleanup(migrate.stop)

    def test_health_reports_instance_and_tab_check_ins(self):
        client = create_app().test_client()
        first = client.get('/health').get_json()
        self.assertTrue(first['boot']); self.assertIsNone(first['tab_age'])
        self.assertEqual(client.get('/health?tab=1').get_json()['boot'], first['boot'])
        self.assertLess(client.get('/health').get_json()['tab_age'], 5)
        self.assertNotEqual(create_app().test_client().get('/health').get_json()['boot'], first['boot'])

    def test_launcher_waits_briefly_for_an_open_tab(self):
        answers = iter([{'tab_age': None}, {'tab_age': None}, {'tab_age': 0.1}])
        with patch.object(launcher, 'health', side_effect=lambda url: next(answers)), patch.object(launcher.time, 'sleep'):
            self.assertTrue(launcher.tab_is_open('http://127.0.0.1:1', wait=60))
        with patch.object(launcher, 'health', return_value={'tab_age': None}):
            self.assertFalse(launcher.tab_is_open('http://127.0.0.1:1', wait=0))
        with patch.object(launcher, 'health', return_value={'tab_age': 30.0}):
            self.assertFalse(launcher.tab_is_open('http://127.0.0.1:1', wait=0))

    def test_pages_reload_after_restart_but_builder_asks_first(self):
        source = (Path(__file__).parents[1] / 'slurmy_web/static/app.js').read_text()
        self.assertIn("fetch('/health?tab=1'", source)
        self.assertIn("document.body.dataset.page!=='new'", source)


if __name__ == '__main__':
    unittest.main()
