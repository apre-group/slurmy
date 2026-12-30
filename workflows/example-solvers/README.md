# Example solvers

These solvers are used by the example workflows. `Vampire---5.1.1/` and
`E---3.5/` hold prebuilt Linux binaries that the workflows upload and run as is.
`PyCheck---0.1/` holds the PyCheck proof checker, which is written in Python, and
the Linux `eprover` binary that it uses to check proof steps.
`E---3.5-build/` holds the CASC-style E scripts, including `build_E`, but no
binaries: `example-build-e` runs its `build_E` on the cluster, which downloads
and compiles E, and the built folder is copied back here.

| Directory | Upstream | Version |
| --- | --- | --- |
| `Vampire---5.1.1/` | https://github.com/vprover/vampire | Vampire 5.1.1, prebuilt static Linux x86-64 binary |
| `E---3.5/` | https://wwwlehre.dhbw-stuttgart.de/~sschulz/WORK/E_DOWNLOAD/V_3.5/E.tgz | E 3.5, prebuilt `eprover` and `eprover-ho` |
| `E---3.5-build/` | https://wwwlehre.dhbw-stuttgart.de/~sschulz/WORK/E_DOWNLOAD/V_3.5/E.tgz | E 3.5, downloaded by `build_E` when the build job runs |
| `PyCheck---0.1/` | Stephan Schulz; based on https://github.com/eprover/PyRes | PyCheck 0.1, with a prebuilt `eprover` 3.3.6 |

Each prebuilt solver comes with its licence: Vampire's (a BSD 3-Clause licence)
in `Vampire---5.1.1/LICENCE`, with its `AUTHORS`, and E's (GNU GPL 2.0 or later,
or LGPL 2.1 or later) in `E---3.5/COPYING`. E's source code is available from the
address in the table above, which is also what `build_E` downloads. PyCheck is
under the GNU GPL 2.0 or later (`PyCheck---0.1/COPYING`, copied from PyRes). Its
`pycheck.py`, `formulas.py`, `derivations.py`, and `fofspec.py` were changed on
2026-12-30 to fix crashes, to accept input clauses whose literals E has
reordered, and to report `Unknown` for steps that it cannot check. Its
`eprover` has E's licence, given in `E---3.5/COPYING`, and its source code is
available from https://github.com/eprover/eprover.
