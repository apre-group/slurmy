#!/usr/bin/env python3
"""Read-only cluster monitoring shared by the local web interface."""

from __future__ import annotations
from ssh_transport import connection_options
import slurm_api
import szs


import base64
import functools
import csv
import gzip
from dataclasses import dataclass, field
import io
import json
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import subprocess
import time
from typing import Any



VERSION = "0.2.0"
import site_config
DEFAULT_HOST = site_config.ssh_host()
NORMAL_TASK_RESULTS = {"ok", "time-limit", "memory-limit", "counter-satisfiable", "no-success", "resource-limit", "unknown"}
SLURM_ERROR_STATES = {
    "BOOT_FAIL",
    "DEADLINE",
    "FAILED",
    "NODE_FAIL",
    "OUT_OF_MEMORY",
    "REVOKED",
    "TIMEOUT",
}
SLURM_INCOMPLETE_STATES = SLURM_ERROR_STATES | {"CANCELLED", "PREEMPTED"}


def slurm_state_code(state: str) -> str:
    return state.upper().split()[0].rstrip("+") if state else ""

# This script is sent to `ssh HOST bash -s`. It reads only the small monitoring
# files under $HOME/slurmy/jobs and emits NUL-delimited records. Compact overview
# records are cached under $HOME/.cache/slurmy; job files are never modified.
REMOTE_SNAPSHOT_SCRIPT = r"""
set -u

DETAIL=${1:-}
SINCE=${2:-}
BASE="$HOME/slurmy/jobs"

printf 'REMOTE_HOME\0%s\0' "$BASE"
if [[ ! -d "$BASE" ]]; then
    printf 'DETAIL\0\0'
    printf 'SQUEUE\0\0SACCT\0\0'
    exit 0
fi

shopt -s nullglob
# Progress is one small file per call. Forking `cat` for every file makes a
# large job's refresh exceed the web request timeout even while SLURM advances.
emit_file() {
    local line
    while IFS= read -r line || [[ -n "$line" ]]; do
        printf '%s\n' "$line"
    done < "$1"
}
job_dirs=("$BASE"/*)
if [[ -n "$DETAIL" && "$DETAIL" != - ]]; then
    [[ "$DETAIL" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || exit 2
    job_dirs=("$BASE/$DETAIL")
fi
if [[ -z "$DETAIL" ]]; then
    for directory in "${job_dirs[@]}"; do
        [[ -d "$directory" ]] || continue
        candidate=${directory##*/}
        if [[ -z "$DETAIL" || "$candidate" > "$DETAIL" ]]; then
            DETAIL=$candidate
        fi
    done
fi
printf 'DETAIL\0%s\0' "$DETAIL"

# Atomic cache records include their invalidation signature and protocol payload.
# Result/progress publishers rename files atomically, changing directory mtimes.
# An hourly safety refresh also catches external edits made in place.
CACHE="$HOME/.cache/slurmy/history-v2"
mkdir -p -- "$CACHE" 2>/dev/null || true
now=$(date +%s)
oldest=
for directory in "${job_dirs[@]}"; do
    [[ -d "$directory" ]] || continue
    job=${directory##*/}
    # Generated IDs retain their submission epoch across downloads and renames.
    # Directory mtimes change whenever exports or controller files are written.
    if [[ "$job" =~ _([0-9]{9,10})_[0-9]+$ ]]; then
        created=${BASH_REMATCH[1]}
    else
        created=$(stat -c %W "$directory" 2>/dev/null || printf '0')
        if [[ ! "$created" =~ ^[1-9][0-9]*$ ]]; then
            created=$(stat -c %Y "$directory" 2>/dev/null || printf '0')
        fi
    fi
    if [[ "$created" =~ ^[0-9]+$ ]] && { [[ -z "$oldest" ]] || (( created < oldest )); }; then oldest=$created; fi
    emit_job() {
        printf 'JOB\0%s\0%s\0' "$job" "$created"

        metadata_changed=1
        if [[ -n "$SINCE" && -f "$directory/results/index/.ready" ]]; then
            metadata_epoch=$(stat -c %Y "$directory/metadata.json" 2>/dev/null || printf 0)
            (( metadata_epoch >= SINCE )) || metadata_changed=0
        fi
        if [[ -f "$directory/metadata.json" ]] && (( metadata_changed )); then
            printf 'METADATA\0%s\0' "$job"
            cat "$directory/metadata.json"
            printf '\0'
        fi

        # New jobs keep one compact index per sequential batch. Opening every
        # per-call CSV on NFS makes a large job's refresh time out.
        indexed_results=("$directory"/results/index-legacy/batch_*.csv "$directory"/results/index/batch_*.csv)
        if [[ -f "$directory/results/index/.ready" ]]; then
            csv_results=("${indexed_results[@]}")
        else
            csv_results=("$directory"/results/batch_*.csv)
        fi
        # Never glob the huge raw result directory for legacy formats when a
        # compact index exists: even a no-match glob enumerates every archive.
        tsv_results=()
        if [[ ! -f "$directory/results/index/.ready" ]]; then
            tsv_results=("$directory"/results/batch_*.tsv "$directory"/results/chunk_*.tsv)
        fi
        modern_results=0
        if [[ -f "$directory/call.sh" ]] && grep -Fq 'The watcher is authoritative.' "$directory/call.sh"; then modern_results=1; fi
        # Detailed rows are summarized locally, including incremental merges.
        # Only legacy jobs need the extra scan for historical corrections.
        if [[ "$job" != "$DETAIL" ]] || (( ! modern_results )); then
        if (( ${#csv_results[@]} )); then
            printf 'SUMMARY\0%s\0' "$job"
            # One CSV pass, including quoted commas/newlines and raw custom statuses.
            summary_payload=$(awk -F, '
__SZS_AWK__
                function value(field) {
                    gsub(/\034/, ",", field)
                    if (field ~ /^".*"$/) {
                        sub(/^"/, "", field); sub(/"$/, "", field)
                        gsub(/""/, "\"", field)
                    }
                    return field
                }
                BEGIN {
                    for (n=1; n<32; n++) json_control[sprintf("%c", n)]=sprintf("\\u%04x", n)
                }
                function json_quote(text, output, i, char) {
                    output="\""
                    for (i=1; i<=length(text); i++) {
                        char=substr(text, i, 1)
                        if (char=="\\" || char=="\"") output=output "\\" char
                        else if (char in json_control) output=output json_control[char]
                        else output=output char
                    }
                    return output "\""
                }
                {
                    # Doubled quotes contribute an even count. Assemble multiline
                    # quoted fields before splitting, without rereading any file.
                    record=record (record=="" ? "" : "\n") $0
                    physical=$0
                    quoted=(quoted + gsub(/"/, "", physical)) % 2
                    if (quoted) next
                    sub(/\r$/, "", record)
                    $0=protect_csv(record)
                    record=""
                }
                NF >= 3 && value($1) ~ /^[0-9]+$/ {
                    id = value($1)
                    complete[id] = value($2)
                    result_status[id] = value($3)
                    if (result_status[id] == "solver-error" && value($4) == "143" && value($16) == "")
                        suspect_archive[id] = value($15)
                    custom_status[id] = NF >= 21 ? value($21) : ""
                    szs[id] = szs_canonical(value($16))
                    result_status[id] = szs_normalize(result_status[id], szs[id], custom_status[id])
                    wall[id] = value($5)
                }
                END {
                    for (id in result_status) {
                        if (complete[id] == "true") {
                            completed++
                            count[result_status[id]]++
                            if (custom_status[id]!="") {
                                custom_key=json_quote(result_status[id]) "," json_quote(custom_status[id])
                                custom_outcomes[custom_key]++
                            } else outcomes[result_status[id] "\t" szs[id]]++
                            if (wall[id] ~ /^[0-9]+([.][0-9]+)?$/) {
                                wall_sum += wall[id]
                                if (wall[id] > wall_max) wall_max = wall[id]
                            }
                        } else {
                            unresolved[result_status[id]]++
                        }
                    }
                    printf "completed\t%d\nwall_sum\t%.9f\nwall_max\t%.9f\n", completed, wall_sum, wall_max
                    for (outcome in outcomes) printf "outcome\t%s\t%d\n", outcome, outcomes[outcome]
                    for (outcome in custom_outcomes) printf "postprocess_outcome\t[%s,%d]\n", outcome, custom_outcomes[outcome]
                    for (status in count) printf "status\t%s\t%d\n", status, count[status]
                    for (status in unresolved) printf "unresolved\t%s\t%d\n", status, unresolved[status]
                    for (id in suspect_archive) printf "candidate\t%s\t%s\n", id, suspect_archive[id]
                }
            ' "${csv_results[@]}")
            printf '%s\n' "$summary_payload"
            printf '\0'
        elif (( ${#tsv_results[@]} )); then
            printf 'SUMMARY\0%s\0' "$job"
            awk -F '\t' '
                NF >= 3 && $1 ~ /^[0-9]+$/ {
                    complete[$1] = $2
                    result_status[$1] = $3
                    szs[$1] = $16
                    wall[$1] = $5
                }
                END {
                    for (id in result_status) {
                        if (complete[id] == "true") {
                            completed++
                            count[result_status[id]]++
                            outcomes[result_status[id] "\t" szs[id]]++
                            if (wall[id] ~ /^[0-9]+([.][0-9]+)?$/) {
                                wall_sum += wall[id]
                                if (wall[id] > wall_max) wall_max = wall[id]
                            }
                        } else {
                            unresolved[result_status[id]]++
                        }
                    }
                    printf "completed\t%d\nwall_sum\t%.9f\nwall_max\t%.9f\n", completed, wall_sum, wall_max
                    for (outcome in outcomes) printf "outcome\t%s\t%d\n", outcome, outcomes[outcome]
                    for (status in count) printf "status\t%s\t%d\n", status, count[status]
                    for (status in unresolved) printf "unresolved\t%s\t%d\n", status, unresolved[status]
                }
            ' "${tsv_results[@]}"
            printf '\0'
        else
            legacy_results=()
            if [[ ! -f "$directory/results/index/.ready" ]]; then
                legacy_results=("$directory"/results/chunk_*.jsonl)
            fi
            if (( ${#legacy_results[@]} )); then
                printf 'LEGACY_RESULTS\0%s\0' "$job"
                cat "${legacy_results[@]}"
                printf '\0'
            fi
        fi

        fi

        if [[ "$job" == "$DETAIL" && ! -f "$directory/results/index/.ready" ]]; then
            for progress_file in "$directory"/progress/task_*.csv; do
                printf 'CALL_PROGRESS\0%s\0' "$job"
                emit_file "$progress_file"
                printf '\0'
            done
        fi
        if [[ "$job" == "$DETAIL" ]]; then
            csv_progress=(); tsv_progress=()
            if [[ -f "$directory/results/index/.ready" ]]; then
                # The small batch-plan directory supplies the exact progress filenames.
                for plan in "$directory"/batches/batch_*.sh; do
                    progress_name=${plan##*/}
                    progress_file="$directory/progress/${progress_name%.sh}.csv"
                    [[ ! -f "$progress_file" ]] || csv_progress+=("$progress_file")
                done
            else
                csv_progress=("$directory"/progress/batch_*.csv)
                tsv_progress=("$directory"/progress/batch_*.tsv "$directory"/progress/chunk_*.tsv)
            fi
            if (( ${#csv_progress[@]} )); then
                printf 'PROGRESS_CSV\0%s\0' "$job"
                # One buffered reader replaces Bash's per-file, per-line reads.
                awk 'FNR == 1 {name=FILENAME; sub(/^.*\//, "", name); printf "\"%s\",", name} {print}' "${csv_progress[@]}"
                printf '\0'
            elif (( ${#tsv_progress[@]} )); then
                printf 'PROGRESS_TSV\0%s\0' "$job"
                for progress_file in "${tsv_progress[@]}"; do
                    printf '%s\t' "${progress_file##*/}"
                    emit_file "$progress_file"
                done
                printf '\0'
            fi
        fi

        if [[ -f "$directory/submission.csv" ]]; then
            printf 'SUBMISSION_CSV\0%s\0' "$job"
            cat "$directory/submission.csv"
            printf '\0'
        elif [[ -f "$directory/submission.tsv" ]]; then
            printf 'SUBMISSION_TSV\0%s\0' "$job"
            cat "$directory/submission.tsv"
            printf '\0'
        fi
        if [[ -f "$directory/submission.state" ]]; then
            printf 'SUBMISSION_STATE\0%s\0' "$job"
            cat "$directory/submission.state"
            printf '\0'
        fi

        # Older runsolver result rows may say solver-error/143 and MEMOUT=false even
        # though their archived watcher explicitly records a memory-limit kill.
        # Inspect only those exceptional rows; never infer a limit from exit 143.
        if (( ${#csv_results[@]} && ! modern_results )); then
            while IFS=$'\t' read -r kind task_id archive; do
                [[ "$kind" == candidate ]] || continue
                [[ "$task_id" =~ ^[0-9]+$ && "$archive" =~ ^[A-Za-z0-9._-]+[.]tar[.]gz$ ]] || continue
                archive_path="$directory/results/$archive"
                [[ -f "$archive_path" ]] || continue
                if tar -xOzf "$archive_path" --wildcards '*watcher.log' 2>/dev/null | grep -Fq 'Maximum memory exceeded:'; then
                    printf 'RESULT_OVERRIDE\0%s\0%s\0memory-limit\0' "$job" "$task_id"
                fi
            done <<< "$summary_payload"
        fi


        if [[ "$job" == "$DETAIL" ]]; then
            detail_csv_results=("${csv_results[@]}")
            if [[ -n "$SINCE" && -f "$directory/results/index/.ready" ]]; then
                mapfile -d '' -t detail_csv_results < <(
                    find "$directory/results/index" -maxdepth 1 -type f -name 'batch_*.csv' \
                        -newermt "@$SINCE" -print0
                )
            fi
            if (( ${#csv_results[@]} )); then
                printf 'RESULTS_CSV\0%s\0' "$job"
                if (( ${#detail_csv_results[@]} )); then cat "${detail_csv_results[@]}"; fi
                printf '\0'
            elif (( ${#tsv_results[@]} )); then
                printf 'RESULTS_TSV\0%s\0' "$job"
                cat "${tsv_results[@]}"
                printf '\0'
            fi
            legacy_results=()
            if [[ ! -f "$directory/results/index/.ready" ]]; then
                legacy_results=("$directory"/results/chunk_*.jsonl)
            fi
            if (( ${#legacy_results[@]} )); then
                printf 'RESULTS_JSONL\0%s\0' "$job"
                cat "${legacy_results[@]}"
                printf '\0'
            fi
            if [[ -f "$directory/manifest.jsonl" && ( -z "$SINCE" || ! -f "$directory/results/index/.ready" ) ]]; then
                printf 'MANIFEST\0%s\0' "$job"
                cat "$directory/manifest.jsonl"
                printf '\0'
            fi

            # Modern metadata already lists every task's batch. Legacy jobs need
            # their batch scripts scanned to reconstruct that mapping.
            if [[ -z "$SINCE" || ! -f "$directory/results/index/.ready" ]]; then
             if [[ ! -f "$directory/metadata.json" ]] || ! grep -q '"planned_batch_tasks"' "$directory/metadata.json"; then
              batch_files=("$directory"/batches/batch_*.sh "$directory"/chunks/chunk_*.sh)
              for batch_file in "${batch_files[@]}"; do
                (
                    set +u
                    source "$batch_file"
                    if [[ "$batch_file" =~ (batch|chunk)_([0-9]+)[.]sh$ ]] && declare -p TASK_IDS >/dev/null 2>&1; then
                        batch_id=$((10#${BASH_REMATCH[2]}))
                        for task_id in "${TASK_IDS[@]}"; do
                            printf 'BATCH_TASK\0%s\0%s\0%s\0' "$job" "$batch_id" "$task_id"
                        done
                    fi
                    declare -p TASK_IDS TASK_KEYS TASK_PROBLEM_RELS TASK_COMMANDS TASK_SOLVER_ROOT_RELS >/dev/null 2>&1 || exit 0
                    for index in "${!TASK_IDS[@]}"; do
                        solver=
                        if declare -p TASK_SYSTEMS >/dev/null 2>&1; then
                            solver=${TASK_SYSTEMS[$index]}
                        fi
                        printf 'TASKDEF\0%s\0%s\0%s\0%s\0%s\0%s\0%s\0' \
                            "$job" "${TASK_IDS[$index]}" "${TASK_KEYS[$index]}" \
                            "$solver" "${TASK_PROBLEM_RELS[$index]}" "${TASK_COMMANDS[$index]}" \
                            "${TASK_SOLVER_ROOT_RELS[$index]}"
                    done
                )
              done
             fi
            fi

            if (( ! modern_results )); then
            log_count=0
            log_files=("$directory"/logs/*.out)
            for log_file in "${log_files[@]}"; do
                (( log_count >= 100 )) && break
                if [[ -n "$SINCE" ]]; then
                    log_epoch=$(stat -c %Y "$log_file" 2>/dev/null || printf 0)
                    (( log_epoch >= SINCE )) || continue
                fi
                printf 'LOG\0%s\0%s\0' "$job" "${log_file##*/}"
                tail -n 160 "$log_file" 2>/dev/null || true
                printf '\0'
                log_count=$((log_count + 1))
            done
            fi
        fi
    }
    if [[ "$job" != "$DETAIL" ]]; then
        now=$(date +%s)
        signature=$(stat -c '%n:%y:%z:%s' -- "$directory" "$directory/results" \
            "$directory/results/index" "$directory/results/index-legacy" \
            "$directory/metadata.json" "$directory/submission.csv" "$directory/submission.tsv" \
            "$directory/submission.state" 2>/dev/null | cksum)
        record="$CACHE/$job"
        header=
        if [[ -f "$record" ]]; then IFS= read -r header < "$record" || true; fi
        cached_time=${header%% *}
        if [[ "$cached_time" =~ ^[0-9]+$ && "$header" == "$cached_time $signature" ]] && (( now-cached_time < 3600 && now >= cached_time )); then
            tail -n +2 -- "$record"
        else
            temporary=$(mktemp "$CACHE/.overview.XXXXXXXX" 2>/dev/null) || temporary=
            if [[ -n "$temporary" ]]; then
                printf '%s %s\n' "$now" "$signature" > "$temporary"
                emit_job >> "$temporary"
                tail -n +2 -- "$temporary"
                # A publication during this read changes the next signature.
                mv -f -- "$temporary" "$record" 2>/dev/null || rm -f -- "$temporary"
            else
                emit_job
            fi
        fi
    else
        emit_job
    fi
    # Probe the kernel lock on every poll, outside the overview cache. A stale
    # "submitting" file cannot prove a controller still exists after SSH loss.
    controller=unknown
    if [[ -f "$directory/.submit-controller.lock" ]]; then
        if flock -s -n -E 75 "$directory/.submit-controller.lock" true; then
            controller=inactive
        else
            lock_status=$?
            controller=unknown
            if (( lock_status == 75 )); then controller=active; fi
        fi
    fi
    printf 'CONTROLLER_STATE\0%s\0%s\0' "$job" "$controller"
    # Startup failures need a useful explanation, not just "Incomplete".
    submission_kind=
    if [[ "$controller" != active && -f "$directory/submission.state" ]]; then read -r submission_kind _ < "$directory/submission.state" || true; fi
    if [[ "$submission_kind" == failed || ( "$submission_kind" == submitting && "$controller" == inactive ) ]]; then
        if [[ -f "$directory/submission-controller.log" && ! -L "$directory/submission-controller.log" ]]; then
            printf 'CONTROLLER_LOG\0%s\0' "$job"
            tail -c 8192 -- "$directory/submission-controller.log"
            printf '\0'
        fi
    fi
done

if queue_snapshot=$(squeue -r -h -u "${USER:-$(id -un)}" -o '%i|%F|%K|%T|%M|%L|%j|%Z|%R|%V|%S' 2>/dev/null); then
    printf 'QUEUE_AVAILABLE\0true\0SQUEUE\0'
    printf '%s\n' "$queue_snapshot" | awk -F '|' -v prefix="$BASE/" 'index($8, prefix) == 1'
else
    printf 'QUEUE_AVAILABLE\0false\0SQUEUE\0'
fi
printf '\0'

if [[ -n "$oldest" ]]; then
    start=$(date -d "@$((oldest - 86400))" +%F 2>/dev/null || printf '1970-01-01')
else
    start=$(date +%F)
fi
accounting_options=()
accounting_files=(); accounting_complete=1
for accounting_directory in "${job_dirs[@]}"; do
    [[ -d "$accounting_directory" ]] || continue
    if [[ -f "$accounting_directory/submission.csv" ]]; then
        accounting_files+=("$accounting_directory/submission.csv")
    elif [[ -f "$accounting_directory/submission.tsv" ]]; then
        accounting_files+=("$accounting_directory/submission.tsv")
    else
        accounting_complete=0
    fi
done
if (( accounting_complete && ${#accounting_files[@]} )); then
    accounting_ids=$(awk -F '[,\t]' '{id=$1; gsub(/"/, "", id); if (id ~ /^[0-9]+$/ && !seen[id]++) ids=ids (ids ? "," : "") id} END {print ids}' "${accounting_files[@]}")
    if [[ -n "$accounting_ids" && ${#accounting_ids} -lt 110000 ]]; then accounting_options+=(--jobs="$accounting_ids"); fi
fi
printf 'SACCT\0'
sacct "${accounting_options[@]}" -X -S "$start" -n -P \
    -o JobIDRaw,JobID,JobName,State,Elapsed,Start,End,Submit,WorkDir,NodeList \
    2>/dev/null | awk -F '|' -v prefix="$BASE/" 'index($9, prefix) == 1'
printf '\0'
"""

