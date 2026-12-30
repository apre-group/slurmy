"""Results of one solver as inputs of another: {{stdout(NAME)}}, {{stderr(NAME)}} and {{data(NAME,FIELD)}}.

NAME is another solver of the same workflow, and its results are those for the same problem. When the
workflow is prepared, substitute() turns the placeholders into quoted shell variables, and link() finds the
pairs they refer to; such pairs run in the same batch, in the order in which they need each other. Just before a
pair starts, resolve() reads the results of the pairs it refers to and gives the values of its variables.

This file is also copied into every job: ``python3 solver_inputs.py JOB BATCH_ID FOLDER INPUTS_JSON`` prints the
variables as shell exports, and exits with status 3 when a pair it needs has no complete result yet.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
import re
import shlex
import sys
import tarfile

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


_SAME = (('cores', 'physical cores'), ('threads_per_core', 'threads per core'), ('cpus', 'CPU sockets'),
         ('exclusive_cpu', 'dedicated CPU sockets'), ('exclusive_node', 'dedicated node'))


def link(tasks):
    """Give each task that refers to other solvers its "inputs", with the pairs they come from. Returns the groups of
    linked tasks, each in an order in which they can run."""
    asked = [(task, references(task['command'])) for task in tasks]
    if not any(found for _, found in asked):
        return []
    solvers, pairs = {}, {}
    for task in tasks:
        solvers.setdefault(task['solver'], task)
        pairs.setdefault((task['solver'], task['problem'], task['remote_problem']), []).append(task)
    needs = {}
    for task, found in asked:
        for reference in found:
            name, solver = reference['solver'], task['solver']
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
            source = sources[0]
            different = [label for key, label in _SAME if source[key] != task[key]]
            if different:
                raise ValueError(f'{solver} uses the results of {name}, so both must have the same settings for: ' + ', '.join(different) + '.')
            task.setdefault('inputs', []).append(dict(reference, task=source['task_id']))
            needs.setdefault(task['task_id'], set()).add(source['task_id'])
    by_id = {task['task_id']: task for task in tasks}
    linked = {}
    for task_id, sources in needs.items():
        for source in sources:
            linked.setdefault(task_id, set()).add(source)
            linked.setdefault(source, set()).add(task_id)
    groups, seen = [], set()
    for task in tasks:
        if task['task_id'] not in linked or task['task_id'] in seen:
            continue
        members, waiting = [], [task['task_id']]
        while waiting:
            current = waiting.pop()
            if current not in seen:
                seen.add(current)
                members.append(current)
                waiting.extend(linked[current] - seen)
        ordered, remaining = [], sorted(members)
        while remaining:
            ready = next((member for member in remaining if not needs.get(member, set()) - set(ordered)), None)
            if ready is None:
                raise ValueError("These solvers wait for each other's results in a circle: "
                                 + ', '.join(dict.fromkeys(by_id[member]['solver'] for member in remaining)) + '.')
            ordered.append(ready)
            remaining.remove(ready)
        groups.append([by_id[member] for member in ordered])
    return groups


def by_dependency(names, uses):
    """NAMES with each solver after those whose results it uses (USES: a set per name), otherwise in the given order."""
    names, result = list(names), []
    known = set(names)
    while names:
        following = next((name for name in names if not (set(uses.get(name, ())) & known) - {name, *result}), names[0])
        names.remove(following)
        result.append(following)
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
            result = job / 'results' / f'batch_{int(batch_id):06d}_task_{task:09d}.csv'
            try:
                with result.open(newline='', encoding='utf-8', errors='replace') as stream:
                    rows[task] = next(csv.DictReader(stream), None)
            except OSError:
                rows[task] = None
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
