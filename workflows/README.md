# 🧭 Workflows

A workflow is a reusable definition; dispatching it creates a new job. The web
app is the easiest way to create, edit, copy, and dispatch one. It saves
your workflows in `my-workflows/` and lists the supplied examples
separately. Saving does not run anything.

<details>
<summary><strong>📁 What is here?</strong></summary>

<blockquote>

- [`example-workflows/`](example-workflows/README.md) contains ready-to-run
  example workflows for Vampire, E, and PyCheck.
- [`example-solvers/`](example-solvers/README.md) contains the solvers they
  use: prebuilt Vampire and E binaries, E's CASC scripts for building it on
  the cluster, and the PyCheck proof checker.
- [`example-problems/`](example-problems/README.md) contains small sample TPTP
  problems.
- [`my-workflows/`](my-workflows/README.md) contains workflows created in the
  web app. Those user folders are ignored by Git.

</blockquote>
</details>

<details>
<summary><strong>📄 Files in a saved workflow</strong></summary>

<blockquote>

The web app writes a folder such as `my-workflows/my-study/`. The principal
files are:

```text
my-study/
  workflow.json              # Everything chosen in the web app's editor.
  Makefile                   # Cluster settings and the shared prepare, submit, monitor and sync targets.
  solvers.csv                # One row per solver: command, folder, limits and cores.
  problem-globs.txt          # Problem sources: files, globs and archives, local or on the cluster.
  axiom-globs.txt            # Axiom sources for TPTP include directives (optional).
  solver-problem-pairs.csv   # Generated: every solver crossed with every problem, one pair per row.
  building.json              # Solver and limiter folders, and optional cluster build recipes.
  resource-limiter.txt       # Command that wraps each solver-problem pair (runsolver by default).
```

Preparing a job adds `submit.sh` and `submit.sh.files/`. Build commands typed in
the editor are saved as `build-resource-*.sh`. Solver folders and problem files
stay where they are on your computer; they are packaged when a job is prepared.
Problems can be local files, globs, or ZIP/tar archives, or files on the cluster,
written with a `cluster:` prefix, for example
`cluster:/shared/TPTP/TPTP-v10.0.0/Problems/AGT/*.p`. Cluster problems
are never uploaded. If custom axioms are selected, they replace the default
shared TPTP axiom library for that job.

The three core inputs are `solver-problem-pairs.csv`, `building.json`, and
`resource-limiter.txt`. Each CSV row is one explicit solver-problem pair; Slurmy
does not silently expand it into other calls. See the
[input format and runner reference](../implementation/README.md) for details.

</blockquote>
</details>

<details>
<summary><strong>🔧 The Makefile setup</strong></summary>

<blockquote>

Workflow Makefiles set a few variables and include the shared rules in
`implementation/templates/workflow.mk`. For example:

```make
REPO_ROOT := ../../..
BATCH_SIZE := 20
SLURMY_MAX_OUTSTANDING := 32
BUILD_RECIPES := build-solver.sh
include $(REPO_ROOT)/implementation/templates/workflow.mk
```

`REPO_ROOT` is the path from the workflow folder to this repository.
`BATCH_SIZE` is the maximum number of solver-problem pairs in one SLURM task; those solver-problem pairs run
**one at a time** within that task, while different tasks may run on different
nodes. `SLURMY_MAX_OUTSTANDING` caps the pending/running batches from one job;
the default is 50, and any positive value is allowed. Slurmy also coordinates
concurrent submissions under the same cluster Unix user and shares available
slots fairly; a SLURM-reported or observed submit limit takes precedence.
The coordinator counts all of your queued and running SLURM allocations,
including non-Slurmy jobs, before each `sbatch`. Active Slurmy submitters
divide the remaining capacity fairly: a small job's unused share goes to
other waiting jobs. A submit-limit rejection records a temporary observed
ceiling and is retried; the batch is not discarded. The per-job setting is a
ceiling on *simultaneously pending or running* batches, not on the total
number that can run over the lifetime of a job.

Workflow progress during **Prepare & dispatch** waits for the current preparation's
metadata rather than displaying a previous preparation's solver-problem pair
count. Once preparation produces fresh metadata, its count appears; unchanged
prepared files become authoritative when dispatch begins. When remote submission
reports the Slurmy job ID, the temporary dispatching row is replaced immediately,
even while further batches are still being submitted. Cluster history supplies
running state and completion progress on subsequent refreshes.

In an expanded cluster node, `task 894551_0` identifies one SLURM array task
running one Slurmy batch: `894551` is the array job ID and `0` is its index
within that array. The index is not a job-wide batch number; another array can
also have index `0`. Two task entries on a node mean two batch allocations there.
Each batch runs its solver-problem pairs sequentially. An 8-core request is not
a promise of a fixed number of batches on each node: other allocations, memory,
and scheduler placement can affect where tasks run. The displayed physical core
count describes the allocation on that node.

For example, two configurations with 1,429 problems each produce 2,858
solver-problem pairs. With a batch size of 500, the current packing rule produces
six batches: 500, 500, 429 for the first configuration and 500, 500, 429 for
the second. Solver-major order keeps each configuration in its own batches.
Problem-major and random order pack compatible allocation requests together
and can mix configurations with identical core and isolation settings. Different
core/socket/node requests use separate batches. All pairs in a batch still run
sequentially, including dedicated socket and node requests. Direct users
of `implementation/slurmy.py` can declare the input ordering with `--pair-order`;
workflow Makefiles pass `PAIR_ORDER` automatically.

`BUILD_RECIPES` lists build scripts whose changes should trigger fresh
submission-file generation. All-pairs workflows add a rule to create
`solver-problem-pairs.csv` from configurations and problem globs; see the
[examples](example-workflows/README.md).

