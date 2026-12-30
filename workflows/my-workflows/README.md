# 🧭 Your workflows

This folder holds the workflows you create, copy, or upload in the web app.
Start the app from the repository root with `python3 web-app/main.py` and use
**New workflow** on the Workflows page (or `python3 web-app/main.py --new` to
open the editor directly).

Saving creates `workflows/my-workflows/NAME/`. Each workflow contains
`workflow.json` (the editor's choices), `solvers.csv`, `problem-globs.txt`,
the generated `solver-problem-pairs.csv`, `building.json`,
`resource-limiter.txt`, a Makefile, and optionally `axiom-globs.txt`;
inline build commands become Bash scripts in the workflow folder.
Solver and problem resources stay at their existing paths until submission.
User workflow folders are ignored by Git.

Use the workflow page to edit, rename, copy, download, delete, prepare, and
dispatch jobs. Its Makefile
also supports `make`, `make build`, `make prepare-submit` (refresh and dispatch),
`make submit` (dispatch already-prepared files), `make monitor`, `make sync`,
`make stop`, and `make clean`. A manually created workflow folder here uses
`REPO_ROOT := ../../..` in its Makefile.

Deleted workflows are retained under `.deleted-workflows/`; **Recovery archive**
on the Workflows page restores them. The files of ZIP and tar archives used as
problem or axiom sources are kept in `workflows/uncompressed-problems/`.

See the [main README](../../README.md) for setup and the web interface, the
[workflow guide](../README.md) for the files and Makefile, and the
[implementation reference](../../implementation/README.md) for input formats.
