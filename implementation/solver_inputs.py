"""Results of one solver as inputs of another: {{stdout(NAME)}}, {{stderr(NAME)}} and {{data(NAME,FIELD)}}.

NAME is another solver of the same workflow, and its results are those for the same problem. When the
workflow is prepared, substitute() turns the placeholders into quoted shell variables, and link() finds the
pairs they refer to; such pairs run in the same batch, in the order in which they need each other, or in a later
batch if their core settings differ. Just before a pair starts, resolve() reads the results of the pairs it refers
to and gives the values of its variables.

A solver can also be written once for several others: NAME is then * for every solver that uses no other's results,
[A,B] for those named, and V-* or V-[A,B] for the copies of the solver V, which itself is written that way. copies()
makes one copy of it for each of them, before the solver-problem pairs are made; the rest sees only the copies.

This file is also copied into every job: ``python3 solver_inputs.py JOB BATCH_ID FOLDER INPUTS_JSON`` prints the
variables as shell exports, and exits with status 3 when a pair it needs has no complete result yet.
"""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path
import re
import shlex
import sys
import tarfile
import time

REFERENCE = re.compile(r'\{\{\s*([a-z_]+)\((.*?)\)\s*\}\}')
_FIELD = re.compile(r'[A-Za-z_][A-Za-z0-9_.-]{0,127}')
_STREAMS = {'stdout': '.solver.log', 'stderr': '.solver-stderr.log'}


def _reference(match):
    kind, text = match[1], match[2]
    if kind in _STREAMS:
        name, field = text.strip(), ''
    elif kind == 'data':
        name, comma, field = text.rpartition(',')
        name, field = name.strip(), field.strip()
        if not comma or not _FIELD.fullmatch(field):
            raise ValueError(f'Write {match[0]} as {{{{data(SOLVER,FIELD)}}}}, for example {{{{data(E,status)}}}}.')
    elif kind in {'status', 'output'}:
        raise ValueError(f'Instead of {match[0]} use {{{{data({text.strip()},{kind})}}}}.')
    else:
        raise ValueError(f'Unknown placeholder {match[0]}. Use {{{{stdout(SOLVER)}}}}, {{{{stderr(SOLVER)}}}} or {{{{data(SOLVER,FIELD)}}}}.')
    if not name:
        raise ValueError(f'{match[0]} needs the name of a solver.')
    return dict(kind=kind, solver=name, field=field)


def references(command):
    """The inputs that COMMAND refers to, each once and in order."""
    found = []
    for match in REFERENCE.finditer(command or ''):
        reference = _reference(match)
        if reference not in found:
            found.append(reference)
    return found


def variable(index, reference):
    """A shell variable whose name also says what it is, as commands are shown with it."""
    label = '_'.join(part for part in (reference['kind'], reference['solver'], reference['field']) if part)
    return f'SLURMY_{index}_' + re.sub(r'[^A-Za-z0-9]+', '_', label).strip('_')


def substitute(command):
    """COMMAND with its references as quoted shell variables, so that no value is ever read as shell code."""
    found = references(command)
    if not found:
        return command
    result, quote, index = [], '', 0
    while index < len(command):
        match = REFERENCE.match(command, index)
        if match:
            if quote == "'":
                raise ValueError(f'Take {match[0]} out of the single quotes; Slurmy quotes its value.')
            reference = _reference(match)
            value = '${' + variable(found.index(reference) + 1, reference) + '}'
            result.append(value if quote else '"' + value + '"')
            index = match.end()
            continue
        character = command[index]
        if character == '\\' and quote != "'":
            result.append(command[index:index + 2])
            index += 2
            continue
        if character in '\'"' and (not quote or quote == character):
            quote = '' if quote else character
        result.append(character)
        index += 1
    return ''.join(result)


_MANY = re.compile(r'(?:(.+)-)?(?:\*|\[(.*)\])', re.S)
MAXIMUM_NAME = 80
WAIT_SECONDS = int(os.environ.get('SLURMY_WAIT_SECONDS') or 20)