| Target | What it does |
| --- | --- |
| `make` or `make prepare` | Check the selected partition's thread topology over SSH, then create or refresh local `submit.sh` and its helper files. No job is submitted. |
| `make prepare-submit` | Prepare if needed, then build declared resources and submit a new job. |
| `make submit` | Dispatch the **already prepared** files without regenerating them; still rebuild declared resources. |
| `make build` | Build and download declared resources without submitting the proving job. |
| `make monitor` | Start or reuse the web app and open this workflow. |
| `make sync` | Follow and incrementally download the latest job's results. |
| `make stop SLURMY_ID=JOB_ID` | Stop the whole Slurmy job and cancel its outstanding SLURM allocations. |
| `make resume SLURMY_ID=JOB_ID` | Resume only unfinished solver-problem pairs in a stopped job. |
| `make clean` | Remove generated submission files, leaving definitions and downloaded builds intact. |

`SLURMY_HOST` and `SLURMY_PARTITION` choose the SSH alias and partition; they
default to `ssh_host` and `partition` in the Slurmy site file (see the main
README). For example:

```bash
make SLURMY_HOST=my-cluster SLURMY_PARTITION=my-cpu-partition prepare-submit
```

Changing an input file or the Makefile refreshes the prepared scripts on the
next `make`. For a one-off `BATCH_SIZE` override, run `make clean` first:
command-line variable changes do not alter file timestamps. `make submit`
always uses the current prepared files, so use `make prepare-submit` when you
want changed inputs incorporated. `make sync SLURMY_ID=JOB_ID` selects a
specific job rather than the latest one.

</blockquote>
</details>

The optional **SLURM reservation** beside the partition field accepts a code
such as `R-01`. It is passed to both cluster build tasks and solver tasks,
and retained when a stopped job resumes. CLI workflows can set
`SLURMY_RESERVATION := R-01` in their Makefile; leave it empty for normal scheduling.

To use only problems that are already on the cluster, add cluster sources and no
local ones. Each problem source has **Browse local…** and **Browse cluster…**
buttons, which mark the path with `local:` or `cluster:`. Choose a file,
or select a directory to form an editable recursive `/**/*.p` glob. A path
typed without a mark is local. A path inside the Slurmy folder is written
`slurmy:…` instead, here and in the other files and fields that name local paths;
it does not depend on where that folder is. The older
`tptp://TPTP-v10.0.0/Problems/AGT/*.p` form is still accepted and means
`TPTP-v10.0.0/Problems/AGT/*.p` in the site file's `tptp_root`. A shared TPTP problem uses
its version's axiom library unless custom axioms or `SLURMY_TPTP_ROOT` override
it. TPTP 10.0.0 is the default for new selections.

The **Output computer information before solver's output** setting in the
Limiter step is enabled by default. It adds compute-node hardware,
OS and configured limits to solver stdout before the solver’s output. Timestamps
follow the limiter’s `--timestamp` option. This setting is retained when editing,
duplicating, downloading or uploading a workflow.

## Portable workflow downloads

Use **Download** beside a workflow's Delete button to save a `.slurmy.tgz`
bundle. The bundle contains the current expanded solver-problem pair selection,
solver runtime files, declared build source directories and recipes, the resource
limiter, and selected problem files. Shared TPTP problems and the axiom files
referenced by their includes are copied into the bundle as local inputs.
The bundle does not include submitted jobs or downloaded job results.

Use **Upload workflow** beside **New workflow** on the Workflows page, choose
the bundle, and give it a new name. Inputs are restored inside the new workflow's `assets/` directory
and paths are rewritten for this computer. Existing workflow names are never
overwritten. Importing does not build, submit, or execute any bundled command.
Normal all-pairs workflows retain editable solver configurations; explicit
solver-problem pair tables remain explicit. The problem selection is a snapshot,
so expanding a source glob later requires editing the imported workflow.

SSH host, partition, reservation and resource limits are retained. You can edit
them before dispatching on a different cluster. Existing binaries still require
a compatible compute-node architecture; bundled source and recipes allow them
to be rebuilt there. Bundles support uploads up to 10 GiB and expanded contents
up to 30 GiB. Resources referenced by commands must be within the declared
runtime/source directories, just as for ordinary submissions.

Portable bundles retain all declared resource builds: separate solver and limiter
builds, source/artifact builds, in-place builds, legacy recipes, inline build
commands (saved as scripts), and resources that need no build. The original
editor's build-source controls may be normalized to an equivalent script-based
configuration after import.

Portability covers declared files and build instructions, not the cluster's
software environment. Compilers, system libraries, modules, licenses, credentials,
and network downloads used by recipes must still be available on the destination.
Absolute paths embedded inside arbitrary recipe bodies are not rewritten; use
`SLURMY_BUILD_WORK`, `SLURMY_BUILD_OUTPUT`, and files within the declared source
context. Git metadata and generated submission helpers are omitted. Custom
Makefile targets are not exported; imports use Slurmy's standard workflow rules.

## Save, prepare, and dispatch

**Save workflow** validates the current inputs and writes the reusable
definition. It does not build solvers or dispatch a job.

On the saved workflow, **Prepare only** refreshes submission scripts and batch
plans. **Prepare & dispatch job** includes that preparation, builds the declared
resources, downloads their outputs, and submits a new SLURM job. **Dispatch
prepared job** uses the existing plans while still building and submitting.

Dedicated socket/node settings keep other tasks out of the allocated socket or
node. They do not increase the solver's requested core limit. Cluster status
reports solver cores separately from all physical cores allocated by SLURM.
