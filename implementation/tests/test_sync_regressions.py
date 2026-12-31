"""Download correctness regressions; all SSH and transfers are local fakes."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
from contextlib import redirect_stdout
import csv
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from remote_export import RESULT_FIELDS

spec = importlib.util.spec_from_file_location('sync_regressions_cli', Path(__file__).parent.parent/'slurmy-sync.py')
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)


class SyncRegressions(unittest.TestCase):
    def test_appended_postprocess_fields_survive_verbose_reader(self):
        for kind in ('csv', 'jsonl', 'tsv'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                (root / 'results').mkdir()
                row = dict.fromkeys(RESULT_FIELDS, '')
                row.update(task_id='0', complete='true', status='ok',
                           postprocess_data=json.dumps({'status': 'sat', 'metric': 'quoted,value'}),
                           postprocess_return_code='0', postprocess_error='diagnostic', postprocess_status='sat')
                path = root / 'results' / ('pair.' + kind)
                if kind == 'jsonl':
                    path.write_text(json.dumps(row) + '\n')
                else:
                    with path.open('w', newline='') as stream:
                        writer = csv.DictWriter(stream, fieldnames=RESULT_FIELDS,
                                                delimiter='\t' if kind == 'tsv' else ',')
                        writer.writeheader()
                        writer.writerow(row)
                record = sync.read_result_records(root)[0]
                for key in RESULT_FIELDS[17:]:
                    self.assertEqual(record[key], row[key])

    def test_job_id_rejected_before_ssh_or_shell_expansion(self):
        for value in ('$(touch marker)', 'job;true', 'a b', '../job', ''):
            with self.subTest(value=value), patch.object(sync.subprocess, 'run') as run:
                with self.assertRaises(sync.SyncError):
                    sync.resolve_job_id('unused', value, 1)
                run.assert_not_called()

    def test_optional_job_id_is_one_quoted_remote_argument(self):
        for value in (None, 'job-1_2'):
            with patch.object(sync.shutil, 'which', return_value='/usr/bin/ssh'), \
                    patch.object(sync.subprocess, 'run', return_value=SimpleNamespace(
                        returncode=0, stdout=b'job-1_2\n', stderr=b'')) as run:
                self.assertEqual(sync.resolve_job_id('unused', value, 1), 'job-1_2')
                import shlex
                self.assertEqual(shlex.split(run.call_args.args[0][-1]), ['bash', '-s', '--', value or ''])

    def test_saved_status_and_legacy_stderr_status_are_counted(self):
        for kind in ('csv', 'tsv', 'jsonl'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                (root/'results').mkdir()
                (root/'metadata.json').write_text(json.dumps({'task_count': 2}))
                rows = []
                for task in (0, 1):
                    row = dict.fromkeys(RESULT_FIELDS, '')
                    row.update(task_id=str(task), complete='true', status='ok', archive=f'{task}.tar.gz',
                               szs_status='Theorem' if task == 0 else '')
                    rows.append(row)
                    with tarfile.open(root/f'results/{task}.tar.gz', 'w:gz') as archive:
                        # Saved status must take precedence over stale archived text.
                        data = b'% SZS status Satisfiable\n' if task == 0 else b'% SZS status Theorem\n'
                        member = tarfile.TarInfo(f'task_{task:09d}_ab.solver-stderr.log')
                        member.size = len(data)
                        archive.addfile(member, io.BytesIO(data))
                target = root/f'results/result.{kind}'
                if kind == 'jsonl':
                    target.write_text('\n'.join(json.dumps({**r, 'complete': True}) for r in rows))
                else:
                    with target.open('w', newline='') as stream:
                        writer = csv.DictWriter(stream, fieldnames=RESULT_FIELDS,
                                                delimiter='\t' if kind == 'tsv' else ',')
                        writer.writeheader(); writer.writerows(rows)
                summary = sync.build_summary(host='local', job_id='test', destination=root,
                                             changed_paths=0, iteration=1, cache=sync.ArchiveStatusCache())
                self.assertEqual(summary['solved_tasks'], 2)
                self.assertEqual(summary['szs_status_counts'], {'Theorem': 2})

    def test_failed_download_keeps_old_files_and_another_job_gets_its_own_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)/'standard'/'Run'
            args = SimpleNamespace(host='testcluster', job_id='job', output=str(root), root=folder, ssh_timeout=1,
                                   follow=False, incremental=False, debug=False, starexec=False, interval=5)
            state = dict(name='Old', fail=False, pairs={'0': 'a'})
            def fetch(arguments, job_id, stage, **options):
                if state['fail']:
                    raise sync.SyncError('interrupted')
                if options['skip_unchanged'] and options['delivered'] == state['pairs']:
                    return None
                stage.mkdir(parents=True, exist_ok=True)
                names = [f"{state['name']}_results-summary.csv", f"{state['name']}_solver-stdout.tgz", f"{state['name']}_solver-stderr.tgz"]
                for filename in names:
                    (stage/filename).write_text('complete\ntrue\n' if filename.endswith('.csv') else job_id)
                return names, dict(state['pairs'])
            with patch.object(sync, 'resolve_job_id', side_effect=lambda host, job, timeout: job), \
                    patch.object(sync, 'fetch_export', side_effect=fetch), redirect_stdout(io.StringIO()):
                self.assertEqual(sync.download_loop(args), 0)
                visible = lambda path: {p.name: p.read_bytes() for p in path.iterdir() if not p.name.startswith('.')}
                original = visible(root)
                state.update(name='New', fail=True, pairs={'0': 'a', '1': 'b'})
                with self.assertRaisesRegex(sync.SyncError, 'interrupted'):
                    sync.download_loop(args)
                self.assertEqual(visible(root), original)
                self.assertEqual(sorted(p.name for p in root.parent.iterdir()), ['Run'])
                state['fail'] = False
                self.assertEqual(sync.download_loop(args), 0)
                self.assertEqual(set(visible(root)), {'New_results-summary.csv', 'New_solver-stdout.tgz', 'New_solver-stderr.tgz'})
                kept, = [p for p in root.parent.iterdir() if p.name != 'Run']
                self.assertEqual(visible(kept), original)
                # Another job with the same name downloads to Run_<its ID>, never into this job's folder.
                other = SimpleNamespace(**{**vars(args), 'job_id': 'other-job'})
                self.assertEqual(sync.download_loop(other), 0)
                self.assertTrue((root.parent/'Run_other-job').is_dir())
                self.assertEqual(visible(root)['New_solver-stdout.tgz'], b'job')


if __name__ == '__main__':
    unittest.main()
