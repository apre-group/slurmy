"""Where Slurmy keeps its files. Tests point these elsewhere, so always use them as places.STATE and places.REPO."""
import os
from pathlib import Path

from . import workflows

REPO = workflows.REPO
# The app's own records (operations, caches, settings).
STATE = Path(os.environ.get('SLURMY_STATE_DIR') or REPO / 'web-app/.state')
