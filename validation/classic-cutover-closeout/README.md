# Classic dashboard and Perl cutover rehearsal

The native package can replace the Classic dashboard and test manager for a qualified campaign with registered plans, Git-owned sources and retained evidence. The two-case `Regression/lno` qualification compares Classic and native case selection, primary compiler arguments, verdicts and baseline digests. Checksum-verified previous and candidate packages both submitted a failure, collected it locally and replayed it on an isolated Linux ARM64 worker. The restored previous package reopened and replayed the candidate's saved failure. [Package evidence](package-result.json)

The qualified `regression-lno-gcc` campaign now has its own installed Python entry point and bundled Git inputs. It retires the listed Classic schedule, test-manager and CGI dependencies for that campaign. [Campaign retirement record](../../cti_regression/README.md) · [Isolated cutover evidence](../lno-native-cutover/README.md)

The packaged `regression-sync-add-fetch-gcc` and `regression-sync-fetch-add-gcc` campaigns advance the same retirement for five compile-only cases each. Their saved compiler failures replay independently with no runtime baseline prerequisite. [SYNC cutover qualification](../sync-native-cutover/README.md)

## Local cutover disposition

The isolated local package covers **87 tracked cases** on Linux ARM64 GCC
13.3. It uses native schedules, Results, Submit tests and the local Docker
session CLI. The package excludes the CGI and Perl paths in the inventory.
Its dashboard returns `404` for all 21 Classic CGI endpoints.

| Scope | Disposition and evidence |
| --- | --- |
| `Regression/sync` | All 81 tracked C cases are cut over across three native schedules with no duplicates. The 71-case batch includes both compare-and-swap families and the synchronization barrier. [Batch qualification](../sync-native-cutover/remaining-sync-result.json) |
| `Regression/fe`, `Regression/wopt` | Cut over `bug585_case1.c`, `bug585_case3.c` and `bug707.c` with their original compile-only settings. [FE evidence](../sync-native-cutover/frontend-result.json) · [WOPT evidence](../sync-native-cutover/wopt-result.json) |
| `Regression/lno` | Keep the previous two-test native schedule and add `bug15855_case1.c` as a separate schedule. Its comparison replay reads the original tracked master. [Runtime evidence](../lno-native-cutover/extra-case-result.json) |
| Remaining Classic compiler suites | Preserve the Classic routes for Open64-specific flags and diagnostics, C++ or Fortran toolchains, 32-bit profiles, and OpenMP baselines. The stock `cti_regression.opt` targets Open64 on Linux SLES x86-64 through dTM. Those settings have a separate cutover authority from the local ARM64 GCC profiles. |
| `Applications/gsl-1.14` and `Applications/hmmer-2.3.2` | Keep their compatibility route. The tracked GSL source tar is 17,745,920 bytes, above the native input packet's 8 MiB limit. HMMER's `make check` invokes the Perl `testsuite/sqc` interpreter. These are real application dependencies beyond the qualified native make-wrapper fixtures. |
| `Perf/ex1`, site SCM and Classic pool operations | Keep the site-owned compatibility routes. The performance wrapper uses `MACHID=hp` and the reference inputs. SCM remastering, site schedule controls, and Classic pool administration have the separate ownership and qualification requirements below. |

The local rollback rehearsal restores the previous package and reopens a
candidate failure from the shared store. It checks the journal, original
baseline and retained objects. An operator can switch one named schedule by
changing its timer and keeping the prior launcher and results available.
B02 verification remains on the separate computer. [Rollback evidence](package-result.json)

## What can move to the native dashboard