REMOTE_SNAPSHOT_SCRIPT = REMOTE_SNAPSHOT_SCRIPT.replace('__SZS_AWK__', szs.awk_library())

# Recovery heartbeat: running jobs need a scheduler check, not result scans.
REMOTE_ACTIVITY_SCRIPT = r'''
set -u
BASE="$HOME/slurmy/jobs"
queue_available=false
if queue=$(squeue -h -r -u "${USER:-$(id -un)}" -o '%Z' 2>/dev/null); then queue_available=true; else queue=; fi
printf '{"queue_available":%s,"jobs":[' "$queue_available"
separator=
for job in "$@"; do
    [[ "$job" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || exit 2
    directory="$BASE/$job"
    active=false; controller=unknown; stopped=false; exists=null
    if [[ "$queue_available" == true ]]; then
        if grep -Fxq -- "$directory" <<< "$queue"; then
            # No job files are touched while SLURM confirms active work.
            active=true; exists=true
        elif [[ -d "$directory" && ! -L "$directory" ]]; then
            exists=true
            if [[ -e "$directory/.stopped" ]]; then
                stopped=true
            elif [[ -f "$directory/.submit-controller.lock" ]]; then
                if flock -s -n -E 75 "$directory/.submit-controller.lock" true; then
                    controller=inactive
                else
                    lock_status=$?
                    if (( lock_status == 75 )); then controller=active; fi
                fi
            fi
        else
            exists=false
        fi
    fi
    printf '%s{"job_id":"%s","active":%s,"controller_state":"%s","stopped":%s,"exists":%s}' \
        "$separator" "$job" "$active" "$controller" "$stopped" "$exists"
    separator=,
done
printf ']}\n'
'''