def many(name):
    """For * and [A,B], alone or after V-: the solver V (or '') and the names (None for *). None for one solver's name."""
    match = _MANY.fullmatch(name)
    if not match:
        return None
    if match[2] is None:
        return match[1] or '', None
    names = [part.strip() for part in match[2].split(',')]
    if not all(names):
        raise ValueError(f'{name} needs the names of solvers, separated by commas, for example [E,Vampire].')
    return match[1] or '', list(dict.fromkeys(names))


def copies(rows):
    """ROWS (solvers, in the order of the workflow) with each one that is written for several solvers replaced by its
    copies: V-A, V-B, etc."""
    names = [str(row.get('solver_name') or '').strip() for row in rows]
    wanted = [[(reference, many(reference['solver'])) for reference in references(row.get('command'))] for row in rows]
    repeated = {index: [found for _, found in items if found] for index, items in enumerate(wanted) if any(found for _, found in items)}
    if not repeated:
        return list(rows)
    for name in names:
        if re.search(r'[*\[\],]', name):
            raise ValueError(f'The solver name {name} cannot contain *, [, ] or a comma, because the workflow uses them to choose solvers.')
    for name, items in zip(names, wanted):
        for reference, found in items:
            if not found and reference['solver'] in names and names.index(reference['solver']) in repeated:
                raise ValueError('The command of {0} refers to {1}, which has a copy for each of several solvers. Use {1}-* or {1}-[...] for them.'.format(name, reference['solver']))
    plain = [name for name, items in zip(names, wanted) if not items]
    labels, made = {}, {}

    def label(index, waiting=()):
        """The start of the names of a solver's copies: V, or W-V if it uses the copies of V."""
        if index in waiting:
            raise ValueError("These solvers wait for each other's results in a circle: " + ', '.join(names[other] for other in waiting) + '.')
        if index not in labels:
            before = next((start for start, _ in repeated[index] if start), '')
            labels[index] = names[index] + ('-' + label(source(before, index, waiting), (*waiting, index)) if before else '')
        return labels[index]

    def source(start, user, waiting=()):
        """The solver that is written for several others and is called START, or whose copies' names start with it."""
        found = next((index for index in repeated if names[index] == start), None)
        if found is None:
            found = next((index for index in repeated if index != user and index not in waiting and label(index, (*waiting, user)) == start), None)
        if found is None:
            raise ValueError(f'The command of {names[user]} refers to the copies of {start}, but '
                             + (f'{start} is not used for several solvers.' if start in names else f'this workflow does not have the solver {start}.'))
        return found

    def make(index):
        """The copies of a solver, by the name of the solver that each is for."""
        if index in made:
            return made[index]
        name, start = names[index], label(index)
        lists = [chosen for _, chosen in repeated[index] if chosen is not None]
        if any(set(chosen) != set(lists[0]) for chosen in lists):
            raise ValueError(f'The command of {name} has different lists of solvers; they must be the same.')
        earlier = {before: make(source(before, index)) for before, _ in repeated[index] if before}
        chosen = lists[0] if lists else [other for other in (next(iter(earlier.values())) if earlier else plain)
                                         if all(other in group for group in earlier.values())]
        if not chosen:
            raise ValueError(f'The command of {name} is for other solvers, but there are none.')
        for other in chosen:
            if other not in names:
                raise ValueError(f'The command of {name} refers to the solver {other}, which this workflow does not have.')
            if names.index(other) in repeated:
                raise ValueError(f'The command of {name} refers to {other}, which has a copy for each of several solvers. Use {other}-* or {other}-[...] for them.')
            for before, group in earlier.items():
                if other not in group:
                    raise ValueError(f'The command of {name} refers to the copy of {before} for {other}, but {before} is not used for {other}.')
        made[index] = {}
        for other in chosen:
            def one(match):
                reference = _reference(match)
                found = many(reference['solver'])
                if not found:
                    return match[0]
                target = (label(source(found[0], index)) + '-' if found[0] else '') + other
                return '{{' + reference['kind'] + '(' + target + (',' + reference['field'] if reference['field'] else '') + ')}}'
            copy = {**rows[index], 'solver_name': f'{start}-{other}', 'command': REFERENCE.sub(one, rows[index]['command'])}
            if len(copy['solver_name']) > MAXIMUM_NAME:
                raise ValueError(f"The name {copy['solver_name']} has more than {MAXIMUM_NAME} characters. Use shorter solver names.")
            made[index][other] = copy
        return made[index]

    result = []
    for index, row in enumerate(rows):
        result.extend(make(index).values() if index in repeated else [row])
    seen = set()
    for row in result:
        name = str(row.get('solver_name') or '').strip()
        if name and name.casefold() in seen:
            raise ValueError(f'Two solvers would be called {name}. Rename one of the solvers.')
        seen.add(name.casefold())
    return result


