"""Check a SLURM reservation before a job is dispatched with it."""
from __future__ import annotations

from datetime import datetime
import re
import shlex
import subprocess

import site_config
from ssh_transport import run_ssh, ssh_command


def parse(text: str) -> dict:
    """The fields of `scontrol -o show reservation NAME` (one line of KEY=VALUE)."""
    return dict(re.findall(r'(\w+)=(\S*)', text))


def listed(value: str) -> list[str]:
    return [item for item in (value or '').split(',') if item and item != '(null)']


def assess(fields: dict, user: str, account: str, partition: str, now: datetime | None = None) -> dict:
    """Problems that stop a job from using the reservation (errors) and ones worth knowing
    (warnings), from the reservation's own fields."""
    now = now or datetime.now()
    errors, warnings = [], []
    def when(key):
        try:
            return datetime.fromisoformat(fields.get(key, ''))
        except ValueError:
            return None
    start, end = when('StartTime'), when('EndTime')
    name = fields.get('ReservationName', 'The reservation')
    if end and end <= now:
        errors.append(f'{name} ended at {end:%Y-%m-%d %H:%M}.')
    elif start and start > now:
        warnings.append(f'{name} starts at {start:%Y-%m-%d %H:%M}; the job will wait until then.')
    users, accounts = listed(fields.get('Users', '')), listed(fields.get('Accounts', ''))
    # A job may use the reservation if its user or its account is admitted. Users can also
    # be listed as exclusions (-name), admitting everyone else.
    included = [name for name in users if not name.startswith('-')]
    excluded = [name[1:] for name in users if name.startswith('-')]
    if users or accounts:
        user_ok = user in included or (users and not included and user not in excluded)
        account_ok = (account or 'default') in accounts
        if user in excluded:
            user_ok = False
        if not (user_ok or account_ok):
            who = [f'users {", ".join(users)}'] if users else []
            who += [f'accounts {", ".join(accounts)}'] if accounts else []
            errors.append(f'{name} is only for {" and ".join(who)}; you are {user or "unknown"}'
                          f'{f" with account {account}" if account else " with the default account"}.')
    reserved = fields.get('PartitionName', '')
    if partition and reserved and reserved != '(null)' and reserved != partition:
        warnings.append(f'{name} is for partition {reserved}, but this workflow uses {partition}.')
    state = fields.get('State', '')
    return dict(name=name, state=state, start=fields.get('StartTime', ''), end=fields.get('EndTime', ''),
                errors=errors, warnings=warnings)


def check(host: str, reservation: str, account: str = '', partition: str = '', timeout: float = 20) -> dict:
    """Look the reservation up on the cluster and assess it for this user."""
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', reservation or ''):
        return dict(name=reservation, errors=[f'"{reservation}" is not a valid reservation name.'], warnings=[])
    command = 'printf "%s\\n" "${USER:-$(id -un)}"; scontrol -o show reservation ' + shlex.quote(reservation)
    try:
        result = run_ssh(ssh_command(host, command),
                         capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f'Could not check the reservation on {site_config.shown(host)}: {exc}') from exc
    if result.returncode == 255:
        raise RuntimeError(f'Could not connect to {site_config.shown(host)} to check the reservation.')
    user, _, rest = result.stdout.partition('\n')
    fields = parse(rest)
    if result.returncode or not fields.get('ReservationName'):
        return dict(name=reservation, errors=[f'Reservation {reservation} was not found on {site_config.shown(host)}.'], warnings=[])
    return assess(fields, user.strip(), account, partition)
