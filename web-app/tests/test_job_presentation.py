"""Job sections and status names preserve the intended display and interactions."""
import _bootstrap  # noqa: F401
from html.parser import HTMLParser
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
from slurmy_web import app as web

STATIC=Path(__file__).parent.parent/'slurmy_web/static'


class JobPresentationTests(unittest.TestCase):
    def test_pairs_start_closed_and_batching_is_last(self):
        class Sections(HTMLParser):
            def __init__(self):
                super().__init__();self.panels=[]
            def handle_starttag(self,tag,attrs):
                attrs=dict(attrs)
                if 'panel' in attrs.get('class','').split():self.panels.append((tag,attrs))
        with patch.object(web.workflows,'migrate_user_runs'):
            app=web.create_app()
        response=app.test_client().get('/jobs/example?host=local')
        self.assertEqual(response.status_code,200)
        parser=Sections();parser.feed(response.text)
        pairs=next((tag,attrs) for tag,attrs in parser.panels if attrs.get('id')=='remote-data')
        self.assertEqual(pairs[0],'details');self.assertNotIn('open',pairs[1])
        self.assertEqual(parser.panels[-1][1]['id'],'job-batches')

    def test_status_codes_keep_full_names_and_custom_status_spelling(self):
        source=(STATIC/'app.js').read_text()
        functions=source[source.index('function szsLabel('):source.index('const otherOutcomeColors=')]
        script=r'''
const assert=require('node:assert/strict');
const szsCatalog={Theorem:{name:'Theorem',code:'THM'},ContradictoryAxioms:{name:'ContradictoryAxioms',code:'CAX'},Assumed:{name:'Assumed',code:'ASS'},Timeout:{name:'Timeout',code:'TMO'}};
'''+functions+r'''
assert.equal(szsCode('ContradictoryAxioms'),'CAX');
assert.equal(szsLabel('ContradictoryAxioms'),'ContradictoryAxioms (CAX)');
assert.equal(szsCode('Assumed(Timeout,Theorem)'),'ASS(TMO,THM)');
assert.equal(szsCode('myCustomStatus'),'myCustomStatus');
assert.equal(szsLabel('myCustomStatus'),'myCustomStatus');
'''
        subprocess.run(['node','-e',script],check=True,capture_output=True,text=True)

    def test_solver_results_pane_opens_with_tables_and_order_sits_in_overview(self):
        with patch.object(web.workflows,'migrate_user_runs'):
            app=web.create_app()
        html=app.test_client().get('/jobs/example?host=local').text
        overview=html[html.index('id="results-overview"'):html.index('id="solver-results"')]
        results=html[html.index('id="solver-results"'):html.index('id="remote-data"')]
        self.assertNotIn('Solver-Problem Pair Outcomes',html)
        self.assertNotIn('toggle-outcome-table',html)
        self.assertIn('“limiter” means',overview)
        self.assertIn('id="outcome-cube-legend"',overview)
        self.assertIn('<details id="solver-results" class="panel"><summary>Solver Results Summary<span class="path-info">',html)
        self.assertIn('<details class="outcome-order"><summary>Status Order<span class="path-info">',overview)
        self.assertIn('>Show 3D plot</button>',results)
        tables=results.index('id="outcome-table-panel"');cube=results.index('id="outcome-cube-panel"')
        self.assertLess(tables,cube)
        self.assertNotIn('hidden',results[tables:results.index('>',tables)])
        self.assertIn('hidden',results[cube:results.index('>',cube)])

    def test_updated_templates_reload_in_the_same_server(self):
        import os,tempfile
        from jinja2 import FileSystemLoader
        from flask import render_template
        with patch.object(web.workflows,'migrate_user_runs'):
            app=web.create_app()
        with tempfile.TemporaryDirectory() as folder:
            template=Path(folder)/'reload.html';template.write_text('old layout')
            app.jinja_env.loader=FileSystemLoader(folder)
            with app.app_context():
                self.assertEqual(render_template('reload.html'),'old layout')
                stamp=template.stat().st_mtime
                template.write_text('new layout');os.utime(template,(stamp+2,stamp+2))
                self.assertEqual(render_template('reload.html'),'new layout')