# Task output is extracted only when the user asks for it. To keep a mistaken huge
# output from flooding SSH or the terminal, each displayed member is capped at
# 1 MiB, preserving both its beginning and end.
REMOTE_TASK_OUTPUT_SCRIPT = r"""
set -u

JOB=$1
ARCHIVE=$2
TASK_ID=$3
TASK_KEY=$4
LIMIT=1048576

if ! command -v tar >/dev/null || ! command -v base64 >/dev/null; then
    printf 'ERROR\0The cluster needs tar and base64 to display task output.\0'
    exit 0
fi

if [[ ! "$JOB" =~ ^[A-Za-z0-9._-]+$ ]] \
    || [[ ! "$ARCHIVE" =~ ^[A-Za-z0-9._-]+[.]tar[.]gz$ ]] \
    || [[ ! "$TASK_ID" =~ ^[0-9]+$ ]] \
    || [[ ! "$TASK_KEY" =~ ^[A-Fa-f0-9]+$ ]]; then
    printf 'ERROR\0Invalid task-output request.\0'
    exit 0
fi

archive_path="$HOME/slurmy/jobs/$JOB/results/$ARCHIVE"
if [[ ! -f "$archive_path" ]]; then
    printf 'ERROR\0Result archive not found: %s\0' "$ARCHIVE"
    exit 0
fi

stem=$(printf 'task_%09d_%s' "$TASK_ID" "$TASK_KEY")
emit_member() {
    local kind=$1 suffix=$2 member="$stem.$2" size truncated half
    if ! tar -tzf "$archive_path" "$member" >/dev/null 2>&1; then
        member="./$member"
        if ! tar -tzf "$archive_path" "$member" >/dev/null 2>&1; then
            printf 'TASK_OUTPUT\0%s\0-1\0false\0\0' "$kind"
            return
        fi
    fi
    size=$(tar -tvzf "$archive_path" "$member" 2>/dev/null | awk 'NR == 1 {print $3}')
    [[ "$size" =~ ^[0-9]+$ ]] || size=0
    truncated=false
    printf 'TASK_OUTPUT\0%s\0%s\0' "$kind" "$size"
    if (( size > LIMIT )); then
        truncated=true
    fi
    printf '%s\0' "$truncated"
    if [[ "$truncated" == true ]]; then
        half=$((LIMIT / 2))
        {
            tar -xOzf "$archive_path" "$member" 2>/dev/null | head -c "$half" || true
            printf '\n\n--- middle omitted by Slurmy monitor ---\n\n'
            tar -xOzf "$archive_path" "$member" 2>/dev/null | tail -c "$half" || true
        } | base64 -w0
    else
        tar -xOzf "$archive_path" "$member" 2>/dev/null | base64 -w0
    fi
    printf '\0'
}

emit_member postprocessor postprocessor.log
emit_member postprocessor_stderr postprocessor-stderr.log
emit_member solver solver.log
emit_member solver_combined solver-combined.log
emit_member solver_stderr solver-stderr.log
emit_member limiter_stdout limiter-stdout.log
emit_member controller controller.log
emit_member watcher watcher.log
emit_member variables var
"""


