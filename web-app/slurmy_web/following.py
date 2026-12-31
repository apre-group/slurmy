"""What the solvers that use another solver's results say about its solutions, e.g. a proof checker's statuses."""
from collections import Counter

import solver_inputs
from .web_pages import full_label, table_label


def followers(matrix):
    """For each solver that others follow, and that itself follows none: those that use its results, directly or
    through others, each after the ones that it uses."""
    uses, names = matrix.get('uses') or {}, matrix.get('added') or matrix['solvers']
    result = {}
    for root in names:
        if any(name in names for name in uses.get(root, ())):
            continue
        reached, waiting = {root}, [root]
        while waiting:
            source = waiting.pop()
            for name in names:
                if name not in reached and source in uses.get(name, ()):
                    reached.add(name)
                    waiting.append(name)
        if len(reached) > 1:
            order = solver_inputs.by_dependency([root] + [name for name in names if name in reached and name != root], uses)
            result[root] = order[1:]
    return result


def solved(matrix, root):
    """The problems that ROOT solved."""
    return [path for path in matrix['problems'] if (matrix['cells'].get((path, root)) or {}).get('success')]


def following_table(matrix):
    """The rows (a solver, how many problems it solved, and per column the statuses that the following solver gave
    for those problems) and the columns, headed by the short names of the following solvers."""
    columns, rows, totals = [], [], {}
    for root, names in followers(matrix).items():
        problems, cells = solved(matrix, root), {}
        short = solver_inputs.headings([root, *names], matrix['uses'])[1:]
        for name, heading in zip(names, short):
            if heading in cells or short.count(heading) > 1:
                heading = name
            if heading not in columns:
                columns.append(heading)
            counts = Counter(tuple(cell['outcome']) for path in problems if (cell := matrix['cells'].get((path, name))))
            totals.setdefault(heading, Counter()).update(counts)
            cells[heading] = dict(solver=name, counts=counts)
        rows.append(dict(solver=root, solutions=len(problems), cells=cells))
    for row in rows:
        row['cells'] = [cell and dict(solver=cell['solver'], counts=[
            dict(label=label, source=source, count=count, short=table_label(label, source).removesuffix(' (solver)'), name=full_label(label, source).removesuffix(' (solver)'))
            for (label, source), count in sorted(cell['counts'].items(), key=lambda item: (item[0][0] == 'Not finished', -totals[heading][item[0]], item[0]))])
            for heading in columns for cell in [row['cells'].get(heading)]]
    return dict(columns=columns, rows=rows)


def chosen_problems(matrix, problems, root, name=None, outcome=None):
    """Those of PROBLEMS that ROOT solved, and to which the solver NAME gave the status OUTCOME."""
    wanted = set(solved(matrix, root))
    return [path for path in problems if path in wanted
            and (name is None or tuple((matrix['cells'].get((path, name)) or {}).get('outcome', ())) == outcome)]
