"""Location choices keep identical local/remote absolute paths distinct."""
import _bootstrap  # noqa: F401
from pathlib import Path
import subprocess,unittest


class ClusterSourceUITests(unittest.TestCase):
    def test_plain_absolute_display_roundtrips_location_and_legacy_sources(self):
        source=(Path(__file__).parent.parent/'slurmy_web/static/builder.js').read_text()
        helpers=source[source.index(' function clusterDisplay('):source.index(' function fill(')]
        code="const assert=require('node:assert/strict');const document={body:{dataset:{tptpVersion:'TPTP-v10.0.0',tptpRoot:'/shared/TPTP'}}};const shortPath=x=>x.replace(/^\/slurmy\//,'slurmy:');"+helpers+r'''
const input={value:'',_sourceSelect:{get value(){return /^(tptp:\/\/|cluster:)/.test(input.value.trim())?'cluster':'local';}}};
setSourceValue(input,'tptp://TPTP-v9.2.1/Problems/SET/*.p');
assert.equal(input.value,'cluster:/shared/TPTP/TPTP-v9.2.1/Problems/SET/*.p');
assert.equal(input._sourceSelect.value,'cluster');
assert.equal(sourceValue(input),input.value);
setSourceValue(input,'cluster:/projects/team/*.p');
assert.equal(input.value,'cluster:/projects/team/*.p');assert.equal(sourceValue(input),'cluster:/projects/team/*.p');
setSourceValue(input,'/projects/team/*.p');
assert.equal(input._sourceSelect.value,'local');assert.equal(input.value,'local:/projects/team/*.p');assert.equal(sourceValue(input),'/projects/team/*.p');
setSourceValue(input,'cluster:/projects/team/*.p');
setSourceValue(input,'local:/projects/team/*.p');
assert.equal(input._sourceSelect.value,'local');assert.equal(input.value,'local:/projects/team/*.p');assert.equal(sourceValue(input),'/projects/team/*.p');
setSourceValue(input,'/slurmy/example/*.p');assert.equal(input.value,'slurmy:example/*.p');assert.equal(sourceValue(input),'slurmy:example/*.p');
setSourceValue(input,'../problems/*.p');assert.equal(input.value,'../problems/*.p'); // Only absolute paths are marked.
input.value='/typed/*.p';assert.equal(sourceValue(input),'/typed/*.p');
input.value='tptp://TPTP-v10.0.0/Problems/SET/*.p';assert.equal(sourceValue(input),'cluster:/shared/TPTP/TPTP-v10.0.0/Problems/SET/*.p');
const plain={value:''};setSourceValue(plain,'cluster:/projects/*.p');assert.equal(plain.value,'/projects/*.p'); // The local backend has no cluster.
document.body.dataset.tptpRoot='/Users/me/TPTP';
assert.equal(clusterDisplay('tptp://TPTP-v10.0.0/Problems/SET/*.p'),'/Users/me/TPTP/TPTP-v10.0.0/Problems/SET/*.p');
'''
        subprocess.run(['node','-e',code],check=True,capture_output=True,text=True)
