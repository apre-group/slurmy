"""Download folders carry an exact host/job identity (their hidden record) for deletion."""
import _bootstrap  # noqa: F401
import json
from pathlib import Path
import tempfile
import unittest
from download_records import snapshots


def mark(path, host, job_id):
    path.mkdir(parents=True, exist_ok=True)
    (path/('.'+path.name+'_downloaded-pairs.json')).write_text(json.dumps(dict(host=host, job_id=job_id)))


class DownloadRecordTests(unittest.TestCase):
    def test_multiple_formats_and_dated_downloads_match_only_the_same_host_and_job(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/'job-results';root.mkdir()
            wanted=[]
            for name in ['standard/Name','standard/Name_2026-12-19_10-12-47','starexec/Name','debug/Name']:
                mark(root/name,'testcluster','job_123');wanted.append(root/name)
            mark(root/'standard'/'other','other-host','job_123')
            self.assertEqual(set(snapshots(root,'testcluster','job_123')),set(wanted))
            self.assertEqual(snapshots(root,'testcluster','different-job'),[])

    def test_corrupt_records_and_outside_paths_or_symlinks_are_not_deleted(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/'results';(root/'standard').mkdir(parents=True)
            outside=Path(folder)/'keep';mark(outside,'host','job')
            alias=root/'standard'/'alias';alias.symlink_to(outside,target_is_directory=True)
            broken=root/'standard'/'broken';broken.mkdir();(broken/'.broken_downloaded-pairs.json').write_text('bad json')
            registry=root/'.downloads';registry.mkdir()
            (registry/'outside.json').write_text(json.dumps(dict(host='host',job_id='job',destination=str(outside))))
            self.assertEqual(snapshots(root,'host','job'),[])
            self.assertTrue(outside.is_dir())

    def test_older_downloads_use_their_existing_identity(self):
        import hashlib
        import os
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);compact=root/'old-name';compact.mkdir()
            identity=root/('.slurmy-export-identity-'+hashlib.sha256(os.fsencode(compact)).hexdigest()+'.json')
            identity.write_text(json.dumps(dict(host='host',job_id='job')))
            verbose=root/'verbose'/'old-name';verbose.mkdir(parents=True)
            (verbose/'sync-metadata.json').write_text(json.dumps(dict(host='host',slurmy_job_id='job')))
            registered=root/'standard'/'registered';registered.mkdir(parents=True)
            (root/'.downloads').mkdir();(root/'.downloads'/'x.json').write_text(json.dumps(dict(host='host',job_id='job',destination=str(registered))))
            self.assertEqual(set(snapshots(root,'host','job')),{compact,verbose,registered})
            self.assertEqual(snapshots(root,'other','job'),[])

    def test_delete_cli_removes_registered_snapshots_only_after_remote_success(self):
        import contextlib
        import importlib.util
        import io
        import sys
        from types import SimpleNamespace
        from unittest.mock import patch
        spec=importlib.util.spec_from_file_location('download_cleanup_cli',Path(__file__).parents[1]/'slurmy-job.py')
        cli=importlib.util.module_from_spec(spec);spec.loader.exec_module(cli)
        with tempfile.TemporaryDirectory() as folder:
            snapshot=Path(folder)/'saved';snapshot.mkdir();(snapshot/'results').write_text('data')
            with patch.object(sys,'argv',['slurmy-job.py','delete','download-cleanup-fixture','--delete-local']), \
                 patch.object(cli,'snapshots',return_value=[snapshot]),patch('local_dispatch.stop'), \
                 patch('slurm_api.enabled',return_value=False),patch.object(cli.subprocess,'run',return_value=SimpleNamespace(returncode=0)), \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(),0)
            self.assertFalse(snapshot.exists())

    def test_deleted_snapshots_no_longer_offer_local_cleanup(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);path=root/'standard'/'saved';mark(path,'host','job')
            self.assertEqual(snapshots(root,'host','job'),[path])
            for item in path.iterdir():item.unlink()
            path.rmdir();self.assertEqual(snapshots(root,'host','job'),[])


if __name__ == '__main__':
    unittest.main()