@dataclass
class ResultRecord:
    task_id: int
    complete: bool
    status: str
    return_code: str = ""
    wall_seconds: float | None = None
    cpu_seconds: float | None = None
    max_memory_kib: float | None = None
    task_key: str = ""
    archive: str = ""
    szs_status: str = ""
    szs_output: str = ""
    problem: str = ""
    command: str = ""
    postprocess_data: dict = field(default_factory=dict)
    postprocess_return_code: str = ""
    postprocess_error: str = ""
    postprocess_status: str = ""
    node: str = ""
    slurm_id: str = ""


def used_solvers(row):
    return tuple(dict.fromkeys(str(item.get('solver', '')) for item in row.get('inputs') or [] if isinstance(item, dict)))


@dataclass
class TaskDefinition:
    task_id: int
    task_key: str = ""
    solver: str = ""
    problem: str = ""
    command: str = ""
    limiter_command: str = ""
    solver_root: str = ""
    remote_problem: bool = False  # PROBLEM is a path on the cluster, used in place; otherwise on this computer.
    uses: tuple = ()  # The solvers whose results this one uses.


@dataclass
class BatchProgress:
    batch_id: int
    state: str
    task_id: int | None
    started_epoch: float | None
    updated_epoch: float | None
    finished_count: int = 0


@dataclass
class SlurmRecord:
    display_id: str
    array_job_id: str
    array_task_id: str
    state: str
    elapsed: str
    time_left: str
    job_name: str
    workdir: str
    location: str
    source: str
    start: str = ""
    end: str = ""
    submitted: str = ""
    raw_id: str = ""


@dataclass
class OutputStream:
    name: str
    content: str
    size: int
    truncated: bool
    exists: bool


@dataclass
class TaskOutput:
    job_id: str
    task_id: int
    archive: str
    streams: dict[str, OutputStream]


@dataclass
class JobSnapshot:
    job_id: str
    remote_dir: str
    created_epoch: float
    metadata: dict[str, Any] = field(default_factory=dict)
    completed: int = 0
    wall_sum: float = 0.0
    wall_max: float = 0.0
    status_counts: dict[str, int] = field(default_factory=dict)
    outcome_counts: dict[tuple[str, str], int] = field(default_factory=dict)
    unresolved_counts: dict[str, int] = field(default_factory=dict)
    results: dict[int, ResultRecord] = field(default_factory=dict)
    tasks: dict[int, TaskDefinition] = field(default_factory=dict)
    progress: dict[int, BatchProgress] = field(default_factory=dict)
    call_progress: dict[int, BatchProgress] = field(default_factory=dict)
    task_batches: dict[int, int] = field(default_factory=dict)
    submission_offsets: dict[str, int] = field(default_factory=dict)
    submitted_batches: set[int] = field(default_factory=set)
    submission_state: str = ""
    changed_since: bool = False  # For a prepared job: the workflow was changed after it was prepared.
    controller_state: str = ""
    controller_log: str = ""
    queue_available: bool = False
    submission_count: int = 0
    slurm: list[SlurmRecord] = field(default_factory=list)
    logs: dict[str, str] = field(default_factory=dict)

    @property
    def task_count(self) -> int:
        return int(self.metadata.get("task_count", 0) or 0)

    @property
    def batch_count(self) -> int:
        # The fallback keeps jobs generated before the batch terminology change visible.
        return int(self.metadata.get("batch_count", self.metadata.get("chunk_count", 0)) or 0)

    @property
    def batch_size(self) -> int:
        return int(self.metadata.get("batch_size", self.metadata.get("chunk_size", 1)) or 1)

    @property
    def job_name(self) -> str:
        name = self.metadata.get("job_name")
        if name:
            return str(name)
        for record in self.slurm:
            if record.job_name:
                return record.job_name
        return "Slurmy"

    @property
    def issue_count(self) -> int:
        task_issues = sum(
            count
            for status, count in self.status_counts.items()
            if status.lower() not in NORMAL_TASK_RESULTS
        ) + sum(
            count
            for status, count in self.unresolved_counts.items()
            if status.lower() not in NORMAL_TASK_RESULTS
        )
        unresolved_slurm_failure = (
            self.completed < self.task_count
            and not self.active_records
            and any(
                slurm_state_code(record.state) in SLURM_ERROR_STATES
                for record in self.slurm
            )
        )
        setup_incomplete = not self.metadata and not self.submission_offsets and not self.slurm
        submission_incomplete = self.completed < self.task_count and (self.submission_state == 'failed' or
                                 (self.submission_state == 'submitting' and self.controller_state == 'inactive') or
                                 (self.submission_state not in {'submitting', 'stopped'} and
                                  bool(self.submitted_batches) and
                                  self.batch_count > len(self.submitted_batches) and
                                  not self.active_records))
        return task_issues + int(unresolved_slurm_failure) + int(setup_incomplete) + int(submission_incomplete)

    @property
    def controller_error(self) -> str:
        lines=[line.strip() for line in self.controller_log.splitlines() if line.strip()]
        return lines[-1][:300] if lines else ''

    @property
    def attention(self) -> str:
        if self.submission_state == 'prepared':
            return 'The workflow has been changed since this job was prepared. Start runs the job as it was prepared.' if self.changed_since else ''
        if self.metadata.get('backend')=='local':
            return '' if self.completed>=self.task_count or self.submission_state=='stopped' or self.controller_state=='active' else 'Local job is not running. Resume to retry unfinished solver-problem pairs; completed results are kept. '+self.controller_error
        if self.completed >= self.task_count or self.submission_state == 'stopped':
            return ''
        if self.submission_state == 'failed' or (self.submission_state == 'submitting' and self.controller_state == 'inactive'):
            pending = max(0, self.batch_count - len(self.submitted_batches))
            suffix = f' {pending} batches have not been submitted.' if pending else ''
            if self.controller_error:
                suffix += ' Last controller output: ' + self.controller_error
            if self.active_records:
                return 'Submission controller stopped; accepted SLURM tasks are still active.' + suffix
            return 'Job is not running: its submission controller stopped and no SLURM tasks are active.' + suffix + ' Resume to retry unfinished solver-problem pairs; completed results are kept.'
        if not self.active_records and self.state == 'INCOMPLETE':
            return 'Job is not running: SLURM tasks ended with unfinished solver-problem pairs. Resume to retry them; completed results are kept.'
        return ''

    @property
    def can_resume(self) -> bool:
        return bool(self.task_count > self.completed and not self.active_records and
                    self.controller_state != 'active' and
                    self.state in {'STOPPED', 'INCOMPLETE'})

    @property
    def percent(self) -> float:
        return 100.0 * self.effective_completed / self.task_count if self.task_count else 0.0

    @property
    def active_batch_ids(self) -> set[int]:
        batches: set[int] = set()
        for record in self.active_records:
            if record.state.upper() not in {"RUNNING", "COMPLETING"}:
                continue
            if record.array_task_id.isdigit():
                batches.add(
                    self.submission_offsets.get(record.array_job_id, 0)
                    + int(record.array_task_id)
                )
        return batches

    @property
    def effective_completed(self) -> int:
        live = sum(
            progress.finished_count
            for batch_id, progress in self.progress.items()
            if batch_id in self.active_batch_ids
        )
        return min(self.task_count, self.completed + live)

    @property
    def active_records(self) -> list[SlurmRecord]:
        return [record for record in self.slurm if record.source == "queue"]

    @property
    def state(self) -> str:
        if self.submission_state == 'prepared':return 'PREPARED'
        if self.metadata.get('backend')=='local' and self.controller_state=='active' and self.metadata.get('local_state')=='building':return 'BUILDING'
        if not self.metadata and not self.submission_offsets and not self.slurm:
            return "SETUP INCOMPLETE"
        active_states = {record.state.upper() for record in self.active_records}
        if "RUNNING" in active_states or "COMPLETING" in active_states:
            return "RUNNING"
        if active_states:
            return "PENDING"
        if self.task_count and self.completed >= self.task_count:
            return "DONE" if not self.issue_count else "DONE · ERRORS"
        if self.controller_state == 'active':
            return 'SUBMITTING'
        if self.submission_state == 'stopped':
            return 'STOPPED'
        if self.submission_state == 'submitting' and self.controller_state != 'inactive':
            return 'SUBMITTING'
        if self.submission_state == 'failed' or self.controller_state == 'inactive':
            return 'INCOMPLETE'
        historical_states = {slurm_state_code(record.state) for record in self.slurm}
        if historical_states & SLURM_INCOMPLETE_STATES:
            return "INCOMPLETE"
        if self.completed:
            return "INCOMPLETE"
        return "SUBMITTED" if self.submission_offsets or self.slurm else "UNKNOWN"


