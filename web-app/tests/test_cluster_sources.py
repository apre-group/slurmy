"""Location choices keep identical local/remote absolute paths distinct."""
import _bootstrap  # noqa: F401
from pathlib import Path
import subprocess,unittest


class ClusterSourceUITests(unittest.TestCase):
    def test_plain_absolute_display_roundtrips_location_and_legacy_sources(self):
        source=(Path(__file__).parent.parent/'slurmy_web/static/builder.js').read_text()
        helpers=source[source.index(' function clusterDisplay('):source.index(' function fill(')]
        code="const assert=require('node:assert/strict');const document={body:{dataset:{tptpVersion:'TPTP-v10.0.0',tptpRoot:'/share/datasets/TPTP'}}};"+helpers+r'''
const input={value:'',_sourceSelect:{value:'local'}};
setSourceValue(input,'tptp://TPTP-v9.2.1/Problems/SET/*.p');
assert.equal(input.value,'/share/datasets/TPTP/TPTP-v9.2.1/Problems/SET/*.p');
assert.equal(input._sourceSelect.value,'cluster');
assert.equal(sourceValue(input),'cluster:'+input.value);
setSourceValue(input,'cluster:/projects/team/*.p');
assert.equal(input.value,'/projects/team/*.p');assert.equal(sourceValue(input),'cluster:/projects/team/*.p');
setSourceValue(input,'/projects/team/*.p');
assert.equal(input._sourceSelect.value,'local');assert.equal(sourceValue(input),'/projects/team/*.p');
setSourceValue(input,'cluster:/projects/team/*.p');
setSourceValue(input,'local:/projects/team/*.p');
assert.equal(input._sourceSelect.value,'local');assert.equal(input.value,'/projects/team/*.p');assert.equal(sourceValue(input),'/projects/team/*.p');
document.body.dataset.tptpRoot='/Users/me/TPTP';
assert.equal(clusterDisplay('tptp://TPTP-v10.0.0/Problems/SET/*.p'),'/Users/me/TPTP/TPTP-v10.0.0/Problems/SET/*.p');
'''
        subprocess.run(['node','-e',code],check=True,capture_output=True,text=True)
