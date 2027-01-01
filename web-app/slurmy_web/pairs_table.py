"""The Solver-Problem Pairs table: its cells, searches, selections, order and summary."""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from pathlib import PurePosixPath

import solver_inputs
import szs
from flask import abort, request

from .job_results import batch_allocations, call_outcome, job_outcomes, unfinished_call
from .slurmy_paths import problem_path, problem_source


def add_success_times(totals, cpu, wall):
    if cpu is not None and math.isfinite(cpu):
        totals[0] += cpu; totals[1] += 1
    if wall is not None and math.isfinite(wall):
        totals[2] += wall; totals[3] += 1


def average_success_times(totals):
    """Average CPU and WC seconds over successful pairs (None when there are none)."""
    cpu_sum, cpu_count, wall_sum, wall_count = totals or (0.0, 0, 0.0, 0)
    return dict(success_cpu=cpu_sum / cpu_count if cpu_count else None,
                success_wall=wall_sum / wall_count if wall_count else None)


def pair_matrix(job):
    """Problems × solvers: each solver-problem pair's status code, CPU and wall time.

    Problems keep the order in which the workflow lists them (first appearance in
    pair order). A pair counts as Success when its solver-reported status is in
    the SZS Success ontology, as in the Results Overview."""
    problems, cells, success, solvers, uses = {}, {}, Counter(), {}, {}
    no_success, solver_problems = Counter(), Counter()
    outcomes, shown = job_outcomes(job), {}
    success_times = defaultdict(lambda: [0.0, 0, 0.0, 0])  # per solver: CPU sum, count, WC sum, count
    batch_records = None
    for task_id in sorted(set(job.tasks) | set(job.results)):
        definition = job.tasks.get(task_id)
        if not definition:
            continue
        solvers.setdefault(definition.solver, None)
        for used in getattr(definition, 'uses', ()):
            uses.setdefault(definition.solver, {})[used] = None
        problem = problem_source(definition)
        problems.setdefault(problem, len(problems))
        key = (problem, definition.solver)
        if key in cells:
            continue
        solver_problems[definition.solver] += 1
        result = job.results.get(task_id)
        if result is None:
            progress = job.call_progress.get(task_id)
            # Not finished yet: the SZS status InProgress (INP), with the pair's own state
            # (queued, pending, running, …) shown where finished pairs show their times.
            progress = job.call_progress.get(task_id)
            try:
                if batch_records is None:
                    batch_records = batch_allocations(job)
                state = unfinished_call(job, task_id, progress, batch_records)[0]
            except (AttributeError, KeyError, TypeError, ValueError):
                state = 'running' if progress and progress.state == 'running' else 'pending'
            cells[key] = dict(id=task_id, code='INP', label='InProgress (INP)', state=state, cpu=None, wall=None, success=False, finished=False,
                              outcome=['Not finished', ''])
            continue
        label, source = outcomes.get(task_id) or call_outcome(result)
        if (label, source) not in shown:
            if source == 'solver':
                code = szs.mnemonic(label) or label
            elif source == 'resource limiter':
                code = szs.mnemonic(szs.LIMITS.get(label, '')) or label
            elif szs.mnemonic(label):
                code = szs.mnemonic(label)
            else:
                code = label
            shown_source = 'limiter' if source == 'resource limiter' else source
            shown[(label, source)] = (code, label + (f' ({shown_source})' if shown_source else ''),
                                      source == 'solver' and szs.ontology(label) == 'Success', [label, source])
        code, text, is_success, outcome = shown[(label, source)]
        if is_success:
            add_success_times(success_times[definition.solver], result.cpu_seconds, result.wall_seconds)
            success[definition.solver] += 1
        else:
            no_success[definition.solver] += 1
        cells[key] = dict(id=task_id, code=code, label=text,
                          cpu=result.cpu_seconds, wall=result.wall_seconds, success=is_success, finished=True,
                          outcome=outcome)
        # A postprocessor's short text for the table (SZS data display=...).
        display = result.postprocess_data.get('display')
        if isinstance(display, str) and display.strip():
            cells[key]['display'] = display.strip()[:60]
    ordered_solvers = sorted(solvers, key=lambda name: (-success[name], name.casefold()))
    return dict(problems=sorted(problems, key=problems.get), solvers=ordered_solvers,
                success=[success[name] for name in ordered_solvers], cells=cells,
                added=list(solvers), uses={name: list(used) for name, used in uses.items()},
                summary=[dict(success=success[name], no_success=no_success[name], problems=solver_problems[name],
                              **average_success_times(success_times.get(name))) for name in ordered_solvers])


def selected_outcomes():
    """Statuses chosen in the Results Overview, as (label, source) pairs (as for the pairs list)."""
    outcomes, origins = request.args.getlist('outcome'), request.args.getlist('origin')
    if outcomes and not origins:
        origins = [''] * len(outcomes)
    if len(outcomes) != len(origins) or any(not label or len(label) > 100 or len(source) > 40 for label, source in zip(outcomes, origins)):
        abort(400, 'Invalid outcome filter.')
    return set(zip(outcomes, origins))


