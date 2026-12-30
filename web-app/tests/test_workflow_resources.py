"""Workflow-level solver-problem pair resources seed new solvers; solvers can reset to them."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
from pathlib import Path
import unittest

STATIC = Path(__file__).parents[1] / 'slurmy_web'


class WorkflowResourceTests(unittest.TestCase):
    def test_each_solver_resources_section_has_a_reset_button(self):
        template = (STATIC / 'templates/new.html').read_text()
        limits = template[template.index('data-solver-section="limits"'):]
        self.assertIn('data-reset-resources>Reset to workflow solver-problem pair resources</button>', limits[:600])

    def test_builder_creates_saves_and_applies_workflow_resources(self):
        source = (STATIC / 'static/builder.js').read_text()
        template = (STATIC / 'templates/new.html').read_text()
        defaults = template.index('<details id="workflow-defaults"')
        self.assertIn('<summary><span>Workflow Defaults{% call help(', template[defaults:defaults+200])
        self.assertLess(defaults, template.index('id="workflow-postprocessing"'))
        for text in ("section.id='workflow-resources'", "$('#workflow-postprocessing').before(section)", "function updateWorkflowDefaults(){",
                     "data.pair_resources=workflowResourceValues();", "if(workflowResources)applyWorkflowResources(node);",
                     "const saved=initial.pair_resources;"):
            self.assertIn(text, source)


if __name__ == '__main__':
    unittest.main()
