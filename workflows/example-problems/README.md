# Example problems

Small TPTP problems used by the example workflows:

- `basic/`: three problems, used by `example-build-e`, `example-e-and-vampire`, and
  `example-e-pycheck`.
- `easy/` and `hard/`: five easy and five hard problems, used by `example-vampire`;
  `example-e-pycheck` uses the hard ones.
- `ATPSystemsProblems.tgz`: an archive of problems, also used by
  `example-e-and-vampire`. Slurmy extracts problem archives itself; every file
  in the archive is a problem.

The example workflows select these files by relative glob; your own workflows
may point to problems anywhere on your computer or on the cluster.