SOLVER_ORDERS = ('added', 'name', 'dependency-name', 'dependency-added')


def natural_name(name):
    """Alphabetical, ignoring letter case, with numbers by value (3.5 before 3.10), as in the workflow editor."""
    return [(1, int(part), '') if part.isdigit() else (0, 0, part) for part in re.findall(r'\d+|\D+', name.casefold())], name


def matrix_of(job):
    """pair_matrix(job), worked out once for each update from the cluster."""
    if not hasattr(job, '_pair_matrix'):
        job._pair_matrix = pair_matrix(job)
    return job._pair_matrix


def ordered_solvers(matrix):
    """Solvers by decreasing Success count; equal counts by increasing average CPU or WC time
    of their successful pairs (the tie query argument), then by name. The columns argument asks for one of the
    workflow editor's orders instead: added, name, dependency-added or dependency-name."""
    columns = request.args.get('columns')
    if columns in SOLVER_ORDERS:
        order = matrix['added'] if columns.endswith('added') else sorted(matrix['solvers'], key=natural_name)
        return solver_inputs.by_dependency(order, matrix['uses']) if columns.startswith('dependency-') else order
    which = 'wall' if request.args.get('tie') == 'wall' else 'cpu'
    summary = dict(zip(matrix['solvers'], matrix['summary']))

    def key(solver):
        average = summary[solver].get('success_' + which)
        return (-summary[solver]['success'], math.inf if average is None else average, solver.casefold())
    return sorted(matrix['solvers'], key=key)


def selected_solvers(matrix):
    """Solvers chosen in the Solver Results Summary (all of them when none are chosen), in table order."""
    chosen = set(request.args.getlist('solver'))
    return [solver for solver in ordered_solvers(matrix) if not chosen or solver in chosen]


def matching_problems(matrix, problems, selected, solvers=None):
    """Problems where at least one (shown) solver's pair has one of the selected statuses."""
    if not selected:
        return problems
    wanted = wanted_outcomes(selected)

    def matches(cell):
        return bool(cell) and tuple(cell['outcome']) in wanted
    return [path for path in problems if any(matches(matrix['cells'].get((path, solver))) for solver in (solvers or matrix['solvers']))]


def searched_problems(problems):
    """Problems whose shown path (and so name) contains the search query argument, ignoring case."""
    text = request.args.get('search', '').strip().casefold()
    if len(text) > 500:
        abort(400, 'Search text is too long.')
    return [path for path in problems if text in problem_path(path).casefold()] if text else problems


def following_problems(matrix, problems):
    """Problems of a count chosen in the table of solutions and following solvers: those that the solver "solved"
    solved, and, with "by", to which that following solver gave the status "bylabel" ("byorigin")."""
    root, name = request.args.get('solved'), request.args.get('by')
    if not root:
        return problems
    from .following import chosen_problems
    return chosen_problems(matrix, problems, root, name, (request.args.get('bylabel', ''), request.args.get('byorigin', '')))


def requested_pairs(job):
    """What the Solver-Problem Pairs table, and its download as CSV, show for this request: the whole table, the order
    of its problems, and the solvers, problems and summary after the searches and selections."""
    order = request.args.get('order', 'workflow')
    if order not in {'workflow', 'name'}:
        abort(400, 'Order must be workflow or name.')
    matrix, selected = matrix_of(job), selected_outcomes()
    problems = matrix['problems']
    if order == 'name':
        problems = sorted(problems, key=lambda path: (problem_name(path).casefold(), path))
    solvers = selected_solvers(matrix)
    problems = matching_problems(matrix, following_problems(matrix, searched_problems(problems)), selected, solvers)
    return matrix, order, solvers, problems, filtered_summary(matrix, problems, selected, solvers)


def wanted_outcomes(selected):
    return selected | {(szs.canonical(label), source) for label, source in selected if source == 'solver'}


def filtered_summary(matrix, problems, selected, solvers=None):
    """Summary per solver of the displayed PROBLEMS (those left by the search and the selected statuses,
    on all pages). With statuses selected, Successes/NoSuccesses count only pairs with a selected status."""
    solvers = solvers or matrix['solvers']
    if not selected and len(problems) == len(matrix['problems']):
        base = dict(zip(matrix['solvers'], matrix['summary']))
        return [base[solver] for solver in solvers]
    wanted = wanted_outcomes(selected)
    summary = []
    for solver in solvers:
        cells = [cell for cell in (matrix['cells'].get((path, solver)) for path in problems) if cell]
        chosen = [cell for cell in cells if not selected or tuple(cell['outcome']) in wanted]
        totals = [0.0, 0, 0.0, 0]
        for cell in chosen:
            if cell['success']:
                add_success_times(totals, cell['cpu'], cell['wall'])
        summary.append(dict(success=sum(cell['success'] for cell in chosen),
                            no_success=sum(cell['finished'] and not cell['success'] for cell in chosen),
                            problems=len(cells), **average_success_times(totals)))
    return summary


def problem_name(path):
    return PurePosixPath(str(path).removeprefix('tptp:')).name or str(path)
