"""TermComp postprocessor: reads an answer in the Termination and Complexity
Competition format and reports its SZS status.

The workflow builder settings for it are:

    Postprocessor folder:  the folder containing this file (the default folder)
    Invocation:            python3 TermComp.py {{stdout}} {{stderr}}

For a solver that also checks a certificate, add ``--require-certificate``:

    Invocation:            python3 TermComp.py {{stdout}} {{stderr}} --require-certificate

See SZS.py for what every postprocessor receives and how it reports results.

The answer is the first line that is exactly one of

    YES                        termination proved               Success
    NO                         nontermination proved            Success
    MAYBE                      no proof                         GaveUp
    WORST_CASE(LOWER, UPPER)   complexity bounds, ? if unknown  Success, or GaveUp if both are ?

KoAT3 prints it with ``-r termcomp`` or ``-r termcompLog`` in complexity mode,
and in the termination modes. The answer is kept as ``SZS data answer=...``, the
bounds as ``SZS data lower=...`` and ``SZS data upper=...``, and a short text for
the Solver-Problem Pairs Table as ``SZS data display=...``: the upper bound
(with the lower one if known), YES, NO, or MAYBE when nothing was proved.

A certificate counts as checked when the output contains the lines
``certificate verified: ...`` and ``program check passed: ...``, which
``koat3-certify`` prints after Lean accepted it. This is reported as
``SZS data certified=yes`` and marked with "certified" in the table. A certificate
counts as rejected when Lean reports an error (``FILE:LINE:COL: error: ...``
or ``program check failed: ...``) or KoAT3 could not write one
(``cannot certify ...``). This is reported as ``SZS data certified=no`` and
marked with "non-certified".

Without ``--require-certificate``, the certificate does not change the status:
an answer with a rejected certificate is still a Success. With
``--require-certificate``, an answer is a Success only with a checked
certificate, and an Error (ERR) with a rejected one. An answer whose
certificate was neither checked nor rejected (e.g. the solver was stopped
during the check by a time or memory limit, or did not try to certify) gets no
status, thus Slurmy reports the limit or what else it knows from running the
solver; it is kept as ``SZS data certified=unchecked``. If the solver gave no
answer at all, nothing is reported and Slurmy uses what it knows from running
the solver.
"""
import argparse
import re

_VERDICT = re.compile(r'^\s*(YES|NO|MAYBE)\s*$')
# WORST_CASE(LOWER, UPPER); the bounds themselves contain parentheses but no commas.
_WORST_CASE = re.compile(r'^\s*WORST_CASE\(\s*([^,]*?)\s*,\s*(.*?)\s*\)\s*$')
_CERTIFIED = re.compile(r'^\s*certificate verified:')
_PROGRAM_CHECKED = re.compile(r'^\s*program check passed:')
# Lean's errors ("FILE:LINE:COL: error: ..."), a failed program check, or KoAT3 refusing a certificate.
_REJECTED = re.compile(r'^\S.*:\d+:\d+: error\b|^\s*program check failed:|\bcannot certify\b')


def read_solver_output(filenames):
    """Read the solver's output files.

    Returns (answer, lower, upper, certificate): answer is the answer line, or '' if
    there is none; lower and upper are the bounds of a WORST_CASE answer, or '';
    certificate is 'yes' if a certificate was checked, 'no' if it was rejected, or
    '' if neither. Only the first answer counts.
    """
    answer = lower = upper = ''
    verified = checked = rejected = False
    for filename in filenames:
        # errors='replace' keeps going if the solver printed bytes that are not valid UTF-8.
        with open(filename, encoding='utf-8', errors='replace') as stream:
            for line in stream:
                verified = verified or bool(_CERTIFIED.match(line))
                checked = checked or bool(_PROGRAM_CHECKED.match(line))
                rejected = rejected or bool(_REJECTED.search(line))
                if answer:
                    continue
                if match := _VERDICT.match(line):
                    answer = match[1]
                elif match := _WORST_CASE.match(line):
                    answer, lower, upper = line.strip(), match[1], match[2]
    certificate = 'yes' if verified and checked and not rejected else 'no' if rejected else ''
    return answer, lower, upper, certificate


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('stdout', help="file containing the solver's standard output")
    parser.add_argument('stderr', help="file containing the solver's standard error")
    parser.add_argument('--require-certificate', action='store_true',
                        help='report an answer as Success only if its certificate was checked, as Error if it '
                             'was rejected, and with no status (thus Slurmy reports the limit) otherwise')
    args = parser.parse_args(argv)
    try:
        answer, lower, upper, certificate = read_solver_output((args.stdout, args.stderr))
    except OSError as exc:
        # A file could not be read: exit with status 1, which Slurmy reports as a postprocessing error.
        parser.exit(1, f'{parser.prog}: {exc}\n')
    if not answer:
        return
    proved = answer in ('YES', 'NO') or lower not in ('', '?') or upper not in ('', '?')
    if not proved:
        display = 'MAYBE'
    elif answer.startswith('WORST_CASE'):
        display = upper if lower == '?' else f'{lower}, {upper}'
    else:
        display = answer
    status = 'Success'
    if not proved:
        status = 'GaveUp'
    elif certificate == 'yes':
        display += ', certified'
    elif certificate == 'no':
        # A rejected certificate is shown in any case, but only makes the answer an Error when required.
        display += ', non-certified'
        if args.require_certificate:
            status = 'Error'
    elif args.require_certificate:
        # Stopped before the check finished: no status, thus Slurmy reports the limit.
        status, certificate = '', 'unchecked'
        display += ', unchecked'
    if status:
        print(f'SZS data status={status}')
    print(f'SZS data answer={answer}')
    if lower:
        print(f'SZS data lower={lower}')
        print(f'SZS data upper={upper}')
    if proved and (certificate or args.require_certificate):
        print(f'SZS data certified={certificate}')
    print(f'SZS data display={display}')


if __name__ == '__main__':
    main()
