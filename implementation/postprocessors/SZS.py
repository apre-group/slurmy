"""SZS postprocessor: reads a solver's output and reports its SZS status.

Slurmy runs a postprocessor once for every solver-problem pair, after the solver
has finished. This one is the default. To make your own (for example, for an SMT
solver), copy this file, e.g. to MyPostprocessor.py in this same folder, change
the parts marked "CHANGE HERE" in this file. In the workflow builder set:

    Postprocessor folder:  the folder containing your copy (this folder is the default)
    Invocation:            python3 MyPostprocessor.py {{stdout}} {{stderr}}

What a postprocessor receives
-----------------------------
Two command-line arguments: the name of a file holding the solver's standard
output, and the name of a file holding its standard error. Both files always
exist, even when the solver printed nothing.

What a postprocessor reports
----------------------------
It prints lines of the form

    SZS data NAME=VALUE

to its own standard output. Slurmy also accepts the regular SZS lines described
at https://szs.tptp.org/:

    SZS status VALUE          the same as  SZS data status=VALUE
    SZS output start VALUE    the same as  SZS data output_start=VALUE
    SZS output end VALUE      the same as  SZS data output_end=VALUE

If no "SZS data output=..." line is printed, the output form (see below) is
taken from output_end only. An output is complete only when its end line has
been printed: a solver stopped by a resource limit while printing a proof
leaves a start line without an end line, and then no output form is recorded.

Each line may start with "%" and may have more text after VALUE (e.g. "for
PROBLEM"). An "SZS status" line whose VALUE is not an SZS status name is ignored.
Slurmy collects these lines after the run; for a name given more than
once, the first line wins and later ones are ignored. Other printed lines are
ignored. Three names have a special meaning:

    status   The result of the pair, as an SZS status name such as Theorem,
             CounterSatisfiable, Unsatisfiable, Satisfiable, GaveUp or Timeout.
             This is what the job's results tables count.
    output   The kind of output the solver produced, as an SZS output form
             such as Proof, Refutation or Model.
    display  A short text (at most 60 characters are shown) that the Solver-Problem Pairs table shows next to the status.

Any other name (e.g. ``SZS data answer=sat``) is kept with the pair's results
as extra data. If no status is printed, the pair's status is the resource limit
that was reached, if any, and otherwise Unknown. The solver's exit status is not used.

A postprocessor should exit with status 0. A non-zero exit, or running longer
than the postprocessor timeout set in the builder, is reported as a
postprocessing error; the solver's own results are kept.

Example: an SMT solver prints "sat", "unsat" or "unknown" as its answer. A copy
of this file could replace the loop in read_solver_output() with

    if line.strip() == 'unsat':   status = 'Unsatisfiable'
    elif line.strip() == 'sat':   status = 'Satisfiable'
    elif line.strip() == 'unknown': status = 'Unknown'

and could also report the raw answer with ``print(f'SZS data answer={line.strip()}')``.
"""
from pathlib import Path
import argparse
import os
import re
import sys

# szs.py (Slurmy's table of SZS status and output-form names) lives in the
# repository's implementation/ folder, which is this folder's parent. When a job
# runs on the cluster, a copy of szs.py is in the job's folder, named by the
# JOB_DIR environment variable. Both places are added to Python's search path.
# A postprocessor that does not use SZS names can delete these lines and the
# import, and use only the Python standard library.
sys.path[:0] = [str(Path(__file__).resolve().parent.parent)] + ([os.environ['JOB_DIR']] if os.environ.get('JOB_DIR') else [])
import szs

# CHANGE HERE: the patterns that recognise the solver's answer.
#
# szs.find_status (defined in szs.py) reads lines such as "% SZS status Theorem for PROBLEM",
# with the status name in full (Theorem) or as an abbreviation (THM). Lines whose value is
# not an SZS status (https://szs.tptp.org/), such as "SZS status Started", are ignored.
#
# _OUTPUT matches "SZS output end Proof ..."; its group is the output form. Only the
# end line counts, because the output is complete only once it has been printed:
# a solver stopped by a resource limit may print the start line but never the end line.
_OUTPUT = re.compile(r'\bSZS\s+output\s+end\s+([A-Za-z][A-Za-z0-9_-]*)', re.I)
# _TERMINATION matches Vampire-style "% Termination reason: Time limit" lines,
# used when the solver ran out of time or memory without printing an SZS status.
# Vampire and portfolio drivers may put an elapsed time or process number in front.
_TERMINATION = re.compile(r'(?:^|\s)%\s+Termination reason:\s+(Time|Memory) limit\s*$', re.I)
# _DATA matches "SZS data NAME=VALUE" lines, in case the solver itself reports in that form.
_DATA = re.compile(r'^\s*%?\s*SZS\s+data\s+([A-Za-z_][A-Za-z0-9_.-]{0,127})\s*=\s*(.*?)\s*$')


def read_solver_output(filenames):
    """Read the solver's output files.

    Returns (status, output form, other data): the status and output form are ''
    if not found; other data holds any other "SZS data NAME=VALUE" lines the solver printed.
    """
    status = output = ''
    data = {}
    time_limit = memory_limit = False
    for filename in filenames:
        # errors='replace' keeps going if the solver printed bytes that are not valid UTF-8.
        with open(filename, encoding='utf-8', errors='replace') as stream:
            for line in stream:
                # CHANGE HERE: decide what each line of solver output means.
                # The first valid status and the first output form found are kept; later ones are ignored.
                if not status:
                    # find_status() turns abbreviations and spelling variants into the
                    # standard name, e.g. "THM" or "theorem" into "Theorem".
                    status = szs.find_status(line)
                match = _OUTPUT.search(line)
                if match and not output:
                    # data_form() does the same for the names of output forms, e.g. "CNFRefutation".
                    output = szs.data_form(match[1])
                match = _DATA.fullmatch(line.rstrip('\r\n'))
                if match:
                    name, value = match[1], match[2]
                    if name == 'status':
                        status = status or szs.canonical(value)
                    elif name == 'output':
                        output = output or szs.data_form(value)
                    else:
                        data.setdefault(name, value)
                match = _TERMINATION.search(line)
                if match:
                    time_limit |= match[1].lower() == 'time'
                    memory_limit |= match[1].lower() == 'memory'
    # No SZS status, but the solver said it hit a limit: report that instead.
    if not status:
        status = 'Timeout' if time_limit else 'MemoryOut' if memory_limit else ''
    return status, output, data


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('stdout', help="file containing the solver's standard output")
    parser.add_argument('stderr', help="file containing the solver's standard error")
    args = parser.parse_args(argv)
    try:
        status, output, data = read_solver_output((args.stdout, args.stderr))
    except OSError as exc:
        # A file could not be read: exit with status 1, which Slurmy reports as a postprocessing error.
        parser.exit(1, f'{parser.prog}: {exc}\n')
    # CHANGE HERE: report the results, one "SZS data NAME=VALUE" line each.
    # Print nothing for a value that was not found.
    if status:
        print(f'SZS data status={status}')
    if output:
        print(f'SZS data output={output}')
    for name, value in data.items():
        print(f'SZS data {name}={value}')


if __name__ == '__main__':
    main()
