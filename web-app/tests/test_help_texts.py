"""Explanatory texts sit behind an (i), so that they take no space once they are known."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
from html.parser import HTMLParser
from pathlib import Path
import re
import unittest
from unittest.mock import patch

from slurmy_web import app as web

TEMPLATES = Path(__file__).parents[1] / 'slurmy_web/templates'


class Plain(HTMLParser):
    """The text of paragraphs and small print outside the (i) texts."""
    def __init__(self):
        super().__init__(); self.stack, self.texts, self.helps = [], [], []
    def handle_starttag(self, tag, attributes):
        if tag in {'p', 'small', 'span'}:
            self.stack.append((tag, dict(attributes)))
            if tag != 'span': self.texts.append([dict(attributes), ''])
            if 'path-info-text' in (dict(attributes).get('class') or ''): self.helps.append('')
    def handle_endtag(self, tag):
        if tag in {'p', 'small', 'span'} and self.stack: self.stack.pop()
    def handle_data(self, data):
        if any('path-info-text' in (attributes.get('class') or '') for _, attributes in self.stack): self.helps[-1] += data
        elif self.stack and self.texts and any(tag != 'span' for tag, _ in self.stack): self.texts[-1][1] += data


class HelpTextTests(unittest.TestCase):
    def test_long_explanations_are_behind_an_i(self):
        with patch.object(web.workflows, 'migrate_user_runs'):
            client = web.create_app().test_client()
        for url in ('/?host=testcluster', '/jobs/example?host=testcluster', '/cluster?host=testcluster', '/workflows?host=testcluster'):
            with self.subTest(url=url):
                page = Plain(); page.feed(client.get(url).text)
                self.assertTrue(page.helps); self.assertTrue(all(text.strip() for text in page.helps))
                # Messages about the current state (they have an id or are hidden at first) stay visible.
                long = [text for attributes, text in page.texts if len(text.strip()) > 90 and 'id' not in attributes and 'hidden' not in attributes]
                self.assertEqual(long, [])

    def test_every_i_has_a_text_and_a_name(self):
        for file in TEMPLATES.glob('*.html'):
            for about in re.findall(r"call help\('([^']*)'\)", file.read_text()):
                self.assertTrue(about.strip(), file.name)
        self.assertIn("filename='help.js'", (TEMPLATES / 'base.html').read_text())


if __name__ == '__main__':
    unittest.main()
