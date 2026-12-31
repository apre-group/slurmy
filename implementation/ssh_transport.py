"""Reuse authenticated SSH transports without changing the user's SSH config."""
from __future__ import annotations
import os
from pathlib import Path
import stat
import subprocess
import tempfile


_QUIET=None


def quiet_options() -> list[str]:
    """Silence OpenSSH 10.1+'s non-post-quantum key exchange warning, which is
    advisory, would otherwise be mixed into stderr-based error messages, and is
    the cluster administrators' to fix. Older clients reject the option, so it
    is only used when this ssh accepts it. Checked once, on first use (never by
    code that does not use ssh), with `ssh -G`, which parses options without
    connecting. It is spawned directly so it stays out of callers' subprocess
    bookkeeping."""
    global _QUIET
    if _QUIET is None:
        option=['-o','WarnWeakCrypto=no-pq-kex']
        try:
            null=os.open(os.devnull,os.O_RDWR)
            try:
                pid=os.posix_spawnp('ssh',['ssh','-G',*option,'slurmy-option-check.invalid'],os.environ,
                                    file_actions=[(os.POSIX_SPAWN_DUP2,null,0),(os.POSIX_SPAWN_DUP2,null,1),(os.POSIX_SPAWN_DUP2,null,2)])
            finally:
                os.close(null)
            accepted=os.waitstatus_to_exitcode(os.waitpid(pid,0)[1])==0
        except (OSError,AttributeError,ValueError):
            accepted=False
        _QUIET=option if accepted else []
    return list(_QUIET)


def without_banners(text: str) -> str:
    """Drop OpenSSH's multi-line '** WARNING ...' advisories from stderr text."""
    return '\n'.join(line for line in str(text or '').splitlines() if not line.lstrip().startswith('**')).strip()


def run_ssh(command: list[str], attempts: int = 3, **kwargs) -> subprocess.CompletedProcess:
    """subprocess.run for an ssh command, retrying when ssh itself fails (exit 255,
    e.g. the server closing a new connection while several queries connect at
    once). Remote commands' own failures are returned at once."""
    import time
    for attempt in range(1, attempts+1):
        result=subprocess.run(command, **kwargs)
        if result.returncode != 255 or attempt == attempts:
            return result
        time.sleep(attempt)


def connection_options() -> list[str]:
    return quiet_options()+sharing_options()


def ssh_options(timeout: float = 10) -> list[str]:
    """The options of every connection to the cluster, for ssh, scp and rsync: never ask for a password."""
    return [*connection_options(),'-o','BatchMode=yes','-o',f'ConnectTimeout={max(1,int(timeout))}']


def ssh_command(host: str, *command: str, timeout: float = 10, options=()) -> list[str]:
    """The arguments that run COMMAND on HOST without a terminal. TIMEOUT is for connecting, in seconds. OPTIONS are
    further ones; those for all connections come first, so they win."""
    return ['ssh','-T',*ssh_options(timeout),*options,'--',host,*command]


def sharing_options() -> list[str]:
    directory=Path(tempfile.gettempdir())/f'slurmy-ssh-{os.getuid()}'
    if len(str(directory))+41 >= 104:
        return []
    try:
        directory.mkdir(mode=0o700,exist_ok=True)
        info=directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or stat.S_IMODE(info.st_mode)!=0o700:
            return []
    except OSError:
        return []
    # %C includes the destination, port, user and jump host; unrelated aliases
    # cannot accidentally share a connection. Expire idle masters automatically.
    return ['-o','ServerAliveInterval=10','-o','ServerAliveCountMax=2','-o','ControlMaster=auto','-o','ControlPersist=60','-o',f'ControlPath={directory}/%C']


if __name__=='__main__':
    print('\n'.join(connection_options()))
