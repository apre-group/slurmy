"""About credits and version information need no cluster connection or git install."""
import _bootstrap  # noqa: F401
from pathlib import Path
import re
import shutil
import subprocess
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
        for value in ('<code>1.1.0</code>','abc1234','Jack McKeown','Geoff Sutcliffe','TU Wien dataLAB','FORSYTE','APRe','<span>About</span>','/logo.svg'):
            self.assertIn(value,html)
        self.assertIn('<section class="panel" data-collapsible-ready="true">',html)
        self.assertNotIn('<summary>Slurmy</summary>',html)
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
            with patch('git_versions._output',return_value=tag):
                self.assertEqual(version.label(),shown)
                self.assertEqual(version.tag(),{'':'','v1.1.0-1-ga6f1e32':'v1.1.0','v2.0.0-rc1-12-ga6f1e32':'v2.0.0-rc1'}.get(tag,tag))

    def test_every_picture_on_the_page_is_part_of_slurmy(self):
        table=self.client.get('/about').text.split('<table class="about-table"')[1].split('</table>')[0]
        pictures=re.findall(r'<img src="([^"]+)"',table)
        self.assertEqual((len(pictures),table.count('<tr>')),(6,6))
        for picture in pictures:
            with self.client.get(picture) as response:self.assertEqual(response.status_code,200,picture)

    def test_only_the_about_page_may_ask_github_for_the_release_title(self):
        with patch('git_versions._output',side_effect=lambda top,command,*rest:'v1.1.0-3-ga6f1e32' if command=='describe' else 'a6f1e32'):
            response=self.client.get('/about')
        self.assertIn('data-tag="v1.1.0" hidden',response.text);self.assertIn('release-title.js',response.text)
        self.assertLess(response.text.index('revision <code>'),response.text.index('id="release-title"'))
        self.assertIn("connect-src 'self' https://api.github.com",response.headers['Content-Security-Policy'])
        self.assertNotIn('github',self.client.get('/workflows').headers['Content-Security-Policy'])

    @unittest.skipUnless(shutil.which('node'),'Node is optional')
    def test_release_title_is_remembered_and_never_required(self):
        script=(Path(__file__).parents[1]/'slurmy_web/static/release-title.js').read_text()
        program='''const assert=require('assert'),vm=require('vm'),script=process.argv[1];
async function run(fetch,saved={}){const line={dataset:{tag:'v1.1.0'},hidden:true,textContent:''};
 vm.runInNewContext(script,{document:{getElementById:()=>line},localStorage:{getItem:k=>saved[k]??null,setItem:(k,v)=>{saved[k]=v;}},fetch});
 await new Promise(r=>setTimeout(r,5));return [line.hidden,line.textContent];}
(async()=>{const saved={},reply=(name,ok=true)=>async url=>{assert(url.endsWith('/releases/tags/v1.1.0'));return {ok,json:async()=>({name})};},offline=async()=>{throw Error('offline');};
assert.deepEqual(await run(offline,saved),[true,'']);
assert.deepEqual(await run(reply('A <b>title</b>'),saved),[false,' (A <b>title</b>)']);
assert.deepEqual(await run(offline,saved),[false,' (A <b>title</b>)']);
assert.deepEqual(await run(reply('',false),saved),[false,' (A <b>title</b>)']);
assert.deepEqual(await run(reply('v1.1.0'),{}),[true,'']);
})().catch(e=>{console.error(e);process.exit(1);});'''
        result=subprocess.run(['node','-e',program,script],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_archive_from_github_has_its_version_without_git(self):
        with patch('git_versions._output',side_effect=AssertionError),patch.object(version,'ARCHIVE_VERSION','v1.1.0'),patch.object(version,'ARCHIVE_REVISION','a6f1e32'):
            self.assertEqual((version.label(),version.revision()),('1.1.0','a6f1e32'))
        with patch('git_versions._output',return_value=''),patch.object(version,'ARCHIVE_VERSION','%(describe:tags=true)'):self.assertEqual(version.label(),'unreleased')
        attributes=(Path(version.__file__).parents[1]/'.gitattributes').read_text()
        self.assertIn('implementation/version.py export-subst',attributes)

