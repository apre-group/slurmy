#!/usr/bin/env python3
"""Coordinate one user's Slurmy submissions on a shared SLURM login filesystem.

This runs on the cluster head node. The lock covers the queue snapshot and
sbatch itself, so simultaneous Slurmy submitters cannot both claim one slot.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time


JOB_ID = re.compile(r"[A-Za-z0-9._-]+\Z")
LIMIT_ERRORS = (
    "AssocMaxSubmitJobLimit", "AssocGrpSubmitJobsLimit",
    "QOSMaxSubmitJobPerUserLimit", "QOSMaxSubmitJobPerAccountLimit",
    "QOSGrpSubmitJobLimit", "QOSGrpSubmitJobsLimit",
    "job submit limit", "maximum number of submitted jobs",
)
LEASE_SECONDS = 45
OBSERVATION_SECONDS = 300
# A job without a maximum (0) asks for this many tasks: more than any job has batches. Its
# account's limit and fair share with the user's other jobs still apply.
NO_MAXIMUM = 10**9



def default_account_limit():
    """The default account's submitted-task limit, from the site file (via site-policy.json
    written next to this script when the job was prepared), if the site states one."""
    try:
        value = json.loads(Path(__file__).with_name('site-policy.json').read_text()).get('default_account_submit_limit')
    except (OSError, ValueError, AttributeError):
        try:  # Run from the repository (not a prepared job): read the site file directly.
            import site_config
            value = site_config.get('default_account_submit_limit')
        except ImportError:
            return None
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None

def command(argv: list[str], timeout: int = 20) -> subprocess.CompletedProcess[str]:
    if os.environ.get('SLURMY_API_BRIDGE') == '1' and argv[0] in {'squeue', 'sbatch'}:
        payload = dict(argv=argv)
        if argv[0] == 'sbatch':
            payload.update(script=Path(argv[-1]).read_text(), cwd=str(Path.cwd()), environment=dict(os.environ))
        with os.fdopen(os.dup(3), 'w') as stream:
            stream.write('SLURMY_SCHEDULER_RPC '+json.dumps(payload)+'\n'); stream.flush()
        with os.fdopen(os.dup(4), 'r') as stream:
            response = json.loads(stream.readline())
        return subprocess.CompletedProcess(argv, response['returncode'], response['stdout'], response['stderr'])
    # A blank workflow reservation means no reservation, not a login shell's
    # old SBATCH_RESERVATION default. Explicit --reservation still takes effect.
    environment = ({key: value for key, value in os.environ.items() if key != 'SBATCH_RESERVATION'}
                   if argv[0] == 'sbatch' else None)
    return subprocess.run(argv, text=True, capture_output=True, timeout=timeout, check=False, env=environment)


def save_json(path: Path, value: dict) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(value, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def read_json(path: Path) -> dict:
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return result if isinstance(result, dict) else {}


def association_limit(output, account, partition='', user=None):
    limits = []
    for line in output.splitlines():
        fields = line.split('|')
        if len(fields) < 4 or (user and fields[0] != user) or fields[1] != account:
            continue
        if fields[2] and partition and fields[2] != partition:
            continue
        if fields[3].isdigit() and int(fields[3]) > 0:
            limits.append(int(fields[3]))
    return min(limits) if limits else None


def reported_limit(user: str, account='default', partition='') -> int | None:
    try:
        result = command(["sacctmgr", "-nP", "show", "assoc", f"user={user}",
                          f"account={account}", "format=User,Account,Partition,MaxSubmitJobs"], timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode:
        return None
    return association_limit(result.stdout, account, partition, user)


def queue_snapshot(user: str, jobs_root: Path, account='default') -> tuple[int, int, dict[str, int]]:
    result = command(["squeue", "-h", "-r", "-u", user, "-A", account, "-o", "%i|%Z|%k"])
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "squeue failed")
    total = other = 0
    own: dict[str, int] = {}
    prefix = str(jobs_root) + os.sep
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        total += 1
        fields = line.split('|', 2)
        directory = fields[1] if len(fields) > 1 else ''
        if len(fields) > 2 and fields[2] == 'slurmy-controller:v1':
            other += 1  # Controllers consume account slots, not worker-window slots.
            continue
        name = directory[len(prefix):] if directory.startswith(prefix) else ""
        if name and JOB_ID.fullmatch(name):
            own[name] = own.get(name, 0) + 1
        else:
            other += 1
    return total, other, own


def fair_targets(demands: dict[str, int], capacity: int, turn: int = 0) -> dict[str, int]:
    """Max-min fair allocation, redistributing unused shares."""
    targets = {name: 0 for name in demands}
    remaining = max(0, capacity)
    waiting = sorted(demands, key=lambda name: (demands[name], name))
    while waiting:
        level, extra = divmod(remaining, len(waiting))
        smallest = demands[waiting[0]]
        if smallest > level:
            ordered = sorted(waiting)
            rotated = ordered[turn % len(ordered):] + ordered[:turn % len(ordered)]
            bonus = set(rotated[:extra])
            for name in ordered:
                targets[name] = min(demands[name], level + (name in bonus))
            break
        name = waiting.pop(0)
        targets[name] = smallest
        remaining -= smallest
    return targets


def array_request(arguments):
    """Only generated contiguous arrays are resized; unknown syntax fails closed."""
    options=[(index,value) for index,value in enumerate(arguments) if value.startswith('--array=')]
    if not options:return None,0,1
    if len(options)!=1:raise ValueError('Duplicate SLURM array options.')
    index,value=options[0]
    match=re.fullmatch(r'--array=(\d+)-(\d+)',value)
    if not match:raise ValueError('Expected a contiguous SLURM array range.')
    first,last=map(int,match.groups())
    if first>last:raise ValueError('Invalid SLURM array range.')
    return index,first,last-first+1


def main() -> int:
    if sys.argv[1:]==['capabilities']:
        print('slurmy-arrays-v1')
        return 0
    if len(sys.argv) == 3 and sys.argv[1] == 'active':
        # The SLURM tasks of one job that are still queued or running, for the batches that wait for them.
        if not JOB_ID.fullmatch(sys.argv[2]):
            raise SystemExit("Invalid Slurmy job ID")
        user = os.environ.get("USER") or command(["id", "-un"]).stdout.strip()
        result = command(["squeue", "-h", "-r", "-u", user, "-o", "%i|%Z"])
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or "squeue failed")
        directory = str(Path.home() / "slurmy/jobs" / sys.argv[2])
        for line in result.stdout.splitlines():
            identifier, _, folder = line.partition('|')
            if folder == directory:
                print(identifier)
        return 0
    if len(sys.argv) < 3 or sys.argv[1] not in {"attempt", "release"}:
        raise SystemExit("usage: submit_coordinator.py attempt|release JOB_ID [MAX_OUTSTANDING -- sbatch options]")
    action, job_id = sys.argv[1:3]
    if not JOB_ID.fullmatch(job_id):
        raise SystemExit("Invalid Slurmy job ID")
    if action == "attempt":
        if len(sys.argv) < 6 or not sys.argv[3].isdigit() or sys.argv[4] != "--":
            raise SystemExit("attempt requires a maximum (0 for none) and sbatch arguments")
        requested = int(sys.argv[3]) or NO_MAXIMUM
        sbatch_args = sys.argv[5:]
    else:
        requested, sbatch_args = 0, []
    account = os.environ.get('SLURMY_ACCOUNT') or 'default'
    partition = os.environ.get('SLURMY_PARTITION') or ''
    for option in sbatch_args:
        if option.startswith('--account='): account = option.split('=', 1)[1]
        if option.startswith('--partition='): partition = option.split('=', 1)[1]
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', account):
        raise SystemExit('Invalid SLURM account')
    base = Path.home() / "slurmy"
    jobs_root = base / "jobs"
    leases_dir = base / "submitters"
    base.mkdir(mode=0o700, exist_ok=True)
    leases_dir.mkdir(mode=0o700, exist_ok=True)
    with (base / "submit.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        lease = leases_dir / f"{job_id}.json"
        if action == "release":
            lease.unlink(missing_ok=True)
            return 0
        now = time.time()
        save_json(lease, {"job_id": job_id, "requested": requested, "updated": now, "account": account})
        demands = {}
        for path in leases_dir.glob("*.json"):
            record = read_json(path)
            if now - float(record.get("updated", 0)) > LEASE_SECONDS or not JOB_ID.fullmatch(str(record.get("job_id", ""))):
                path.unlink(missing_ok=True)
                continue
            demand = int(record.get("requested", 0))
            if demand > 0 and record.get('account', 'default') == account:
                demands[record["job_id"]] = demand
        user = os.environ.get("USER") or command(["id", "-un"]).stdout.strip()
        try:
            total, other, own = queue_snapshot(user, jobs_root, account)
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            # This observation is read-only. Never submit against an unknown
            # queue, but do not kill the controller over a transient outage.
            message = str(exc).replace("\n", " ")
            print(f"WAIT|Cannot read SLURM queue; submission paused until a successful query: {message}")
            return 0
        partition_key = hashlib.sha256(partition.encode()).hexdigest()[:12]
        capacity_file = base / f"submit-capacity-{account}-{partition_key}.json"
        capacity_record = read_json(capacity_file)
        if now - float(capacity_record.get("checked", 0)) > OBSERVATION_SECONDS:
            capacity_record["reported"] = reported_limit(user, account, partition)
            capacity_record["checked"] = now
            save_json(capacity_file, capacity_record)
        observed = capacity_record.get("observed") if now - float(capacity_record.get("observed_at", 0)) < OBSERVATION_SECONDS else None
        known = [value for value in (default_account_limit() if account == 'default' else None, capacity_record.get("reported"), observed) if isinstance(value, int) and value > 0]
        ceiling = min(known) if known else None
        active_without_submitter = sum(count for name, count in own.items() if name not in demands)
        available = (ceiling - other - active_without_submitter) if ceiling is not None else sum(demands.values())
        target = fair_targets(demands, available, int(capacity_record.get("turn", 0))).get(job_id, requested)
        current = own.get(job_id, 0)
        share = 'no maximum' if target >= NO_MAXIMUM else f'fair share {target}'
        if current >= target or (ceiling is not None and total >= ceiling):
            print(f"WAIT|{current} active for this job; {share}; {total} user jobs; "
                  f"{'reported/observed limit ' + str(ceiling) if ceiling is not None else 'limit not reported'}")
            return 0
        array_option, array_first, array_count = array_request(sbatch_args)
        accepted_count = min(array_count, target-current,
                             ceiling-total if ceiling is not None else array_count)
        try:
            while True:
                if array_option is not None:
                    sbatch_args[array_option]=f'--array={array_first}-{array_first+accepted_count-1}'
                submitted = command(["sbatch", *sbatch_args], timeout=60)
                rejection=(submitted.stdout+'\n'+submitted.stderr).casefold()
                if submitted.returncode and accepted_count>1 and any(token.casefold() in rejection for token in LIMIT_ERRORS):
                    # A stricter QOS can exist below the reported association
                    # limit. A definite rejection is safe to retry more narrowly.
                    accepted_count=max(1,accepted_count//2)
                    continue
                break
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"ERROR|Could not confirm sbatch acceptance: {exc}. Inspect SLURM before retrying.")
            return 2
        message = (submitted.stdout + "\n" + submitted.stderr).strip().replace("\n", " ")
        if submitted.returncode == 0:
            slurm_id = submitted.stdout.strip().split(";", 1)[0]
            if not slurm_id.isdigit():
                print(f"ERROR|sbatch returned an unrecognized ID: {message}")
                return 2
            capacity_record["turn"] = int(capacity_record.get("turn", 0)) + 1
            save_json(capacity_file, capacity_record)
            print(f"ACCEPTED|{slurm_id}|accepted={accepted_count}; {f'{current + accepted_count} submitted, no maximum' if target >= NO_MAXIMUM else f'{current + accepted_count}/{target} fair share'}; {total + accepted_count} user jobs"
                  + (f"; submit limit {ceiling}" if ceiling is not None else ""))
            return 0
        if any(token.casefold() in message.casefold() for token in LIMIT_ERRORS):
            if total == 0:
                print(f"ERROR|SLURM rejected submission with no queued jobs: {message}")
                return 2
            prior = capacity_record.get("observed")
            capacity_record.update(observed=min(total, prior) if isinstance(prior, int) and prior > 0 else total,
                                   observed_at=now)
            save_json(capacity_file, capacity_record)
            print(f"WAIT|SLURM rejected submission at {total} user jobs; "
                  f"observed ceiling {capacity_record['observed']} (expires in five minutes): {message}")
            return 0
        print(f"ERROR|sbatch rejected submission: {message}")
        return 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"ERROR|Submission coordination failed: {exc}")
        raise SystemExit(2)
