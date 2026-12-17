AXIOMS := axiom-globs.txt
REPO_ROOT := ../../..
BATCH_SIZE := 10
SLURMY_MAX_OUTSTANDING := 50
PAIR_ORDER := solver-major
GET_COMPUTER_INFO := true
include $(REPO_ROOT)/implementation/templates/workflow.mk

.PHONY: pairs refresh-problems
pairs: solver-problem-pairs.csv

solver-problem-pairs.csv: solvers.csv problem-globs.txt refresh-problems
	"$(SLURMY_PYTHON)" "$(REPO_ROOT)/implementation/slurmy-pairs.py" --configurations solvers.csv --problem-globs-file problem-globs.txt --order "$(PAIR_ORDER)" --output $@
