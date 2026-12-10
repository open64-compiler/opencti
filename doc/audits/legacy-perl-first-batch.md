# First Perl migration batch

The six directories were reviewed independently in an isolated worktree
based on [master at PR #42](https://github.com/open64-compiler/opencti/commit/2204d66a9d537af16d6cbb494db25e6d2eae48ad).
The first batch switches two active leaf utilities and qualifies a narrow
native schedule. Existing campaign bindings, rollback paths and captured
evidence remain available.

| Directory | Result | Evidence and remaining work |
| --- | --- | --- |
| **Scripts** | Ported the shared output comparator to Python and switched the runtime, diagnostic and Codegen Dotz wrappers to prefer it. | Seven fixtures matched the Perl implementation's exit status, stdout, stderr and diff bytes. All three wrappers passed with Python and with the original Perl fallback. Python also handled a path containing spaces. The wrappers and other stock callers still use Perl. [Parity check](../../Scripts/tests/check_diff_compare.py) |
| **cti_groups** | Ported the HMMER byte-swapped model conversion test to Python and switched the actual **exercises.sqc** entry. | Both versions passed with the built HMMER 2.3.2 converter and real models. Different-model, missing-converter and missing-argument controls matched their expected verdicts. The one-case manifests passed with temporary shims for the historical Perl harness. The suite's broader **sqc** runner remains Perl. [Suite notes](../../cti_groups/Applications/hmmer-2.3.2/Src/testsuite/README) |
| **cti_regression** | Added a native daily schedule for **bug15841.c** and **bug16160.c** in **Regression/lno**. | Both passed in isolated ARM64 GCC Docker with the original Git masters. A repeat invocation on the same local date reused the same run. The schedule operator supplies the time, timezone and approved image. The legacy schedule still covers the broader campaign. [Native schedule](../../cti_regression/README.md) |
| **cti_perf** | Kept the current speed/rate scheduler and documented the deployment prerequisites for a replacement. | The example benchmark matched the checked-in test, train and reference outputs locally. Performance parity still needs a site CPU worker, per-copy placement, and a timing and result oracle. [Performance boundary](../../cti_perf/README.md) |
| **lib** | Retained **CTI_lib.pm** and **TestInfo.pm**. | They serve shared configuration, scheduler, cache and reporting callers. The scan found 43 source files importing **CTI_lib** and 12 importing **TestInfo**. Move a named consumer to the native contracts before removing either module. |
| **conf** | Retained all five configuration files. | Four feed the native option and result registries. The stock defaults file is sourced shell configuration. The native registry read 112 option entries and 48 result entries and reported the existing malformed **APP_LANG** row. |

The compatibility comparator can be rechecked from the source root with
**python3 -B Scripts/tests/check_diff_compare.py**. The regression schedule
instructions describe how to preview and execute a private plan. Switching a
deployed campaign still requires its consumer inventory, named owner and
rollback procedure. B02 live verification stays on the verification computer.
