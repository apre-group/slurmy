"""Exercise the actual download engines through an isolated local SSH transport."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import contextlib
import csv
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'web-app'))
import download
from slurmy import RESULT_COLUMNS


@unittest.skipUnless(shutil.which('rsync') and shutil.which('bash'),'Full download formats require rsync and Bash')
class DownloadIntegrationTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name);self.remote=self.root/'cluster';self.bin=self.root/'bin';self.bin.mkdir()
        self.identifier='download-demo_1795517000_1'
        self.job=self.remote/'slurmy/jobs'/self.identifier;self.job.mkdir(parents=True)
        (self.job/'metadata.json').write_text(json.dumps(dict(job_name='Archive demo (1)',task_count=1,batch_count=1,planned_batch_tasks=[[0]],batch_size=1)))
        definition=dict(task_id=0,solver='Example',problem='/problems/SET002+3.p',command='./solver',cores=1,wc_limit=1,cpu_limit=1,mem_limit=100)
        (self.job/'manifest.jsonl').write_text(json.dumps(definition)+'\n')
        results=self.job/'results';(results/'index').mkdir(parents=True)
        archive='batch_0_task_000000000_abcdef_12345_1795517001.tar.gz'
        with tarfile.open(results/archive,'w:gz') as target:
            for name,content in [('solver','% SZS status Theorem\n'),('solver-stderr',''),('postprocessor','SZS data status=Theorem\n')]:
                payload=content.encode();info=tarfile.TarInfo('task_000000000_abcdef.'+name+'.log');info.size=len(payload);target.addfile(info,io.BytesIO(payload))
        row=dict(task_id=0,complete='true',status='ok',return_code=0,wall_seconds=.1,cpu_seconds=.05,task_key='abcdef',archive=archive,szs_status='Theorem',postprocess_data=json.dumps({'status':'Theorem'}),postprocess_return_code=0,postprocess_status='Theorem')
        with (results/'batch_000000_task_000000000.csv').open('w',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=RESULT_COLUMNS);writer.writeheader();writer.writerow(row)
        shutil.copy2(results/'batch_000000_task_000000000.csv',results/'index/batch_000000.csv');(results/'index/.ready').touch()
        executable=self.bin/'ssh'
        executable.write_text('#!'+sys.executable+'\n'+'''import os,sys
args=sys.argv[1:]
while args:
 if args[0] in ['-o','-p','-i','-l','-F','-J']:args=args[2:]
 elif args[0]=='--':args=args[1:];break
 elif args[0].startswith('-'):args=args[1:]
 else:break
assert args.pop(0)=='fixture',args
os.environ['HOME']=os.environ['TEST_CLUSTER_HOME']
os.chdir(os.environ['HOME'])
os.execvp('bash',['bash','-c',' '.join(args)])
''');executable.chmod(0o755)
        self.environment=dict(PATH=str(self.bin)+os.pathsep+os.environ['PATH'],TEST_CLUSTER_HOME=str(self.remote),SLURMY_HOST='fixture')

    def test_real_engines_all_formats_are_silent_and_return_true(self):
        with patch.dict(os.environ,self.environment):
            for mode in download.MODES:
                with self.subTest(mode=mode):
                    output=self.root/mode;stdout,stderr=io.StringIO(),io.StringIO()
                    with contextlib.redirect_stdout(stdout),contextlib.redirect_stderr(stderr):
                        success=download.download('Archive demo (1)',mode,host='fixture',output=output)
                    self.assertTrue(success,mode);self.assertEqual(stdout.getvalue()+stderr.getvalue(),'')
                    if mode=='default':
                        self.assertEqual(len(list(output.glob('*.tgz'))),3)
                        self.assertEqual(len(list(output.glob('*_results-summary.csv'))),1)
                    elif mode=='starexec':self.assertEqual(len(list(output.glob('*.zip'))),2)
                    else:self.assertTrue((output/'solver-problem-pairs').is_dir())

    def run_engine(self, mode, destination, incremental=False):
        argv=[sys.executable,str(ROOT/'implementation/slurmy-sync.py'),self.identifier,'--host','fixture','--output',str(destination)]
        if incremental:argv.append('--incremental')
        if mode!='default':argv.append('--'+mode)
        result=subprocess.run(argv,cwd=self.root,env={**os.environ,**self.environment},capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        return result

    def summary_rows(self, destination, mode):
        if mode=='starexec':
            import zipfile
            with zipfile.ZipFile(next(destination.glob('*_info.zip'))) as archive:
                name=next(name for name in archive.namelist() if name.endswith('.csv'))
                return list(csv.DictReader(io.StringIO(archive.read(name).decode())))
        with next(destination.glob('*_results-summary.csv')).open() as stream:
            return list(csv.DictReader(stream))

    def folders(self, destination):
        """The download folders beside DESTINATION (the latest and any dated earlier ones)."""
        return sorted(path.name for path in destination.parent.iterdir() if not path.name.startswith('.'))

    def test_only_new_results_sends_only_pairs_not_yet_in_the_folder(self):
        from download_records import snapshots
        for mode in ('default','starexec'):
            with self.subTest(mode=mode):
                destination=self.root/'job-results'/mode/'Archive-demo-1'
                self.run_engine(mode,destination,incremental=True)
                # Its first "only new" download has every finished pair (more after the previous subtest).
                self.assertEqual(len(self.summary_rows(destination,mode)),1+getattr(self,'added',0))
                before={path.name:path.read_bytes() for path in destination.iterdir()}
                # The folder's hidden record of what it holds, and no cache or other hidden files beside it.
                ledger,=destination.glob('.*_downloaded-pairs.json')
                self.assertEqual(ledger.name,'.Archive-demo-1_downloaded-pairs.json')
                self.assertEqual(json.loads(ledger.read_text())['job_id'],self.identifier)
                self.assertFalse(list(self.root.rglob('.download-cache')));self.assertFalse(list(self.root.rglob('.downloads')))
                self.assertFalse([path for path in destination.parent.iterdir() if path.name.startswith('.')])
                # Fixed names, without the download time, as in StarExec: JobNNNN/JobNNNN_info.csv.
                if mode=='starexec':
                    import zipfile
                    with zipfile.ZipFile(next(destination.glob('*_info.zip'))) as archive:
                        name=next(destination.glob('*_info.zip')).name.removesuffix('_info.zip')
                        self.assertEqual(archive.namelist(),[f'{name}/{name}_info.csv'])
                # Nothing new: the latest download is dated too, and there is no undated folder.
                for _ in range(2):
                    result=self.run_engine(mode,destination,incremental=True)
                    self.assertIn('No new results since the previous download',result.stdout)
                    dated,=[destination.parent/name for name in self.folders(destination)]
                    self.assertRegex(dated.name,r'^Archive-demo-1_\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d$')
                    self.assertEqual({path.name:path.read_bytes() for path in dated.iterdir()},before)
                    self.assertIn(dated,snapshots(self.root/'job-results','fixture',self.identifier))
                # New results later: only they are sent (from the dated download's record), undated again.
                self.add_result()
                self.run_engine(mode,destination,incremental=True)
                self.assertEqual(len(self.summary_rows(destination,mode)),1)
                self.assertEqual(len(self.folders(destination)),2)

    def test_previous_download_in_the_same_folder_is_kept_with_its_date(self):
        from download_records import snapshots
        for mode in ('default', 'starexec', 'debug'):
            with self.subTest(mode=mode):
                destination = self.root/'job-results'/('kept-'+mode)/'Archive-demo-1'
                self.run_engine(mode, destination)
                before = sorted(path.name for path in destination.iterdir())
                if mode != 'debug':
                    # A full download with nothing new leaves the latest download as it is.
                    result = self.run_engine(mode, destination)
                    self.assertIn('No new results since the previous download', result.stdout)
                    self.assertEqual(self.folders(destination), [destination.name])
                    self.add_result()
                result = self.run_engine(mode, destination, incremental=(mode != 'debug'))
                kept = [path for path in destination.parent.iterdir() if path.name.startswith(destination.name + '_')]
                self.assertEqual(len(kept), 1, result.stdout)
                self.assertRegex(kept[0].name, r'_\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d$')
                self.assertEqual(sorted(path.name for path in kept[0].iterdir()), before)
                self.assertIn('Kept the previous download as', result.stdout)
                # The new download has the plain name, and both are found for deletion.
                self.assertTrue(destination.is_dir())
                found = snapshots(self.root/'job-results', 'fixture', self.identifier)
                self.assertIn(destination, found); self.assertIn(kept[0], found)

    def test_debug_downloads_are_complete_each_time(self):
        first=self.root/'debug'/'first';second=self.root/'debug'/'second'
        self.run_engine('debug',first)
        self.run_engine('debug',second)
        for folder in (first,second):
            self.assertTrue((folder/'diagnostics/results').is_dir())
            self.assertTrue((folder/'solver-problem-pairs').is_dir())

    def test_full_download_sets_baseline_and_new_completion_is_in_next_delta_only(self):
        # The unfinished definition belongs in a full CSV, but never in a delta.
        with (self.job/'manifest.jsonl').open('a') as stream:
            stream.write(json.dumps(dict(task_id=1,solver='Other',problem='/problems/NEW.p',command='./other'))+'\n')
        metadata=json.loads((self.job/'metadata.json').read_text());metadata['task_count']=2
        (self.job/'metadata.json').write_text(json.dumps(metadata))
        folder=self.root/'standard'/'Archive-demo-1';self.run_engine('default',folder)
        self.assertEqual(len(self.summary_rows(folder,'default')),2)
        self.assertIn('No new results',self.run_engine('default',folder,incremental=True).stdout)
        results=self.job/'results'
        archive='batch_1_task_000000001_bbb_1_2.tar.gz'
        with tarfile.open(results/archive,'w:gz') as target:
            data=b'new result\n';info=tarfile.TarInfo('task_000000001_bbb.solver.log');info.size=len(data);target.addfile(info,io.BytesIO(data))
        with (results/'batch_000001_task_000000001.csv').open('w') as stream:
            writer=csv.DictWriter(stream,fieldnames=RESULT_COLUMNS);writer.writeheader();writer.writerow(dict(task_id=1,complete='true',status='ok',archive=archive))
        self.run_engine('default',folder,incremental=True)
        self.assertEqual([row['task_id'] for row in self.summary_rows(folder,'default')],['1'])
        with tarfile.open(next(folder.glob('*_solver-stdout.tgz'))) as archive:
            names=[m.name for m in archive if m.isfile()]
        self.assertEqual(len(names),1);self.assertIn('NEW.p___000000001.log',names[0])
        # A StarExec download has its own folder and record: its first "only new" has everything.
        star=self.root/'starexec'/'Archive-demo-1';self.run_engine('starexec',star,incremental=True)
        self.assertEqual(len(self.summary_rows(star,'starexec')),2)

    def add_result(self):
        """Another solver-problem pair completes on the cluster (a new one at each call)."""
        task=self.__dict__.setdefault('added',0)+1;self.added=task
        results=self.job/'results'
        archive=f'batch_1_task_{task:09d}_bbb_1_2.tar.gz'
        with tarfile.open(results/archive,'w:gz') as target:
            data=b'new result\n';info=tarfile.TarInfo(f'task_{task:09d}_bbb.solver.log');info.size=len(data);target.addfile(info,io.BytesIO(data))
        with (results/f'batch_000001_task_{task:09d}.csv').open('w') as stream:
            writer=csv.DictWriter(stream,fieldnames=RESULT_COLUMNS);writer.writeheader();writer.writerow(dict(task_id=task,complete='true',status='ok',archive=archive))
        with (self.job/'manifest.jsonl').open('a') as stream:
            stream.write(json.dumps(dict(task_id=task,solver='Other',problem=f'/problems/NEW{task}.p',command='./other'))+'\n')

    def test_repeated_downloads_to_one_folder_transfer_only_new_data(self):
        destination=self.root/'job-results'/'standard'/'Archive-demo-1'
        self.run_engine('default',destination)
        # Nothing new on the cluster: nothing is transferred, and the download is left as it is.
        again=self.run_engine('default',destination)
        self.assertIn('No new results',again.stdout);self.assertNotIn('Downloading the packaged results',again.stdout)
        # One new result: only it is sent, and the previous download is kept with its date.
        self.add_result()
        self.run_engine('default',destination,incremental=True)
        self.assertEqual([row['task_id'] for row in self.summary_rows(destination,'default')],['1'])
        kept=[name for name in self.folders(destination) if name!=destination.name]
        self.assertEqual(len(kept),1)
        self.assertRegex(kept[0],r'^Archive-demo-1_\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d$')

    def test_failed_export_does_not_consume_changed_result(self):
        folder=self.root/'standard'/'Archive-demo-1'
        self.run_engine('default',folder,incremental=True)
        record=next(folder.glob('.*_downloaded-pairs.json')).read_text()
        original=next((self.job/'results').glob('*.tar.gz'))
        revised=original.with_name('batch_0_task_000000000_abcdef_12345_1795517999.tar.gz')
        revised.write_bytes(b'corrupt archive')
        result_path=self.job/'results/batch_000000_task_000000000.csv'
        result_path.write_text(result_path.read_text().replace(original.name,revised.name))
        argv=[sys.executable,str(ROOT/'implementation/slurmy-sync.py'),self.identifier,'--host','fixture','--incremental','--output',str(folder)]
        failed=subprocess.run(argv,cwd=self.root,env={**os.environ,**self.environment},capture_output=True,text=True)
        self.assertNotEqual(failed.returncode,0)
        self.assertEqual(next(folder.glob('.*_downloaded-pairs.json')).read_text(),record)
        self.assertEqual(self.folders(folder),['Archive-demo-1'])
        with tarfile.open(revised,'w:gz') as archive:
            data=b'revised output\n';member=tarfile.TarInfo('task_000000000_abcdef.solver.log');member.size=len(data);archive.addfile(member,io.BytesIO(data))
        self.run_engine('default',folder,incremental=True)
        self.assertEqual(len(self.summary_rows(folder,'default')),1)

    def test_debug_incremental_is_rejected_before_connecting(self):
        result=subprocess.run([sys.executable,str(ROOT/'implementation/slurmy-sync.py'),self.identifier,'--debug','--incremental','--host','missing'],capture_output=True,text=True)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('cannot be combined',result.stderr)

    @unittest.skipUnless(importlib.util.find_spec('rich'),'Rich is optional')
    def test_interactive_cli_selects_from_real_lists_and_downloads(self):
        output=self.root/'interactive'
        result=subprocess.run([sys.executable,str(ROOT/'web-app/download.py'),'--interactive','--host','fixture','--output',str(output)],
                              env={**os.environ,**self.environment},input='3\n1\n',capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        self.assertIn('Download Mode',result.stdout);self.assertIn('Archive demo (1)',result.stdout)
        self.assertEqual(len(list(output.glob('*.zip'))),2)

    def test_latest_cli_uses_the_same_dispatch_selection(self):
        output=self.root/'latest'
        result=subprocess.run([sys.executable,str(ROOT/'web-app/download.py'),'--latest','--host','fixture','--output',str(output)],
                              env={**os.environ,**self.environment},capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        self.assertEqual(len(list(output.glob('*.tgz'))),3)
