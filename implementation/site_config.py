"""This installation's site settings: the cluster's SSH host, partition, REST API and
shared TPTP location, and its scheduling policy.

They are kept outside the repository, in ~/.config/slurmy/site.json (or the file named by
$SLURMY_SITE), so that the repository holds no details of any particular cluster. See
site.example.json in the repository root. Environment variables (SLURMY_HOST,
SLURMY_PARTITION, SLURMY_ACCOUNT, SLURMY_RESERVATION, SLURMY_TPTP_ROOT) override the file.

    python3 implementation/site_config.py ssh_host      # prints one setting
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

# Every setting, with its value when the site file does not give one.
DEFAULTS = {
    'ssh_host': '',                       # SSH alias of the cluster; empty: run on this computer
    'partition': '',                      # default SLURM partition
    'account': '',                        # default SLURM account (empty: the cluster's default)
    'reservation': '',                    # default SLURM reservation
    'rest_url': '',                       # SLURM REST API server, e.g. http://slurmapi.example.org:6820
    'rest_api_version': 'v0.0.40',        # SLURM REST API version
    'tptp_root': '',                      # folder on the cluster holding TPTP-vX.Y.Z versions
    'tptp_legacy_roots': [],              # older TPTP locations still found in job paths
    'default_account_submit_limit': None, # submitted-task limit of the default account, if known
}
ENVIRONMENT = {'ssh_host': 'SLURMY_HOST', 'partition': 'SLURMY_PARTITION', 'account': 'SLURMY_ACCOUNT',
               'reservation': 'SLURMY_RESERVATION', 'tptp_root': 'SLURMY_TPTP_ROOT'}


def path() -> Path:
    return Path(os.environ.get('SLURMY_SITE') or Path.home() / '.config' / 'slurmy' / 'site.json').expanduser()


def load() -> dict:
    """The site settings, without environment overrides."""
    values = dict(DEFAULTS)
    try:
        data = json.loads(path().read_text(encoding='utf-8'))
    except FileNotFoundError:
        return values
    except (OSError, ValueError) as exc:
        print(f'Slurmy: ignoring the unreadable site file {path()}: {exc}', file=sys.stderr)
        return values
    if isinstance(data, dict):
        for key, default in DEFAULTS.items():
            value = data.get(key, default)
            if default is None:
                valid = value is None or (isinstance(value, int) and not isinstance(value, bool) and value > 0)
            else:
                valid = isinstance(value, type(default))
            if valid:
                values[key] = value
    return values


def get(key: str, environment: bool = True):
    """One setting; for those listed in ENVIRONMENT, a set environment variable wins."""
    if environment and key in ENVIRONMENT and os.environ.get(ENVIRONMENT[key]):
        return os.environ[ENVIRONMENT[key]]
    return load()[key]


def ssh_host() -> str:
    """The default SSH host; 'local' (this computer) when none is configured."""
    return get('ssh_host') or 'local'


def shown(host: str) -> str:
    """HOST in messages. Commands and stored data use the SSH alias itself, and so do messages about other clusters than
    the one in the site file, to tell them apart."""
    if host == 'local':
        return 'this computer'
    return 'the SLURM cluster' if not host or host == get('ssh_host') else f'the SLURM cluster {host}'


if __name__ == '__main__':
    if len(sys.argv) != 2 or sys.argv[1] not in DEFAULTS:
        raise SystemExit('Usage: site_config.py ' + '|'.join(DEFAULTS))
    value = get(sys.argv[1])
    print('' if value is None else ' '.join(value) if isinstance(value, list) else value)
