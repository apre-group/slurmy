# 🧪 Example workflows

These workflows are ready to run. Each one uses the
[three-file format](../../implementation/README.md) and the
[shared Makefile targets](../README.md). All paths in them are relative, so they
work wherever the repository is cloned.

| Folder | Workflow |
| --- | --- |
| [example-vampire](example-vampire/) | Vampire 5.1.1 (prebuilt binary) on the easy and hard example problems. |
| [example-build-e](example-build-e/) | E 3.5, built on the cluster by its CASC `build_E` script, on the basic example problems. |
| [example-e-and-vampire](example-e-and-vampire/) | E 3.5 and Vampire 5.1.1 (both prebuilt) on the basic example problems and the problems in `ATPSystemsProblems.tgz`. |
| [example-pycheck](example-pycheck/) | E 3.5 and Vampire 5.1.1, with the proofs of both checked by PyCheck 0.1, on the basic and hard example problems. |

The solvers are in [example-solvers](../example-solvers/README.md) and the
problems in [example-problems](../example-problems/README.md). Every solver
runs with a 60-second wall-clock limit, a 480-second CPU limit, 8 physical cores
and 24 GiB of memory. All examples use the bundled prebuilt runsolver as their
resource limiter, without building it.

## 🚀 Run an example

After completing the [main README's setup](../../README.md), start the app with
`python3 web-app/main.py` from the repository root. On the **Workflows** page,
open **Example Workflows**, choose an example, and use **Prepare & dispatch job**;
its arrow menu also offers **Prepare only** and **Dispatch prepared job**.

Examples cannot be edited in place. To change one, use **Copy**: the copy is
saved in `workflows/my-workflows/`, and its **Edit** button opens the workflow
editor.

The same examples work from the command line:

```bash
cd workflows/example-workflows/example-vampire
make                          # Check cluster thread topology, then generate scripts.
make prepare-submit           # Refresh scripts, build dependencies, then submit.
make submit                   # Dispatch the already-prepared scripts without refreshing them.
make monitor                  # Start/reuse the local web app and open this workflow.
make sync                     # Continuously download the latest job's results.
make stop SLURMY_ID=JOB_ID    # Stop the whole job and cancel its SLURM allocations.
make resume SLURMY_ID=JOB_ID  # Continue unfinished pairs in that stopped job.
```

Use `SLURMY_HOST=your-alias SLURMY_PARTITION=your-partition make prepare-submit`
to override the defaults (`ssh_host` and `partition` from your Slurmy site file). To change the batch size for
one run, use `make clean`, then `make BATCH_SIZE=10` (or edit the Makefile).
Solver-problem pairs within a batch run sequentially. Command-line Make
variables alone do not invalidate existing submission scripts; editing the
Makefile does. After changing inputs or recipes, run `make` to refresh the
scripts automatically.

## 🔨 Building a solver on the cluster

`example-build-e` shows how Slurmy builds a solver on a cluster compute node. Its
`building.json` names `../../example-solvers/E---3.5-build` as both the source
and the runtime root, with `build_E` as the recipe. Slurmy copies that folder to
a SLURM build job and runs `build_E` there; the script downloads E 3.5, compiles
`eprover` and `eprover-ho`, and removes the E source. The built folder is then
copied back into `E---3.5-build` and packaged with each job. The compute node
needs internet access to download E.

The other examples run prebuilt solvers and build nothing.

## 🔗 Using one solver's results in another

`example-pycheck` shows how one solver can work on the results of others. PyCheck's
invocation contains `{{stdout(*)}}`, so Slurmy makes a copy of it for each of the
other solvers, `PyCheck---0.1-E---3.5` and `PyCheck---0.1-Vampire---5.1.1`. In each
copy, `{{stdout(*)}}` becomes the path of the file with that solver's output for the
same problem. PyCheck uses one core and the provers eight, so PyCheck has batches of its
own, which start after the batches with the proofs that they check. See
[One Solver for Several Others](../../implementation/README.md#one-solver-for-several-others)
for lists of solvers and longer chains. PyCheck is a Python program, so the compute
node needs `python3`.

PyCheck reports `VerifiedBad` for every output that is not a complete proof in the
form it needs. That includes problems for which there is no proof, and all of Vampire's
proofs: PyCheck needs the status of each inference, e.g. `status(thm)`, which
Vampire 5.1.1 does not print. It does not mean that Vampire's proofs are wrong.

## 📁 What to edit

- `solvers.csv`: solver names, commands, folders, limits, and core/socket/node choices.
- `problem-globs.txt`: problem sources (`example-build-e` sets its problem glob in the Makefile).
- `axiom-globs.txt`: axiom sources for TPTP `include` directives (`example-e-and-vampire` only).
- `building.json`: runtime roots, optional source directories, build recipes, and expected executables.
- `resource-limiter.txt`: limiter invocation.
- `Makefile`: batch size, SLURM settings, and optional `PAIR_ORDER`
  (`problem-major`, `solver-major`, or `random`).

`make` does not compile or submit. `make build` explicitly builds and downloads
resources; `make submit` builds them again before packaging.
`make clean` removes only `submit.sh` and `submit.sh.files/`, retaining inputs
and downloaded binaries. In `example-vampire` and `example-build-e`,
`make pairs-clean` also removes the generated `solver-problem-pairs.csv`, so
edits to solvers or problem selection are expanded again.
