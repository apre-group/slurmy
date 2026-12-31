"""Live CPU-capacity estimate for the workflow builder's batch-size default."""
from ssh_transport import connection_options, run_ssh, without_banners

import subprocess

import solver_inputs
from slurmy import boolean, nonnegative, positive
from slurm_time_limits import query_remote as wall_time_policy
from . import workflows


class Topology(list):
    def __init__(self, values, active_tasks=None, submit_limit=50):
        super().__init__(values)
        self.active_tasks = active_tasks
        self.submit_limit = submit_limit


def partition_nodes(host, partition, account=''):
    if host=='local':
        from local_backend import topology,settings
        node=topology();node.update(sockets=1,cores_per_socket=settings()['max_cores'])
        return Topology([node],active_tasks=0,submit_limit=None)
    host, partition = workflows.alias(host), workflows.alias(partition)
    import slurm_api
    submit_limit = slurm_api.account_limit(host, account, partition)
    if slurm_api.enabled(host):
        user = slurm_api.credentials(host)['user']
        active = sum(j.get('user_name') == user and (j.get('account') or 'default') == (account or 'default') for j in slurm_api.submission_queue(host))
        return Topology(slurm_api.partition_nodes(host, partition), active, submit_limit)
    command = ['ssh', *connection_options(), '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '--', host,
               f"set -o pipefail; sinfo -p {partition} -N -h -o '%N|%X|%Y|%Z' && "
               f"if count=$(squeue -h -r -u \"$USER\" -A {account or 'default'} -o '%i' | awk 'NF {{n++}} END {{print n+0}}'); then printf '@QUEUE|%s\\n' \"$count\"; fi"]
    try:
        result = run_ssh(command, text=True, capture_output=True, timeout=25, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f'Cannot inspect partition topology: {exc}') from exc
    if result.returncode:
        raise ValueError(without_banners(result.stderr) or 'Cannot inspect partition topology.')
    nodes = {}
    active_tasks = None
    for line in result.stdout.splitlines():
        if line.startswith('@QUEUE|'):
            value = line.split('|', 1)[1]
            if value.isdecimal(): active_tasks = int(value)
            continue
        fields = line.strip().split('|')
        if len(fields) != 4 or any(not field.isdecimal() or int(field) < 1 for field in fields[1:]):
            raise ValueError('The cluster returned incomplete node topology.')
        nodes[fields[0]] = dict(sockets=int(fields[1]), cores_per_socket=int(fields[2]),
                                threads_per_core=int(fields[3]))
    if not nodes:
        raise ValueError('No compute nodes found in the selected partition.')
    return Topology(nodes.values(), active_tasks, submit_limit)


