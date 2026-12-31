# Shared targets for explicit solver-problem pair experiments. No solver limits live here.
SHELL := /usr/bin/env bash
.DEFAULT_GOAL := all
SLURMY_PYTHON ?= $(shell command -v python3 2>/dev/null || command -v python 2>/dev/null)
export SLURMY_PYTHON
BATCH_SIZE ?= 1
PAIR_ORDER ?= solver-major
GET_COMPUTER_INFO ?= true
# Cluster defaults come from the Slurmy site file (~/.config/slurmy/site.json or
# $SLURMY_SITE); a workflow's Makefile or the environment can override them.
SLURMY_SITE_SETTING = $(shell "$(SLURMY_PYTHON)" '$(REPO_ROOT)/implementation/site_config.py' $(1))
SLURMY_HOST ?= $(call SLURMY_SITE_SETTING,ssh_host)
SLURMY_PARTITION ?= $(call SLURMY_SITE_SETTING,partition)
SLURMY_ACCOUNT ?= $(call SLURMY_SITE_SETTING,account)
SLURMY_RESERVATION ?= $(call SLURMY_SITE_SETTING,reservation)
SLURMY_MAX_OUTSTANDING ?= 50
SLURMY_ID ?=
export SLURMY_HOST SLURMY_PARTITION SLURMY_MAX_OUTSTANDING SLURMY_RESERVATION SLURMY_ACCOUNT
JOBPAIRS ?= $(if $(wildcard solver-problem-pairs.csv solvers.csv building.json),solver-problem-pairs.csv,jobpairs.csv)
BUILDING ?= $(if $(wildcard building.json),building.json,building.txt)
LIMITER ?= $(if $(wildcard resource-limiter.txt),resource-limiter.txt,resource_limiter_template.txt)
BUILD_RECIPES ?=
AXIOMS ?=

.PHONY: all prepare prepare-submit submit monitor sync stop resume clean build
all: prepare

# Keep the generated submission complete and current. This target is deliberately
# safe to run repeatedly: it does nothing when the generated files are current,
# and refreshes them automatically after an input or Slurmy template changes.
prepare:
	@if [ ! -f submit.sh ] || [ ! -d submit.sh.files ]; then \
		rm -f -- submit.sh; rm -rf -- submit.sh.files; \
	fi
	@$(MAKE) --no-print-directory submit.sh

submit.sh: $(REPO_ROOT)/implementation/problem_axioms.py $(REPO_ROOT)/implementation/slurm_time_limits.py $(REPO_ROOT)/implementation/szs.py $(REPO_ROOT)/implementation/solver_inputs.py $(REPO_ROOT)/implementation/local_dispatch.py $(REPO_ROOT)/implementation/slurm_api.py $(REPO_ROOT)/implementation/tools/GetComputerInfo Makefile $(JOBPAIRS) $(BUILDING) $(LIMITER) $(AXIOMS) $(BUILD_RECIPES) $(REPO_ROOT)/implementation/slurmy.py $(REPO_ROOT)/implementation/job_names.py $(REPO_ROOT)/implementation/check_threads.py $(REPO_ROOT)/implementation/ssh_transport.py $(REPO_ROOT)/implementation/package_inputs.py $(REPO_ROOT)/implementation/upload_inputs.py $(REPO_ROOT)/implementation/prepare_axioms.py $(REPO_ROOT)/implementation/submit_coordinator.py $(REPO_ROOT)/implementation/build/slurmy-build.py $(REPO_ROOT)/implementation/templates/workflow.mk $(wildcard $(REPO_ROOT)/implementation/templates/*.sh)
	@if [ -e submit.sh ] || [ -d submit.sh.files ]; then \
		printf '♻️  Inputs changed; refreshing generated submission files.\n'; \
		rm -f -- submit.sh; rm -rf -- submit.sh.files; \
	fi
	@"$(SLURMY_PYTHON)" '$(REPO_ROOT)/implementation/check_threads.py' '$(JOBPAIRS)' --host '$(SLURMY_HOST)' --partition '$(SLURMY_PARTITION)'
	"$(SLURMY_PYTHON)" '$(REPO_ROOT)/implementation/slurmy.py' '$(JOBPAIRS)' '$(BUILDING)' '$(LIMITER)' $(if $(filter false 0 no,$(GET_COMPUTER_INFO)),--no-computer-info) --batch-size '$(BATCH_SIZE)' --pair-order '$(PAIR_ORDER)' --max-outstanding '$(SLURMY_MAX_OUTSTANDING)' $(if $(AXIOMS),--axioms-file '$(AXIOMS)')
	@printf '\n✅ Prepared the batches, in submit.sh.files/. Nothing has been submitted yet.\n👉 make prepare-submit prepares again and dispatches; make submit dispatches these prepared files as-is.\n'

build: prepare
	bash ./submit.sh.files/builds/run.sh
	@printf '✅ Built and downloaded the declared resources.\n'

prepare-submit: prepare
	@$(MAKE) --no-print-directory submit

# Dispatch exactly the prepared submission; never regenerate submit.sh here.
submit:
	@test -f submit.sh && test -d submit.sh.files || { printf 'No prepared submission found. Run make prepare or make prepare-submit first.\n' >&2; exit 1; }
	@test -f submit.sh.files/local_dispatch.py || { printf 'Prepared files use an archived submitter. Run make prepare to refresh them before dispatch.\n' >&2; exit 1; }
	bash ./submit.sh
	@if grep -qx 'BUILD_ONLY_DEFAULT=1' submit.sh.files/submission_settings.sh; then printf '✅ Built and saved. No job was created.\n'; \
	else printf '✅ Submitted. Next: make monitor, make sync, or make stop.\n'; fi

monitor:
	"$(SLURMY_PYTHON)" '$(REPO_ROOT)/web-app/main.py' --background --host '$(SLURMY_HOST)' --directory '$(CURDIR)'
sync:
	cd '$(REPO_ROOT)' && "$(SLURMY_PYTHON)" ./implementation/slurmy-sync.py $(SLURMY_ID) --host '$(SLURMY_HOST)' --follow --interval 2
stop:
	@test -n '$(SLURMY_ID)' || { printf 'Set SLURMY_ID to the Slurmy job ID to stop.\n' >&2; exit 1; }
	"$(SLURMY_PYTHON)" '$(REPO_ROOT)/implementation/slurmy-job.py' stop '$(SLURMY_ID)' --host '$(SLURMY_HOST)'
resume:
	@test -n '$(SLURMY_ID)' || { printf 'Set SLURMY_ID to the stopped Slurmy job ID to resume.\n' >&2; exit 1; }
	"$(SLURMY_PYTHON)" '$(REPO_ROOT)/implementation/slurmy-job.py' resume '$(SLURMY_ID)' --host '$(SLURMY_HOST)'
clean:
	rm -f -- submit.sh
	rm -rf -- submit.sh.files
	@printf '✅ Removed generated submission files; input specifications retained.\n'