@dataclass
class ClusterSnapshot:
    host: str
    remote_home: str
    detail_job: str
    fetched_epoch: float
    jobs: list[JobSnapshot]

    def find_job(self, job_id: str | None) -> JobSnapshot | None:
        return next((job for job in self.jobs if job.job_id == job_id), None)


PROTOCOL_ARITY = {
    "CALL_PROGRESS": 2,
    "BATCH_TASK": 3,
    "REMOTE_HOME": 1,
    "DETAIL": 1,
    "JOB": 2,
    "METADATA": 2,
    "SUMMARY": 2,
    "LEGACY_RESULTS": 2,
    "PROGRESS_CSV": 2,
    "PROGRESS_TSV": 2,
    "SUBMISSION_CSV": 2,
    "SUBMISSION_STATE": 2,
    "CONTROLLER_STATE": 2,
    "CONTROLLER_LOG": 2,
    "QUEUE_AVAILABLE": 1,
    "RESULT_OVERRIDE": 3,
    "SUBMISSION_TSV": 2,
    "RESULTS_CSV": 2,
    "RESULTS_TSV": 2,
    "RESULTS_JSONL": 2,
    "MANIFEST": 2,
    "TASKDEF": 7,
    "LOG": 3,
    "SQUEUE": 1,
    "SACCT": 1,
}


def decode_protocol(data: bytes) -> list[tuple[str, list[str]]]:
    parts = data.split(b"\0")
    records: list[tuple[str, list[str]]] = []
    index = 0
    while index < len(parts) and parts[index]:
        kind = parts[index].decode("utf-8", "replace")
        index += 1
        if kind not in PROTOCOL_ARITY:
            raise RuntimeError(f"unknown response record from cluster: {kind!r}")
        arity = PROTOCOL_ARITY[kind]
        if index + arity > len(parts):
            raise RuntimeError(f"truncated {kind} record from cluster")
        fields = [part.decode("utf-8", "replace") for part in parts[index : index + arity]]
        index += arity
        records.append((kind, fields))
    return records


def as_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def inferred_solver_name(command: str) -> str:
    """Give older solver-problem pairs without a recorded solver a readable fallback name."""
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    for word in words:
        if word in {'env', 'exec'} or (word.find('=') > 0 and '/' not in word.split('=', 1)[0]):
            continue
        return PurePosixPath(word).name or 'Unknown solver'
    return 'Unknown solver'


@functools.lru_cache(maxsize=4096)
def canonical_szs(value):
    # Statuses repeat across hundreds of thousands of results: look each one up once.
    return szs.canonical(value) if szs.mnemonic(value) else ''


def parse_postprocess_data(value):
    if isinstance(value, dict):
        return value
    try:
        data = json.loads(value)
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def result_status(result):
    value = result.postprocess_status or result.postprocess_data.get('status')
    return value if isinstance(value, str) and value else canonical_szs(result.szs_status)


def parse_result_rows(rows: Any) -> dict[int, ResultRecord]:
    results: dict[int, ResultRecord] = {}
    for fields in rows:
        if len(fields) < 15 or not fields[0].isdigit():
            continue
        task_id = int(fields[0])
        results[task_id] = ResultRecord(
            task_id=task_id,
            complete=fields[1].lower() == "true",
            status=fields[2],
            return_code=fields[3],
            wall_seconds=as_float(fields[4]),
            cpu_seconds=as_float(fields[5]),
            max_memory_kib=as_float(fields[10]),
            task_key=fields[13],
            archive=fields[14],
            szs_status=canonical_szs(fields[15]) if len(fields) > 15 else '',
            szs_output=szs.data_form(fields[16]) if len(fields) > 16 else '',
            postprocess_data=parse_postprocess_data(fields[17]) if len(fields) > 17 else {},
            postprocess_return_code=fields[18] if len(fields) > 18 else '',
            postprocess_error=fields[19] if len(fields) > 19 else '',
            postprocess_status=fields[20] if len(fields) > 20 else '',
            node=fields[21] if len(fields) > 21 else '',
            slurm_id=fields[22] if len(fields) > 22 else '',
        )
    return results


def parse_csv_results(payload: str) -> dict[int, ResultRecord]:
    return parse_result_rows(csv.reader(io.StringIO(payload)))


def parse_tsv_results(payload: str) -> dict[int, ResultRecord]:
    return parse_result_rows(line.split("\t") for line in payload.splitlines())


def parse_jsonl_results(payload: str) -> dict[int, ResultRecord]:
    results: dict[int, ResultRecord] = {}
    for line in payload.splitlines():
        try:
            item = json.loads(line)
            task_id = int(item["task_id"])
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            continue
        results[task_id] = ResultRecord(
            task_id=task_id,
            complete=bool(item.get("complete")),
            status=str(item.get("status", "unknown")),
            return_code=str(item.get("return_code", "")),
            wall_seconds=as_float(item.get("wall_seconds")),
            cpu_seconds=as_float(item.get("cpu_seconds")),
            max_memory_kib=as_float(item.get("max_memory_kib")),
            task_key=str(item.get("task_key", "")),
            archive=str(item.get("archive", "")),
            problem=str(item.get("problem", "")),
            command=str(item.get("command", "")),
            szs_status=canonical_szs(item.get("szs_status", "")),
            szs_output=szs.data_form(item.get("szs_output", "")),
            postprocess_data=parse_postprocess_data(item.get("postprocess_data", {})),
            postprocess_return_code=str(item.get("postprocess_return_code", "")),
            postprocess_error=str(item.get("postprocess_error", "")),
            postprocess_status=str(item.get("postprocess_status", "")),
            node=str(item.get("node", "")),
            slurm_id=str(item.get("slurm_id", "")),
        )
    return results


def normalize_szs_result(result: ResultRecord) -> None:
    result.szs_status = canonical_szs(result.szs_status)
    result.szs_output = szs.data_form(result.szs_output)
    result.status = szs.normalize_execution(result.status, result.szs_status, result_status(result))


def summarize_results(job: JobSnapshot, results: dict[int, ResultRecord]) -> None:
    completed = [result for result in results.values() if result.complete]
    job.completed = len(completed)
    job.wall_sum = sum(result.wall_seconds or 0.0 for result in completed)
    job.wall_max = max((result.wall_seconds or 0.0 for result in completed), default=0.0)
    counts: dict[str, int] = {}
    unresolved: dict[str, int] = {}
    job.outcome_counts = {}
    for result in results.values():
        target = counts if result.complete else unresolved
        normalize_szs_result(result)
        if result.complete:
            key = (result.status, result_status(result))
            job.outcome_counts[key] = job.outcome_counts.get(key, 0) + 1
        status = result.status
        target[status] = target.get(status, 0) + 1
    job.status_counts = counts
    job.unresolved_counts = unresolved


