<div align="center">
  <img src="implementation/logo.svg" alt="Slurmy logo" width="240">
</div>

# Slurmy

Slurmy is a web app that runs one or more solvers on one or more problems on a
SLURM cluster, from your own computer. You do not need to use or understand
SLURM commands or scripts.

- Solvers can be ready-to-run executables, or Slurmy can build them on the
  cluster, so your computer need not have the cluster's architecture.
- Problems can be files, globs or archives on your computer, or files already
  on the cluster (such as the TPTP problem library).
- Slurmy runs every solver on every problem on the cluster's compute nodes,
  with resource limits and a record of the resources each run used.
- You can watch solver output as it is produced, compare the solvers' results
  in tables and a 3D plot, and download the results to your computer.

**Terminology:**
- **SLURM** is the cluster's job scheduler.
- A **workflow** defines the solvers, the problems, the resource limits and the
  SLURM settings. It is reusable.
- Each time a workflow is dispatched, a new **job** is created.
- A job runs every solver on every problem; each run is a **solver-problem pair**.
- The pairs of a job are grouped into **batches**. Each batch runs as one SLURM
  **task**, and its pairs run one after another. The resource use of every pair
  is measured separately.

<details>
<summary><strong>🚀 Install and start</strong></summary>
<blockquote>

**Your computer** needs Python **3.9+**, Bash **3.2+**, OpenSSH (`ssh` and
`scp`), `tar` and `make`, plus SSH access to a SLURM cluster. Linux and macOS
are supported; on Windows, use WSL. The app installs only Flask, Waitress,
psutil and Rich; no Node.js, npm or compiler is needed to run it.
- On macOS, the built-in Bash, OpenSSH and tar are sufficient. Install Python 3
  if needed, and run `xcode-select --install` if `make` is missing.
- On Debian/Ubuntu, install `python3 python3-venv python3-pip bash openssh-client tar make`.
- `rsync` is needed for builds on the cluster and for debug downloads; standard
  downloads use it when available and otherwise fall back to `scp`. Install it
  with `brew install rsync` on macOS, or with your Linux package manager.

**The cluster** needs Python 3.9+, Bash 4+, the SLURM commands, tar/gzip and
standard Linux tools (`lscpu`, `taskset`, `flock`, `setsid`, `timeout`); builds
on the cluster and debug downloads also need rsync. Solvers built on the cluster
may need further build tools there. SSH authentication, and any VPN access the
cluster requires, must already work.

<details open>
<summary><strong>🏫 Cluster access and the site file</strong></summary>
<blockquote>

Slurmy relies on SSH access to a cluster that offers SLURM. Access is managed by
your cluster's administrators, not by Slurmy.

1. Add an SSH alias for the cluster to `~/.ssh/config` on your computer, and check
   that `ssh ALIAS` works:

   ```sshconfig
   Host mycluster
       HostName login.cluster.example.org
       User YOUR_CLUSTER_USERNAME
       IdentityFile ~/.ssh/YOUR_PRIVATE_KEY_FILE
   ```

2. Describe the cluster in a **site file**, `~/.config/slurmy/site.json` (or a
   file named by the environment variable `SLURMY_SITE`). Copy
   [`site.example.json`](site.example.json) and fill in your cluster's values:

   | Setting | Meaning |
   | --- | --- |
   | `ssh_host` | The SSH alias from step 1. Without one, Slurmy runs jobs on this computer. |
   | `cluster_name` | The cluster's name as Slurmy's pages and messages show it, e.g. `MyCluster`. Empty: the SSH alias. |
   | `partition` | The default SLURM partition for new workflows. |
   | `account`, `reservation` | Default SLURM account and reservation (usually empty). |
   | `rest_url`, `rest_api_version` | The cluster's SLURM REST API, if it has one and you want to use it. |
   | `tptp_root` | A folder on the cluster holding TPTP versions (`TPTP-v10.0.0`, …), if there is one. |
   | `tptp_legacy_roots` | Older TPTP locations that saved workflows may still refer to. |
   | `default_account_submit_limit` | The default account's limit on submitted tasks, if the cluster has one. |

   The site file keeps cluster details out of this repository: keep it private.
   The environment variables `SLURMY_HOST`, `SLURMY_PARTITION`, `SLURMY_ACCOUNT`,
   `SLURMY_RESERVATION` and `SLURMY_TPTP_ROOT` override it, and the SSH host can
   also be changed in the app (see **Cluster status and connection** below).
   Restart the app after editing the site file.

