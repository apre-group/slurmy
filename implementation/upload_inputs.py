#!/usr/bin/env python3
"""Upload the packaged inputs of a job over SSH, reporting how much has arrived.

The files are sent as one stream. The cluster reports the size of what it has stored, so the progress is not ahead
of a slow connection by what the operating systems hold in their buffers.
"""
from __future__ import annotations

from collections import deque
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import threading
import time

# Arguments: the folder, the number of files, and the size and name of each one.
RECEIVE = r'''
set -euo pipefail
umask 077
cd -- "$HOME/$1"; count=$2; shift 2
names=(); sizes=()
while (( count-- )); do sizes+=("$1"); names+=("$2"); shift 2; done
rm -f -- "${names[@]}"; touch -- "${names[@]}"
exec 3<&0
{ for i in "${!names[@]}"; do head -c "${sizes[i]}" > "${names[i]}"; done; } <&3 &
writer=$!
exec 3<&-
stored() { local total=0 size; for size in $(stat -c %s -- "${names[@]}"); do (( total += size )) || :; done; echo "stored $total"; }
while kill -0 "$writer" 2>/dev/null; do stored; sleep 1; done
wait "$writer"
for i in "${!names[@]}"; do [[ $(stat -c %s -- "${names[i]}") == "${sizes[i]}" ]] || exit 1; done
echo complete
'''


def size(value):
    return f'{value / 1e6:.1f} MB' if value >= 1e6 else f'{value / 1e3:.0f} kB'


def remaining(seconds):
    if seconds < 90:
        return f'about {max(1, round(seconds))} s left'
    minutes = round(seconds / 60)
    return f'about {minutes} min left' if minutes < 90 else f'about {seconds / 3600:.1f} h left'


class Progress:
    """The lines about the progress, with the speed over the last seconds."""

    def __init__(self, total, now):
        self.total, self.started, self.samples, self.reported = total, now, deque([(now, 0)]), None

    def line(self, stored, now):
        """The line to print now, or None: every second, and after two minutes every five."""
        self.samples.append((now, stored))
        while len(self.samples) > 2 and now - self.samples[0][0] > 15:
            self.samples.popleft()
        if self.reported is not None and now - self.reported < (0.9 if now - self.started < 120 else 5):
            return None
        self.reported = now
        text = f'{size(stored)} of {size(self.total)} ({100 * stored // self.total if self.total else 100}%)'
        before, earlier = self.samples[0]
        speed = (stored - earlier) / (now - before) if now > before else 0
        if speed > 0:
            text += f', {size(speed)}/s, {remaining((self.total - stored) / speed)}' if stored < self.total else f', {size(speed)}/s'
        elif now - before >= 10:
            text += ', waiting for the connection'
        return 'Upload progress: ' + text


def main(arguments):
    host, folder, *rest = arguments
    split = rest.index('--')
    options, files = rest[:split], [Path(name) for name in rest[split + 1:]]
    sizes = [path.stat().st_size for path in files]
    names = [item for path, length in zip(files, sizes) for item in (str(length), path.name)]
    remote = shlex.join(['env', '-u', 'BASH_ENV', '-u', 'ENV', 'bash', '--noprofile', '--norc', '-c', RECEIVE, 'receive', folder, str(len(files)), *names])
    progress = Progress(sum(sizes), time.monotonic())
    print(progress.line(0, time.monotonic()), flush=True)
    process = subprocess.Popen(['ssh', '-T', *options, '--', host, remote], stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def send():
        try:
            with process.stdin as stream:
                for path in files:
                    with path.open('rb') as source:
                        shutil.copyfileobj(source, stream, 256 * 1024)
        except OSError:
            pass  # The connection was lost: ssh's exit status says so.

    sender = threading.Thread(target=send, daemon=True)
    sender.start()
    complete = False
    for line in process.stdout:
        word, _, value = line.decode('utf-8', 'replace').strip().partition(' ')
        complete = complete or word == 'complete'
        if word == 'stored' and value.isdigit() and (text := progress.line(min(int(value), progress.total), time.monotonic())):
            print(text, flush=True)
    code = process.wait()
    sender.join(5)
    if code or not complete:
        return code or 1
    print(f'Upload progress: complete, {size(progress.total)} in {max(1, round(time.monotonic() - progress.started))} s', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