def parse_summary(job: JobSnapshot, payload: str) -> None:
    for line in payload.splitlines():
        fields = line.split("\t")
        if len(fields) == 2 and fields[0] == "completed":
            job.completed = int(fields[1])
        elif len(fields) == 2 and fields[0] == "wall_sum":
            job.wall_sum = float(fields[1])
        elif len(fields) == 2 and fields[0] == "wall_max":
            job.wall_max = float(fields[1])
        elif len(fields) == 3 and fields[0] == "status":
            job.status_counts[fields[1]] = int(fields[2])
        elif len(fields) == 2 and fields[0] == "postprocess_outcome":
            status, custom, count = json.loads(fields[1])
            key = (status, custom)
            job.outcome_counts[key] = job.outcome_counts.get(key, 0) + count
        elif len(fields) == 4 and fields[0] == "outcome":
            key = (szs.normalize_execution(fields[1], fields[2]), szs.canonical(fields[2]))
            job.outcome_counts[key] = job.outcome_counts.get(key, 0) + int(fields[3])
        elif len(fields) == 3 and fields[0] == "unresolved":
            job.unresolved_counts[fields[1]] = int(fields[2])


def parse_slurm_lines(payload: str, source: str) -> list[SlurmRecord]:
    records: list[SlurmRecord] = []
    for line in payload.splitlines():
        fields = line.rstrip("|").split("|")
        if source == "queue" and len(fields) >= 9:
            records.append(
                SlurmRecord(
                    display_id=fields[0],
                    array_job_id=fields[1],
                    array_task_id=fields[2],
                    state=fields[3],
                    elapsed=fields[4],
                    time_left=fields[5],
                    job_name=fields[6],
                    workdir=fields[7],
                    location=fields[8] if len(fields) >= 11 else "|".join(fields[8:]),
                    source=source,
                    submitted=fields[9] if len(fields) >= 11 else "",
                    start=fields[10] if len(fields) >= 11 and slurm_state_code(fields[3]) != "PENDING" else "",
                )
            )
        elif source == "accounting" and len(fields) >= 10:
            job_id = fields[1]
            array_job_id, _, array_task_id = job_id.partition("_")
            records.append(
                SlurmRecord(
                    display_id=job_id or fields[0],
                    raw_id=fields[0],
                    array_job_id=array_job_id,
                    array_task_id=array_task_id or "N/A",
                    state=fields[3],
                    elapsed=fields[4],
                    time_left="—",
                    job_name=fields[2],
                    workdir=fields[8],
                    location=fields[9] or "—",
                    source=source,
                    start=fields[5],
                    end=fields[6],
                    submitted=fields[7],
                )
            )
    return records


def parse_snapshot(host: str, data: bytes) -> ClusterSnapshot:
    protocol = decode_protocol(data)
    remote_home = ""
    detail_job = ""
    jobs: dict[str, JobSnapshot] = {}
    pending_metadata: dict[str, str] = {}
    summaries: dict[str, str] = {}
    legacy_overviews: dict[str, str] = {}
    detail_csv: dict[str, str] = {}
    detail_tsv: dict[str, str] = {}
    detail_jsonl: dict[str, str] = {}
    manifests: dict[str, str] = {}
    taskdefs: dict[str, list[list[str]]] = {}
    progress_payloads: dict[str, tuple[str, str]] = {}
    call_payloads: dict[str, list[str]] = {}
    batch_tasks: dict[str, list[tuple[str, str]]] = {}
    submissions: dict[str, tuple[str, str]] = {}
    submission_states: dict[str, str] = {}
    controller_states: dict[str, str] = {}
    controller_logs: dict[str, str] = {}
    result_overrides: dict[str, dict[int, str]] = {}
    logs: dict[str, dict[str, str]] = {}
    queue_payload = ""
    queue_available = False
    accounting_payload = ""

    for kind, fields in protocol:
        if kind == "REMOTE_HOME":
            remote_home = fields[0]
        elif kind == "DETAIL":
            detail_job = fields[0]
        elif kind == "JOB":
            job_id, created = fields
            submitted = re.search(r'_([0-9]{9,10})_[0-9]+$', job_id)
            jobs[job_id] = JobSnapshot(
                job_id=job_id,
                remote_dir=f"{remote_home}/{job_id}" if remote_home else job_id,
                created_epoch=float(submitted[1]) if submitted else as_float(created) or 0.0,
            )
        elif kind == "METADATA":
            pending_metadata[fields[0]] = fields[1]
        elif kind == "SUMMARY":
            summaries[fields[0]] = fields[1]
        elif kind == "LEGACY_RESULTS":
            legacy_overviews[fields[0]] = fields[1]
        elif kind == "CALL_PROGRESS":
            call_payloads.setdefault(fields[0], []).append(fields[1])
        elif kind == "BATCH_TASK":
            batch_tasks.setdefault(fields[0], []).append((fields[1], fields[2]))
        elif kind in {"PROGRESS_CSV", "PROGRESS_TSV"}:
            progress_payloads[fields[0]] = (kind, fields[1])
        elif kind in {"SUBMISSION_CSV", "SUBMISSION_TSV"}:
            submissions[fields[0]] = (kind, fields[1])
        elif kind == "CONTROLLER_LOG":
            controller_logs[fields[0]] = fields[1]
        elif kind == "CONTROLLER_STATE":
            controller_states[fields[0]] = fields[1]
        elif kind == "SUBMISSION_STATE":
            submission_states[fields[0]] = fields[1]
        elif kind == "RESULT_OVERRIDE" and fields[1].isdigit():
            result_overrides.setdefault(fields[0], {})[int(fields[1])] = fields[2]
        elif kind == "RESULTS_CSV":
            detail_csv[fields[0]] = fields[1]
        elif kind == "RESULTS_TSV":
            detail_tsv[fields[0]] = fields[1]
        elif kind == "RESULTS_JSONL":
            detail_jsonl[fields[0]] = fields[1]
        elif kind == "MANIFEST":
            manifests[fields[0]] = fields[1]
        elif kind == "TASKDEF":
            taskdefs.setdefault(fields[0], []).append(fields[1:])
        elif kind == "LOG":
            logs.setdefault(fields[0], {})[fields[1]] = fields[2]
        elif kind == "QUEUE_AVAILABLE":
            queue_available = fields[0] == "true"
        elif kind == "SQUEUE":
            queue_payload = fields[0]
        elif kind == "SACCT":
            accounting_payload = fields[0]

    for job_id, job in jobs.items():
        job.controller_state = controller_states.get(job_id, "unknown")
        job.controller_log = controller_logs.get(job_id, "")
        job.queue_available = queue_available
        state_fields = submission_states.get(job_id, '').split()
        if len(state_fields) >= 2 and state_fields[0] in {'submitting', 'complete', 'failed', 'stopped'}:
            job.submission_state = state_fields[0]
            job.submission_count = int(state_fields[1]) if state_fields[1].isdigit() else 0
        try:
            job.metadata = json.loads(pending_metadata.get(job_id, "{}"))
        except json.JSONDecodeError:
            job.metadata = {}
        for batch_id, task_id in batch_tasks.get(job_id, []):
            if batch_id.isdigit() and task_id.isdigit():
                job.task_batches[int(task_id)] = int(batch_id)
        if not job.task_batches:
            for batch_id, task_ids in enumerate(job.metadata.get('planned_batch_tasks', [])):
                for task_id in task_ids:
                    if isinstance(task_id, int):
                        job.task_batches[task_id] = batch_id
        if job_id in summaries:
            parse_summary(job, summaries[job_id])
            for override in result_overrides.get(job_id, {}).values():
                if job.status_counts.get('unknown', 0):
                    job.status_counts['unknown'] -= 1
                    if not job.status_counts['unknown']:
                        del job.status_counts['unknown']
                    job.status_counts[override] = job.status_counts.get(override, 0) + 1
                    if job.outcome_counts.get(('unknown', ''), 0):
                        job.outcome_counts[('unknown', '')] -= 1
                        job.outcome_counts[(override, '')] = job.outcome_counts.get((override, ''), 0) + 1
        elif job_id in legacy_overviews:
            summarize_results(job, parse_jsonl_results(legacy_overviews[job_id]))

        for payload in call_payloads.get(job_id, []):
            for fields in csv.reader(io.StringIO(payload)):
                if len(fields) == 5 and fields[1].isdigit() and fields[4].isdigit():
                    task_id = int(fields[1])
                    job.call_progress[task_id] = BatchProgress(
                        batch_id=int(fields[4]), state=fields[0], task_id=task_id,
                        started_epoch=as_float(fields[2]), updated_epoch=as_float(fields[3]),
                        finished_count=0,
                    )
        progress_kind, progress_payload = progress_payloads.get(job_id, ("", ""))
        progress_rows = (
            csv.reader(io.StringIO(progress_payload))
            if progress_kind == "PROGRESS_CSV"
            else (line.split("\t") for line in progress_payload.splitlines())
        )
        for fields in progress_rows:
            if len(fields) < 5:
                continue
            match = re.search(r"(?:batch|chunk)_(\d+)\.(?:csv|tsv)$", fields[0])
            if not match:
                continue
            job.progress[int(match.group(1))] = BatchProgress(
                batch_id=int(match.group(1)),
                state=fields[1],
                task_id=int(fields[2]) if fields[2].isdigit() else None,
                started_epoch=as_float(fields[3]),
                updated_epoch=as_float(fields[4]),
                finished_count=int(fields[5]) if len(fields) > 5 and fields[5].isdigit() else 0,
            )

        submission_kind, submission_payload = submissions.get(job_id, ("", ""))
        submission_rows = (
            list(csv.reader(io.StringIO(submission_payload)))
            if submission_kind == "SUBMISSION_CSV"
            else [line.split("\t") for line in submission_payload.splitlines()]
        )
        # Read by column name: new per-element rows share a parent and group offset;
        # historical CSV/TSV rows retain their original offset semantics.
        for row in (dict(zip(submission_rows[0], fields)) for fields in submission_rows[1:]):
            parent, offset = row.get('slurm_job_id', ''), row.get('offset', '')
            if parent and offset.isdigit():
                job.submission_offsets[parent] = int(offset)
                batch = row.get('batch_id', '')
                if batch.isdigit():
                    job.submitted_batches.add(int(batch))

        if job_id == detail_job:
            results = parse_tsv_results(detail_tsv.get(job_id, ""))
            results.update(parse_csv_results(detail_csv.get(job_id, "")))
            results.update(parse_jsonl_results(detail_jsonl.get(job_id, "")))
            for result in results.values():
                normalize_szs_result(result)
            for task_id, override in result_overrides.get(job_id, {}).items():
                if task_id in results and results[task_id].status == 'unknown':
                    results[task_id].status = override
            job.results = results
            if results:
                summarize_results(job, results)

            for values in taskdefs.get(job_id, []):
                task_id, key, solver, problem, command, solver_root = values
                if task_id.isdigit():
                    job.tasks[int(task_id)] = TaskDefinition(
                        task_id=int(task_id),
                        task_key=key,
                        solver=solver,
                        problem=problem,
                        command=command,
                        solver_root=solver_root,
                    )
            for line in manifests.get(job_id, "").splitlines():
                try:
                    item = json.loads(line)
                    task_id = int(item["task_id"])
                except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                    continue
                job.tasks[task_id] = TaskDefinition(
                    task_id=task_id,
                    task_key=str(item.get("task_key", "")),
                    solver=str(item.get("solver") or item.get("system", "")),
                    problem=str(item.get("problem", "")),
                    command=str(item.get("remote_command") or item.get("command", "")),
                    limiter_command=str(item.get("limiter_command", "")),
                    solver_root=str(item.get("solver_root", "")),
                    remote_problem=item.get("remote_problem") is True,
                    uses=used_solvers(item),
                )
            for task_id, result in results.items():
                definition = job.tasks.setdefault(task_id, TaskDefinition(task_id))
                if not definition.problem and result.problem:
                    definition.problem = result.problem
                if not definition.command and result.command:
                    definition.command = result.command
                if not definition.task_key and result.task_key:
                    definition.task_key = result.task_key
            for definition in job.tasks.values():
                if not definition.solver:
                    definition.solver = inferred_solver_name(definition.command)
            job.logs = logs.get(job_id, {})

    all_slurm = parse_slurm_lines(queue_payload, "queue") + parse_slurm_lines(
        accounting_payload, "accounting"
    )
    previous_ids = {}
    for job in jobs.values():
        history = job.metadata.get('previous_job_ids', [])
        for old_id in history if isinstance(history, list) else []:
            if isinstance(old_id, str):
                previous_ids[old_id] = job.job_id
    for record in all_slurm:
        job_id = previous_ids.get(PurePosixPath(record.workdir).name, PurePosixPath(record.workdir).name)
        if job_id in jobs:
            if record.job_name == 'slurmy:controller':
                if record.source == 'queue':
                    jobs[job_id].controller_state = 'active'
                    jobs[job_id].controller_log = ''
                continue  # A controller is not a solver batch or ETA parallelism.
            jobs[job_id].slurm.append(record)

    return ClusterSnapshot(
        host=host,
        remote_home=remote_home,
        detail_job=detail_job,
        fetched_epoch=time.time(),
        jobs=sorted(jobs.values(), key=lambda item: item.created_epoch, reverse=True),
    )