| Classic workflow | Qualified native path | Boundary for retirement |
| --- | --- | --- |
| Schedule and failure pages, caches and per-test details | Register a structured schedule and a frozen Classic failure/cache capture. The dashboard serves schedule filters, grouped failures, log/options/artifact downloads, case details and links back to the failure summary. Use the Results view for live compile, run and compare status. | When a site still authors schedules in Classic format, the Python `tools/export-classic-schedule` reads supported declarative records; executable site definitions use the retained Perl reader. Replace the source with the site's registered schedule or keep the exporter in the compatibility service. Existing failures need a capture with their source, logs and artifacts. [Schedule](../classic-schedule/README.md), [native links and caches](../classic-native-navigation/README.md), [details](../classic-details/README.md), [progress](../run-progress/README.md) |
| Schedule review and submission | Schedule review resolves an approved native plan and submits it through the normal launcher. | Classic `start_tests.cgi`, its mail and site role checks, and ad hoc deployed schedule administration remain on the Classic service where used. Qualify the site's registered plans from the schedule and confirm operator roles before switching its links. [Schedule action](../classic-native-actions/README.md) |
| Known failures | Import eligible captured notes into the native editable store. Review grouping, annotations and filtering with the retained raw results. | Classic `update_known_failures.cgi`, `update_all_known_failures.cgi` and `update_cache.cgi` still serve Classic pages and can be invoked by a site. Reconcile the final import and switch the authoritative editor once per site. Sites running `bin/www/update_cache.pl` on a timer can migrate to `bin/www/update_cache.py`; complex executable site formats retain the Classic fallback. [Annotations](../classic-annotations/README.md) |
| Rerun, baseline promotion and debugging | Rerun a trusted registered plan. Review and stage eligible plain, filtered, compiler-diagnostic and linker-diagnostic masters through Git. Download the bundle for independent replay or open an enrolled debugging session. | Unregistered packages or incomplete evidence remain inspectable when files are available. Classic reruns that depend on mutable options, in-place RCS/SVN remastering and externally configured Terminal enrollment need explicit site handling. Browser handoff and seeing a retained URI do not validate a deployed Terminal integration. [Reruns](../classic-native-rerun/README.md), [batch promotion](../classic-batch-promotion/README.md), [filtered promotion](../classic-filtered-promotion/README.md), [diagnostics](../classic-diagnostic-promotion/README.md), [debugging access](../../doc/guide/debugging-sessions.md) |
| Add tests and browse type/option help | Review changes against a configured Git suite and enroll via the normal catalog. | Keep `addtest.cgi` and its SCM helpers with any live Classic repository until the site explicitly migrates its source of truth. Classic option/result reference endpoints already use Python behind their CGI URLs. Match the site's published links and permissions when switching. [Git enrollment](../git-adoption-dashboard/README.md), [registry CGI](../registry-cgi/README.md) |
| dTM and the web command gateway | The isolated Java scheduler pilot with Python client/worker runs two registered cases concurrently, targets one case for cancellation and collects independent evidence. | `dTMState.php` still calls `dtmcmd.cgi` for Classic pool operations. `bin/www/webserver_run.pl` still calls the old gateway. Inventory the deployed operators' actions and qualify only named, bounded operations through registered providers before retiring any gateway or Classic pool endpoint. [Two-slot pilot](../cutover-followup/README.md), [dTM deployment](../../doc/guide/distributed.md) |

`chk_test_errors.cgi` and `cti-session-identity.cgi` serve the opt-in Classic browser bridge. `get-file.cgi` and `get-options-file.cgi` use the scoped Python artifact implementation. [Registered triage logs and grouped reports](../../doc/audits/classic-web-cutover.md) have moved to React. The original 21-URL inventory remains the reference for package exclusion checks. The document-variation hook uses registered build pairs when configured and the general file reader on older sites. The native dashboard serves its own authorized, captured artifacts. Check access to scheduled logs, options, debug bundles and identity links before taking a site's CGI routes out of service. [Bridge setup](../../doc/guide/debugging-sessions.md#enable-the-existing-cti-dashboard), [artifact CGI](../artifact-cgi/README.md)

## Why production Perl and CGI are still present

The [historical source inventory](inventory.json) records 147 production infrastructure files, including 21 CGI endpoints (14 use Perl), 33 Perl modules and six Perl programs outside the usual file extensions. It lists symlink aliases separately, including the `www/bin` link. It excludes archived validation copies, Markdown documentation and third-party suite source. Static references for CGI, Perl modules and Perl programs cover literal basenames and simple Perl imports in infrastructure and suite option/configuration files. They include parsers that recognize old links. Deployed bookmarks, service timers, dynamic dispatch and external scripts require a site ownership and usage check.

