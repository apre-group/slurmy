"""StarExec exports mirror the supplied archives without changing other downloads."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import argparse
import csv
import contextlib
import shutil
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from starexec_export import FIELDS, counts, export, job_number, summary_row
from remote_export import RESULT_FIELDS


class StarExecExportTests(unittest.TestCase):
    def fixture(self, root, stdout=None, combined=None):
        """A job's folder on the cluster: four pairs, one of them unfinished."""
        job=root/'test-job';(job/'results').mkdir(parents=True)
        (job/'metadata.json').write_text(json.dumps(dict(job_name='test',task_count=4)))
        with (job/'manifest.jsonl').open('w') as manifest:
            for task,problem,status,szs in [(0,'/shared/old-TPTP/TPTP-v9.2.1/Problems/SET/SET002+3.p','ok','Theorem'),
                                            (1,'/shared/old-TPTP/TPTP-v9.2.1/Problems/SET/SET002^3.p','time-limit',''),
                                            (2,'/local/a/local_name.p','',''),(3,'/local/b/local_name.p','solver-error','Error')]:
                manifest.write(json.dumps(dict(task_id=task,problem=problem,solver='Vampire_config',cpu_limit=1))+'\n')
                if task==2:continue
                archive=f'batch_0_task_{task:09d}_ab.tar.gz'
                row={**dict.fromkeys(RESULT_FIELDS,''),**dict(task_id=str(task),complete='true',status=status,szs_status=szs,szs_output='Proof' if task==0 else '',
                     cpu_seconds='1.25',wall_seconds='2.5',max_memory_kib='2048',archive=archive)}
                with (job/f'results/batch_000000_task_{task:09d}.csv').open('w',newline='') as stream:
                    writer=csv.DictWriter(stream,fieldnames=RESULT_FIELDS);writer.writeheader();writer.writerow(row)
                logs={'solver':stdout if stdout is not None else b'% SZS status Theorem\n0.10/0.20\tpre-timestamped\nproof\n',
                      'solver-stderr':b'error diagnostic\n','postprocessor':b'SZS data status=Theorem\n'}
                if combined is not None:logs['solver-combined']=combined
                with tarfile.open(job/'results'/archive,'w:gz') as target:
                    for kind,content in logs.items():
                        member=tarfile.TarInfo(f'task_{task:09d}_ab.{kind}.log');member.size=len(content);target.addfile(member,io.BytesIO(content))
        return job

    def export(self, job, task_ids=None):
        """(folder, names) of the ZIPs written in the job's folder."""
        with contextlib.redirect_stdout(io.StringIO()) as output:
            result=export(job,task_ids)
        self.output=output.getvalue()
        return result

    def test_schema_units_filenames_and_outputs_match_reference_layout(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.fixture(Path(folder));target,names=self.export(job)
            self.assertEqual(counts(target/names[0]),(3,4))
            prefix='Job'+str(job_number('test-job'))
            self.assertEqual(names,(prefix+'_info.zip',prefix+'_output.zip'))
            with zipfile.ZipFile(target/names[0]) as z:
                self.assertEqual(z.namelist(),[prefix+'/'+prefix+'_info.csv'])
                reader=csv.DictReader(io.StringIO(z.read(z.namelist()[0]).decode()))
                self.assertEqual(tuple(reader.fieldnames),FIELDS);rows=list(reader)
            self.assertEqual(rows[0]['benchmark'],'Problems/SET/SET002+3.p')
            self.assertEqual(rows[1]['benchmark'],'Problems/SET/SET002^3.p')
            self.assertEqual(rows[0]['memory usage'],'2097152')
            self.assertEqual(rows[0]['SZSResult'],'THM-Prf')
            self.assertEqual(rows[1]['status'],'timeout (cpu)')
            self.assertEqual(rows[2]['status'],'incomplete');self.assertEqual(rows[2]['SZSStatus'],'-')
            self.assertEqual(rows[3]['status'],'error');self.assertNotEqual(rows[2]['benchmark'],rows[3]['benchmark'])
            self.assertEqual(rows[0]['expected'],'--')
            with zipfile.ZipFile(target/names[1]) as z:
                self.assertEqual(len(z.namelist()),3)
                name=prefix+'_output/Problems/SET/Vampire_config___Vampire_config/SET002+3.p/0.txt'
                text=z.read(name).decode()
                self.assertIn('1.25/2.5\t% SZS status Theorem',text)
                self.assertIn('0.10/0.20\tpre-timestamped',text)
                self.assertNotIn('stderr follows stdout',text);self.assertIn('error diagnostic',text)
                self.assertNotIn('Slurmy export:',text)
                self.assertFalse(text.endswith('EOF\n'))
            self.assertIn('Warning: 3 solver-problem pairs have separate stdout and stderr logs',self.output)
            # Only the two ZIPs are made, none of the standard download's files.
            self.assertEqual(sorted(p.name for p in target.iterdir() if not p.name.startswith('.')),sorted(names))
            self.assertEqual([p.name for p in (job/'exports').iterdir()],['starexec'])
            # Repeating reuses them; asking for some pairs makes ZIPs of those only.
            self.assertEqual(self.export(job),(target,names));self.assertIn('reusing the existing files',self.output)
            part,_=self.export(job,{3,1})
            self.assertEqual((part.name,counts(part/names[0])),('incremental',(2,2)))
            with zipfile.ZipFile(part/names[1]) as z:self.assertEqual([Path(n).name for n in z.namelist()],['1.txt','3.txt'])
            self.assertEqual(counts(target/names[0]),(3,4))

    def test_custom_status_preserves_starexec_semantics(self):
        row = summary_row(dict(complete='true', status='custom status', execution_status='memory-limit'), 'problem')
        self.assertEqual(row['status'], 'memout')

    def test_native_eof_and_space_separated_timestamps_are_preserved(self):
        native=b'0.00/0.01   # SZS status Theorem\n0.00/0.01\t# SZS output start CNFRefutation\n0.01/0.02\tEOF\n'
        with tempfile.TemporaryDirectory() as folder:
            target,names=self.export(self.fixture(Path(folder),stdout=native))
            with zipfile.ZipFile(target/names[1]) as archive:
                for name in archive.namelist():
                    text=archive.read(name)
                    self.assertTrue(text.startswith(native.splitlines(keepends=True)[0]))
                    self.assertTrue(text.endswith(b'0.01/0.02\tEOF\n'))
                    self.assertEqual(text.count(b'EOF\n'),1)
                    self.assertIn(b'error diagnostic\n',text)
                    self.assertNotIn(b'Slurmy export:',text)
                    self.assertNotIn(b'stderr follows stdout',text)

    def test_theorem_cnfrefutation_codes_are_explicit_registry_lookups(self):
        row=summary_row(dict(complete='true',status='ok',szs_status='Theorem',szs_output='CNFRefutation'),'problem')
        self.assertEqual((row['SZSResult'],row['SZSOutput'],row['SZSStatus']),('THM-CRf','CRf','THM'))

    def test_live_combined_stream_is_exported_verbatim_without_appending_stderr_again(self):
        native = b'0.00/0.01\tearly stderr diagnostic\n0.10/1.00\tstdout\n0.10/1.01\tEOF\n'
        with tempfile.TemporaryDirectory() as folder:
            target,names=self.export(self.fixture(Path(folder),combined=native))
            self.assertNotIn('Warning',self.output)
            with zipfile.ZipFile(target/names[1]) as archive:
                for name in archive.namelist():
                    self.assertEqual(archive.read(name),native)

    def test_failed_export_keeps_previous_zips_and_removes_the_old_two_step_files(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.fixture(Path(folder));(job/'exports/starexec').mkdir(parents=True)
            old=job/'exports/starexec/test_solver-stdout.tgz';old.write_bytes(b'old')
            target,names=self.export(job);before={n:(target/n).read_bytes() for n in names}
            self.assertFalse(old.exists())
            next((job/'results').glob('*.tar.gz')).write_bytes(b'broken archive')
            with self.assertRaises(tarfile.TarError):self.export(job)
            self.assertEqual({n:(target/n).read_bytes() for n in names},before)

    def test_missing_measurements_and_memory_limit_are_not_marked_solved(self):
        row=summary_row(dict(complete='true',status='memory-limit'), 'Problems/local/test.p')
        self.assertEqual(row['status'],'memout');self.assertEqual(row['result'],'--');self.assertEqual(row['memory usage'],'0.0')

    def test_cli_packages_once_and_keeps_formats_separate(self):
        spec=importlib.util.spec_from_file_location('starexec_sync_test',Path(__file__).parent.parent/'slurmy-sync.py')
        sync=importlib.util.module_from_spec(spec);spec.loader.exec_module(sync)
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            def fetch(args,job_id,stage,**options):
                self.assertEqual(job_id,'test-job');self.assertTrue(options['starexec'])
                ready,names=export(self.fixture(root),None);stage.mkdir(parents=True)
                for name in names:shutil.copy(ready/name,stage/name)
                return list(names),{}
            args=sync.build_parser().parse_args(['test-job','--starexec','--output',str(root/'out')])
            with patch.object(sync,'resolve_job_id',return_value='test-job') as resolve,patch.object(sync,'fetch_export',side_effect=fetch) as transfer, \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(sync.download_loop(args),0)
            resolve.assert_called_once();transfer.assert_called_once()
            self.assertEqual(len(list((root/'out').glob('*.zip'))),2)
            with self.assertRaises(SystemExit):sync.build_parser().parse_args(['--verbose','--starexec'])