def parse_task_output(job_id: str, task_id: int, archive: str, data: bytes) -> TaskOutput:
    parts = data.split(b"\0")
    streams: dict[str, OutputStream] = {}
    labels = {
        "postprocessor": "Postprocessor stdout",
        "postprocessor_stderr": "Postprocessor stderr",
        "solver": "Solver stdout (raw)",
        "solver_combined": "Runsolver output (stdout + stderr)",
        "solver_stderr": "Solver stderr",
        "limiter_stdout": "Limiter stdout",
        "controller": "Slurmy controller diagnostics",
        "watcher": "Runsolver watcher",
        "variables": "Runsolver variables",
    }
    index = 0
    while index < len(parts) and parts[index]:
        kind = parts[index].decode("utf-8", "replace")
        index += 1
        if kind == "ERROR":
            if index >= len(parts):
                raise RuntimeError("truncated task-output error from cluster")
            raise RuntimeError(parts[index].decode("utf-8", "replace"))
        if kind != "TASK_OUTPUT" or index + 4 > len(parts):
            raise RuntimeError(f"invalid task-output response from cluster: {kind!r}")
        stream_kind = parts[index].decode("utf-8", "replace")
        size_text = parts[index + 1].decode("ascii", "replace")
        truncated_text = parts[index + 2].decode("ascii", "replace")
        encoded = parts[index + 3]
        index += 4
        try:
            raw = base64.b64decode(encoded, validate=True) if encoded else b""
        except ValueError as exc:
            raise RuntimeError(f"invalid base64 for {stream_kind} output") from exc
        streams[stream_kind] = OutputStream(
            name=labels.get(stream_kind, stream_kind),
            content=raw.decode("utf-8", "replace"),
            size=int(size_text) if size_text.isdigit() else len(raw),
            truncated=truncated_text == "true",
            exists=size_text != "-1",
        )
    return TaskOutput(job_id=job_id, task_id=task_id, archive=archive, streams=streams)


