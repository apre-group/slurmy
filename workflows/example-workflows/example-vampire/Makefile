REPO_ROOT := ../../..
BATCH_SIZE := 2
include $(REPO_ROOT)/implementation/templates/workflow.mk

solver-problem-pairs.csv: Makefile solvers.csv problem-globs.txt $(REPO_ROOT)/implementation/slurmy-pairs.py $(wildcard ../../example-problems/easy/*.p ../../example-problems/hard/*.p)
	"$(SLURMY_PYTHON)" '$(REPO_ROOT)/implementation/slurmy-pairs.py' --configurations solvers.csv --problem-globs-file problem-globs.txt --order '$(PAIR_ORDER)' --output $@

.PHONY: pairs-clean
pairs-clean: clean
	rm -f -- solver-problem-pairs.csv
	@printf '✅ Removed the generated all-pairs table.\n'
