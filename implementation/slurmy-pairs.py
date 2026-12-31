#!/usr/bin/env python3
"""Expand solver configurations over problem files, globs, and archives."""
from __future__ import annotations

import argparse
import csv
import json
import problem_selection
import solver_inputs
import os
from pathlib import Path
import sys
import tempfile

from slurmy import COLUMNS, PAIR_ORDERS, SlurmyError, order_jobpairs, path_at, read_pairs
from slurmy_archives import expand_problem_pattern, expand_cluster_tptp_many, expand_cluster_paths_many


def expand(configurations: list[Path], patterns: list[str], output: Path,
           order: str = "solver-major", selections=None) -> int:
    sources = []
    host=__import__('site_config').ssh_host()
    cluster_matches=expand_cluster_tptp_many([p for p in patterns if p.startswith('tptp://')],host)
    cluster_matches.update(expand_cluster_paths_many([p for p in patterns if p.startswith('cluster:')],host))
    for pattern in patterns:
        matches = (cluster_matches[pattern]
                   if pattern in cluster_matches else expand_problem_pattern(pattern))
        sources.append(matches)
    problems=problem_selection.merge(sources,selections)
    solvers = []
    for filename in configurations:
        with filename.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            required = set(COLUMNS) - {"solver_name", "problem", "threads_per_core", "exclusive_cpu", "exclusive_node", "omit_cpu_limit", "omit_wc_limit", "omit_mem_limit", "environment", "postprocessor_mode", "postprocessor_directory", "postprocessor_command", "postprocessor_timeout"}
            headers = reader.fieldnames or []
            if len(set(headers)) != len(headers) or not required <= set(headers) or set(headers) - (set(COLUMNS) - {"problem"}):
                raise SlurmyError(f"{filename}: configuration columns are {', '.join(c for c in COLUMNS if c != 'problem')}")
            for row in reader:
                if None in row or any(not row.get(key, '').strip() for key in required):
                    raise SlurmyError(f"{filename}: malformed configuration row")
                row['solver_directory'] = str(path_at(row['solver_directory'], filename.resolve().parent))
                if row.get('postprocessor_directory'):row['postprocessor_directory']=str(path_at(row['postprocessor_directory'],filename.resolve().parent))
                solvers.append({**row, "solver_name": row.get("solver_name", "")})
    rows = [{**row, "problem": str(problem)} for row in solver_inputs.copies(solvers) for problem in problems]
    if not rows:
        raise SlurmyError("no solver configurations")
    rows = order_jobpairs(rows, order)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", dir=output.parent,
                                         prefix=output.name + ".", suffix=".tmp", delete=False) as target:
            temporary = Path(target.name)
            writer = csv.DictWriter(target, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
        read_pairs(temporary.resolve())
        if output.is_file() and output.read_bytes() == temporary.read_bytes():
            temporary.unlink()
        else:
            os.replace(temporary, output)
    except Exception:
        if temporary:
            temporary.unlink(missing_ok=True)
        raise
    return len(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configurations", required=True, action="append", type=Path)
    parser.add_argument("--problems", action="append", nargs="+", default=[])
    parser.add_argument("--problem-globs-file", type=Path, help="one glob per line, relative to this file")
    parser.add_argument("--output", type=Path, default=Path("solver-problem-pairs.csv"))
    parser.add_argument("--order", choices=PAIR_ORDERS, default="solver-major",
                        help="solver-problem pair order; random is reproducible for unchanged inputs")
    parser.add_argument('--problem-selection-file',type=Path,help='JSON filename selections, aligned with the problem sources')
    args = parser.parse_args()
    try:
        patterns = [p for group in args.problems for p in group]
        if args.problem_globs_file:
            patterns.extend(line.strip() if line.strip().startswith(('tptp://','cluster:')) else str(path_at(line, args.problem_globs_file.resolve().parent))
                            for line in args.problem_globs_file.read_text().splitlines() if line.strip())
        if not patterns:
            raise SlurmyError("provide --problems or --problem-globs-file")
        # Files of problem names are read again now, so edits made since saving take effect.
        selections=[problem_selection.entry_text(entry, reread=True) for entry in json.loads(args.problem_selection_file.read_text())] if args.problem_selection_file else None
        count = expand(args.configurations, patterns, args.output, args.order,selections)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"Wrote {count} explicit solver-problem pairs to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
