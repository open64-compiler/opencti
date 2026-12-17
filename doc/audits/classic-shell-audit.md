# Classic shell audit

Reviewed OpenCTI master at `0cbdd042fc40e1854c858af8dcb1a721d0cc06b7` plus the Classic machine selector and cleanup and launcher guards. The [shell inventory](classic-shell-inventory.tsv) accounts for all 97 tracked `.sh` paths, including aliases, suite files, and preserved evidence. It records the declared interpreter, syntax results, and example references from runtime and suite source. A basename match is a lead to check. A site can invoke a script from an external configuration or generate its name at runtime.

All 93 paths declaring sh, Bash, or KornShell passed syntax checks on macOS and Linux ARM64. Three paths have no shebang, and the released H20 entry point with a `.sh` suffix declares Python. The checks resolve the declared interpreter name in each test environment. They do not verify that a hardcoded interpreter path exists on a deployed worker or that a command behaves the same across shells.

## Fixes in this change

[`bin/ping_machines.sh`](../../bin/ping_machines.sh) remains a compatibility entry point for Classic sites. It uses a portable `/bin/sh` launcher and delegates to the Python TCP load probe. Each distinct nonblank candidate is tried at most once in randomized order. An available worker takes priority, and a busy worker is a fallback only when it returns valid load measurements. Connection errors, stalled reads, malformed replies, and unavailable measurements are excluded. An exhausted list prints `ALLDOWN!` and exits with status 1.

[`bin/get_load_info.py`](../../bin/get_load_info.py) preserves the Classic exit-code distinction of 0 for available, 1 for a valid but busy worker, and 255 for probe failures. The selector defaults to the Classic `loadd` port 5010. H20 uses the configured SSH submit host and verifies the GPU and toolchain inside a Slurm allocation. [Classic Java load monitor](../../dtm/src/TestMachineMonitor.java) · [SSH gateway](../../tools/cti_reservation/cli.py) · [H20 allocation checks](../../cti/backends/h20_worker.py)

The host sweeper now skips every directory named `dTM` and protects explicitly selected roots under one. The legacy unit launcher now requires both directory changes to succeed before it executes the parent driver.

## Review host cleanup and worker launchers first

The [runtime characterization](../../validation/classic-shell-audit/arm64-results.json) used synthetic files, sockets, and launchers in a non-root, network-disabled Linux ARM64 container with a disposable scratch directory. Host cleanup ran with Bash and an explicit scratch root so the Classic options were interpreted. No project or host scratch directory was supplied to the sweeper.

| Priority | Path and dependency | Observed behavior and recommended disposition |
| --- | --- | --- |
| 1 | [Host sweeper](../../bin/CTItmpclean.sh) | The original traversal preserved the `dTM` directory entry while deleting aged files underneath it. The Bash sweeper now prunes `dTM` subtrees before collecting removal candidates and skips cleanup roots that resolve inside them. The `-cleandir=DIR` option treats its value as one literal directory. The fixture confirms that evidence, empty `dTM` directories, symlinks named `dTM`, and sockets survive while expired ordinary entries are removed. Prefer site-owned system cleanup and dedicated worker scratch maintenance for future deployments. |
| 1 | [Legacy unit launcher](../../Scripts/drivers/legacyTmUnitDriver.sh) | The original launcher continued after a failed directory change and ran a different disposable `UTM`. The fixed launcher exits with status 2 on a directory-change failure. A source path containing spaces reaches the intended driver, and the driver exit status passes through. Inventory configured `UNIT_DRIVER` values before removing this adapter. |
| 1 | [ClearCase launcher](../../bin/inview.sh) and [dTM alias](../../dtm/bin/inview.sh) | The same-view path split one quoted argument into two. The other path depends on a hardcoded ClearCase installation. The Classic schedule launcher and Java unit-task code still reference this helper. Preserve it for qualified ClearCase campaigns until their owners verify an argument-safe replacement. The fixture exercised the same-view path. |
| 1 | [Load-daemon dispatcher](../../dtm/bin/osarch_exec.sh) | The variant name follows the host OS and architecture. The repository ships i686, ia64, and x86_64 Linux binaries. The ARM64 fixture had no tracked variant. A synthetic native executable confirmed that the dispatcher preserves a supplied argument containing spaces but injects an empty argument when invoked without arguments. Qualify the load-daemon build and invocation for each supported Classic host before deployment. |
| 1 | [Classic SSH wrapper](../../dtm/bin/rsh.sh) and [real-hardware recipe generator](../../Scripts/real_hardware_scripts/cti_gen_real_hardware_run_log.sh) | The wrapper uses a hardcoded SSH client and joins command arguments for the remote shell. The recipe generator is selected by Classic performance configuration and generates remote copy, lock, and cleanup commands with platform dependencies. Qualify these with a mock SSH endpoint and isolated worker paths before site cutover. Keep modern provider capability checks on their declared interfaces. |
| 1 | [Flow cleanup](../../Scripts/utils/cleanupFlowCollectHook.sh), [object cleanup](../../Scripts/utils/removeDotOsHook.sh), and [compression hooks](../../Scripts/utils/gzipSomeFiles.sh) | These Classic hooks remove, move, or compress workspace files using campaign environment variables and, in some cases, hardcoded program paths. Confirm each campaign's invocation, confine deletion to its private working directory, and verify the saved evidence and expected output before migration. This pass inspected their source and in-repository references. |

