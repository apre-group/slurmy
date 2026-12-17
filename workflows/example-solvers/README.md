# Example solvers

These solvers are used by the example workflows. `Vampire---5.1.1/` and
`E---3.5/` hold prebuilt Linux binaries that the workflows upload and run as is.
`E---3.5-build/` holds the CASC-style E scripts, including `build_E`, but no
binaries: `example-build-e` runs its `build_E` on the cluster, which downloads
and compiles E, and the built folder is copied back here.

| Directory | Upstream | Version |
| --- | --- | --- |
| `Vampire---5.1.1/` | https://github.com/vprover/vampire | Vampire 5.1.1, prebuilt static Linux x86-64 binary |
| `E---3.5/` | https://wwwlehre.dhbw-stuttgart.de/~sschulz/WORK/E_DOWNLOAD/V_3.5/E.tgz | E 3.5, prebuilt `eprover` and `eprover-ho` |
| `E---3.5-build/` | https://wwwlehre.dhbw-stuttgart.de/~sschulz/WORK/E_DOWNLOAD/V_3.5/E.tgz | E 3.5, downloaded by `build_E` when the build job runs |