**TU Wien users:** see [Slurmy on the dataLAB cluster](https://github.com/apre-group/slurmy-tuwien) for how
to get access to the cluster, and for the site file to use.

</blockquote>
</details>

**Install** Slurmy from the repository root:
```bash
python3 -m venv .venv          # Optional: keep dependencies separate from other projects.
source .venv/bin/activate      # Skip this line if you skipped the venv.
python3 -m pip install -r requirements.txt
```

**Start** it:
```bash
python3 web-app/main.py                # Runs the app and opens it in your browser; Ctrl-C stops it.
python3 web-app/main.py --background   # Starts the app (or reuses a running one) and returns to the shell.
python3 web-app/main.py --stop         # Stops an app running in the background.
```

The app runs in your browser at `http://127.0.0.1:7569`. Other options:
`--new` opens the workflow editor, `--directory PATH` opens a workflow,
`--job ID` opens a job, `--host ALIAS` selects the SSH host, `--port N` changes
the port, and `--no-browser` does not open a browser.

Closing the browser tab does not stop the app, and stopping the app does not
stop jobs on the cluster. Slurmy is a single-user tool with access to your local
files and runs the commands in your workflows; do not expose it as a public web
service.

The sidebar has the **Workflows**, **Jobs** and **Cluster Status** pages, a
**Help** link to this manual, an **Issues** link for reporting problems, and
**Themes**.

Explanations of the pages and their fields are behind an **ⓘ** next to the heading
or label. Rest the pointer on it for a second to read them, or click it to open
them at once and keep them open; Escape or a click elsewhere closes them.

</blockquote>
</details>

<details>
<summary><strong>⚡ Quick start: run an example</strong></summary>
<blockquote>

1. Start the app and open **Workflows**.
2. Under **Example Workflows**, open `example-vampire`. It runs Vampire on ten
   small example problems.
3. Press **Prepare & dispatch job**. Slurmy prepares the job, uploads what it
   needs and submits it to SLURM; the progress is shown on the page.
4. The new job appears under **Jobs Created from this Workflow** (and on the
   **Jobs** page). Open it to watch the results arrive.

The other examples are described in
[`workflows/example-workflows/`](workflows/example-workflows/README.md).
Examples cannot be edited; use **Copy** to make your own editable copy.

</blockquote>
</details>

<details>
<summary><strong>🗃️ The Workflows page</strong></summary>
<blockquote>

**Your Workflows** lists the workflows you created, copied or uploaded; they are
saved in `workflows/my-workflows/`. **Example Workflows** lists the supplied
examples. Both are in alphabetical order. Open a workflow by its name. Hovering
over a name for a moment shows an overview of the workflow: its solvers and their
limits, problem and axiom sources (and any selection of problem names), limiter,
SLURM and batch settings, and its latest job (once the Jobs page has loaded the
job list). **Enter** opens the workflow; **Dismiss**, Escape or a
click elsewhere closes the overview.

- **New workflow** asks for the new workflow's name, then opens the workflow
  editor.
- **Upload workflow** imports a workflow downloaded as a `.slurmy.tgz` bundle,
  under a new name.
- Each of your workflows has **Rename**, **Copy**, **Download** and **Delete**;
  examples have **Copy** and **Download**. **Copy** suggests the workflow's name
  for the copy; **Download** saves a portable bundle with the workflow's solvers,
  build sources and problems (see the [workflow guide](workflows/README.md)).
- **Delete** always asks first, and offers **Move to recovery archive** or
  **Delete permanently**.
- **Recovery archive** lists the archived workflows. **Inspect files** shows what a
  deleted workflow contains, **Restore** brings it back (never overwriting an
  existing workflow), and **Remove permanently** deletes it after confirmation.
  Jobs created from a workflow are not affected by deleting it.

A workflow's page shows its name, the number of solvers, its folder and when it
was created. For your own workflows it is the first of five tabs: **1 · Jobs**
(this page), then the editor's steps **2 · Solvers** to **5 · SLURM Settings**, each of
which opens the workflow editor at that step. Rename, copy, download and delete a
workflow on the Workflows page. The page has:
- **Job name** and **Prepare & dispatch job**; see **Running a job** below. They are
  above the tabs in the editor too, where the button is enabled only while there are
  no unsaved changes.
- **Jobs Created from this Workflow** lists its jobs.
- **Generated Workflow Files (for advanced users)** shows the files that define
  the workflow (`solvers.csv`, `problem-globs.txt`, `resource-limiter.txt`,
  `building.json` and the `Makefile`), each of which can be downloaded or
  replaced.
- **Prepared Batches (for SLURM Monitoring)** shows, after **Prepare only**,
  exactly which solver-problem pairs each batch will run, in order.

</blockquote>
</details>

<details>
<summary><strong>🌐 Creating and editing a workflow</strong></summary>
<blockquote>

**New workflow** asks for the workflow's name (letters, numbers, hyphens and
underscores, starting with a letter or number; letter case is kept as typed, but
two workflows' names may not differ only in case), then opens the workflow editor; so does one of the steps on a
workflow's page. Its steps are tabs at the top, after **1 · Jobs** (the
workflow's page). Click a tab, or **Continue →**, to move between them; each
section shows whether it is ready or still needs setup. **Save** is to the right of
**Continue →** on every tab. It is enabled in the editor once every step is
complete; on **1 · Jobs** there is nothing to save. Leaving the editor with unsaved changes asks for confirmation.

**2 · Solvers.** **Workflow Defaults** holds the starting values for every
solver: the solver-problem pair resources and the result postprocessor. Then add
solvers with **＋ Add solver**, or **Copy solver from existing workflow**. **Sort
solvers** lists them in the order added or alphabetically. If a solver uses the
results of others, it also offers both orders **By dependency**, with each solver
below those it uses. This changes only the list; the solvers are always saved in
the order added. Each solver has:
- **Solver name**, which identifies its pairs and results.
- **Solver root directory**: the folder with the executable and everything else
  it needs at run time. Slurmy copies this folder to the cluster.
- **Invocation**: the command that runs the solver, relative to the solver root,
  with placeholders that Slurmy fills in for each pair. For example:
  `./vampire --mode casc --cores {{cores}} --time_limit {{wc_limit}} {{problem}}`.
  The placeholders are `{{problem}}` (the problem file), `{{cpu_limit}}` and
  `{{wc_limit}}` (seconds), `{{mem_limit}}` (decimal MB) or `{{mem_limit_mib}}`
  (MiB), and `{{cores}}`. `{{stdout(SOLVER)}}`, `{{stderr(SOLVER)}}` and
  `{{data(SOLVER,FIELD)}}` give a solver the results of another one for the same
  problem, e.g. to check its proof. With `*` or a list such as
  `[E---3.5,Vampire---5.1.1]` as SOLVER, the solver is added once and Slurmy makes a
  copy of it for each of those solvers; see
  [One Solver for Several Others](implementation/README.md#one-solver-for-several-others).
  Under **Placeholders for this Invocation**,
  click one to add it, or read what it means behind its ⓘ. Software already
  installed on the cluster is written with a `cluster:` prefix, e.g.
  `cluster:/home/me/bin/swipl`.
- **Environment variables (optional)**, e.g. `THREADS={{cores}}`.
- **Build on the Cluster (optional)**: **No build — use the solver root as-is**,
  **Only build on first job or when source changes**, **Build for every job**,
  or **Build and save (no job created)**. A build needs a **Source directory**
  (blank uses the solver root) and an **Invocation**: the build script, followed
  by its arguments. Slurmy runs the build in a SLURM job and copies the result
  back. **Parallel build** gives it a whole CPU socket's cores; turn it off to
  build with one core. With **Build and save**, the workflow's **Prepare &
  dispatch job** button becomes **Build and save**: it builds only the solvers
  set to that option, saves the results in their root directories, and creates
  no job. Choose another option to run jobs again; **Only build on first job or
  when source changes** reuses the saved build.
- **Solver-Problem Pair Resources**: WC (wall-clock) limit, CPU limit (summed
  over cores), memory, physical cores and threads per core, and whether to
  dedicate whole CPU sockets or a whole node. A limit of 0 means no limit.
- **Postprocessing**: how each pair's output is turned into a result status.
  The default **SZS postprocessor** reads `SZS status` lines from the solver's
  output, so solvers that print them (as TPTP solvers do) need nothing else. The
  first valid [SZS status](https://szs.tptp.org/) counts; lines with any other
  value are ignored. A pair without an SZS status that did not reach a resource
  limit is Unknown (UNK); the solver's exit status is recorded but does not
  affect the status.
  `implementation/postprocessors/SMT.py` handles SMT-LIB `sat`/`unsat` output,
  and `implementation/postprocessors/TermComp.py` handles Termination and
  Complexity Competition answers (`YES`, `NO`, `MAYBE`, `WORST_CASE(…)`), with
  optional certificates. To use either, choose **Custom postprocessor**, which can
  be any command, with its own placeholders.

Instead of adding solvers one by one, an existing `solvers.csv` or
`solver-problem-pairs.csv` can be imported.

**3 · Problems.** **Problem Sources** are paths, globs, or ZIP/tar archives
(every file in an archive is a problem). Slurmy keeps an archive's files in
`workflows/uncompressed-problems/`, in a folder named after the archive. Each source has **Browse local…** and
**Browse cluster…**. An absolute path always shows where it is: `local:` on your
computer or `cluster:` on the cluster. The browsers fill this in; a path typed
without it is local. In every field for a file or folder on your computer,
`slurmy:` means the Slurmy folder, e.g. `slurmy:workflows/my-problems/*.p`. Slurmy
writes paths inside its folder that way, on screen and in the saved files, so
workflows still work after the folder is moved or copied to another computer.
Problems on the cluster, such as a TPTP library there (the site
file's `tptp_root`), are never uploaded. **Select and Order Specific
Filenames (optional)** restricts a source to listed problem names, typed in or
read from files; with files, **Show the N problem names** lists the names read,
in order. **Axiom Sources for include Directives** says where TPTP
`include` directives find axioms; by default, the TPTP axioms on the cluster. It
is optional: remove all axiom sources if no problem uses `include`.

**Using a git repository.** To use a solver or problems from a git repository,
clone it yourself and choose the folder as usual, e.g.

```bash
git clone --recurse-submodules --branch v1.2 https://github.com/example/solver.git Solver---1.2
```

`--branch` takes a tag or a branch, and `--recurse-submodules` also fetches any
repositories it includes. A repository usually holds source code, so the solver
also needs a build script (**Build on the Cluster**). For problems, use a source
such as `/path/to/clone/**/*.p`. When a solver, problems or axioms are in a git
clone, Slurmy records the commit when it prepares the job, and whether there were
uncommitted changes. The job's page lists them under **Git Versions**. Files that
git ignores do not count as changes. Nothing is recorded for ZIP/tar archives or
files already on the cluster. Slurmy never updates a clone: run `git pull` yourself.

**4 · Limiter.** The resource limiter wraps each solver-problem pair and enforces
its limits. It is preconfigured to use the included runsolver, so you normally
need not change anything here. **Output computer information before solver's
output** adds the compute node's hardware and limits at the start of each pair's
output.

**5 · SLURM Settings.**
- The SLURM partition, the maximum submitted SLURM tasks (see below), the SLURM
  account (Slurmy lists the accounts you belong to), and an optional SLURM
  reservation.
- **Solver-problem pair order**: problem major (each problem across all solvers
  first), solver major (each solver across all problems first), or random.
- **Solver-problem pairs per batch**: pairs in a batch run one after another;
  batches run in parallel. Slurmy suggests a batch size based on the partition's
  capacity and the number of pairs; **?** explains the calculation and **Use
  suggested batch size** applies it.
- **Maximum submitted SLURM tasks for this job** (default 50): at most this many
  batches of the job are pending or running at once; Slurmy submits more as
  they finish. It is not a limit on the total number of batches. 0 means no
  maximum: all the batches that the batch size creates are submitted as soon as
  the cluster's own limits allow. Jobs submitted
  under the same cluster account share the cluster's limit on submitted tasks.

**Save**, to the right of the steps, writes the workflow to
`workflows/my-workflows/NAME/`. Saving does not submit a job.

The files Slurmy writes, and how to use a workflow from the command line with
`make`, are described in the [workflow guide](workflows/README.md).

</blockquote>
</details>

<details>
<summary><strong>🏃‍♀️ Running a job</strong></summary>
<blockquote>

On a workflow's page, optionally enter a **Job name**, then press **Prepare &
dispatch job**. This prepares the submission files, runs any builds, uploads the
solvers and problems, and submits the batches to SLURM. The arrow menu beside it
offers **Prepare only** (prepare without submitting, e.g. to inspect the batches:
the job is then listed as Prepared, and **Start** on its page submits it)
and **Dispatch prepared job** (submit what was prepared last). **View submission
progress** shows the progress of a running submission. It has a bar when it is known how much of
a step is done, e.g. the size, speed and time left of the upload.

Without a job name, Slurmy uses the workflow name, adding `(1)`, `(2)` and so on
when that name is already taken.

If the workflow uses a SLURM reservation, **Prepare & dispatch job** and
**Dispatch prepared job** first check it on the cluster. A reservation that does
not exist, has ended, or does not admit your user or account stops the dispatch;
one that has not started yet, or is for another partition, asks before dispatching.

Batches are submitted from your computer in short waves, as the cluster accepts
them. **Keep your computer awake, the app running, and the cluster reachable
until all batches are accepted.** After that, the job runs on the cluster without
your computer.

Jobs are listed on the **Jobs** page, with their status and a progress bar; hover
over a segment for its outcome, count and percentage. Hovering over a job's name
for a moment shows its Results Overview; selecting a status there opens the job
with that status selected. Hovering over the workflow's name below it shows the
workflow's overview, as on the Workflows page. A workflow's own **1 · Jobs** tab
shows the same overview of its jobs. On a job's page, the workflow's name is below
the job's name and works the same way, and:
- **Stop** cancels the job's remaining SLURM tasks and keeps finished results.
- **Resume** runs only the unfinished solver-problem pairs of a stopped job.
- **Delete** always asks first, and offers two choices. **Move to recovery
  archive** hides the job from the job lists and keeps its cluster files and
  downloads; a running job is stopped first. **Delete permanently** stops the job
  and deletes its cluster files; if its results were downloaded, you can keep or
  remove the local copy.
- **Recovery archive** on the Jobs page lists the archived jobs. **Open** shows a
  job's page, **Restore** puts it back in the Jobs list, and **Delete
  permanently** deletes it as above. An archived job's page also has **Restore**.
  The archive is kept on this computer.

</blockquote>
</details>

<details>
<summary><strong>📖 Looking at job results</strong></summary>
<blockquote>

A job's page updates while the job runs.

- **Results Overview** shows how many solver-problem pairs ended with each
  status. Statuses come from the solver's output via the postprocessor (e.g. the
  SZS statuses `Theorem`, `Unsatisfiable`, `GaveUp`), from the limiter (e.g.
  `Timeout`, `MemoryOut`), or from Slurmy (e.g. `Error`). Successful statuses
  count as **Success**, the others as **NoSuccess**; unfinished pairs are
  **InProgress**. Select statuses to filter the tables below. **Status Order**
  sets the order in which statuses are listed (drag to reorder).
- **Solver Results Summary** compares the solvers: counts per status, with the
  average CPU/WC times of successful pairs in brackets. **Show 3D plot** shows
  the same counts as bars.
  If solvers use the results of others, e.g. to check their proofs, a table also
  shows how many problems each solver solved, and the statuses that the solvers
  following it gave for those. Select a count to show its problems in the table below.
- **Solver-Problem Pairs** has one row per problem and one column per
  solver, each entry giving the status and CPU/WC time, and a postprocessor's
  short display text if it reports one (e.g. `O(n^2), certified`). Solvers are
  ordered by decreasing Success count, ties by average time, or as chosen under
  **Sort solvers**, which has the same orders as the workflow editor. It can be sorted,
  searched by problem name or path, filtered and paged, and downloaded with
  **Download as CSV**. **Show full paths** shows each problem's full path instead
  of its file name, marked `local:`, `cluster:` or `slurmy:` as in the workflow
  editor. Downloads have full paths instead of `local:` and `slurmy:`. The Summary
  row covers the problems found by the search and the selected statuses. Unfinished
  pairs show as `INP` with their queued, pending or running state.
- **Solver-Problem Pair Output** shows a pair's output streams: the solver's
  stdout and stderr, the postprocessor's output, the limiter's output and
  measurements, and Slurmy's diagnostics.
- **Batches** shows the job's batches and the pairs in each.

Select a problem's name to see its text and the results of all solvers on it.

How the Solver Results Summary and the Solver-Problem Pairs table are sorted is
remembered per workflow: the workflow's next jobs open sorted the same way, and
so do their saved web pages.

</blockquote>
</details>

<details>
<summary><strong>💾 Downloading and publishing results</strong></summary>
<blockquote>

Downloads of a job go to `TOP/TYPE/JOB`. `TOP` is `job-results/` unless you
choose another folder; `TYPE` is `standard`, `debug`, `starexec` or
`web-pages`; and `JOB` is the job's name, e.g. `whole-tptp-gkc`. The latest
download never has a date in its name.

**Download** on a job's page saves `<job-name>_results-summary.csv`, plus
`<job-name>_solver-stdout.tgz`, `<job-name>_solver-stderr.tgz` and
`<job-name>_postprocessing.tgz`. Each archive extracts into a directory of the
same name (e.g. `<job-name>_solver-stdout/`), with one log per solver-problem pair
named `<solver>___<problem-filename>___<pair-id>.log` (or `.stderr.log`). Problem
filenames are preserved exactly. File names do not include the download time.
When a download brings new results, the previous download is kept by renaming
its folder to `JOB_DATE`, where `DATE` is when it was downloaded (its folder's
creation time), e.g. `whole-tptp-gkc_2026-12-19_10-12-47`; the new download
gets the plain `JOB` name. When **Download only new results** finds nothing new,
the previous download is still dated, and there is no `JOB` folder until new
results arrive. When **Download all results** finds nothing new, the latest
download is left as it is. If another job
with the same name already downloads to `JOB`, this job's downloads use
`JOB_<job ID>`.

The results are packaged on the cluster and downloaded once, compressed. Each
download folder holds a small hidden file, `.JOB_downloaded-pairs.json`, listing
the solver-problem pairs it holds; **Download only new results** uses it so that
the cluster packages and sends only the rest. Nothing else is kept on your
computer: older versions of Slurmy kept a copy of every result in a hidden
`.download-cache` folder (and a `.downloads` folder) inside the download folder,
which you can delete.

The arrow menu offers:
- **Download all results**: the same as the **Download** button.
- **Download only new results**: like **Download**, but with only the results
  completed (or changed) since the previous download in this format.
- **Download all results, in StarExec format**: `JobNNNN_info.zip`, which unzips to
  `JobNNNN/JobNNNN_info.csv`, and `JobNNNN_output.zip`, which unzips to
  `JobNNNN_output/` with the solvers' outputs, as StarExec does. `NNNN` is a
  number derived from the job's ID.
- **Download only new results, in StarExec format**: the same, with only the
  results completed (or changed) since the previous StarExec-format download.
- **Download web pages**: standalone copies of the Solver Results Summary and the
  Solver-Problem Pairs table, with the job's data embedded (`index.html` links
  them). They open in any browser without Slurmy and keep sorting, searching,
  filtering, paging and CSV export. The 3D plot and pair outputs are not included.
- **Download details for debugging**: everything, including diagnostics, SLURM
  logs and plans. `CONTENTS.txt` explains the layout. Needs rsync.
- **Choose download folder…**: the job's `TOP` folder. It is remembered for the
  job, and offered for the next jobs of the same workflow. After choosing
  another folder, the next download there is a full one. Hover over
  **Download** to see where it saves.

**Publishing web pages.** The **Download web pages** dialog also takes an
optional **Publish command**, run in the web-pages folder through your login
shell after the pages are saved, e.g. `scp * user@server:public_html/results`.
It gets no keyboard input (so password prompts fail at once), and is stopped
after two minutes; its output is shown. **Repeat export and publish every
(seconds)** (0 for no repeat, otherwise at least 60) keeps the published pages
current: the app saves and publishes the latest results at that
interval, even with the browser closed, until the job finishes (it then
publishes once more), you publish again with 0, you press **Stop publishing**, or
the app stops. Pages published from a running job check about once a minute
whether the data has changed, and reload when it has, keeping the viewer's
sorting, filters and position.
The publish command and the repeat time are both remembered per workflow, also
across app restarts, and are offered again for the workflow's next jobs.

### Downloading from the terminal or Python

`web-app/download.py` uses the same download engine as the job page, and saves
to the same folders with the same file names:

```sh
python3 web-app/download.py "Job name" --mode default
python3 web-app/download.py "Job name" --mode debug
python3 web-app/download.py --latest --mode starexec
python3 web-app/download.py "Job name" --mode starexec --incremental
python3 web-app/download.py --interactive
python3 web-app/download.py "Job name" --directory ~/results
```

Use the job name shown in the app, or the job's ID if the name is ambiguous.
`--latest` selects the most recently dispatched job. `--interactive` lets you
choose the mode and the job from lists.

Without `--incremental`, each download is a complete snapshot. With
`--incremental`, only pairs that completed (or changed) since the last successful
download in that format are included. As with any download that brings new
results, it gets the plain folder name and the previous download is kept as
`JOB_DATE`; with nothing new, the previous download is dated and there is no
`JOB` folder. `--mode debug`
cannot be combined with `--incremental`. Downloads go to `TOP/TYPE/JOB`, as from the job page: `TOP` is
`--directory`, or else the job's download folder chosen in the app, or
`job-results/`. For example, `job-results/starexec/demo-workflow`.
`--output` gives an exact destination folder instead. `--host` and `--ssh-timeout` select the
SSH host and timeout. The command exits with 0 on success, 1 on failure, and 130
when cancelled.

From Python (run from `web-app/`, or add it to `PYTHONPATH`):

```python
from download import download

success = download("Job name", mode="default")
success = download(latest=True, mode="starexec", host="mycluster", incremental=True)
success = download("Job name", mode="debug", directory="/path/to/results")
```

The function prints nothing and returns `True` on success or `False` on failure.
It downloads the results available now; it does not wait for a running job to
finish.

</blockquote>
</details>

<details>
<summary><strong>🖥️ Cluster status and connection</strong></summary>
<blockquote>

The **Cluster Status** page shows the cluster's current use, for the partition
selected at the top (the site file's `partition` by default, or **All partitions**):
- **Allocated Cores by User**, as a pie chart. **Percentages relative to**
  **Allocated cores** or **Total cores** (the latter adds an **Unallocated cores**
  slice, which can include offline nodes).
- **Nodes**, with their allocated, idle and total cores and memory. **Show nodes**
  selects the nodes running your tasks, all nodes, or the nodes running a chosen
  Slurmy job or SLURM task; expand a node to see its tasks.
- **Users with Active Tasks** and **Active SLURM Tasks** (running and pending).
  For Slurmy jobs, a task's row shows its batch and the pair it is running.

**Connection ▾** on this page opens the cluster connection settings:
- **SSH host**: the SSH alias of the cluster; press **Connect** to switch.
  Leave it empty to run jobs on this computer instead (see below).
- **Live scheduler operations**: **SSH commands** (the default), or the **SLURM
  REST API**, with its server URL and API version. With REST, Slurmy obtains a
  short-lived token through SSH and uses HTTP for scheduler queries, submissions
  and cancellations; file transfers and builds still use SSH. The server URL and
  version default to `rest_url` and `rest_api_version` in the site file.
- **Save connection** saves the settings; **Test saved connection** checks them.

</blockquote>
</details>

<details>
<summary><strong>💻 Running on this computer</strong></summary>
<blockquote>

Slurmy can also run jobs on your own computer, without SSH or SLURM. In
**Connection ▾**, clear the SSH host and press **Connect**; the Cluster Status
page becomes **Local Status**. Linux and macOS are supported.

The local settings are the **Physical cores available to Slurmy**, the
**Maximum concurrent batches**, the **Memory budget (MiB)**, and an optional
**Local TPTP directory** (containing version folders such as `TPTP-v10.0.0`).
These budgets are shared by all local Slurmy jobs; other applications can still
use the same hardware.

Local jobs work like cluster jobs: the same pages, outputs and downloads, Stop
and Resume. Builds run locally. Batches run pairs one after another; different
batches can run in parallel. Linux pins solvers to their allocated CPUs; macOS
cannot, so a solver that ignores its thread settings can use more cores. Keep
the computer awake while jobs run; after a crash, an interrupted job can be
resumed. Local jobs are stored under `web-app/.state/local-backend/`.

Solvers must be executables for your computer: a Linux binary does not run on
macOS. On macOS, the included runsolver is replaced by Slurmy's own supervisor,
which enforces the same CPU, wall-clock and memory limits by sampling (not with
Linux's guarantees). A job prepared on one operating system must be prepared
again on another, and switching back to a cluster also needs a new preparation.

</blockquote>
</details>

<details>
<summary><strong>🎨 Themes</strong></summary>
<blockquote>

**Themes** in the sidebar offers preset color themes: hover over one to preview
it, click to keep it. **Custom theme** opens an editor for your own colors, fonts,
background image and effects. Themes are saved in your browser.

</blockquote>
</details>

<details>
<summary><strong>🗂️ Repository map</strong></summary>
<blockquote>

- [`workflows/`](workflows/README.md): your saved workflows, and example
  workflows, solvers and problems. The workflow guide also explains the files of
  a workflow and how to run it from the command line with `make`.
- `job-results/`: downloaded job results (created as needed).
- [`web-app/`](web-app/): the local web app.
- [`implementation/`](implementation/README.md): the job runner, submission
  templates, build tooling, command-line utilities, and notes on how Slurmy
  works internally. Of interest if you want to see how the execution on SLURM
  works, or to work below the web interface.

Slurmy is released under the [MIT License](LICENSE). The bundled third-party
software (runsolver, the example solvers, Font Awesome, three.js) keeps its own
licence. The TU Wien, dataLAB, FORSYTE and APRe logos on the About page belong to
their organizations and are not covered by the MIT License; the TU Wien and
dataLAB logos are used with permission.

</blockquote>
</details>
