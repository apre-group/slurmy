#!/usr/bin/env bash
# Run locally. The three input files have already been compiled into
# submit.sh.files/. Builds run on compute nodes and their outputs are downloaded
# before packaging. Job submission returns without waiting for results.
# Set SLURMY_HOST and SLURMY_PARTITION in your environment (workflow Makefiles take
# them from the Slurmy site file).
set -euo pipefail
HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
ASSETS="$HERE/submit.sh.files"
source "$ASSETS/workflow_name.sh"
source "$ASSETS/submission_settings.sh"
# Use the app's interpreter, or discover Python on standalone CLI installs.
if [[ -z ${SLURMY_PYTHON:-} ]]; then
    SLURMY_PYTHON=$(command -v python3 || command -v python) || {
        echo 'Python 3.9+ is required. Install Python 3 and retry.' >&2; exit 1;
    }
fi
export SLURMY_PYTHON
for tool in ssh tar; do
    command -v "$tool" >/dev/null || { echo "Missing required tool: $tool. Install it and retry." >&2; exit 1; }
done
HOST=${SLURMY_HOST:?Set SLURMY_HOST, or ssh_host in your Slurmy site file (~/.config/slurmy/site.json)}
MAX_OUTSTANDING=${SLURMY_MAX_OUTSTANDING:-$MAX_OUTSTANDING_DEFAULT}
# Local submission also supports macOS's Bash 3.2 (no mapfile). Capture the
# helper first so its failure propagates, and keep the array nonempty for nounset
# compatibility on older Bash even when connection sharing is unavailable.
SSH_REUSE=(-o BatchMode=yes -o ConnectTimeout=10)
SSH_REUSE_TEXT=$("$SLURMY_PYTHON" "$ASSETS/ssh_transport.py")
while IFS= read -r option; do
    [[ -z "$option" ]] || SSH_REUSE+=("$option")
done <<< "$SSH_REUSE_TEXT"
SSH_OPTIONS=(-T "${SSH_REUSE[@]}")
ssh_stage() {
    local script=$1 label=$2 attempt
    for attempt in 1 2 3; do
        if ssh "${SSH_OPTIONS[@]}" -- "$HOST" env -u BASH_ENV -u ENV bash --noprofile --norc -s -- "$JOB_ID" < "$ASSETS/$script"; then return 0; fi
        echo "$label: SSH attempt $attempt/3 failed." >&2
        (( attempt == 3 )) || sleep 2
    done
    return 1
}
: "${SLURMY_PARTITION:?Set SLURMY_PARTITION to the SLURM partition to use}"
[[ "$SLURMY_PARTITION" =~ ^[A-Za-z0-9_.-]+$ ]] || { echo 'Invalid partition' >&2; exit 1; }
[[ -z ${SLURMY_ACCOUNT:-} || ${SLURMY_ACCOUNT} =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]] || { echo 'Invalid SLURM account' >&2; exit 1; }
AUTO_JOB_NAME=0
[[ -n ${SLURMY_JOB_NAME:-} ]] || AUTO_JOB_NAME=1
JOB_NAME_B64=$(printf '%s' "$JOB_DISPLAY_NAME" | base64 | tr -d '\r\n')
if [[ -n ${SLURMY_RESUME_JOB_ID:-} ]]; then
    JOB_ID=$SLURMY_RESUME_JOB_ID
    [[ "$JOB_ID" =~ ^[A-Za-z0-9._-]+$ ]] || { echo 'Invalid SLURMY_RESUME_JOB_ID.' >&2; exit 1; }
    echo "Resuming accepted batches for $JOB_ID; no inputs are rebuilt or uploaded."
    "$SLURMY_PYTHON" "$ASSETS/local_dispatch.py" "$HOST" "$JOB_ID" "$SLURMY_PARTITION" "$MAX_OUTSTANDING" "$JOB_PREFIX" "$JOB_NAME_B64" 0 "${SLURMY_RESERVATION:--}" "$AUTO_JOB_NAME" "${SLURMY_ACCOUNT:--}"
    exit $?