_ALLOCATION = ('cores', 'threads_per_core', 'cpus', 'exclusive_cpu', 'exclusive_node')


def link(tasks):
    """Give each task that refers to other solvers its "inputs", with the pairs they come from. Returns the groups of
    linked tasks that run in one batch, each in an order in which they can run, and the stage of every linked task.

    Linked tasks with the same core settings share a batch. A task that needs the results of one with other settings
    runs in a later stage: in a batch of its own kind, which waits for the batches of the earlier stages it needs."""
    asked = [(task, references(task['command'])) for task in tasks]
    if not any(found for _, found in asked):
        return [], {}
    solvers, pairs = {}, {}
    for task in tasks:
        solvers.setdefault(task['solver'], task)
        pairs.setdefault((task['solver'], task['problem'], task['remote_problem']), []).append(task)
    needs, users = {}, {}
    for task, found in asked:
        for reference in found:
            name, solver = reference['solver'], task['solver']
            if many(name):
                raise ValueError(f'The command of {solver} is for several solvers ({name}); that works only for the solvers of a workflow, not in a list of solver-problem pairs.')
            if name == solver:
                raise ValueError(f'The command of {solver} refers to its own results.')
            if name not in solvers:
                close = next((other for other in solvers if other.casefold() == name.casefold()), None)
                raise ValueError(f'The command of {solver} refers to the solver {name}, which this workflow does not have.'
                                 + (f' Did you mean {close}?' if close else ''))
            sources = pairs.get((name, task['problem'], task['remote_problem']), [])
            if len(sources) != 1:
                raise ValueError(f'The command of {solver} refers to {name}, but {name} runs '
                                 + ('more than once' if sources else 'not') + f" on the problem {Path(task['problem']).name}.")
            source = sources[0]['task_id']
            task.setdefault('inputs', []).append(dict(reference, task=source))
            needs.setdefault(task['task_id'], set()).add(source)
            users.setdefault(source, set()).add(task['task_id'])
    by_id = {task['task_id']: task for task in tasks if task['task_id'] in needs or task['task_id'] in users}
    # In an order in which they can run, with the stage of each.
    waiting = {task_id: len(needs.get(task_id, ())) for task_id in by_id}
    ready, ordered, stages = [task_id for task_id in by_id if not waiting[task_id]], [], {}
    allocation = {task_id: tuple(task[key] for key in _ALLOCATION) for task_id, task in by_id.items()}
    for task_id in ready:  # Grows while it is read.
        stages[task_id] = max((stages[source] + (allocation[source] != allocation[task_id]) for source in needs.get(task_id, ())), default=0)
        ordered.append(task_id)
        for user in sorted(users.get(task_id, ())):
            waiting[user] -= 1
            if not waiting[user]:
                ready.append(user)
    if len(ordered) < len(by_id):
        raise ValueError("These solvers wait for each other's results in a circle: "
                         + ', '.join(dict.fromkeys(by_id[task_id]['solver'] for task_id in by_id if task_id not in stages)) + '.')
    together = {}
    for task_id, sources in needs.items():
        for source in sources:
            if stages[source] == stages[task_id] and allocation[source] == allocation[task_id]:
                together.setdefault(task_id, set()).add(source)
                together.setdefault(source, set()).add(task_id)
    place, groups, seen = {task_id: index for index, task_id in enumerate(ordered)}, [], set()
    for task_id in by_id:
        if task_id not in together or task_id in seen:
            continue
        members, following = [], [task_id]
        while following:
            current = following.pop()
            if current not in seen:
                seen.add(current)
                members.append(current)
                following.extend(together[current] - seen)
        groups.append([by_id[member] for member in sorted(members, key=place.get)])
    return groups, stages