The Classic scheduler already invokes [scoped scratch cleanup](../../dtm/bin/cleanup_workdirs.py), and its unit launcher calls the [Python dTM task wrapper](../../dtm/bin/dtm_runUTM.py). Native database retention and the compiler baseline protection contract belong to the results store. Saved debugging sessions intentionally use [an interactive Bash recipe](../../tools/cti_session/interactive.bash).

## Triage the remaining inventory

| Group | Count | Audit outcome and follow-up |
| --- | ---: | --- |
| Host and workspace cleanup, worker launch | 11 | The reproduced dTM deletion and legacy unit-launch failures are fixed. The other launchers and workspace hooks still require site qualification. |
| Classic machine selection | 1 | Fixed and checked against the Perl status contract and isolated TCP replies. |
| Classic web helpers | 3 | [Classic add-test flow](../../bin/www/addtest.pl) calls the check-in helper, and [bucketize CGI](../../www/cgi-bin/bucketize.cgi) calls both failure filters. Keep deployment behavior until each owner verifies the React or Python replacement, especially the repository writes in the check-in helper. |
| Released Python launcher | 1 | [H20 runner](../../validation/h20-pilot/run-cti-test.sh) uses Python. Retain its historical name while the H20 harness still requests that filename. |
| Other Classic campaign hooks | 70 | The inventory traces available call sites and highlights hooks with no tracked references. Prioritize hooks selected by shipped options or by live campaigns. Test their dependencies and retained outputs before moving or retiring them. |
| Suite-owned files | 6 | Includes vendored GSL tooling, a performance helper, and a regression recipe. Keep suite-input contracts with their owning campaign. Qualify changes using the suite and its baseline. |
| Validation and retained fixtures | 5 | Keep deterministic inputs and recorded scripts with their fixtures. Evaluate changes through the validation or replay that consumes them. |

Three files omit an interpreter declaration. They are [the Classic options comparator](../../Scripts/utils/options_test/mycompare.sh), [the vendored GSL libtool helper](../../cti_groups/Applications/gsl-1.14/Src/ltmain.sh), and [the LNO regression recipe](../../cti_groups/Regression/lno/Src/struct_split_regression.sh). Determine their invocation contract before choosing an interpreter or changing their content.

For each campaign cutover, record the caller, target OS and interpreter, dependencies, equivalent replacement, and rollback owner. Include extensionless launchers, sourced shell files, and generated recipes in that pass. The current inventory establishes syntax and reference evidence across all tracked `.sh` paths, with behavioral evidence for the selected high-priority fixtures. [Repeatable checks](../../validation/classic-shell-audit/README.md)
