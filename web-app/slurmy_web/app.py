"""The single-user, loopback-only web application: its security, its errors, and the groups of pages it consists of."""
from __future__ import annotations

import os
import re
import secrets
import threading
import time
from types import SimpleNamespace

import site_config
from flask import (
    Flask,
    Request,
    abort,
    jsonify,
    render_template,
    request,
    send_file,
    session,
)
from werkzeug.exceptions import HTTPException

from . import (
    cluster_pages,
    editor_pages,
    job_actions,
    job_downloads,
    job_pages,
    operations,
    places,
    slurmy_paths,
    workflow_pages,
)
from .launcher import web_version
from .page_request import page


class SlurmyRequest(Request):
    @property
    def max_content_length(self):
        # Flask 3.0 exposes this as read-only. Select the upload limit here
        # instead of mutating the request or shared application configuration.
        if self.path == '/api/workflows/import':
            return 10 * 1024**3
        if self.path == '/api/workflows/files/replace':
            return 64 * 1024**2
        return super().max_content_length


def create_app():
    app = Flask(__name__)
    app.request_class = SlurmyRequest
    startup_web_version = web_version()
    # A new id per server process lets open tabs notice a restart; tab check-ins tell
    # the launcher whether a browser tab is already open before it opens another.
    boot_id = secrets.token_hex(8)
    last_tab_check = [None]
    app.config.update(TEMPLATES_AUTO_RELOAD=True, SECRET_KEY=secrets.token_hex(32), MAX_CONTENT_LENGTH=2 * 1024 * 1024,
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Strict',
                      TRUSTED_HOSTS=['127.0.0.1', 'localhost'])
    guard = threading.Lock()
    # Each group of pages adds its addresses to APP, and puts in SHARED what the other groups use.
    shared = SimpleNamespace(guard=guard)
    for group in (operations, job_pages, job_actions, job_downloads, cluster_pages, workflow_pages, editor_pages):
        group.add(app, shared)

    @app.before_request
    def local_only():
        if request.remote_addr not in {'127.0.0.1', '::1', None}:
            abort(403)
        if request.headers.get('Sec-Fetch-Site') == 'cross-site' and (
                request.method != 'GET' or request.path.startswith('/api/')):
            abort(403)
        origin = request.headers.get('Origin')
        if origin and origin != request.host_url.rstrip('/'):
            abort(403)
        if request.method == 'POST':
            token = session.get('csrf')
            if not token or not secrets.compare_digest(token, request.headers.get('X-CSRF-Token', '')):
                abort(403, 'Reload the page before making changes.')

    @app.after_request
    def headers(response):
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        if request.path == '/about':  # Only this page asks GitHub, for the release's title.
            response.headers['Content-Security-Policy'] += "; connect-src 'self' https://api.github.com"
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'same-origin'
        response.headers['Cache-Control'] = 'no-store'
        return response

    app.add_template_filter(slurmy_paths.contract_path, 'slurmy_path')

    @app.errorhandler(Exception)
    def error(exc):
        if isinstance(exc, HTTPException):
            code, message = exc.code, exc.description
        elif isinstance(exc, (ValueError, OSError, RuntimeError)):
            code, message = 400, str(exc)
        else:
            # A mistake in Slurmy, not in what the user asked for.
            app.logger.error('%s %s failed', request.method, request.path, exc_info=exc)
            code, message = 500, f'Unexpected error in Slurmy ({type(exc).__name__}: {exc}). The details are in web-app/.state/server.log.'
        if request.path.startswith('/api/'):
            return jsonify(error=slurmy_paths.contract_text(str(message))), code
        selected_host = (request.args.get('host') or 'local') if 'host' in request.args else site_config.ssh_host()
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', selected_host):
            selected_host = 'local'
        session.setdefault('csrf', secrets.token_hex(32))
        return render_template('error.html', message=message, host=selected_host, csrf=session['csrf']), code

    @app.get('/health')
    def health():
        if request.args.get('tab'):
            last_tab_check[0] = time.monotonic()
        tab_age = None if last_tab_check[0] is None else round(time.monotonic() - last_tab_check[0], 1)
        return jsonify(app='slurmy-web', repository=str(places.REPO), pid=os.getpid(),
                       web_version=startup_web_version, boot=boot_id, tab_age=tab_age)

    @app.get('/about')
    def about():
        import version
        return page('about.html', version=version.label(), revision=version.revision(), release_tag=version.tag())

    @app.get('/logo.svg')
    def logo():
        return send_file(places.REPO / 'implementation/logo.svg')

    @app.post('/api/shutdown')
    def shutdown():
        callback = app.config.get('SHUTDOWN')
        if not callback:
            abort(409, 'This server is managed externally.')
        with guard:
            if any(op['state'] == 'running' for op in shared.operations.values()):
                abort(409, 'Wait for active build/submit/download operations before stopping the app.')
            app.config['SHUTTING_DOWN'] = True
        threading.Timer(0.3, callback).start()
        return jsonify(stopped=True)

    return app
