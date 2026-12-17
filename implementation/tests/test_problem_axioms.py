"""StarExec's dirname(problem) convention works without editing the wrapper."""
import _bootstrap  # noqa: F401
import json,os,subprocess,tempfile,unittest
from pathlib import Path
from problem_axioms import prepare


class AdjacentAxiomTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name);self.job=self.root/'job';self.job.mkdir()
        self.original=self.root/'source';self.original.mkdir()
        self.name="SET002+3_with spaces.p"
        (self.original/self.name).write_text("include('Axioms/SET001-0.ax').\n")
        self.staged=self.job/'rootfs'/str(self.original).lstrip('/')
        self.staged.mkdir(parents=True)
        (self.staged/self.name).write_bytes((self.original/self.name).read_bytes())
        self.axioms=self.root/'selected collection/Axioms';self.axioms.mkdir(parents=True)
        (self.axioms/'SET001-0.ax').write_text('selected axiom')
        (self.job/'metadata.json').write_text(json.dumps({'default_axiom_root':str(self.axioms.parent)}))
        self.tasks=[{'problem':str(self.original/self.name),'remote_problem':False}]
        self.manifest()

    def manifest(self):
        (self.job/'manifest.jsonl').write_text(''.join(json.dumps(task)+'\n' for task in self.tasks))

    def test_unchanged_starexec_wrapper_uses_selected_shared_axioms(self):
        wrapper=self.root/'run_E'
        wrapper.write_text('''#!/bin/bash
export TPTP=$(dirname "$1")
cat "$TPTP/Axioms/SET001-0.ax"
''')
        content=wrapper.read_bytes()
        problem=self.staged/self.name
        before=subprocess.run(['bash',str(wrapper),str(problem)],capture_output=True,text=True)
        self.assertNotEqual(before.returncode,0)
        self.assertEqual(prepare(self.job),1)
        after=subprocess.run(['bash',str(wrapper),str(problem)],capture_output=True,text=True,check=True)
        self.assertEqual(after.stdout,'selected axiom')
        self.assertEqual(wrapper.read_bytes(),content)
        self.assertFalse((self.original/'Axioms').exists())
        self.assertEqual(problem.name,self.name)
        self.assertEqual(prepare(self.job),0)

    def test_custom_axioms_take_precedence_and_work_on_resume(self):
        custom=self.job/'rootfs/.slurmy-tptp/Axioms';custom.mkdir(parents=True)
        (custom/'SET001-0.ax').write_text('custom selection')
        prepare(self.job)
        self.assertEqual((self.staged/'Axioms/SET001-0.ax').read_text(),'custom selection')
        self.assertEqual(prepare(self.job),0)

    def test_existing_neighbors_are_not_replaced(self):
        for kind in ('directory','broken link'):
            with self.subTest(kind=kind):
                target=self.staged/'Axioms'
                if kind=='directory':target.mkdir();(target/'kept').touch()
                else:target.symlink_to(self.root/'not present',target_is_directory=True)
                self.assertEqual(prepare(self.job),0)
                if kind=='directory':self.assertTrue((target/'kept').exists());(target/'kept').unlink();target.rmdir()
                else:self.assertTrue(target.is_symlink());target.unlink()

    def test_remote_problems_and_escaping_mirror_links_are_not_modified(self):
        self.tasks=[{'problem':str(self.original/self.name),'remote_problem':True}];self.manifest()
        self.assertEqual(prepare(self.job),0)
        self.assertFalse((self.original/'Axioms').exists())
        outside=self.root/'outside';outside.mkdir()
        alias=self.job/'rootfs/alias';alias.symlink_to(outside,target_is_directory=True)
        self.tasks=[{'problem':'/alias/problem.p','remote_problem':False}];self.manifest()
        self.assertEqual(prepare(self.job),0)
        self.assertFalse((outside/'Axioms').exists())
