"""Start or reuse this checkout's loopback server and open the requested page."""
from __future__ import annotations

import argparse
import hashlib
import http.cookiejar
import importlib.util
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

REPO = Path(__file__).resolve().parents[2]


def web_version():
    """Fingerprint files loaded into the web server at startup."""
    package = REPO / 'web-app/slurmy_web'
    paths = [REPO / 'web-app/main.py', REPO/'implementation/szs.py', REPO/'implementation/slurm_time_limits.py', *sorted(package.glob('*.py')),
             *sorted((package / 'templates').glob('*.html')),
             *sorted((package / 'static').glob('*'))]
    digest = hashlib.sha256()
    for path in paths:
        if path.is_file():
            digest.update(str(path.relative_to(REPO)).encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


def stop_server(url):
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    with opener.open(url + '/') as response:
        html = response.read().decode()
    token = re.search(r'name="csrf-token" content="([a-f0-9]+)"', html)[1]
    request = urllib.request.Request(url + '/api/shutdown', data=b'{}', headers={
        'Content-Type': 'application/json', 'X-CSRF-Token': token, 'Origin': url})
    with opener.open(request) as response:
        response.read()
    deadline = time.monotonic() + 10
    while health(url):
        if time.monotonic() >= deadline:
            raise RuntimeError('Shutdown requested, but the server has not stopped yet.')
        time.sleep(0.1)


def health(url):
    try:
        with urllib.request.urlopen(url + '/health', timeout=1) as response:
            data = json.load(response)
        if data.get('app') != 'slurmy-web' or data.get('repository') != str(REPO):
            raise RuntimeError('This port belongs to another app or checkout. Choose another --port.')
        return data
    except (urllib.error.URLError, TimeoutError):
        return None
    except (ValueError, AttributeError) as exc:
        raise RuntimeError('This port is occupied by another app. Choose another --port.') from exc


def tab_is_open(url, wait=4.0, recent=12.0):
    """True when an open Slurmy tab has checked in: within `recent` seconds, or
    (for a server that just started) during the next `wait` seconds. Open tabs
    check /health every few seconds and reload themselves after a restart."""
    deadline = time.monotonic() + wait
    while True:
        try:
            data = health(url) or {}
        except RuntimeError:
            return False
        if data.get('tab_age') is not None and data['tab_age'] <= recent:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.25)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default=__import__('site_config').ssh_host(), help='SSH alias, not a web bind address (default: $SLURMY_HOST, or ssh_host in the Slurmy site file)')
    parser.add_argument('--port', type=int, default=int(os.environ.get('SLURMY_WEB_PORT', '7569')))
    parser.add_argument('--directory', type=Path, help='open this local workflow')
    parser.add_argument('--job', help='open a particular submitted Slurmy job')
    parser.add_argument('--new', action='store_true', help='open the workflow builder')
    parser.add_argument('--serve', action='store_true', help='run in the foreground (the default)')
    parser.add_argument('--background', action='store_true', help='start/reuse the server and return to the shell')
    parser.add_argument('--no-browser', action='store_true', help='do not open a browser')
    parser.add_argument('--stop', action='store_true', help='stop the local server, leaving SLURM jobs alone')
    args = parser.parse_args(argv)
    if not 1024 <= args.port <= 65535:
        parser.error('port must be between 1024 and 65535')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', args.host):
        parser.error('invalid SSH alias')
    for module in ('flask', 'waitress'):
        if importlib.util.find_spec(module) is None:
            parser.error(f'Install web dependencies: {sys.executable} -m pip install -r {REPO / "requirements.txt"}')
    url = f'http://127.0.0.1:{args.port}'
    def target_url():
        query = {'host': args.host}
        path = '/'
        if args.new:
            path = '/new'
        elif args.job:
            path = '/jobs/' + urllib.parse.quote(args.job, safe='')
        elif args.directory:
            path = '/workflow'
            query['directory'] = str(args.directory.resolve())
        return url + path + '?' + urllib.parse.urlencode(query)

    def open_browser(target, wait):
        # A specific page (--new, --job, --directory) always opens; otherwise an
        # existing Slurmy tab is reused: it reloads itself onto the new server.
        if args.no_browser:
            return
        if not (args.new or args.job or args.directory) and tab_is_open(url, wait):
            print('Reusing the open Slurmy browser tab.', flush=True)
            return
        if not webbrowser.open(target):
            print('Open the URL above in your browser.', flush=True)

    if (args.serve or not args.background) and not args.stop and not health(url):
        from waitress import create_server
        from . import create_app
        app = create_app()
        app.config['PREFETCH_HARDWARE']()
        from .uncompressed import migrate
        migrate()
        # Logs of earlier operations (prepare, dispatch, download, …) accumulate, one per operation.
        try:
            from .places import STATE
            removed = remove_old_operation_logs(STATE)
            if removed:
                print(f'Removed {removed} operation log(s) older than {OPERATION_LOG_DAYS} days.', flush=True)
        except Exception as exc:
            print(f'Could not tidy old operation logs: {exc}', flush=True)
        # Lock files of finished submissions accumulate, one per dispatched job.
        try:
            import local_dispatch
            local_dispatch.remove_unused_locks()
        except Exception as exc:
            print(f'Could not tidy old submission locks: {exc}', flush=True)
        server = create_server(app, host='127.0.0.1', port=args.port, threads=24)
        recovery_stop = threading.Event()
        def monitor_idle_jobs():
            while not recovery_stop.wait(30):
                if not app.config.get('SHUTTING_DOWN'):
                    app.config['CHECK_IDLE_JOBS']()
        threading.Thread(target=monitor_idle_jobs, name='slurmy-idle-recovery', daemon=True).start()
        def shutdown():
            recovery_stop.set()
            server.close()
            server.task_dispatcher.shutdown()
            # Close persistent browser connections as well as the listening socket.
            # Only this owned server process is stopped; SLURM jobs are untouched.
            os.kill(os.getpid(), signal.SIGTERM)
        app.config['SHUTDOWN'] = shutdown
        target = target_url()
        print(f'Slurmy is listening at {url}', flush=True)
        print(target, flush=True)
        # Decide once the server is answering, so open tabs can check in first.
        threading.Thread(target=open_browser, args=(target, 4.0), name='slurmy-open-browser', daemon=True).start()
        try:
            server.run()
        except KeyboardInterrupt:
            shutdown()
        return 0
    existing = health(url)
    if args.stop:
        if not existing:
            print('Slurmy web app is not running.')
            return 0
        stop_server(url)
        print('Stopped the local web app. Submitted SLURM jobs are unaffected.')
        return 0
    restarted = not existing
    if existing and args.background and existing.get('web_version') != web_version():
        stop_server(url)
        existing = None
        restarted = True
        print('Restarted the local web app to load changed code.')
    if not existing:
        state = REPO / 'web-app/.state'
        state.mkdir(exist_ok=True)
        with (state / 'server.log').open('ab') as log:
            child = subprocess.Popen([sys.executable, str(REPO / 'web-app/main.py'), '--serve', '--port', str(args.port)],
                                     cwd=REPO, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            if health(url):
                break
            if child.poll() is not None:
                raise RuntimeError(f'Web app did not start. See {state / "server.log"}; the port may be occupied.')
            time.sleep(0.15)
        else:
            raise RuntimeError(f'Timed out starting the app. See {state / "server.log"}.')
    target = target_url()
    print(target)
    open_browser(target, 4.0 if restarted else 0.0)
    return 0


OPERATION_LOG_DAYS = 7


def remove_old_operation_logs(state, days=OPERATION_LOG_DAYS, now=None):
    """Delete operation logs (STATE/<24 hex digits>.log) older than DAYS. Only the running
    app shows an operation's log, so earlier runs' logs are kept just for a while, for
    troubleshooting; server.log and the app's settings are never touched."""
    cutoff = (time.time() if now is None else now) - days * 86400
    removed = 0
    for path in Path(state).glob('*.log'):
        if not re.fullmatch(r'[0-9a-f]{24}\.log', path.name) or path.is_symlink():
            continue
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink(); removed += 1
        except OSError:
            continue
    return removed


def entrypoint(argv=None):
    try:
        return main(argv)
    except urllib.error.HTTPError as exc:
        print(exc.read().decode(errors='replace'), file=sys.stderr)
        return 1
    except (OSError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
