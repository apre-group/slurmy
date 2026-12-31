"""Make code and shared test fixtures importable in direct discovery."""
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT / "implementation", ROOT / "web-app", ROOT / "implementation/tests", ROOT / "web-app/tests", Path(__file__).resolve().parent):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
# Tests use a fictional cluster (implementation/tests/fixtures/site.json), never the
# user's own site file.
os.environ['SLURMY_SITE'] = str(ROOT / 'implementation/tests/fixtures/site.json')
for name in ('SLURMY_HOST', 'SLURMY_PARTITION', 'SLURMY_ACCOUNT', 'SLURMY_RESERVATION', 'SLURMY_TPTP_ROOT'):
    os.environ.pop(name, None)
# Never write into the real web-app/.state (operations, hardware cache, settings).
import atexit, shutil, tempfile
_STATE = tempfile.mkdtemp(prefix='slurmy-test-state-')
atexit.register(shutil.rmtree, _STATE, True)
os.environ.setdefault('SLURMY_STATE_DIR', _STATE)


def runs(program):
    """Whether this computer can run PROGRAM. The bundled runsolver is for x86-64 Linux."""
    import subprocess
    try:
        return subprocess.run([str(program), '--help'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10).returncode in (0, 1)
    except (OSError, subprocess.TimeoutExpired):
        return False
