"""Slurmy's version, which is its latest GitHub release: the git tag vX.Y.Z of the release.

Nothing here is edited for a release. In a git clone the version comes from the tags. An archive
downloaded from GitHub has no tags; there git itself filled in the two values below when it made
the archive (export-subst in .gitattributes).
"""
from pathlib import Path
import re

import git_versions

ARCHIVE_VERSION = '$Format:%(describe:tags=true,match=v[0-9]*)$'
ARCHIVE_REVISION = '$Format:%h$'
REPO = Path(__file__).resolve().parent.parent
UNRELEASED = 'unreleased'


def version() -> str:
    """The release, e.g. 1.1.0; later commits are counted as git does, e.g. 1.1.0-3-ga6f1e32."""
    if ARCHIVE_VERSION.startswith(('$', '%')):  # a clone, or an archive made by a git before 2.35
        found = git_versions._output(REPO, 'describe', '--tags', '--match', 'v[0-9]*')
    else:
        found = ARCHIVE_VERSION
    return found.removeprefix('v') or UNRELEASED


def label() -> str:
    """The version for people to read, e.g. "1.1.0" or "1.1.0 + 3 commits"."""
    text = version()
    later = re.fullmatch(r'(.+)-(\d+)-g[0-9a-f]+', text)
    return f'{later[1]} + {later[2]} commit{"" if later[2] == "1" else "s"}' if later else text


def tag() -> str:
    """The latest release's git tag, e.g. v1.1.0, or ''."""
    text = re.sub(r'-\d+-g[0-9a-f]+$', '', version())
    return '' if text == UNRELEASED else 'v' + text


def revision() -> str:
    """The short commit identifier, or ''."""
    if not ARCHIVE_REVISION.startswith('$'):
        return ARCHIVE_REVISION
    found = git_versions._output(REPO, 'rev-parse', '--short', 'HEAD')
    return found if re.fullmatch(r'[0-9a-f]+', found) else ''
