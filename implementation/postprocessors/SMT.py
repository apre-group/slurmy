"""SMT postprocessor: reads an SMT-LIB solver's output and reports its SZS status.

This is a copy of SZS.py adapted for SMT solvers such as Z3, cvc5, Yices or
MathSAT. The workflow builder settings for it are:

    Postprocessor folder:  the folder containing this file (the default folder)
    Invocation:            python3 SMT.py {{stdout}} {{stderr}}

See SZS.py for what every postprocessor receives and how it reports results.

An SMT-LIB solver answers each (check-sat) command with a line that is exactly
"sat", "unsat" or "unknown". This postprocessor reports the first such answer as
an SZS status:

    unsat     Unsatisfiable
    sat       Satisfiable
    unknown   Unknown

It also reports the answer exactly as the solver printed it, as
``SZS data answer=...``, so it is kept with the pair's results. If the solver
printed an SMT-LIB error such as ``(error "line 3 column 10: unknown constant x")``
before giving an answer, the status is Error (ERR), even if an answer follows,
and the message is kept as ``SZS data error=...``. If the solver gave no answer at all (e.g. it was stopped
by a time or memory limit), nothing is reported and Slurmy uses what it knows
from running the solver.
"""
import argparse
import re

# CHANGE HERE: the patterns that recognise the solver's answer.
#
# _ANSWER matches a line that is just "sat", "unsat" or "unknown" (with any
# surrounding spaces); its group is the answer.
_ANSWER = re.compile(r'^\s*(sat|unsat|unknown)\s*$')
# _ERROR matches an SMT-LIB error response such as (error "message"); its group
# is the message.
_ERROR = re.compile(r'^\s*\(\s*error\s+"(.*)"\s*\)\s*$')

# CHANGE HERE: the SZS status reported for each answer.
# (SZS.py uses szs.py to check status names; the names here are already the
# standard ones, so this postprocessor needs only the Python standard library.)
_STATUS = {'unsat': 'Unsatisfiable', 'sat': 'Satisfiable', 'unknown': 'Unknown'}


def read_solver_output(filenames):
    """Read the solver's output files.

    Returns (status, answer, error): each is '' if not found. Only the first
    answer counts; later ones (from further check-sat commands) are ignored.
    """
    answer = error = ''
    for filename in filenames:
        # errors='replace' keeps going if the solver printed bytes that are not valid UTF-8.
        with open(filename, encoding='utf-8', errors='replace') as stream:
            for line in stream:
                # CHANGE HERE: decide what each line of solver output means.
                match = _ANSWER.match(line)
                if match and not answer:
                    answer = match[1]
                match = _ERROR.match(line)
                if match and not error and not answer:
                    # Only an error before the answer matters; one after it (e.g. for a
                    # later command such as get-model) does not change the result.
                    error = match[1]
    # CHANGE HERE: an error before the answer makes the result an SZS Error (ERR),
    # whatever answer the solver gave afterwards.
    if error:
        status = 'Error'
    elif answer:
        status = _STATUS[answer]
    else:
        status = ''
    return status, answer, error


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('stdout', help="file containing the solver's standard output")
    parser.add_argument('stderr', help="file containing the solver's standard error")
    args = parser.parse_args(argv)
    try:
        status, answer, error = read_solver_output((args.stdout, args.stderr))
    except OSError as exc:
        # A file could not be read: exit with status 1, which Slurmy reports as a postprocessing error.
        parser.exit(1, f'{parser.prog}: {exc}\n')
    # CHANGE HERE: report the results, one "SZS data NAME=VALUE" line each.
    # Print nothing for a value that was not found.
    if status:
        print(f'SZS data status={status}')
    if answer:
        print(f'SZS data answer={answer}')
    if error:
        print(f'SZS data error={error}')


if __name__ == '__main__':
    main()