fi

# Catch topology mismatches before building, packaging, or uploading anything.
"$SLURMY_PYTHON" "$ASSETS/check_threads.py" "$ASSETS/manifest.jsonl" --host "$HOST" --partition "$SLURMY_PARTITION"

[[ -z ${SLURMY_RESERVATION:-} || ${SLURMY_RESERVATION} =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]] || { echo 'Invalid reservation' >&2; exit 1; }

# 1. Build each non-empty building.txt recipe remotely and fetch its outputs.
if (( ${BUILD_COUNT_DEFAULT:-1} > 0 )); then
    echo 'Submission phase: Building dependencies on cluster compute nodes'
else
    echo 'Submission phase: Using prebuilt solver and resource limiter binaries'
fi
bash "$ASSETS/builds/run.sh"
if (( ${BUILD_ONLY_DEFAULT:-0} )); then
    echo 'Submission phase: Built and saved; no job was created'
    exit 0
fi

# 2. Package declared resources and problems with their local path layout.
echo 'Submission phase: Packaging inputs'
# The local helper streams tar through gzip and reports bytes as they are packed.
TEMP_DIR=$(mktemp -d "${TMPDIR:-/tmp}/slurmy-submit.XXXXXXXX")
trap 'rm -rf -- "$TEMP_DIR"' EXIT
"$SLURMY_PYTHON" "$ASSETS/package_inputs.py" --label inputs --output "$TEMP_DIR/inputs.tar.gz" --base / --paths "$ASSETS/archive-paths.txt"
"$SLURMY_PYTHON" "$ASSETS/package_inputs.py" --label job-files --output "$TEMP_DIR/job-files.tar.gz" --base "$ASSETS"
JOB_ID="${JOB_PREFIX}_$(date +%s)_$$"


# 3. Transfer archives. Remote shell logic lives in readable helper files.
if (( ${LOCAL_PROBLEM_FILES_DEFAULT:-1} == 0 )); then
    echo 'Submission phase: Uploading local resources and batch definitions; TPTP problems stay on the cluster'
else
    echo 'Submission phase: Uploading local problems, resources, and batch definitions'
fi
if ! ssh_stage remote_prepare.sh 'Preparing upload'; then
    echo 'SSH failed while creating upload staging; no SLURM batch was submitted.' >&2; exit 1
fi
upload_ok=false
for attempt in 1 2 3; do
    if "$SLURMY_PYTHON" "$ASSETS/upload_inputs.py" "$HOST" "slurmy/jobs/.staging-$JOB_ID/incoming" "${SSH_REUSE[@]}" -- "$TEMP_DIR/inputs.tar.gz" "$TEMP_DIR/job-files.tar.gz"; then
        upload_ok=true; break
    fi
    echo "Uploading inputs: SSH attempt $attempt/3 failed." >&2
    (( attempt == 3 )) || { echo "Upload progress: the connection was lost; trying again ($((attempt + 1)) of 3)"; sleep 2; }
done
if [[ "$upload_ok" != true ]]; then
    echo 'Upload failed; the incomplete staging directory was not published or submitted.' >&2; exit 1
fi
# 4. Commit the files, then drive finite submission waves from this computer.
if ! ssh_stage remote_finish_upload.sh 'Committing upload'; then
    echo "Could not confirm uploaded inputs for $JOB_ID. Retry or use Resume after reconnecting." >&2
    exit 1
fi
"$SLURMY_PYTHON" "$ASSETS/local_dispatch.py" "$HOST" "$JOB_ID" "$SLURMY_PARTITION" "$MAX_OUTSTANDING" "$JOB_PREFIX" "$JOB_NAME_B64" 0 "${SLURMY_RESERVATION:--}" "$AUTO_JOB_NAME" "${SLURMY_ACCOUNT:--}"