- The native catalog can still opt into `cti/adapters/legacy_options.pl` for a trusted Classic options file. That reader imports `CTI_lib.pm`, which in turn uses dTM configuration. Convert each campaign to approved literal native options and compare case selection, commands, verdicts and baseline hashes. The isolated package qualified here uses no Perl interpreter and leaves that compatibility path in the checkout. [Native release and legacy reader](../perl-free/README.md), [dynamic option qualification](../cutover-followup/README.md)
- Stock `TM.pl`, its regression/application/script drivers, and suite hooks under `Scripts/utils` still implement contracts used by the Classic manager. `TM.py` qualifies local regression runs and reads source-backed options for its declared scope. Python-first helpers still have Classic callers, for example `scriptDriver.pm` imports `refineTestList.pm`. Confirm the caller uses the Python path for the campaign and qualify its full harness before removing the fallback. [Local Test Manager](../../doc/guide/running-tests.md), [script selection](../classic-script-selection/README.md)
- `CTI_lib.pm` and `TestInfo.pm` are shared by Classic reports, the schedule exporter and web tools. `DTM_lib.pm` is shared by the Classic scheduler and its worker, machine-lock and log-maintenance tools. Use `configure.py` for Classic configuration. The [Perl entry retirement record](../../doc/audits/perl-entry-retirement.md) documents the retired commands, the archived oracle, and the binary compatibility aliases. Check actual operator commands and scheduled tasks when upgrading a deployed Classic site. [Configurator](../configurator/README.md), [dTM log maintenance](../dtm-log-maintenance/README.md)

Use the [Classic shell audit closeout](../../doc/audits/classic-shell-audit.md#closeout-after-pr-97) to record which shell paths the campaign still uses and which can be retired.

## Cut over and restore one campaign

1. Record the campaign owner, deployment routes and scripts in use, authority for test sources and baselines, exact native and rollback releases, and an operator who can restore the previous setup. Choose a clean Git-owned campaign and qualify its selected cases, commands, verdicts, baseline digests and debugger handoff. Include any application hooks or compare filters that the campaign actually uses. [Campaign retirement ledger](../../doc/guide/legacy-migration-priorities.md#b13-campaign-retirement-ledger)
2. Preserve the current package, launcher configuration and a site-approved snapshot of its private results store. Install the candidate in a separate root using the matching archive and SHA-256. Check submission, local publication, the dashboard and opening a saved failure on a copy of the store before redirecting users. Verify that the prior package can read this store after a candidate run.
3. On an approved cutover, stop the old dashboard and point the launcher to the candidate. Keep recorded Classic links and the original store recoverable until the operators have qualified their actual workflows. To roll back, stop the candidate and repoint the launcher to the preserved previous release with the same store when compatibility has been verified. If it has not, retain the candidate store separately and use the known compatible snapshot with the prior release. Keep candidate attempts available for inspection and recovery.
4. Record the site verification and sign-off for each retired route, consumer and compatibility reader. Unassigned sites or still-used Classic options, mail, SCM and pool actions retain their compatibility deployment. B02 live verification stays on the verification computer.

For example, after stopping the dashboard and checking store compatibility, repoint the launcher to the selected release directory, reusing the original launcher and store paths.

```sh
python3 /absolute/path/to/setup-opencti --checkout /absolute/path/to/selected-release \
  --install-dir /absolute/path/to/laptop --state-dir /absolute/path/to/state
/absolute/path/to/laptop/start-dashboard
```

## Reproduce with isolated local copies

From the repository root, use the cached [Phase 0 legacy image](../../doc/guide/phase0-legacy-capture.md) and [B06 ARM64 image](../regression-suite/README.md). The first command builds two temporary packages from the pinned previous Git revision and current worktree. It verifies checksum rejection, reads a saved comparison failure on both dashboards, switches the same launcher back, and replays that failure with the previous package. It fingerprints the journal, head and retained evidence objects across launcher switches and replay. It uses Docker with networking disabled and keeps its installs, bundles and results under a disposable directory.

```sh
python3 -B validation/classic-cutover-closeout/check.py
python3 -B validation/classic-cutover-closeout/inventory.py
```

With the web dependencies installed and the validation images cached, run `CTI_CHROME_PATH=/absolute/path/to/chromium python3 -B validation/classic-cutover-closeout/qualify.py` to replay the local dashboard, dTM and portable-session checks. [Qualification evidence](qualification.json)

Set `CTI_CLASSIC_CUTOVER_STOCK` and `CTI_CLASSIC_CUTOVER_NATIVE` to cached compatible ARM64 image IDs to override the defaults. This qualifies locally built archives and the identified campaign. Publication, production route switches and site consumer approval remain site or release actions.
