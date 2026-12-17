"""Remote sources may live anywhere readable, without being uploaded as local files."""
import _bootstrap  # noqa: F401
import csv,json,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import slurmy_archives as archives
from slurmy import COLUMNS,read_pairs,shared_axiom_root
from prepare_axioms import prepare


class ClusterPathTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.problem=self.root/"problem with spaces+'$(literal).p";self.problem.write_text('% example')
        self.axiom=self.root/'custom.ax';self.axiom.write_text('% axiom')
        actual=subprocess.run
        def ssh(command,**kwargs):
            self.assertEqual(command[0],'ssh')
            return actual([sys.executable,'-',command[-1]],**kwargs)
        self.mock=patch.object(archives.subprocess,'run',side_effect=ssh);self.mock.start();self.addCleanup(self.mock.stop)

    def test_remote_browse_and_grouped_globs_outside_tptp(self):
        child=self.root/'child';child.mkdir()
        listing=archives.browse_cluster_paths(str(self.root),'cluster-test')
        self.assertEqual(listing['directory'],str(self.root))
        self.assertIn(self.problem.name,[entry['name'] for entry in listing['items']])
        pattern='cluster:'+str(self.root/'*.p')
        matches=archives.expand_cluster_paths_many([pattern,pattern],'cluster-test')
        self.assertEqual(matches,{pattern:['tptp:'+str(self.problem)]})
        sources=archives.expand_axiom_source('cluster:'+str(self.root/'*.ax'),'cluster-test')
        self.assertEqual(sources,[(Path('tptp:'+str(self.axiom)),Path('custom.ax'))])

    def test_pairs_cli_expands_cluster_globs_from_globs_file(self):
        import importlib.util
        spec=importlib.util.spec_from_file_location('cluster_pairs',Path(__file__).parent.parent/'slurmy-pairs.py')
        pairs=importlib.util.module_from_spec(spec);spec.loader.exec_module(pairs)
        workflow=self.root/'workflow';workflow.mkdir()
        configs=workflow/'solvers.csv'
        columns=[c for c in COLUMNS if c!='problem']
        with configs.open('w',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=columns);writer.writeheader()
            writer.writerow(dict(solver_name='test',command='/bin/true',solver_directory=str(self.root),wc_limit=1,cpu_limit=1,mem_limit='1MiB',cores=1,threads_per_core=1,cpus='auto'))
        globs=workflow/'problem-globs.txt';globs.write_text('cluster:'+str(self.root/'*.p')+'\n')
        output=workflow/'pairs.csv'
        argv=['slurmy-pairs.py','--configurations',str(configs),'--problem-globs-file',str(globs),'--output',str(output)]
        with patch.object(sys,'argv',argv),patch.dict('os.environ',{'SLURMY_HOST':'cluster-test'}):
            self.assertEqual(pairs.main(),0)
        with output.open(newline='') as stream:
            self.assertEqual([row['problem'] for row in csv.DictReader(stream)],['tptp:'+str(self.problem)])

    def test_symlink_navigation_can_leave_the_initial_directory(self):
        outside=self.root/'outside';outside.mkdir();(outside/'other.p').write_text('')
        start=self.root/'start';start.mkdir();(start/'link').symlink_to(outside,target_is_directory=True)
        listing=archives.browse_cluster_paths(str(start/'link'),'cluster-test')
        self.assertEqual(listing['items'][0]['name'],'other.p')

    def test_missing_and_invalid_cluster_paths_report_errors(self):
        for value in ('relative/*.p','/tmp/bad\npath'):
            with self.assertRaises(ValueError):archives.cluster_path(value)
        with self.assertRaisesRegex(ValueError,'does not exist'):
            archives.browse_cluster_paths(str(self.root/'missing'),'cluster-test')
        with self.assertRaisesRegex(ValueError,'No cluster problems matched'):
            archives.expand_cluster_paths_many(['cluster:'+str(self.root/'missing*.p')],'cluster-test')

    def test_core_preserves_arbitrary_remote_problem_and_custom_axioms(self):
        rows=self.root/'pairs.csv'
        row=dict(solver_name='test',command='/bin/true',solver_directory=str(self.root),problem='tptp:/projects/team/problem.p',wc_limit=1,cpu_limit=1,mem_limit='1MiB',cores=1,threads_per_core=1,cpus='auto')
        with rows.open('w') as stream:
            writer=csv.DictWriter(stream,fieldnames=COLUMNS);writer.writeheader();writer.writerow(row)
        task=read_pairs(rows)[0]
        self.assertTrue(task['remote_problem']);self.assertEqual(task['problem'],'/projects/team/problem.p')
        job=self.root/'job';job.mkdir();(job/'axiom-paths.json').write_text(json.dumps([['tptp:'+str(self.axiom),'custom.ax']]))
        prepare(job)
        self.assertEqual((job/'rootfs/.slurmy-tptp/Axioms/custom.ax').read_text(),'% axiom')
        globs=self.root/'axiom-globs.txt';globs.write_text('cluster:/projects/data/TPTP/Axioms/**/*.ax\n')
        self.assertEqual(shared_axiom_root(globs),'/projects/data/TPTP')
