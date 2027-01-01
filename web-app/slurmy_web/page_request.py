"""What every page needs from the request: the chosen host, workflow folder and page template."""
from __future__ import annotations

import re
import secrets

import site_config
import szs
from flask import render_template, request, session
from slurmy_archives import TPTP_DEFAULT_ROOT, TPTP_DEFAULT_VERSION, TPTP_ROOT

from . import places, workflows


def safe_job(value):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', value):
        raise ValueError('Invalid job ID.')
    return value


def current_workflow_directory(value):
    """Keep jobs submitted before the repository move linked to their workflow."""
    if not value:
        return ''
    old_root = str(places.REPO)
    for old, new in (('ExampleRuns', 'workflows/example-workflows'),
                     ('YourRuns', 'workflows/my-workflows')):
        prefix = old_root + '/' + old + '/'
        if str(value).startswith(prefix):
            return old_root + '/' + new + '/' + str(value)[len(prefix):]
    return str(value)


def host():
    return workflows.alias((request.args.get('host') or 'local') if 'host' in request.args else site_config.ssh_host())


def directory():
    requested = current_workflow_directory(request.args.get('directory'))
    path = workflows.existing(requested, 'directory').resolve()
    allowed = [places.REPO / 'workflows/example-workflows', workflows.USER_RUNS]
    if not any(path.is_relative_to(root.resolve()) and path != root.resolve() for root in allowed):
        raise ValueError('Choose a workflow under workflows/example-workflows or workflows/my-workflows.')
    if not (path / 'Makefile').is_file():
        raise ValueError('Choose a directory containing a workflow Makefile.')
    return path


def page(template, **kwargs):
    session.setdefault('csrf', secrets.token_hex(32))
    return render_template(template, host=host(), host_name=site_config.shown(host()), csrf=session['csrf'], repo=str(places.REPO), local_platform=__import__('platform').system(),
                           tptp_version=TPTP_DEFAULT_VERSION, tptp_default_root=TPTP_DEFAULT_ROOT,
                           site_partition=site_config.get('partition'), site_rest_url=site_config.get('rest_url'),
                           site_rest_version=site_config.get('rest_api_version'),
                           tptp_base_root=__import__('local_backend').settings()['tptp_root'] if host()=='local' else TPTP_ROOT,
                           szs_catalog={alias: dict(name=name, code=code, ontology=szs.ontology(name), category=szs.execution_status(name))
                                        for name,code in szs.STATUSES.items() for alias in (name,code)}, **kwargs)
