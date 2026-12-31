# ⚙️ Implementation and command-line reference

Most users should start with the [web app](../README.md). This directory holds
the core runner, the generated-submission templates, remote build tooling, and
optional command-line utilities. The web app and workflow Makefiles use these
same components; this is not a separate execution model.

See the [full execution chain](execution-chain/README.md) for a diagram and
description of how creating a workflow leads to solver-problem pair execution
on the cluster.

<details>
<summary><strong>📄 The three input files</strong></summary>

<blockquote>

`slurmy.py` consumes `solver-problem-pairs.csv`, `building.json`, and
`resource-limiter.txt`. A [workflow Makefile](../workflows/README.md)
can prepare them for you. Paths in a handwritten input file resolve relative
to that file; the web app normally saves absolute paths.

`solver-problem-pairs.csv` has one row per solver–problem call. Its columns are:

| Column | Meaning |
| --- | --- |
| `solver_name` | Optional display label for this solver configuration. |
| `command` | Solver shell command; may use the placeholders below. |
| `solver_directory` | Local runtime directory, copied to the cluster and used as the command's working directory. |
| `problem` | Local problem file, or `tptp:/shared/TPTP/TPTP-v10.0.0/Problems/...` for a shared cluster problem (in the site's `tptp_root`). |
| `wc_limit`, `cpu_limit` | Positive wall-clock and total CPU limits in seconds. |
| `mem_limit` | Positive memory limit, e.g. `500MB`, `2GiB`; a bare number means MB. |
| `cores` | Maximum physical cores for the call. |
| `threads_per_core` | Logical threads per physical core for the call. Optional; defaults to `1`. Slurmy rejects values above the partition's hardware limit. |
| `cpus` | Physical CPU sockets, or `auto` for cluster-derived placement; the web builder uses `auto`. |
| `exclusive_cpu`, `exclusive_node` | `true` or `false`: reserve whole sockets or an entire node. Empty values mean false. |

All columns except `solver_name`, `threads_per_core`, `exclusive_cpu`, and
`exclusive_node` are required. Use normal CSV quoting for
commands containing commas, quotes, or newlines. Solver-command placeholders
include `{{problem}}`, `{{wc_limit}}`, `{{cpu_limit}}`, `{{mem_limit}}` (decimal
MB), `{{mem_limit_mib}}` (MiB), and `{{cores}}`. Explicit numeric socket counts
also permit `{{cpus}}`. Leave path placeholders unquoted: the runner quotes
them. Commands without placeholders are valid, but their hard-coded limits
should agree with the row's limits. `{{stdout(SOLVER)}}`, `{{stderr(SOLVER)}}` and
`{{data(SOLVER,FIELD)}}` give a command the results of another solver; see
[below](#using-the-results-of-another-solver).

`building.json` is normally a JSON list. Each item declares a local runtime
`root` and, optionally, a `source` directory, Bash `recipe`, and executable
`artifact` path relative to the root:

```json
[
  {"root": "/home/me/solver/bin", "source": "/home/me/solver/src",
   "recipe": "/home/me/solver/build.sh", "artifact": "solver"},
  {"root": "/home/me/runsolver", "source": "",
   "recipe": "", "artifact": ""}
]
```

With no recipe, Slurmy packages the existing root as-is. With a recipe, it
copies source to a compute node and runs the script from that copy. If source
and root are the same folder, the script may build normally in its working
directory: Slurmy copies the entire resulting folder back into the local root.
No Slurmy-specific environment variables are needed. If source and root differ,
the recipe writes selected runtime files to `$SLURMY_BUILD_OUTPUT`; Slurmy
downloads that output directory into the root. In either mode Slurmy checks
the declared artifact before packaging the job. A blank source lets an
output-mode recipe fetch its own source.
Independent resources build concurrently. Recipes run again on each dispatch;
there is no implicit build cache. Older two-line-per-resource files remain
accepted. The [build guide](build/README.md) covers standalone builds.

`resource-limiter.txt` is one shell invocation beginning with the
limiter executable path inside a declared resource root. The default is
runsolver. Its command should enforce the per-solver-problem pair limits and invoke
`{{solver_command}}`. For runsolver, a useful template is:

```text
/home/me/runsolver/runsolver --cpu-limit {{cpu_limit}} --wall-clock-limit {{wc_limit}} --rss-swap-limit {{mem_limit_mib}} --timestamp --add-eof --watcher-data {{watcher_log}} --var {{var_file}} --solver-data {{solver_log}} {{solver_command}}
```

CPU, wall-clock and memory limits accept **0**, meaning no per-solver-problem-pair
limit for that measure. Core counts and threads per core must still be positive.
Use the included zero-aware runsolver (or a custom limiter supporting this
convention). Solver-specific command options may interpret zero differently.

When a limit is zero, each solver configuration can choose to keep its zero-valued
prover argument or remove it. The optional CSV columns `omit_cpu_limit`,
`omit_wc_limit` and `omit_mem_limit` accept `true`/`false` and default to false.
Removal applies only to the prover command, never to the resource limiter. It
supports `--option {{cpu_limit}}`, `--option={{cpu_limit}}`, short options and
quoted options such as `'-timeout({{cpu_limit}})'`; memory removal covers both
`{{mem_limit}}` and `{{mem_limit_mib}}`. Ambiguous shell expressions or options
mixing an omitted placeholder with another placeholder are rejected for manual
editing. A positive limit always keeps its argument, even if removal was selected.

A batch containing a zero wall limit requests **one week** (`--time=10080`).
A zero memory limit requests **one quarter of node memory**, using the selected
partition’s compute-node RAM; finite memory limits in the same batch must fit
that allocation. The outer per-pair wall-clock watchdog is disabled when the
wall limit is zero. These are finite SLURM batch allowances, not per-pair limits.
SLURM partition, account and QoS policies still apply. In particular, a one-week
request can remain pending if the partition allows less time; see the
[SLURM sbatch documentation](https://slurm.schedmd.com/sbatch.html).
CPU time alone does not impose a wall-clock limit. GetComputerInfo reports these
limits as supplied, using the new script’s `%` comment output and optional timestamps.

The log placeholders designate per-solver-problem pair files: runsolver's watcher log,
measurement variables, and captured solver output. The runner does not add
these flags behind your back. The template can also use solver placeholders.
The job inspector shows the exact rendered invocation and distinguishes empty
output from a file omitted by the limiter configuration.

By default, the bundled `tools/GetComputerInfo` runs on the compute node before
every solver-problem pair. The bundled Linux script comes from
<https://tptp.org/Guest/GetComputerInfo>. The invocation requests
`THIS Model CPUModel RAMPerCPU OS CPULimit WCLimit MemLimit DateTime`, with
`-p --prefix '% '` and the pair's `--cpu-limit`, `--wc-limit`, and `--mem-limit`
(in MiB). macOS uses the native report supplied by its local supervisor.
Its hardware, operating-system and configured-limit
report appears at the start of the full runsolver output as TPTP comments,
without being added to the prover's raw stdout. Report lines use
`0.00/0.00` timestamps only when the limiter invocation contains `--timestamp`.
Collection runs outside solver timing and limits, with a 45-second timeout;
failure is recorded in the controller log and does not prevent the solver from
running. The SLURM wall-time budget includes this extra allowance. Disable it
with `GET_COMPUTER_INFO := false` in the workflow Makefile or
`--no-computer-info` when preparing directly with `slurmy.py`.

</blockquote>
</details>

<details>
<summary><strong>🚀 Prepare and submit without the web app</strong></summary>

<blockquote>

From a directory containing the three input files:

```bash
python /path/to/Slurmy/implementation/slurmy.py solver-problem-pairs.csv building.json resource-limiter.txt --batch-size 20
bash ./submit.sh
```

Direct `slurmy.py` preparation does not connect to the cluster and refuses to overwrite an
existing `submit.sh` or `submit.sh.files/`. Submission builds resources on
compute nodes, downloads their artifacts, packages local inputs, and submits
SLURM tasks. Dispatch checks threads per core over SSH before any build or
upload. Workflow Makefiles also check during `make prepare`, and the web
builder checks before previewing or saving. The generated `submit.sh.files/` directory holds readable remote
prepare/submit scripts, batch and solver-problem pair runners, solver-problem pair definitions, build
drivers, and metadata. Use the workflow's `make prepare-submit` to handle
regeneration when inputs change.

Each batch contains up to `--batch-size` solver-problem pairs, run sequentially. Different
batches can run concurrently across nodes. A batch contains matching core counts
and sharing/isolation requests, so a shared solver never inherits a dedicated
solver's socket or node allocation. Interleaved compatible requests are packed
together up to the batch size; dedicated requests do not create one batch per pair.
All ordering modes group by the same SLURM allocation settings: physical cores,
threads per core, requested socket count, and dedicated socket/node settings.
Solver name, resource directory, command, per-pair limits, and limit-argument
omission settings do not prevent pairs from sharing a batch. Each pair retains
its own command and limits. Partition and reservation apply to the whole job.

Slurmy scans `solver-problem-pairs.csv` in its saved order and fills an open batch for each
allocation type, collecting compatible rows even when incompatible rows appear
between them. For example, A1, B1, A2, B2 with matching allocation settings and
batch size 2 becomes [A1, B1] and [A2, B2]. With different allocation settings for
A and B, it becomes [A1, A2] and [B1, B2]. Every row belongs to exactly one batch,
and rows retain their order within each allocation type. Solver-major ordering
still tends to keep a solver's pairs together, but its final partial batch can
be filled by another compatible solver. Ordering controls which compatible rows
fill batches first; it does not introduce extra configuration boundaries.

Pairs linked by `{{stdout(SOLVER)}}` and the like are the exception. Those with the
same allocation settings are placed in one batch, in the order in which they need each
other's results, and such a group is never split, even if it is larger than the batch
size. With different settings, the pairs that use results are placed in later batches,
in the order of the batches that they need.

For a dispatched job, expand **Batches** on its job page, then expand a batch to
see its solver-problem pairs in execution order, statuses, and output links. The
inspector uses saved membership rather than dividing pair IDs by the batch size;
batch IDs start at 0 and match the submission plan. Batch lists and pair lists are
paginated and load only when expanded, reusing the job's cached snapshot. Stale
snapshots and estimated membership for older jobs are labelled explicitly.
The batch's SLURM wall-time budget includes all its solver-problem pairs; memory
covers its largest pair. Socket/node isolation can allocate more physical cores
than the solver's affinity limit: a 12-core solver still uses 12 cores when SLURM
allocates an entire 32-core socket. The status page shows both counts. Slurmy uses a rolling submission
window (50 pending/running batches per job by default) so large jobs can fit
cluster submission limits. Set `SLURMY_MAX_OUTSTANDING` in a workflow Makefile
or pass `--max-outstanding` to `slurmy.py` to change it. Cluster-side submitters
coordinate under `~/slurmy/submit.lock`, divide available slots among active
Slurmy jobs, and count other jobs submitted by the same user. A configured
association limit is used when visible; submit-limit rejections are retried and
recorded as a temporary observed ceiling (not treated as a permanent exact
limit). Other users sharing an account or QoS may also affect that ceiling.

Remote jobs live under `~/slurmy/jobs/JOB_ID/`; build jobs live under
`~/slurmy/builds/`. Results publish per solver-problem pair, so completed solver-problem pairs can be downloaded
before the entire job finishes. A partially interrupted submission can be
resumed using its prepared files; earlier accepted batches and saved results
are retained. Remote job directories and build directories are private to
their owner (mode `700`).

Uploads are unpacked in a private staging directory and published by an
atomic rename only after completion. SSH failures during preparation/upload
are reported without dispatching a batch. Once `sbatch` begins accepting
batches, submission is checkpointed per batch rather than globally atomic:
SLURM cannot roll back allocations already accepted before a connection loss.
Inspect the reported job ID before attempting a retry.
`local_dispatch.py` drives finite submission waves from the laptop. Each wave
executes `remote_dispatch.sh` and `remote_submit.sh` in a connected SSH session,
yields when the submission window fills, and exits; the local process waits
between waves. No detached head-node submitter or compute-node controller is
launched. Keep the local server running and the laptop awake until every batch
has been accepted. Already submitted tasks continue after disconnecting. Resume
upgrades the coordinator/remote submission helpers on older jobs and returns
the saved context to the local driver; completed results and the unfinished-pair
worklist are preserved.

`slurm_api.py` provides the optional per-SSH-host REST connection, configured from
**Connection ▾** in the app. Settings live in `~/.config/slurmy/connections.json`
(mode 600); JWTs are held only in process memory. `SLURMY_CONNECTIONS_FILE` can
select a separate settings file for testing. Token bootstrap uses one SSH request
with `scontrol token lifespan=3600`; scheduler HTTP calls use the user name and
JWT headers. Tokens renew on expiry or an authentication rejection. Mutations are
never blindly replayed after transport failures and redirects are rejected.
REST status and hardware queries run from the laptop; the existing cluster view
still reads private solver progress over SSH when expanding a node. Historical
accounting and job files also retain their SSH access.

REST submission bridges scheduler requests from the short remote preparation
wave to `local_dispatch.py` over framed messages. The per-user filesystem
lock stays held across the queue check and POST, preserving fairness between
SSH and REST clients. Every generated resource/placement option is translated;
unsupported options fail explicitly. Queue waits use HTTP locally without a held
SSH session. The selected account’s reported/observed cap, configured per-job
window, and other jobs in that account constrain dispatch. The default account
retains its 50-task fallback; custom accounts do not inherit it. Accounting-policy
queries still run through SSH (cached for five minutes), rather than inventing a
REST limit. Batch plans are reused across waves.

The previous compute-node controller and detached launchers are retained under
[`archived/`](archived/README.md) for reference, with regression coverage, but
are not packaged into new submissions.
Custom TPTP axioms are copied atomically by one Python process, with progress
every 500 files, rather than spawning separate `mkdir` and `cp` processes for
every axiom. Monitoring probes the controller's kernel lock on each refresh, including when
history data is cached. An abandoned submission with no active SLURM tasks is
shown as **Incomplete**, with a reason and a **Resume** action. While monitoring,
the local server checks known jobs every 30 seconds, even without an open
browser tab, and automatically resumes jobs it observed active (or with an
abandoned submission) after at least 15 seconds with no active SLURM tasks or
controller. Recovery appears in the progress toast. Explicitly stopped jobs and
old historical failures stay stopped. Automatic retries are spaced at least a
minute apart and stop after three attempts without new completed results.
Resume preserves
completed results and retries unfinished solver-problem pairs. A live solver or
a queued SLURM task can legitimately leave completion counts unchanged while it
runs or waits; unchanged counts alone are not grounds for killing or retrying it.

If the prepared submit script reports a connection loss during batch submission,
`SLURMY_RESUME_JOB_ID=JOB_ID bash ./submit.sh` resumes its checkpointed batch
list without rebuilding or re-uploading inputs.

All 53 **Success** and 30 **NoSuccess** values published at
[the SZS ontologies](https://szs.tptp.org/) are recognized by full name and
three-letter mnemonic, case-insensitively. The shared catalog is
[`szs.py`](szs.py), last checked on 25 December 2026. Its 53 Success
name/code mappings were also checked against the official
[`SZS_Status.thy`](https://github.com/TPTPWorld/SZSOntologies/blob/master/SZS_Ontologies/SZS_Status.thy)
on 18 November 2026. Translation is an offline lookup, not a network request or
a guessed abbreviation. `Theorem` maps to `THM`, `CNFRefutation` to `CRf`, and the
StarExec `SZSResult` joins them as `THM-CRf`. Workers, historical monitoring,
charts, filters and downloads normalize equivalent spellings to the official
full name. Acronyms also work in status searches and solver-outcome filters.
A standalone three-letter code searches that exact status category, so `CTO`
finds CPUTimeout without also matching the text of ContradictoryAxioms.
Unknown future values are preserved, rather than treated as recognized success.

Only an SZS status or a resource limit decides a pair's status; otherwise it is
`Unknown`, with the source `execution`. The solver's exit status is recorded in
`return_code` and never changes the status, also for results of older jobs.

Finishing a solver-problem pair is separate from reporting an SZS Success.
`GaveUp`, `Unknown`, `Incomplete` and other non-error NoSuccess answers finish
the attempt but do not count as SZS success. Error statuses retain their precise
names and are classified as execution issues. `CPUTimeout` and `WCTimeout` retain
their distinction, including their CPU/wall timeout classification in StarExec
exports. `Assumed(Unknown,Theorem)` / `ASS(UNK,THM)` is a NoSuccess value and is
never counted as an established theorem. Download metadata's historical
`solved_tasks` field counts completed attempts with a Success ontology value;
this includes successful processing/verification and is not exclusively a proof count.

The separate DataForm catalog is also supported by full name and mnemonic;
`SAT` in a status means Satisfiable, while `Sat` in an output field means
SaturationHerbrandModel. Standard summary downloads include the additional
`szs_status_code` and `szs_output_code` columns; existing columns stay in place.
StarExec downloads use the official mnemonics throughout.

Each solver-problem pair's result CSV includes `szs_status` and `szs_output`; for example,
`SZS output end Proof` records `Proof` in `szs_output`. The `time` member of a
solver-problem pair's original result archive measures the entire per-solver-problem pair limiter invocation,
including the solver. Runsolver's measurements of the solver tree replace that
fallback when available. Default download exports `<job-name>_<download-time>_results-summary.csv`,
`<job-name>_solver-stdout.tgz`, `<job-name>_solver-stderr.tgz`, and
`<job-name>_postprocessing.tgz` into `job-results/JOB_ID/`.
The public [`web-app/download.py`](../web-app/download.py) wrapper uses these same
formats but reserves a fresh display-name/local-download-time directory on every
call (under `job-results/`, `job-results/debug/`, or `job-results/starexec/`).
Run `python web-app/download.py "Job name"` from the repository root; see the
[root download guide](../README.md#downloading-from-python-or-the-terminal) for
environment setup, Python imports and explicit destinations. Its `--latest`
selection uses the original dispatch timestamp, unaffected by rename or resume.
Each archive extracts into a same-named top-level directory and contains logs
named `<solver>___<original-problem-filename>___<solver-problem-pair-id>.log` (or
`.stderr.log` for stderr). The full problem filename is preserved exactly,
including its extension and characters such as `+` and `^`. Original archives
and diagnostics stay on the cluster. Use `slurmy-sync.py --debug`
for readable per-pair archives under `job-results/debug/JOB_ID/solver-problem-pairs/`
and original cluster files under `job-results/debug/JOB_ID/diagnostics/`.
Standard and StarExec downloads are packaged on the cluster (`remote_export.py`, and `starexec_export.py` for StarExec's ZIPs) and transferred once; nothing is cached locally. Each download folder's hidden `.JOB_downloaded-pairs.json` records its job and a fingerprint of each completed pair it holds. `--incremental` sends that record to the cluster, which packages only new or changed completed results, with matching CSV rows and logs; it cannot be combined with `--debug`. With nothing new, an `--incremental` download still dates the previous download (`JOB_DATE`), leaving no `JOB` folder; the next one finds its record in the latest dated folder. A full download repeating an unchanged full download leaves the folder as it is. Debug downloads copy the job's raw files with rsync directly into the download folder.

Each per-pair archive extracts into its own directory; the original archive
references and retry history are preserved in `diagnostics/results/`.

Relative solver commands run from their `solver_directory` copy. Local paths
for listed problems and packaged resources are translated into the cluster's
`rootfs/`; paths embedded inside a larger shell argument are not rewritten.
Keep runtime dependencies within declared resource roots. For TPTP
`include('Axioms/NAME.ax')`, `--axioms-file` packages custom axioms and points
`TPTP` at their parent. Otherwise Slurmy uses the cluster's shared TPTP root
when available; `SLURMY_TPTP_ROOT` can override the implicit default.
Slurmy also places an `Axioms` link beside staged problem files, pointing to
these selected axioms. StarExec wrappers such as `run_E` that set
`TPTP=$(dirname "$1")` therefore work without modification. Links are prepared
once per staged directory before execution, and are reused on resume. Existing
neighboring files/directories and original source inputs are left intact;
cluster-local problem directories are never modified. The command still receives
the original staged problem path and filename. An explicitly
selected full-collection axiom glob takes precedence over that environment setting.

</blockquote>
</details>

<details>
<summary><strong>🧰 Other scripts</strong></summary>

<blockquote>

| Script | Purpose |
| --- | --- |
| `slurmy-pairs.py` | Expand configurations × all selected problem globs into an explicit `solver-problem-pairs.csv`; supports problem-major, solver-major, or reproducible random order. |
| `slurmy-sync.py` | Download the summary and three log archives into `job-results/JOB_ID/`; `--debug` downloads raw files, and `--follow` keeps updating. |
| `slurmy-cancel.py` | Choose an active SLURM allocation to cancel, or provide its ID non-interactively. |
| `slurmy-job.py` | Stop or resume an entire Slurmy job by ID (`stop` or `resume`); resume keeps completed calls. |
| `check_threads.py` | Check requested threads per core against the selected partition before preparation or dispatch. |
| `build/slurmy-build.py` | Run one build recipe as a SLURM job and download its artifacts; see the [build guide](build/README.md). |
| `submit_coordinator.py` | Cluster-side helper that serializes `sbatch` attempts and fairly shares a user's available submission slots. It is packaged automatically; users do not run it directly. |
| `templates/workflow.mk` | Shared targets for every workflow Makefile; see the [workflow guide](../workflows/README.md). |

Each script has `--help`. The SSH alias defaults to `ssh_host` in the Slurmy site
file (see the main README); `SLURMY_HOST` or a script's `--host` option selects
another alias. Use the web interface
unless you need a scripted workflow or lower-level diagnostics.

</blockquote>
</details>

### Monitoring Load and Refreshes

Monitoring reuses OpenSSH connections and serializes status collections per host.
Automatic browser polling respects the local cache: history and large jobs are
refreshed at most about once every 30 seconds. Previously loaded data remains
available while a refresh runs in the background, with its actual collection
time shown. Expired, invalidated, refreshing, or failed snapshots are explicitly
marked as saved data that may be out of date; their previous status is not a
claim about the current cluster state. Freshness metadata is tied to the exact
snapshot returned, even if a background refresh finishes during the response.
Polling does not stop at 100% while that snapshot still needs revalidation.
Failed collections retain that data and back off for a minute;
opening more tabs or repeatedly clicking Refresh does not bypass an in-flight
collection or the failure backoff. A first visit can show a loading message while
the same background collection continues.

Modern job detail refreshes read each result index once, reuse unchanged workflow
metadata and problem definitions, and fetch SLURM logs only when Inspect Log is
selected. Incremental updates still transfer changed metadata, including renamed
jobs. Accounting requests for a job are restricted to its recorded SLURM IDs.
Collectors also have a remote time budget, so local request timeouts do not leave
unbounded collectors running on the head node. Automatic recovery acts only on
newly collected observations, never on stale cached data.

### Interrupted Job Operations and Submission Diagnostics

Stop and Delete retry interrupted SSH connections or timeouts up to three times.
Each retry replays the complete operation script. Stop rechecks the queue after
cancellation, including when a task finishes during `scancel`. Delete rechecks the
queue and controller lock before removing files. Its separate lock and deletion
marker make a lost acknowledgment or partially completed removal safe to retry.
Missing jobs are acknowledged as already removed; symlink job directories are
rejected. Local downloads are removed only after successful cluster deletion.
Resume is not blindly replayed after an ambiguous connection failure: it may have
already launched work, so the message asks the user to check the refreshed status.

The job page now includes **Submission Diagnostic** when a controller fails,
showing the last 8 KiB of its log. History also shows its last output line. A
zero-batch failure is not enough to identify its cause without that output.
Controller failures also report the phase and number of accepted batches, including
failures before the first submission. A failed or timed-out coordinator `squeue`
read now returns WAIT: the controller pauses and retries after its normal five-second
delay without calling `sbatch` against an unknown queue. This does not retry an
ambiguous `sbatch` acceptance, or suppress permanent submission/validation errors.
Nested submission shells and detached controllers skip noninteractive startup
hooks while preserving exported variables such as PATH. The SSH login shell is
still managed by the user's cluster account; interactive-only commands such as
`bind` belong behind an interactive-shell check there. SSH security warnings are
retained in the full operation log rather than repeated in a large error notice.

Automatic-recovery monitoring uses a lightweight scheduler heartbeat for known
jobs. Running jobs require no result, metadata, or progress-file reads. Checks
are skipped when a collection is already active or a successful collection just
ran. Only confirmed idle candidates receive a fresh detailed collection before
recovery; saved cached results never authorize a resume. This replaces the older
background full-history scan while leaving normal history/detail views available.

Solver placement controls are ordered as whole node, whole CPU sockets, physical
cores, then threads per core (default 1). Changing whole-node isolation defaults
socket isolation to the same Yes/No choice; the socket choice remains editable.
Physical cores is a numeric dropdown populated from the selected partition's
compute nodes: 1 through cores-per-socket for dedicated sockets, or 1 through
sockets-per-node times cores-per-socket otherwise. Whole-node isolation does not
override this socket-based limit. One debounced lookup is shared across solver
cards; changing the host or partition checks again. An out-of-range saved value
requires a new choice. Older `all` editor values become the available maximum;
CSV/CLI definitions still accept `all` for backward compatibility. Numeric limits
continue to restrict the solver when isolation allocates a larger socket or node.

Current submission never uses `nohup`, `tmux` or a detached head-node process.
Earlier probes of session cleanup are historical and do not establish that a
login-session process will survive the cluster’s current logout policy. See the
archived controller notes for the distinct compute-node approach.


Generated workflow file headers offer Download and Replace actions. Replacement
uses the workflow editor's validator and regenerates the definition and related
files together; invalid replacements leave the workflow unchanged. Relative paths
in uploaded definitions are resolved from the workflow directory. Replacing
`solver-problem-pairs.csv` switches to explicit pairs and removes obsolete configuration/glob
derivatives. Changes invalidate `submit.sh`, requiring preparation before the next
dispatch; submitted cluster jobs are unaffected. Example files can be downloaded;
duplicate the workflow before replacing them. Makefile replacement supports the
generated settings, with custom command/rule changes rejected rather than lost.


The job Download menu also offers **Download StarExec-Compatible Results**
(`slurmy-sync.py JOB_ID --starexec --host HOST`). The cluster writes
two ZIPs directly from the job's results (`starexec_export.py`), which are then
transferred to `job-results/starexec/JOB_ID`:
`JobN_info.zip` contains `JobN/JobN_info.csv`; `JobN_output.zip` contains
`JobN_output/Problems/DOMAIN/SOLVER___CONFIG/PROBLEM/PAIR_ID.txt`. N is a stable
numeric alias derived from the Slurmy job ID, and pair IDs retain Slurmy task IDs.
The column order and directory layout match the supplied StarExec Job7575 exports.

Each newly written solver-problem pair result saves its compute node and SLURM
task ID. These stay visible after completion and are included in the results
summary. Older results use SLURM accounting history when available; unknown
locations are left blank rather than assigned to a later retry.

CPU/wall times are seconds and memory usage is bytes. A Slurmy solver configuration
name supplies both the solver and configuration columns because Slurmy does not
store a separate StarExec solver identity. TPTP-relative problem paths and original
filenames are retained; local problems go under Problems/local, with distinct
parent directories when names collide. Unknown expected results are `--`;
unfinished pairs are labelled incomplete. SZS mnemonics follow the
[TPTP ontology](https://szs.tptp.org/) and [manual](https://tptp-manual.tptp.org/).
Like StarExec, new runsolver workers capture stdout and stderr together through
runsolver's live timestamping pipe. StarExec downloads copy that combined stream
verbatim, including its native EOF; stderr is not appended a second time. Separate
raw stdout/stderr copies remain available in the interface and standard downloads.
The output inspector defaults to **Runsolver output (stdout + stderr)** when that
recording exists; **Solver stdout (raw)** and **Solver stderr** remain separate
choices. This exposes the native per-line timestamps for existing saved runs too.
Those copies retain the solver's own formatting rather than runsolver timestamps;
the independently collected computer-information header is prepended only to
the combined full-run recording.
Two small `tee` processes drain the streams during execution and are awaited before
publishing results. Timestamps reflect when runsolver receives output; Slurmy
cannot force a solver to flush its own internal buffers or recover a total order
of simultaneous writes from different processes. This capture applies to limiter
templates using `--solver-data {{solver_log}}`; custom limiters retain their
existing capture behavior.

Older runs have no combined recording. Their timestamped stdout is preserved,
then stderr is appended with final pair CPU/wall totals for untimestamped lines
as a compatibility fallback, not per-line measurements. Their original stderr
timing/interleaving cannot be recovered. A recorded stdout EOF, if present, is
retained last with its original timestamp. Downloading reports this limitation
outside the output files. The exporter adds no commentary or artificial EOF.
The bundled runsolver fixes a missing `break` after the `--add-eof` handler in
the supplied source; builds exercise these options and verify a timestamped EOF.
The bundled prebuilt binary was rebuilt on a Linux x86-64 cluster node on 18 November 2026 and
passes the native EOF smoke test. New defaults and bundled example workflows use
`--timestamp --add-eof` in that order. Add `--add-eof` after `--timestamp` in
existing custom invocations too; previously collected logs are not given an
artificial EOF when downloaded.
Standard and debug downloads remain separate.

## Workflow Builder and REST Transport

New workflows directly define solver configurations paired with all selected
problem sources. CSV replacement remains available through generated workflow
files; older explicit-pair definitions keep their saved semantics when edited.
Problem sources can be copied from another workflow, with duplicate globs omitted.
The axiom editor uses the same source rows and local/cluster browsing as problems,
prefilled with `TPTP_ROOT/TPTP-v10.0.0/Axioms/**/*.ax` (`tptp_root` from the site file) and the
Cluster location selected. Existing custom sources are
retained when editing; workflows with implicit shared axioms show the default glob.
A single full-collection glob uses the selected shared collection directly, even
when problems come from another version, avoiding copies of the whole axiom set.
Replace the row for a different collection or subset, or add rows to combine sources.
Both problem and axiom sources can be copied from existing workflows; the picker
previews their globs, keeps current rows, and skips duplicates already selected.
Local and cluster TPTP browsing are supported for both problems and custom axioms.
Custom shared axioms use an absolute cluster path and are copied on the cluster
into the job-local axiom tree, and are included as real files in portable exports.
Picker addresses navigate on Enter or blur.

The submitted-task window defaults to 50. The unified batch suggestion is the
larger of the conservative half-capacity size and the smallest size that fits all
allocation groups into the currently available submission window.
The capacity estimate is `max(1, floor(hardware parallelism / 2))`, then capped
by the workflow submission window and any reported account submission limit
(50 for the default account); the starting size is the pair count
divided by that assumed parallelism, rounded up. The factor of two allows for
other cluster users rather than aiming for two waves.
If no size can fit, the explanation and submission warning say that later batches
must wait for the local submitter. The explanation exposes capacity arithmetic
and the current values; the estimate is not a promise of immediate scheduling.

REST mode now covers build submission/status and Stop/Resume/Delete scheduler
operations, as well as worker submission, queue monitoring and cluster status.
SSH still transfers files and reads private results. Lifecycle scripts request
fresh queue snapshots through the local HTTP bridge rather than silently using
SSH scheduler commands. API cancellation errors are checked even when HTTP itself
succeeds. Independent API reads no longer serialize behind one global cache lock.
The v0.0.40 distribution field cannot be parsed by some servers; single-task,
single-node submissions omit that redundant field rather than send an ignored
placement setting. Source builds translate SLURM duration syntax to API minutes.


## SLURM Accounts

In SLURM Settings, **SLURM account** selects the account used for worker and
build jobs. Leave it blank for the cluster default, or enter an account your user
has an association with, e.g. `research`. The Makefile equivalent is
`SLURMY_ACCOUNT := research`, and the site file's `account` sets a default.
Slurmy passes `--account=research` to `sbatch` and the corresponding account field to
REST submissions. The selected account is saved for Resume and portable workflows.
An invalid or unauthorized account produces a submission error; Slurmy does not
silently retry under the default account.

Some clusters limit the default account's submitted tasks without reporting it;
the site file's `default_account_submit_limit` states that limit. Slurmy scopes queue counts, fair sharing, cached policy and observed submission
limits to the selected account. Other SLURM/QOS policies still apply. If no limit
is reported for a custom account, Slurmy uses the workflow submission window
without imposing a fictitious 50-task account cap. The window still defaults to
50: increase **Maximum submitted SLURM tasks for this job** to submit more batches
at once, or set it to 0 for no maximum (`SLURMY_MAX_OUTSTANDING := 0`), which leaves
only the account's and SLURM's own limits. Suggestions and the submission warning use the same account-specific
policy; cached/unknown policy is an estimate, not permission to bypass SLURM.


## Text Workflow Definitions and Build Scripts

`workflow.json` is the visible text definition in a saved workflow. It contains
solver configurations, problem/axiom sources, build settings, limits and SLURM
settings, but no SSH host. The app always uses the host selected in its header.
Older hidden `.slurmy-workflow.json` definitions remain readable. The JSON file
appears alongside the other workflow files: edits/replacements through that UI
regenerate derived CSV, Makefile and build files atomically. Editing those files
through their controls updates the JSON too. Use the rename control to rename
an existing workflow; invalid JSON leaves the saved workflow unchanged.

For a text-only workflow, author or edit `workflow.json` in its workflow directory
and run `python implementation/slurmy-workflow.py PATH/workflow.json --host mycluster`
to regenerate its files (`--check` validates without replacing them). The host is
an invocation setting, not part of the definition. Local paths and script paths
may be absolute; quote script filenames containing spaces before appending
arguments, for example `"/path/build solver.py" --configuration release`.
Scripts are staged to the compute node and run with their shebang interpreter;
scripts without a shebang retain the legacy Bash fallback. Arguments are literal
shell-quoted words, are preserved in portable workflows, and invalidate build
reuse when changed. Shell pipelines belong inside a script or the explicit
inline-command build option.

Batch suggestions use the wall-time policy reported for the selected partition
and account, including the account's default/allowed QOS. A different account
does not automatically bypass the partition maximum: a QOS must explicitly
permit that exception. The editor warns when the estimated batch budget exceeds
the reported limit, including startup, computer-info collection and postprocessing.
The conservative capacity is `floor((limit_seconds - 60) / max_pair_budget)`,
where a pair budget includes its wall limit and all these per-pair allowances.

Before each submission wave, Slurmy checks the policy again and caps each
batch's requested SLURM time at the allowed maximum, rounded down to whole
minutes. Keeping a larger batch size is permitted: SLURM may terminate it at
the limit, but completed solver-problem pair results remain saved. Resume
retries unfinished pairs. A zero per-pair wall limit remains unbounded; the
batch still receives a finite SLURM limit when the selected policy imposes one.

For example, on a partition with two 32-core sockets per node, one thread per core,
`CR_CORE_MEMORY` and `OverSubscribe=NO`, a 15-core allocation owns those cores while
other jobs may use the remaining cores. A 64-core request consumes all configured
CPU capacity on one node even without `--exclusive`; explicit whole-node exclusivity additionally
expresses the placement/isolation policy. Selecting a dedicated node suggests
all node cores with dedicated sockets off; selecting dedicated sockets suggests
one socket's cores. Existing saved core choices are kept until the user changes
placement.

The workflow editor discovers SLURM account memberships for the currently selected
SSH user using a read-only `sacctmgr show association` query. Results are cached
per host for five minutes. With one account, it is selected and the control is
hidden. With two accounts, the non-default account is preferred. With three or
more, `default` is preferred if available; otherwise the first account
alphabetically is used. Saved accessible choices are preserved. Only actual
memberships appear in the selector; there is no extra 'Cluster default' option. Lookup failures show a retry action
and do not masquerade as default-only membership. Portable imports preserve an
available account preference or select an available replacement for the importing
user, updating both JSON and Makefile. Membership discovery is required during
GUI import, so an unavailable cluster produces a retryable import error instead
of silently keeping an unauthorized account.

In the workflow editor, the solver command is checked locally without executing
it. Missing files and missing execute permission are shown under **Command** and
must be corrected before continuing. A configured cluster build may produce its
expected executable later; that case is identified explicitly instead of being
rejected as a missing prebuilt solver.

## Inspecting a Preparation Before Dispatch

On a workflow page, choose **Prepare only**. The job is then listed as Prepared, and
**Start** on its page submits it, as **Dispatch prepared job** does. A workflow has at
most one prepared job: it is replaced when the workflow is prepared again, and removed
when changes to the workflow are saved. To see its batches, open its page, or open
**Prepared Batches (for SLURM Monitoring)**. Expand a batch to see its exact
solver-problem pair IDs, solver configurations and problem filenames in execution
order. Page sizes are configurable, and **Download batch plan** exports the complete
mapping as CSV. This reads `submit.sh.files/metadata.json` and `manifest.jsonl`
locally, without submitting anything or contacting SLURM. Preparing again replaces
this local plan; submitted jobs retain their own saved plans. Editing the workflow
invalidates its preparation, so prepare again before inspecting an updated plan.

`metadata.json` also holds `git_versions` (`implementation/git_versions.py`): for each
solver, and for the problems and axioms, that are in a git clone on this computer, the
commit, tag, branch, `origin` address (without any user name or password) and whether the
folders used had uncommitted changes when the job was prepared.

## Selecting and Ordering Problem Filenames

Each problem source has **Select and Order Specific Filenames (optional)**.
Choose **All matched problems** to use every matched problem, **Enter problem
names** to type one name per line, or **Read names from files** (with **Add name
file**) to import multiple text files. Files are concatenated in the displayed order;
only the file picker is shown in file mode. Files chosen with the system file
dialog are remembered by path and read again when the workflow is saved and each
time a job is dispatched, so edits to them take effect; a missing file is then an
error naming it. Where no system dialog is available, the browser's upload copies
the names once. The names as last read are also saved inside the workflow. Absolute paths match the full problem
path exactly (cluster paths are absolute paths on the cluster); relative names match only their
last filename component. Enter names in the desired execution order. Names must
match exactly one file in that source; missing or ambiguous names are errors.
Leave the list blank to use all matches. This works for local globs, archives and
cluster TPTP globs. The ordered lists are saved in `workflow.json` and generated
`problem-selection.json`; the preparation command applies them too. Problem-major
order follows the selected problem sequence across solvers, while solver-major
order follows that sequence within each solver. Duplicate problems across sources
are used once, at their first selected occurrence. Portable workflows preserve the
selected problems and order.

GetComputerInfo now requests only Model, CPUModel, RAMPerCPU, OS, CPULimit,
WCLimit, MemLimit and DateTime, using `-p --prefix '% '`. Its computer-name header
is retained, and `--timestamp` is added only when enabled for the limiter.

Account discovery is advisory: a slow or failed lookup no longer prevents moving
through the workflow editor. Until verified, the saved account or cluster default
is retained. Failed REST topology reads fall back to read-only SSH hardware checks;
submission itself still uses the selected scheduler transport and reports its own
authentication errors.

## Parallel Cluster Builds

Workflow resource builds request one CPU socket’s worth of physical cores from
the selected partition (for example 32 cores on nodes with 32-core sockets), with one hardware thread
per core. This is a core-count allocation, not a dedicated-socket reservation.
The build job exports `MAKEFLAGS` with `-j` and `CMAKE_BUILD_PARALLEL_LEVEL`, so
Make and CMake builds can compile in parallel without changing their scripts.
Other build tools can use `$SLURM_CPUS_PER_TASK` or `$SLURMY_BUILD_CORES` for their
worker count. Explicit parallelism in a recipe should stay within that allocation.
Existing build-cache policies still apply. Run **Prepare only** again for an
already-prepared workflow to regenerate its build launcher with this setting.
The standalone build driver also supports `--cpus-per-task=socket` with an explicit
`--sbatch-option=--partition=NAME`; its numeric option remains available.

## Solver Environment Variables

Each solver configuration accepts optional **Environment variables**, for example:

```text
X=Y Z=3
Hello = World
GREETING="Hello World"
EMPTY=
THREADS={{cores}}
INPUT={{problem}}
```

Assignments may be separated by spaces or newlines, with spaces around `=`.
Names use letters, digits and underscores and cannot start with a digit. Quote
values containing whitespace; single and double quotes are supported, and a
backslash escapes the next character outside single quotes. Empty values are
allowed. Duplicate names, malformed assignments, control characters and unfinished
quotes or escapes are errors, shown beneath the field. Values support the same
solver-command placeholders: `{{problem}}`, `{{cores}}`, `{{cpu_limit}}`,
`{{wc_limit}}`, `{{mem_limit}}` and `{{mem_limit_mib}}` (also `{{cpus}}` when
explicitly configured). Each pair receives its own limits and cluster problem
path, including paths with spaces. Unknown or malformed placeholders are errors.
Other text remains literal: shell expansion and command substitution are never
performed on environment values.

Variables are exported inside the solver process wrapper, so the solver and its
children receive them without changing other pairs, the resource limiter or build
jobs. Solver commands can reference them normally, such as `"$GREETING"`. They
are preserved in `workflow.json`, the optional `environment` CSV column, copied
configurations and portable workflow bundles. Older CSVs may omit the column.

## Submitting Batches as SLURM Arrays

Each Slurmy batch remains an independently scheduled SLURM array element. The
submitter combines consecutive batches only when their complete generated SLURM
requests match, including memory, wall time, cores, placement, account and
reservation. Batch membership, commands, limits and result filenames are unchanged.
Different requests and gaps in a resume worklist start separate arrays. Arrays
are split at the cluster's `MaxArraySize` / `max_array_tasks` limits and at a
conservative maximum of 1000 elements per submission.

The coordinator counts **elements**, including pending elements, against the
workflow window, account limits and fair-share targets. It trims the next array
to fit currently available capacity. A definite submission-limit rejection may
be retried as a smaller array; an ambiguous transport failure is not replayed.
Arrays therefore reduce submission requests without bypassing the 50-job limit
on the default account. The laptop must still remain available until all batches
have been accepted; accepted elements continue independently of the laptop.

`submission.csv` retains one row per accepted batch. The original five columns
remain, with an additional `array_task_id` column recording the local element
index. `offset + array_task_id` gives the stable Slurmy batch ID; several rows
can share the same parent SLURM ID and offset. Old five-column rows remain valid.
The unique scheduler identity and log name use the parent **and** element index
(e.g. `12345_2`, `slurm_12345_2.out`). Batch progress, results, downloads and
stop/resume continue to use each batch's original identity. Resume upgrades the
small scheduler helper scripts for older jobs and preserves completed results.


## Using the Results of Another Solver

A solver's command can use the results of other solvers of the workflow for the same
problem, e.g. to check a proof:

```bash
./check_proof {{data(E---3.2,status)}} {{data(E---3.2,output)}} {{stdout(E---3.2)}} {{problem}}
```

| Placeholder | Value |
| --- | --- |
| `{{stdout(SOLVER)}}`, `{{stderr(SOLVER)}}` | The path of a file with what SOLVER printed. |
| `{{data(SOLVER,FIELD)}}` | The FIELD reported by SOLVER's postprocessor (`SZS data FIELD=VALUE`), as one argument. |

SOLVER is a solver's name, exactly as in the workflow. `status` is never empty: if none
was reported it is `Timeout` or `MemoryOut` when SOLVER reached that limit, and otherwise
`Unknown`. `output` includes the form taken from an `SZS output end` line. Any other
field that was not reported is empty; Slurmy cannot tell a misspelled field from a
missing one. Leave the placeholders unquoted, or in double quotes. The values are put
into shell variables, so nothing in them is run as a command. They cannot be used in
environment variables, limiter or postprocessor commands.

For each problem, SOLVER and its postprocessor finish before the solver that uses them
starts, which then always runs, whatever SOLVER found. It has its own limits, measured
times and results. If both have the same core, thread and dedicated CPU/node settings,
they run in the same batch. Otherwise the solver that uses the results has batches of
its own, so that a prover with eight cores and a proof checker with one never reserve
cores that they do not use. SLURM holds such a batch until the batches that it needs
have ended (`--dependency=afterany`). **Batches** on the job page says which they are,
and **Prepare only** shows the plan before anything is submitted. A solver can use
several others, and chains are possible, but not circles; the order of the solvers in
the workflow does not matter. If SOLVER was interrupted, the solver that uses it does
not start, and **Resume** runs both. Only stdout, stderr and postprocessor data are
available, not other files that SOLVER writes: print a proof to stdout, if necessary
with a wrapper script. `implementation/solver_inputs.py` implements all this.

### One Solver for Several Others

A solver that uses the results of several others in the same way, such as a proof
checker, is added to the workflow once. In place of SOLVER write:

| SOLVER | Stands for |
| --- | --- |
| `*` | Every solver that does not use the results of another one. |
| `[E---3.5,Vampire---5.1.1]` | Only the solvers named. |
| `GDV-*`, `GDV-[E---3.5]` | The copies of the solver GDV, which is itself written this way: all, or those for the solvers named. |

Slurmy makes a copy of the solver for each of them, named after both. For example, with
the solvers `E---3.5` and `Vampire---5.1.1`,

```
GDV       ./run_GDV {{stdout(*)}} {{problem}}
LambdaPi  ./run_LambdaPi {{stdout(GDV-*)}}
```

makes `GDV-E---3.5` and `GDV-Vampire---5.1.1`, and then `LambdaPi-GDV-E---3.5` and
`LambdaPi-GDV-Vampire---5.1.1`. A further solver would use `LambdaPi-*`, or
`LambdaPi-GDV-*`. Within one copy, all such placeholders mean the same solver, so
`{{stdout(GDV-*)}} {{stdout(*)}}` gives it GDV's output and the proof that GDV
checked. If a command has several lists, they must be the same. All copies have the
settings and limits of the solver as it was written.

`solvers.csv` has the solver as it was written, so the copies follow when solvers are
added or removed. `solver-problem-pairs.csv` has the copies. In such a workflow the
solvers' names cannot contain `*`, `[`, `]` or a comma.

## Postprocessing Solver Output

In **Solvers → Workflow Defaults → Postprocessing**, the **Postprocessor folder**
and **Invocation** start with the bundled SZS postprocessor
(`implementation/postprocessors` and `python3 SZS.py {{stdout}} {{stderr}}`).
Empty the folder for no postprocessing. Each solver follows the workflow setting
until its own folder or invocation is changed; **Reset to workflow postprocessing**
restores that. Custom software is specified
by its local folder and invocation, for example `python3 parse.py`,
`bash parse.sh`, or `./parser`. The folder is uploaded with the workflow's other
resources. Commands run from that folder on the compute node after the prover
finishes. Slurmy appends two quoted filename arguments: raw prover stdout first,
then raw prover stderr. The files exist even when a stream is empty.
Alternatively, place `{{stdout}}` and `{{stderr}}` in the command's arguments;
using either disables automatic filename arguments. `{{solver}}` is the solver
configuration name. Solver limit placeholders and `{{problem}}` are also
available. Leave placeholders unquoted: Slurmy inserts shell-safe values.
For example: `python3 parse.py --solver {{solver}} --out {{stdout}} --err {{stderr}}`.

Postprocessor stdout may contain any report text. Lines of this form also define
result fields; whitespace around `=` is optional:

```text
SZS data status = sat
SZS data score = 42
SZS data note = quotes, commas and = signs are literal values
```

Names start with a letter or underscore and may then contain letters, numbers,
underscores, dots or hyphens (up to 128 characters). Values are text, and the first
assignment to a name wins; later ones are ignored. The regular SZS lines
(https://szs.tptp.org/) are accepted too: `SZS status VALUE` is the same as
`SZS data status=VALUE`, `SZS output start VALUE` the same as
`SZS data output_start=VALUE`, and `SZS output end VALUE` the same as
`SZS data output_end=VALUE`. An `SZS status` line whose value is not an SZS status, such
as `SZS status Started`, is ignored; custom statuses need the `SZS data status=` form.
Without an explicit `SZS data output=…` line, the
output form is taken from `output_end` only: an output is complete only when its
end line was printed, so a solver stopped by a resource limit part-way through a
proof records no output form. `status` supplies the solver-problem pair's displayed
outcome, preserving custom names such as SMT-LIB `sat` or `unsat`. Other fields
appear under **Result details** and become columns in the standard CSV, with
blank cells for pairs that do not supply them. The CSV retains `execution_status`
separately. Custom names colliding with protected CSV columns receive a
`postprocess.` prefix rather than replacing measurements or identifiers.

A field named `display`, e.g. `SZS data display = O(n^2)`, is a short text that the
Solver-Problem Pairs table shows next to the pair's status, in the app and in the
downloaded web pages. At most 60 characters are shown. When any pair in a job has one,
**Download as CSV** (in the app and in the web pages) adds a `SOLVER display` column for
each solver, after its status column.

Stdout and stderr from postprocessing are inspectable with each pair's other
output streams. Standard downloads include a fourth file,
`<job-name>_postprocessing.tgz`, containing the raw reports and diagnostics inside
a same-named directory, using the same solver/problem/pair filename convention.
Debug downloads retain these files in the individual pair archives as well.

For SMT-LIB solvers, `implementation/postprocessors/SMT.py` (invocation
`python3 SMT.py {{stdout}} {{stderr}}`) reports the first `sat`, `unsat` or
`unknown` answer as Satisfiable, Unsatisfiable or Unknown, keeps the raw answer as
`answer`, and reports an SMT-LIB `(error "…")` before the answer as Error (ERR),
even if an answer follows.

For the Termination and Complexity Competition's output format,
`implementation/postprocessors/TermComp.py` (invocation
`python3 TermComp.py {{stdout}} {{stderr}}`) uses the first line that is exactly one of
these answers:

| Answer | Meaning | Status | Text in the table |
| --- | --- | --- | --- |
| `YES` | termination proved | Success | `YES` |
| `NO` | nontermination proved | Success | `NO` |
| `WORST_CASE(LOWER, UPPER)` | complexity bounds, `?` for an unknown one | Success | the upper bound, after the lower one if that is known |
| `MAYBE`, or both bounds `?` | nothing proved | GaveUp | `MAYBE` |

The answer is kept as `answer`, and the bounds as `lower` and `upper`. Without an
answer nothing is reported, and Slurmy uses what it knows from running the solver.
A proved answer whose KoAT3 certificate was checked is marked `certified` in the table
(`certified=yes`), and one whose certificate was rejected `non-certified`
(`certified=no`). Neither changes the status.

To count only certified answers, add `--require-certificate` to the invocation:
`python3 TermComp.py {{stdout}} {{stderr}} --require-certificate`. An answer whose
certificate was rejected is then an Error (ERR). If the certificate was neither checked
nor rejected, e.g. because the solver was stopped, the postprocessor gives no status, so Slurmy reports the
limit, and the table's text ends in `unchecked`. The start of `TermComp.py` says which
output lines count as a checked or rejected certificate.

The bundled SZS postprocessor lives at `implementation/postprocessors/SZS.py`. It
recognizes SZS statuses and output forms (including official three-letter names)
and emits `SZS data status=Theorem` and, when a complete output was printed (its
`SZS output end` line is present), `SZS data output=Proof`.
`SZS status` lines with any other value are ignored, so a later valid status counts.
Prover-output recognition is implemented there rather than hardcoded in the
worker. Existing SZS conversions and StarExec downloads remain available.

The default postprocessor timeout is 30 seconds, configurable from 1 to 600.
Batch wall-time planning includes that timeout plus a five-second cleanup
allowance for each active postprocessor. Solver CPU/wall/memory measurements
exclude postprocessing. A failing, timed-out or cancelled postprocessor keeps the
finished solver result and original logs, while exposing its exit code and
error separately. Disabling postprocessing adds no processing allowance.
Workflow definitions, generated CSVs, duplication and portable export/import
retain the effective processor and any solver overrides.


Cluster Problem and Axiom Paths
------------------------------

In the workflow editor an absolute source path starts with `local:` or `cluster:`.
Cluster sources use ordinary absolute paths, including globs, and the browser can navigate any
directory your SSH account can access. The default collection is
`TPTP-v10.0.0` in the site file's `tptp_root`. Local browsing still uses your own computer.

The saved text files tag cluster globs as `cluster:/absolute/path` to distinguish
them from local paths, which have no tag there. Existing `tptp://` workflows remain supported and
appear as `cluster:` paths when opened in the editor. Remote problems are used in
place, while selected custom axioms are assembled on the cluster. Portable
workflow downloads include selected remote files so imports can use local copies.

Local paths inside the Slurmy folder are saved as `slurmy:` paths, relative to that
folder. `path_at()` in `slurmy.py` resolves them, so the command-line tools accept
them too; `web-app/slurmy_web/slurmy_paths.py` writes them. They are used in
`workflow.json`, `building.json`, `solvers.csv`, `solver-problem-pairs.csv`,
`problem-globs.txt`, `axiom-globs.txt` and `resource-limiter.txt`, but not in solver
commands, environment variables or Bash build commands. Absolute and relative paths
work as before. Slurmy 1.1.0 and earlier cannot read `slurmy:` paths.

## Making a Release

Slurmy's version is its latest GitHub release; there is no version number to edit.
On GitHub choose **Releases → Draft a new release**, enter a new tag such as
`v1.1.0` (the letter v, then the version) with `main` as its target, add release
notes, and publish. Then run `git fetch --tags` in your own clone, or `git pull`.

`implementation/version.py` reads the version from the git tags, and counts the
commits made after the release, e.g. "1.1.0 + 3 commits". It is shown on the
About page and recorded with each job as `slurmy_version`. The About page also
shows the release's title, which it asks GitHub for; without a connection the
title last seen is shown, or none.

In a `.zip` or `.tar.gz` from GitHub, which has no tags, git fills in the
version when it makes the archive (see `.gitattributes`). Without either, the
version is "unreleased".

## Notes on the Web App's Internals

These notes were moved here from the main README. They describe how the web app
collects history, talks to the cluster, and prepares submissions.

Job History loads compact per-job summaries rather than individual progress,
manifest, and log files. Summaries are cached on the cluster in
`~/.cache/slurmy/history-v2` and reused across local app restarts. Atomic result
publications, index updates, metadata changes, and stop/resume submission records
invalidate the affected job's cache. An hourly safety refresh catches external
in-place edits. SLURM queue/accounting status is queried fresh on each collection.
The first scan of an older job may take longer while its cache is populated;
SSH keepalives detect lost connections during that scan. Cache files are disposable
and do not modify results or workflow files.

SSH requests throughout the app, submission scripts, build driver and downloads
reuse private OpenSSH control sockets. Idle connections expire after 60 seconds;
keepalives detect broken transports. Socket directories must belong to the current
user and have mode 0700; otherwise connection sharing is disabled. No changes to
`~/.ssh/config` are required. Multiple TPTP globs are resolved in one remote query,
with fresh matches on each preparation.

Use **Connection ▾** on the Cluster Status page to select **SLURM REST API**
and configure the server URL/port and API version. The defaults come from the
site file's `rest_url` and `rest_api_version`. Slurmy bootstraps a
short-lived token with `scontrol token` over SSH, keeps it in local server memory,
and renews it as needed. REST handles live scheduler queries, resource checks,
submissions and cancellations. Shared-filesystem preparation, file transfers,
builds and historical accounting still use SSH. In REST mode the local submitter
polls queue capacity over HTTP and opens an SSH preparation wave only when space
is available; it does not silently fall back to SSH scheduler commands on an API
failure. The HTTP endpoint requires the trusted cluster network or VPN.

The previous compute-node controller implementation is retained in
[`archived/`](archived/README.md) for review and is
not launched by current submissions or Resume.

Normal preparation streams per-pair scripts directly into batch bundles. Use
`slurmy.py --materialize-calls` to also write individual scripts for inspection. Uploads contain one
compressed script bundle per batch, rather than thousands of small script files.
Each compute node unpacks its batch into node-local temporary storage, removed at
batch exit. Upload commit and SLURM dispatch share one SSH channel. Prebuilt-only
jobs perform no cluster builds, and problems already on the cluster are never uploaded.
SLURM queue waits, solver runtime and genuinely large resource transfers still
contribute to time to first result.

Action buttons use locally bundled Font Awesome Free 6.7.2 icons; attribution and
licenses are in `web-app/slurmy_web/static/vendor/fontawesome/LICENSE.txt`.
See [Font Awesome's self-hosting documentation](https://docs.fontawesome.com/web/setup/host-yourself/webfonts/).
Section transitions vary by theme. Custom Theme exposes expand/collapse duration,
easing, and slide/fade style; these settings are included in named theme exports.
Reduced-motion preferences disable the section animations.

Job detail requests collect only the selected job and use compressed SSH responses.
For indexed jobs, they avoid legacy-format globs in the raw results/progress
folders: a glob that matches nothing still scans the whole directory on NFS.
The usual paginated table builds diagnostics and display rows only for visible
pairs. Global sorting uses lightweight IDs/measurements where possible; searching
all displayed fields and sorting derived diagnostics still examines all candidates.
Outcome totals remain global and are cached per monitoring snapshot. Problem-page
source text is cached for paging, with an explicit refresh fetching it again.

Preparation expands the problem table once per Make invocation. The CLI and web
preview use direct script bundles, avoiding three local script files per pair.
The upload phase distinguishes local problem uploads from cluster TPTP use;
local solver/limiter resources and batch definitions still need transferring.
A resource set to build for every job—including runsolver—still runs that build.

### How the Batch Size Is Suggested

The workflow editor suggests a batch size in **SLURM Settings**. It conservatively assumes
only half the hardware capacity is available: `assumed capacity = max(1, floor(hardware capacity / 2))`.
The starting batch size is `ceil(total pairs / assumed parallelism)`.
Parallel capacity uses the selected partition's sockets, physical cores, requested
cores and dedicated-socket/node placement. The half-capacity estimate is then
capped by the workflow's submitted-task limit (default **50**) and the cluster's 50-task cap. This uses total capacity,
not currently idle nodes; memory and scheduling constraints can reduce it.

It then increases that size, if necessary, so the actual grouped batches fit the
available submission window. It counts running/pending account tasks and keeps
solver-order and placement boundaries when calculating batch counts. The field,
submission warning and **?** explanation use this single suggestion. The **?**
opens a visual, numbered explanation using the current values. Manual choices
and saved values are retained until **Use suggested batch size** is selected.

### The Local Backend

Prepare and dispatch builds configured resources locally, commits runtime/problem inputs to a separate job directory, and runs batches within the shared local budgets. Builds receive `MAKEFLAGS`, `CMAKE_BUILD_PARALLEL_LEVEL`, and `SLURM_CPUS_PER_TASK` as a compatibility variable; this does not invoke SLURM. Unchanged-source build reuse is supported. Batches run pairs sequentially; different batches can run in parallel. Other applications can still use the same hardware. Linux pins solver processes to allocated CPUs. macOS uses core slots for admission control and supplies solver parallelism variables; it cannot pin processes to specific CPUs, so a solver that ignores its thread settings can use additional cores. Neither backend claims OS-wide reservations.

On macOS, the bundled runsolver configuration is handled by a native compatibility supervisor rather than executing or compiling the Linux binary. It preserves separate raw stdout/stderr, timestamped combined output and EOF (when enabled), watcher/variable files, result statistics, computer information, and postprocessing. CPU and RSS memory limits are sampled across the process tree; wall limits use a monotonic clock. These are not Linux cgroup guarantees, and extremely short-lived child processes can fall between samples. Unsupported runsolver options cause a preparation error instead of being silently ignored. Custom native resource limiters remain usable.

Solvers must be macOS executables (including Apple Silicon-compatible builds where applicable), scripts, or configured local source builds. Selecting an ELF/Linux solver produces an explicit error; exporting a workflow does not make a Linux executable portable to macOS. Local jobs prepared on one operating system must be prepared again on another. The `Local backends` GitHub Actions workflow runs native execution and supervisor tests on both Ubuntu and macOS.
