"""The Cluster Status page, the connection settings, and the hardware of the compute nodes."""
from __future__ import annotations

import json
import re
import subprocess
import threading
import time

import site_config
import slurm_api
from flask import jsonify, request
from ssh_transport import ssh_command

from . import json_files, places, workflows
from .cluster import fetch_status
from .page_request import host, page


def add(app, shared):
    cluster_cache = {}
    # Compute-node hardware does not change: it is looked up once per cluster
    # partition and shared by every workflow. The values are kept on disk, so a
    # restart has them immediately; at startup they are refreshed in the
    # background. Failures are not remembered, so a later check retries. The
    # local backend is always asked, because its core budget is a setting.
    hardware, hardware_lock, hardware_pending = {}, threading.Lock(), {}
    hardware_file = places.STATE / 'hardware.json'

    def save_hardware():
        with hardware_lock:
            data = {'|'.join(key): list(value) if isinstance(value, tuple) else value for key, value in hardware.items()}
        try:
            json_files.save(hardware_file, data)
        except OSError:
            pass

    def lookup_hardware(kind, selected_host, partition, compute, refresh=False):
        if selected_host == 'local':
            return compute()
        key = (kind, selected_host, partition)
        while True:
            with hardware_lock:
                if key in hardware and not refresh:
                    return hardware[key]
                waiting = hardware_pending.get(key)
                if waiting is None:
                    hardware_pending[key] = threading.Event()
                    break
            waiting.wait(60)  # another request is already asking the cluster
            refresh = False
        try:
            value = compute()
            with hardware_lock:
                hardware[key] = value
            save_hardware()
            return value
        finally:
            with hardware_lock:
                hardware_pending.pop(key).set()

    def supported_threads(selected_host, partition, refresh=False):
        import check_threads
        return lookup_hardware('threads', selected_host, partition,
                               lambda: check_threads.check_requested(selected_host, partition, 1), refresh)

    def core_topology(selected_host, partition, refresh=False):
        import check_threads
        return lookup_hardware('topology', selected_host, partition,
                               lambda: tuple(check_threads.dedicated_core_topology(selected_host, partition)), refresh)

    def prefetch_hardware():
        """At startup: load remembered hardware for all workflows, then refresh it in the background."""
        stored = json_files.read(hardware_file)
        targets = set()
        for text_key, value in stored.items():
            parts = text_key.split('|')
            if len(parts) == 3 and parts[0] in ('threads', 'topology') and parts[1] != 'local':
                with hardware_lock:
                    hardware[tuple(parts)] = tuple(value) if parts[0] == 'topology' else value
                targets.add((parts[1], parts[2]))
        selected_host = site_config.ssh_host()
        partitions = {site_config.get('partition')} - {''}
        for manifest in workflows.USER_RUNS.glob('*/workflow.json'):
            try:
                value = json.loads(manifest.read_text(encoding='utf-8')).get('partition')
            except (OSError, ValueError):
                continue
            if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', value):
                partitions.add(value)
        if selected_host != 'local' and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', selected_host):
            targets.update((selected_host, partition) for partition in partitions)
        def run():
            for target_host, partition in sorted(targets):
                try:
                    threads = supported_threads(target_host, partition, refresh=True)
                    sockets, per_socket = core_topology(target_host, partition, refresh=True)
                    print(f'Compute-node hardware for {target_host}/{partition}: {threads} thread(s) per core, '
                          f'{sockets} socket(s) × {per_socket} cores.', flush=True)
                except Exception as exc:
                    print(f'Could not look up compute-node hardware for {target_host}/{partition}: {exc}', flush=True)
        threading.Thread(target=run, name='slurmy-hardware-prefetch', daemon=True).start()

    app.config['PREFETCH_HARDWARE'] = prefetch_hardware

    def known_hardware():
        """Remembered hardware for the builder page, so it needs no request for it."""
        with hardware_lock:
            items = list(hardware.items())
        known = {}
        for (kind, selected_host, partition), value in items:
            entry = known.setdefault(f'{selected_host}|{partition}', {})
            if kind == 'threads':
                entry['threads'] = value
            else:
                entry['sockets'], entry['cores_per_socket'] = value
        return known

    @app.get('/api/connection')
    def connection_settings():
        if host()=='local':
            from local_backend import settings
            return jsonify(settings())
        return jsonify(slurm_api.settings(host()))

    @app.post('/api/connection')
    def save_connection_settings():
        with shared.guard:
            if any(op['state'] == 'running' for op in shared.operations.values()):
                raise ValueError('Wait for current operations to finish before changing the scheduler connection.')
        if host()=='local':
            from local_backend import save_settings
            value=save_settings(request.get_json() or {})
        else:
            value = slurm_api.save_settings(host(), request.get_json() or {})
        with shared.guard:
            cluster_cache.clear()
            shared.cache.invalidate()
        return jsonify(value)

    @app.post('/api/connection/test')
    def test_connection_settings():
        if host()=='local':
            from local_backend import require_tools
            require_tools()
            return jsonify(message='Local backend ready. No SSH or SLURM is used.')
        if not slurm_api.enabled(host()):
            result = subprocess.run(ssh_command(host(), 'true'), capture_output=True, timeout=20)
            if result.returncode:
                raise ValueError('SSH connection test failed. Check the SSH host and VPN connection.')
            return jsonify(message='SSH connected. Scheduler commands and file access use this host.')
        jobs = slurm_api.request(host(), 'jobs/state')
        return jsonify(message=f"SLURM API connected as {slurm_api.credentials(host())['user']}; {len(jobs.get('jobs', []))} tasks visible. Tokens stay in local server memory.")

    @app.get('/cluster')
    def cluster_page():
        return page('local_status.html') if host()=='local' else page('cluster.html')

    @app.get('/api/local-status')
    def local_status():
        from local_backend import alive, job_path, jobs, read_json, settings
        value=settings();tasks=[]
        for job in jobs():
            directory=job_path(job['id'])
            if not alive(read_json(directory/'controller.json')):continue
            for batch,state in read_json(directory/'local-state.json').get('active',{}).items():
                tasks.append(dict(id=job['id'],name=job['name'],batch=batch,cores=state['cores'],memory=state['memory']))
        return jsonify(**value,tasks=tasks,running=len(tasks),allocated_cores=len({core for task in tasks for core in task['cores']}))

    @app.get('/api/cluster')
    def cluster_status():
        if host()=='local':return local_status()
        partition = request.args.get('partition') or site_config.get('partition')
        key = (host(), partition)
        with shared.guard:
            cached = cluster_cache.get(key)
            if cached and request.args.get('fresh') != '1' and time.monotonic() - cached[0] < 10:
                return jsonify(cached[1])
        value = app.config.get('CLUSTER_COLLECTOR', fetch_status)(*key)
        with shared.guard:
            cluster_cache[key] = (time.monotonic(), value)
            if len(cluster_cache) > 16:
                cluster_cache.pop(next(iter(cluster_cache)))
        return jsonify(value)

    @app.post('/api/validate-threads')
    def validate_threads():
        data = request.get_json() or {}
        requested = data.get('threads_per_core')
        if isinstance(requested, bool) or not str(requested).isdecimal() or int(requested) < 1:
            raise ValueError('Threads per core must be a positive whole number.')
        selected_host, partition = workflows.alias(data.get('host') or host()), workflows.alias(data.get('partition'))
        supported = supported_threads(selected_host, partition)
        if int(requested) > supported:
            raise ValueError(f'{int(requested)} threads per core requested, but partition {partition} on {selected_host} supports {supported}.')
        return jsonify(supported=supported)

    @app.get('/api/slurm-accounts')
    def slurm_accounts():
        from .accounts import memberships
        return jsonify(memberships(host()))

    @app.post('/api/partition-core-topology')
    def partition_core_topology():
        data = request.get_json() or {}
        selected_host = workflows.alias(data.get('host') or host())
        partition = workflows.alias(data.get('partition'))
        try:
            sockets, per_socket = core_topology(selected_host, partition)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError(f'Cannot inspect compute-node topology: {exc}') from exc
        return jsonify(sockets=sockets, cores_per_socket=per_socket)

    # For the other groups of pages:
    shared.known_hardware = known_hardware