def estimate(configurations, total_pairs, maximum_outstanding, nodes, account_submit_limit=50):
    if total_pairs < 1:
        raise ValueError('No solver-problem pairs match the selected sources.')
    capacities = []
    breakdowns = []
    for configuration in configurations:
        all_cores = str(configuration.get('cores', '')).lower() == 'all'
        cores = 1 if all_cores else positive(str(configuration.get('cores', '')), 'solver cores')
        threads = positive(str(configuration.get('threads_per_core') or 1), 'threads per core')
        dedicated_node = boolean(str(configuration.get('exclusive_node') or ''), 'dedicated node')
        dedicated_socket = boolean(str(configuration.get('exclusive_cpu') or ''), 'dedicated CPU')
        if all_cores and not dedicated_socket:
            raise ValueError('All cores requires dedicated whole CPU sockets.')
        slots = 0
        from collections import Counter
        formulas = Counter()
        for node in nodes:
            sockets, per_socket = node['sockets'], node['cores_per_socket']
            if all_cores:
                cores = per_socket * (sockets if dedicated_node else 1)
            if cores > sockets * per_socket or threads > node['threads_per_core']:
                continue
            if dedicated_node:
                per_node = 1
                formula = '1 batch/compute node (dedicated whole compute node)'
            elif dedicated_socket:
                needed = (cores + per_socket - 1) // per_socket
                per_node = sockets // needed
                formula = f"floor({sockets} CPU {'socket' if sockets == 1 else 'sockets'}/compute node ÷ ceil({cores} physical {'core' if cores == 1 else 'cores'}/batch ÷ {per_socket} physical cores/CPU socket))"
            else:
                per_node = sockets * per_socket // cores
                formula = f"floor(({sockets} CPU {'socket' if sockets == 1 else 'sockets'}/compute node × {per_socket} physical cores/CPU socket) ÷ {cores} physical {'core' if cores == 1 else 'cores'}/batch)"
            slots += per_node
            formulas[(formula, per_node)] += 1
        if not slots:
            name = configuration.get('solver_name') or 'A solver configuration'
            raise ValueError(f'{name} cannot run on any node in this partition.')
        capacities.append(slots)
        breakdowns.append([dict(nodes=count, formula=formula, per_node=per_node) for (formula,per_node),count in formulas.items()])
    if not capacities:
        raise ValueError('Add at least one solver configuration.')
    hardware = min(capacities)
    ceiling = [account_submit_limit] if account_submit_limit is not None else []
    # 0 means no maximum: only the hardware and the account's limit count.
    maximum = nonnegative(str(maximum_outstanding), 'maximum submitted SLURM tasks')
    ceiling += [maximum] if maximum else []
    parallelism = min([hardware, *ceiling])
    assumed_hardware = max(1, hardware // 2)
    assumed_parallelism = min([assumed_hardware, *ceiling])
    return dict(batch_size=max(1, (total_pairs + assumed_parallelism - 1) // assumed_parallelism),
                assumed_hardware_parallelism=assumed_hardware, assumed_parallelism=assumed_parallelism,
                total_pairs=total_pairs, node_count=len(nodes), hardware_parallelism=hardware,
                maximum_parallelism=parallelism, configuration_parallelism=capacities, capacity_breakdown=breakdowns)


def suggest(data):
    host, partition = workflows.alias(data.get('host')), workflows.alias(data.get('partition'))
    mode = data.get('mode')
    if mode == 'jobpairs':
        configurations = workflows.imported_rows(workflows.existing(data.get('jobpairs')), check_paths=False)
        count = len(configurations)
        group_counts = [1]*len(configurations)
    elif mode in {'interactive', 'configurations'}:
        configurations = (data.get('configurations') if mode == 'interactive' else
                          workflows.imported_rows(workflows.existing(data.get('configurations_file')), True, False))
        if not isinstance(configurations, list) or not configurations:
            raise ValueError('Add at least one solver configuration.')
        try:
            configurations = solver_inputs.copies(configurations)
        except ValueError:
            pass  # The editor and saving explain what is wrong.
        sources = []
        for value in data.get('globs', []):
            _, matches = workflows.problem_glob(value, materialize=False, host=host)
            sources.append(matches)
        problems = workflows.problem_selection.merge(sources,data.get('problem_selections',[]))
        count = len(configurations) * len(problems)
        group_counts = [len(problems)]*len(configurations)
    else:
        raise ValueError('Choose how to define solver-problem pairs.')
    configurations = [{**config, **workflows.effective_postprocessor(config, data)} for config in configurations]
    account = workflows.alias(data['account']) if data.get('account') else ''
    nodes = partition_nodes(host, partition, account) if account else partition_nodes(host, partition)
    submit_limit = getattr(nodes, 'submit_limit', __import__('site_config').get('default_account_submit_limit') if not account or account=='default' else None)
    result = estimate(configurations, count, data.get('max_outstanding', 50), nodes, submit_limit)
    balance = result['batch_size']
    options = (data.get('pair_order') or 'solver-major', data.get('max_outstanding', 50), nodes,
               getattr(nodes, 'active_tasks', None))
    try:
        linked, stages = workflows.linked_solvers(configurations)
    except ValueError:
        linked, stages = [], {}  # The editor and saving explain what is wrong.
    # Pairs that use each other's results are never split, so only whole groups of them fill a batch.
    unit = max(map(len, linked), default=1)
    fit = submission_fit(configurations, group_counts, data.get('batch_size') or balance, *options, account_submit_limit=submit_limit, linked=linked, stages=stages)
    target = -(-max(balance, fit['recommended_batch_size'] or 1) // unit) * unit
    wall_limits = [int(config.get('wc_limit', 1)) for config in configurations]
    overhead = 80 if data.get('get_computer_info', True) else 30
    policy = wall_time_policy(host, partition, account)
    wall_limit = policy['limit_seconds']
    unknown = any(limit == 0 for limit in wall_limits)
    max_wall = max(wall_limits)
    postprocessing = [workflows.postprocessor_settings(config, check_paths=False) for config in configurations]
    post_budgets = [0 if config['postprocessor_mode'] == 'none' else config['postprocessor_timeout'] + 5 for config in postprocessing]
    max_post = max(post_budgets)
    max_pair_budget = max(wall + overhead + post for wall, post in zip(wall_limits, post_budgets))
    time_capacity = None if unknown or wall_limit is None else (wall_limit-60)//max_pair_budget
    selected = min(target, max(unit,time_capacity//unit*unit)) if time_capacity is not None else target
    suggestion = submission_fit(configurations, group_counts, selected, *options, account_submit_limit=submit_limit, linked=linked, stages=stages)
    result.update(fit)
    result['linked_pairs'] = unit
    result.update(batch_size=selected, balance_batch_size=balance,
                  fit_batch_size=fit['recommended_batch_size'],
                  suggested_batches=suggestion['estimated_batches'],
                  suggested_fits=suggestion['submission_budget'] is None or suggestion['estimated_batches'] <= suggestion['submission_budget'])
    label = 'unlimited' if wall_limit is None else (f'{wall_limit/3600:g} hours' if wall_limit>=3600 else f'{wall_limit/60:g} minutes')
    result.update(wall_limit_seconds=wall_limit, wall_limit_label=label, wall_time_policy=policy, batch_startup_seconds=60,
                  pair_overhead_seconds=overhead, max_pair_wall_seconds=max_wall,
                  max_postprocessor_seconds=max_post, configuration_postprocessor_seconds=post_budgets,
                  configuration_wall_seconds=wall_limits,
                  max_pair_budget_seconds=max_pair_budget,
                  wall_time_unknown=unknown, wall_time_capacity=time_capacity,
                  wall_single_pair_fits=None if unknown or time_capacity is None else time_capacity>=unit,
                  unconstrained_batch_size=target,
                  selected_size_exceeds_wall=(wall_limit is not None and (604800>wall_limit if unknown else max(int(data.get('batch_size') or selected),unit)>time_capacity)))
    # One recommendation is used by the field, explanation and submission warning.
    result.update(configuration_count=len(configurations), problem_count=None if mode=='jobpairs' else len(problems),
                  configuration_names=[str(c.get('solver_name') or f'Solver {i+1}') for i,c in enumerate(configurations)],
                  workflow_submit_limit=int(data.get('max_outstanding', 50)) or None, account=account or 'default')
    result['recommended_batch_size'] = selected if fit['recommended_batch_size'] else None
    result['recommended_batches'] = suggestion['estimated_batches'] if fit['recommended_batch_size'] else None
    return result


def submission_fit(configurations, counts, batch_size, pair_order, maximum_outstanding, nodes, active_tasks=None, account_submit_limit=50, linked=(), stages=None):
    """Count the same homogeneous batches the core planner creates."""
    from collections import Counter
    groups = Counter()
    units = {}  # Per allocation: the sizes of the groups of linked pairs, and how many there are of each.
    group_of = {index: group for group in linked for index in group}
    for index, (configuration, count) in enumerate(zip(configurations, counts)):
        core_text = str(configuration.get('cores') or '1')
        dedicated_cpu = boolean(str(configuration.get('exclusive_cpu') or ''), 'dedicated CPU')
        dedicated_node = boolean(str(configuration.get('exclusive_node') or ''), 'dedicated node')
        if core_text.lower() == 'all':
            topology = {(n['sockets'], n['cores_per_socket']) for n in nodes}
            if len(topology) != 1: raise ValueError('All cores requires homogeneous socket/core topology.')
            sockets, per_socket = topology.pop()
            cores = per_socket*(sockets if dedicated_node else 1)
        else: cores = positive(core_text, 'solver cores')
        cpus = str(configuration.get('cpus') or 'auto')
        allocation = ((stages or {}).get(index, 0), cores, int(configuration.get('threads_per_core') or 1),
                      0 if cpus.lower() == 'auto' else int(cpus), dedicated_cpu, dedicated_node)
        groups[allocation] += count
        group = group_of.get(index, [index])
        if index == min(group):
            units.setdefault(allocation, []).append((len(group), count))
    size = positive(str(batch_size), 'solver-problem pairs per batch')
    window = nonnegative(str(maximum_outstanding), 'maximum submitted SLURM tasks') or None
    free = (max(0, account_submit_limit-active_tasks) if active_tasks is not None else account_submit_limit) if account_submit_limit is not None else None
    # None: neither the job nor the account has a limit, so every batch can be submitted at once.
    budget = min((limit for limit in (free, window) if limit is not None), default=None)
    def count_batches(size):
        if not linked: return sum((count+size-1)//size for count in groups.values())
        batches = 0
        for members in units.values():
            free_pairs = 0  # In the open batch; a group that does not fit starts another one, as in the planner.
            for length, count in members:
                fitting = min(count, free_pairs//length); count -= fitting; free_pairs -= fitting*length
                if count:
                    per_batch = max(1, size//length); more = -(-count//per_batch)
                    batches += more; free_pairs = max(0, size - (count-(more-1)*per_batch)*length)
        return batches
    batches = count_batches(size)
    recommendation = None
    if budget is None:
        recommendation = 1
    elif len(groups) <= budget:
        low, high = 1, max(groups.values(), default=1)
        while low < high:
            middle = (low+high)//2
            if count_batches(middle) <= budget: high = middle
            else: low = middle+1
        recommendation = low
    return dict(estimated_batches=batches, submission_budget=budget, account_submit_limit=account_submit_limit,
                minimum_batches=len(groups), group_pair_counts=list(groups.values()), account_active_tasks=active_tasks, account_free_slots=free,
                recommended_batch_size=recommendation,
                recommended_batches=count_batches(recommendation) if recommendation else None)