class RemoteCollector:
    def __init__(self, host: str, timeout: float) -> None:
        self.host = host
        self.timeout = timeout

    def fetch(self, detail_job: str | None, since_epoch: float | None = None) -> ClusterSnapshot:
        if self.host=='local':
            from .local_monitor import collect
            return collect(detail_job)
        if shutil.which("ssh") is None:
            raise RuntimeError("ssh is not installed or not on PATH")
        budget = 90 if detail_job is None else 45
        command = [
            "ssh", *connection_options(),
            "-T",
            "-o",
            "BatchMode=yes",
            "-o",
            f"ConnectTimeout={max(1, int(self.timeout))}",
            "-o", "ServerAliveInterval=10",
            "-o", "ServerAliveCountMax=2",
            "--",
            self.host,
            shlex.join(['env','-u','BASH_ENV','-u','ENV','bash','--noprofile','--norc','-c',f'set -o pipefail; timeout --signal=TERM --kill-after=5 {budget} bash -s -- "$@" | gzip -1',
                        'slurmy-monitor',detail_job or '-',
                        str(max(0,int(since_epoch))) if since_epoch is not None else '']),
        ]
        try:
            process = subprocess.run(
                command,
                input=('squeue() { return 1; }\n' + REMOTE_SNAPSHOT_SCRIPT).encode() if slurm_api.enabled(self.host) else REMOTE_SNAPSHOT_SCRIPT.encode(),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=budget + 10,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Job history collection timed out while reading remote results" if detail_job is None else "Cluster status collection exceeded its time budget") from exc
        except OSError as exc:
            raise RuntimeError(f"Could not start SSH refresh: {exc}") from exc
        if process.returncode != 0:
            if process.returncode in {124, 137}:
                raise RuntimeError('Cluster status collection reached its remote time budget; retrying is delayed to reduce cluster load.')
            message = process.stderr.decode("utf-8", "replace").strip()
            raise RuntimeError(message or f"ssh exited with status {process.returncode}")
        try:
            payload=gzip.decompress(process.stdout)
        except (OSError,EOFError) as exc:
            raise RuntimeError('Incomplete compressed monitoring response; retry the refresh.') from exc
        if slurm_api.enabled(self.host):
            queue = slurm_api.queue_text(self.host, fresh=True).encode()
            payload = payload.replace(b'QUEUE_AVAILABLE\0false\0SQUEUE\0\0', b'QUEUE_AVAILABLE\0true\0SQUEUE\0'+queue+b'\0', 1)
        value = parse_snapshot(self.host,payload)
        import local_dispatch
        for job in value.jobs:
            if local_dispatch.is_active(self.host, job.job_id):
                job.controller_state = 'active'
        return value

    def fetch_activity(self, job_ids):
        if self.host=='local':
            from .local_monitor import activity
            return activity(job_ids)
        ids=list(job_ids)
        if any(not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', name) for name in ids):
            raise ValueError('Invalid job ID.')
        command=shlex.join(['env','-u','BASH_ENV','-u','ENV','timeout','-k','5','15','bash','--noprofile','--norc','-s','--',*ids])
        try:
            result=subprocess.run(['ssh',*connection_options(),'-T','-o','BatchMode=yes',
                                   '-o',f'ConnectTimeout={max(1,int(self.timeout))}','--',self.host,command],
                                  input=(slurm_api.queue_script(self.host, activity=True) + REMOTE_ACTIVITY_SCRIPT).encode() if slurm_api.enabled(self.host) else REMOTE_ACTIVITY_SCRIPT.encode(),capture_output=True,timeout=20)
        except (OSError,subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f'Could not check job activity: {exc}') from exc
        if result.returncode:
            raise RuntimeError(result.stderr.decode(errors='replace').strip() or 'Job activity check failed.')
        try:
            value=json.loads(result.stdout)
            if not isinstance(value,dict) or not isinstance(value.get('queue_available'),bool) or not isinstance(value.get('jobs'),list):
                raise ValueError('Invalid activity response')
            rows=value['jobs']
            if any(not isinstance(row,dict) or row.get('job_id') not in ids or
                   not isinstance(row.get('active'),bool) or not isinstance(row.get('stopped'),bool) or
                   row.get('controller_state') not in {'active','inactive','unknown'} or
                   row.get('exists') not in {True,False,None} for row in rows):
                raise ValueError('Invalid activity records')
            if len(rows)!=len(ids) or {row['job_id'] for row in rows}!=set(ids):
                raise ValueError('Incomplete activity response')
            import local_dispatch
            for row in rows:
                if local_dispatch.is_active(self.host, row['job_id']):
                    row['controller_state'] = 'active'
            return value
        except (ValueError,TypeError) as exc:
            raise RuntimeError('Invalid job activity response.') from exc

    def fetch_batch_log(self, job_id: str, slurm_id: str) -> str:
        if self.host=='local':
            from .local_monitor import batch_log
            return batch_log(job_id,slurm_id)
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', job_id) or not re.fullmatch(r'[0-9]+_[0-9]+', slurm_id):
            raise ValueError('Invalid job or SLURM task ID.')
        script = r'''set -euo pipefail
log="$HOME/slurmy/jobs/$1/logs/slurm_$2.out"
if [[ -f "$log" && ! -L "$log" ]]; then tail -c 262144 -- "$log"; fi
'''
        try:
            result = subprocess.run(['ssh', *connection_options(), '-T', '-o', 'BatchMode=yes',
                                     '-o', f'ConnectTimeout={max(1, int(self.timeout))}', '--', self.host,
                                     shlex.join(['env','-u','BASH_ENV','-u','ENV','bash','--noprofile','--norc','-s','--',job_id,slurm_id])],
                                    input=script.encode(), capture_output=True, timeout=self.timeout + 10)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f'Could not read batch log: {exc}') from exc
        if result.returncode:
            raise RuntimeError(result.stderr.decode(errors='replace').strip() or 'Could not read batch log.')
        return result.stdout.decode(errors='replace')

    def fetch_problem_text(self, job_id: str, problem: str) -> tuple[str, bool]:
        if self.host=='local':
            from .local_monitor import problem_text
            return problem_text(job_id,problem)
        """Read a packaged problem, never an arbitrary path on the SSH host."""
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', job_id):
            raise ValueError('Invalid job ID.')
        path = Path(problem)
        if not path.is_absolute() or '..' in path.parts:
            raise ValueError('Invalid problem path.')
        script = r'''set -euo pipefail
root=$(realpath -e -- "$HOME/slurmy/jobs/$1/rootfs")
file=
# Shared TPTP problems (the site's TPTP locations follow as arguments) are read in place.
for base in "${@:3}"; do
    if [[ -n "$base" && "/$2" == "$base"/* && "/$2" == */Problems/* ]]; then
        root=$(realpath -e -- "$base")
        file=$(realpath -e -- "/$2")
        break
    fi
done
[[ -n "$file" ]] || file=$(realpath -e -- "$root/$2")
[[ "$file" == "$root/"* && -f "$file" ]] || exit 2
head -c 1048577 -- "$file"
'''
        command = ['ssh', *connection_options(), '-T', '-o', 'BatchMode=yes', '-o',
                   f'ConnectTimeout={max(1, int(self.timeout))}', '--', self.host,
                   'env','-u','BASH_ENV','-u','ENV','bash','--noprofile','--norc','-s','--',job_id,problem.lstrip('/'),
                   *__import__('slurmy_archives').TPTP_COLLECTION_BASES]
        try:
            process = subprocess.run(command, input=script.encode(), stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, timeout=self.timeout + 20, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f'Could not read the problem over SSH: {exc}') from exc
        if process.returncode:
            raise RuntimeError(process.stderr.decode('utf-8', 'replace').strip() or
                               'The packaged problem could not be read on the cluster.')
        return process.stdout[:1048576].decode('utf-8', 'replace'), len(process.stdout) > 1048576

    def fetch_task_output(self, job_id: str, result: ResultRecord) -> TaskOutput:
        if self.host=='local':
            from local_backend import job_path
            path=job_path(job_id)/'results'/result.archive
            if path.parent!=job_path(job_id)/'results':raise ValueError('Invalid local result archive.')
            import tarfile
            suffixes={'postprocessor':'.postprocessor.log','postprocessor_stderr':'.postprocessor-stderr.log',
                      'solver':'.solver.log','solver_combined':'.solver-combined.log','solver_stderr':'.solver-stderr.log',
                      'limiter_stdout':'.limiter-stdout.log','controller':'.controller.log','watcher':'.watcher.log','variables':'.var'}
            protocol=[]
            with tarfile.open(path) as archive:
                members=[member for member in archive if member.isfile()]
                for kind,suffix in suffixes.items():
                    member=next((item for item in members if item.name.endswith(suffix)),None)
                    data=archive.extractfile(member).read(1024*1024) if member else b''
                    protocol.extend([b'TASK_OUTPUT',kind.encode(),str(member.size if member else -1).encode(),
                                     b'true' if member and member.size>len(data) else b'false',base64.b64encode(data)])
            return parse_task_output(job_id,result.task_id,result.archive,b'\0'.join(protocol)+b'\0')
        if not result.archive or not result.task_key:
            raise RuntimeError("this task has no saved result output yet")
        command = [
            "ssh", *connection_options(),
            "-T",
            "-o",
            "BatchMode=yes",
            "-o",
            f"ConnectTimeout={max(1, int(self.timeout))}",
            "--",
            self.host,
            "bash",
            "-s",
            "--",
            job_id,
            result.archive,
            str(result.task_id),
            result.task_key,
        ]
        try:
            process = subprocess.run(
                command,
                input=REMOTE_TASK_OUTPUT_SCRIPT.encode(),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=self.timeout + 30,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"task-output request timed out after {self.timeout + 30:g}s") from exc
        except OSError as exc:
            raise RuntimeError(f"Could not start task-output SSH request: {exc}") from exc
        if process.returncode != 0:
            message = process.stderr.decode("utf-8", "replace").strip()
            raise RuntimeError(message or f"ssh exited with status {process.returncode}")
        return parse_task_output(job_id, result.task_id, result.archive, process.stdout)