def by_dependency(names, uses):
    """NAMES with each solver after those whose results it uses (USES: a set per name), otherwise in the given order."""
    names, result = list(names), []
    known = set(names)
    while names:
        following = next((name for name in names if not (set(uses.get(name, ())) & known) - {name, *result}), names[0])
        names.remove(following)
        result.append(following)
    return result


def headings(names, uses):
    """Short names for solvers shown side by side: a copy, such as V-A, is only V while it follows A, or other solvers
    that follow A and use its results (USES: the solvers that each one uses)."""
    result, group = [], []
    for name in names:
        following = [other for other in uses.get(name, ()) if other in group]
        ending = max((other for other in following if name.endswith('-' + other)), key=len, default='')
        result.append(name[:-len(ending) - 1] if ending else name)
        group = [*group, name] if following else [name]
    return result


class NotReady(Exception):
    pass


def _value(row, field):
    try:
        data = json.loads(row.get('postprocess_data') or '{}')
    except ValueError:
        data = {}
    value = data.get(field) if isinstance(data, dict) else None
    if value not in (None, ''):
        return str(value).replace('\0', '')
    if field == 'status':
        return {'time-limit': 'Timeout', 'memory-limit': 'MemoryOut'}.get(row.get('status'), 'Unknown')
    return ''


def resolve(job, batch_id, folder, inputs):
    """The values of a pair's variables; the files for stdout and stderr are written into FOLDER."""
    job, folder = Path(job), Path(folder)
    rows, values, wanted = {}, {}, {}
    for index, item in enumerate(inputs, 1):
        task = int(item['task'])
        if task not in rows:
            # A pair in an earlier batch ("batch") has just finished on another node, so a shared filesystem may
            # take a moment to show its result here.
            source, patience = int(item.get('batch', batch_id)), WAIT_SECONDS if int(item.get('batch', batch_id)) != int(batch_id) else 0
            result, deadline = job / 'results' / f'batch_{source:06d}_task_{task:09d}.csv', time.monotonic() + patience
            while True:
                try:
                    with result.open(newline='', encoding='utf-8', errors='replace') as stream:
                        rows[task] = next(csv.DictReader(stream), None)
                    break
                except OSError:
                    rows[task] = None
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(1)
                    try:
                        os.listdir(result.parent)
                    except OSError:
                        pass
            if not rows[task] or rows[task].get('complete') != 'true':
                raise NotReady(f"{item['solver']} has no complete result for this problem yet, so this pair cannot run. Resume the job to run both.")
        name = variable(index, item)
        if item['kind'] == 'data':
            values[name] = _value(rows[task], item['field'])
        else:
            path = folder / f"{index}-{item['kind']}.log"
            path.write_bytes(b'')
            values[name] = str(path)
            wanted.setdefault(task, []).append((_STREAMS[item['kind']], path))
    for task, files in wanted.items():
        with tarfile.open(job / 'results' / rows[task]['archive'], 'r:gz') as archive:
            for member in archive:
                for suffix, path in files:
                    if member.isfile() and member.name.endswith(suffix):
                        with archive.extractfile(member) as source, path.open('wb') as output:
                            for block in iter(lambda: source.read(1 << 20), b''):
                                output.write(block)
    return values


def main(argv):
    job, batch_id, folder, inputs = argv
    try:
        values = resolve(job, batch_id, folder, json.loads(inputs))
    except NotReady as error:
        print(error, file=sys.stderr)
        return 3
    for name, value in values.items():
        print(f'export {name}={shlex.quote(value)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
