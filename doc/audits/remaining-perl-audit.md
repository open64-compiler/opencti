# Remaining Perl disposition after PR #104

Audit revision: `e514eb87547a94fba1627e947185285682fafef1` (merged `master`, including PR #104).

The supported native release excludes Perl programs, modules and CGI entry
points from its archive and campaign packets. The RC2 release gate previously
verified installation, submission, collection and failure replay with Perl
absent. The remaining source primarily supports Classic installations,
older test harnesses and validation history. This is a static source and
consumer audit. It does not re-run the release gate or B02.
See the [release gate](../../validation/perl-free/README.md),
[RC2 evidence](../../validation/perl-free/rc2-release-gate.json) and
[Classic cutover disposition](../../validation/classic-cutover-closeout/README.md).

## Count by file kind

| Scope | .pl | .pm | Perl CGI | Extensionless Perl | Total |
| --- | ---: | ---: | ---: | ---: | ---: |
| OpenCTI infrastructure | 88 | 33 | 14 | 6 | **141** |
| Vendored HMMER 2.3.2 test suite | 1 | 1 | 0 | 9 | 11 |
| Legacy validation and evidence | 11 | 0 | 7 | 0 | 18 |
| **Total actual Perl paths** | **100** | **34** | **21** | **15** | **170** |

Seven production CGI files and one archived CGI file already use Python and
are excluded from the Perl count. Six symlink paths point to Perl code or
directories containing Perl code. `bin/tm` is the only direct program alias
in this group; it points to `bin/TM.pl`. The other five are directory
aliases (`Scripts/utils/{driverlib,HPT/driverlib,codegen/driverlib}`,
`www/bin` and `www/dtm`). Count physical Git paths once.

## Disposition of 141 infrastructure paths

| Priority | Disposition | Paths | Recommended action |
| --- | --- | ---: | --- |
| P0 | Python successor available | 20 | Reuse the verified Python implementation, migrate callers and aliases, and retire the old Perl path after checking the relevant operator contract. |
| P0 | Retirement candidate | 5 | Confirm site use, then archive obsolete entry points in Git history. Avoid a speculative port. |
| P1 | Shared utility with an identified consumer | 9 | Migrate high-value report, replay, timeout and build utilities where Classic is still in use. |
| P2 | Coupled Classic execution and option infrastructure | 39 | Cut over campaigns using native contracts. Replace only dependencies demonstrated by an active consumer. |
| P2 | Classic web and site administration | 19 | Use the React dashboard and registered provider workflows when the deployment qualifies. Keep any remaining site authority with Classic until cutover. |
| P3 | Site-specific harnesses, filters and comparators | 48 | Migrate selectively when a site establishes a concrete test, tool, input and expected output. |
| P3 | Vendor preprocessor | 1 | Keep the bundled `bin/filepp` while Classic option processing invokes it. Prefer removing the dependency through campaign cutover. |
| | **Total** | **141** | |

The [path-by-path disposition](remaining-perl-disposition.tsv) records all
170 actual Perl paths, their scope, kind, code line count, Python successor
where identified, reference leads and recommended disposition. The 48
specialized paths include 47 programs and the `preprocIterationHook.pm`
module. They cover old compiler warning filters, debugger and DWARF
inspection, HPT/codegen support, profiling, Fortran and performance
operations. There are internal calls in some of these families, and
Classic Add tests can generate a `cycleCompare.pl` selection. A site
confirmation identifies an actual consuming campaign or operator and its
required semantics; selection by arbitrary site options cannot be
established from this repository.

## P0: finish the inexpensive retirements

The 20 paths with identified Python successors form three groups:

| Group | Perl paths | Successor |
| --- | ---: | --- |
| Configuration | 1 | `configure.py` already receives all `configure.pl` arguments. |
| Classic operator commands | 5 | `check_test_times.py`, `generate_SPEC_CTI_options.py`, `get_load_info.py`, `show_regressions.py`, `tm-schedule.py`. |
| Classic dTM | 8 | Corresponding Python client, worker, lock, machine-information, cleanup and log tools. |
| Comparison utilities | 6 | `diffCompare.py` and `HPT/hptDiffCompare.py` plus verdict-specific executable entry points to replace the Perl wrappers. |

These are existing implementation successors. Some still depend on the
Classic framework, and some expose a new operator interface. Preserve
their contracts during caller migration. For example, the `dtm`,
`getlock`, `releaselock` and `tm-schedule` aliases already select Python,
the Java worker launcher chooses `dtm_runUTM.py`, and dTM configuration
chooses `get_sys_info.py`. The Python database cleanup command uses
retention previews and protected run IDs. The Classic filesystem cleanup
command requires its own consumer cutover.

Default error and output comparison names still appear in
`conf/default.conf`, `cti_groups/Regression/tmconfig`, comparator generators
and promotion code. Migrate those together, including recognition of saved
historical recipes. The Perl wrappers currently select the Python comparison
implementations with Perl fallback; the codegen comparator also performs
specialized result-file staging and remains in the site-harness bucket.

The five retirement candidates are `Scripts/drivers/dummy.pl`,
`Scripts/remove_norecovery_option`, `bin/ckill`,
`bin/www/compare_cache.pl`, and `Scripts/utils/display-test.pl`. They have
no identified active bundled caller in this scan. Check external driver
selection and operator commands, including old cache comparison and
option inspection, before retiring them.

## P1: selective shared dependency migration

| Batch | Paths | Why migrate |
| --- | --- | --- |
| Saved failure and report handling | `Scripts/utils/stageCompareWorkspace.pl`, `bin/genTestLog` | Protect alternate comparator replay and preserve regenerated reporting for saved Classic campaigns. |
| Worker lifecycle | `Scripts/limit.pl`, `Scripts/killtree.pl`, `Scripts/real_hardware_scripts/dan_limit.pl` | Preserve timeout, process-tree cancellation and remote execution status; retire the extensionless shell dispatcher `Scripts/limit` with the Perl pair when verified. |
| Application builds | `Scripts/utils/buildAuxiliaryModules.pl`, `bin/gmake` | Preserve automatically selected auxiliary builds, application arguments, and diagnostics. |
| Classic operator bridge | `tools/export-classic-schedule`, `bin/www/update_cache.pl` | The migrated Python operator/report tools still invoke Perl for trusted schedule/cache data. Replace the consumers with structured schedules and retained-result refresh or preserve their specific Classic contracts. |

These nine paths are distinct from the P0 paths. P0 and P1 therefore
identify 34 infrastructure paths with a concrete exit route, subject to
consumer verification. The remaining 107 paths can be handled through
campaign cutover or selective qualification. The count is a backlog
boundary, rather than a claim that all 34 are immediately removable.

## P2/P3: stop general-purpose translation after the useful batches

The 39 core paths include `TM.pl`, the regression, application and script
drivers, driver/shared modules, `CTI_lib.pm`, `TestInfo.pm`, `DTM_lib.pm`
and the legacy-options adapter. Four driver modules and `tmUtilities.pl`
already have Python helper implementations with remaining Perl callers.
`TM.py` covers a declared local-regression scope. Classic scheduling,
dynamic Perl option evaluation, application and scripted suite behavior
still require their own cutover qualification.

The 19 CGI/administration paths include the legacy dTM web gateway, source
check-in, in-place remastering, cache/known-failure editors and the Classic
browser bridge. React provides the qualified native workflows. A live
Classic site may retain separate SCM, cache or authorization contracts.

After the [P1 utility batch](shared-perl-utilities.md), the
[P2 Classic failure batch](../../validation/classic-failure-tools/README.md)
migrated four confirmed report callers to Python. The daily cache refresh,
both annotation editors and the cross-schedule importer now use the Python
cache and annotation rules. This leaves 15 Classic web administration
implementations in Perl. The counts above describe the original audit.

The [next P2 triage batch](../../validation/classic-triage/README.md) replaces
the summary, case details, rerun and remaster CGI programs at their existing
URLs. This reduces production Perl implementations from 107 to **103** and
leaves **11 of 19** Classic web administration paths in Perl. The site worker
and repository helper retain their separate execution responsibilities.
[Deployment and operator permissions](../guide/installation.md#classic-failure-triage-and-operator-actions)

The [web cutover](classic-web-cutover.md) retired `bucketize.cgi` with both
of its shell helpers, leaving 102 original production Perl implementations
and 10 of the original 19 web administration paths. The current inventory
counts 19 CGI endpoints across both languages. These totals measure different
things. Implement missing web features in React and Python APIs. Reserve any
new CGI port for a demonstrated active deployment requirement.

The audit also found interpreter dependencies outside the Perl inventory.
`configure.py` checks Classic Perl modules and configures shebang paths.
The native catalog has a legacy-options admission path, and the
compatibility regression adapter can invoke `/usr/bin/perl` for `.pl`
helpers. Python Classic scheduling and reporting still use Perl schedule
export and cache operations. `bin/TM.py` and the native release use their
declared native contracts. Retiring the old filenames alone would leave
these Classic dependencies in place.

The 11 vendored HMMER test files belong to the bundled upstream application
test distribution. The 18 validation files consist of 13 frozen evidence
paths and five legacy validation entry points. Preserve frozen evidence
bytes. When the last Classic dependency retires, move the remaining
qualification controls to an explicitly historical validation scope or
retain them in Git history.

## Audit method

The sweep uses Git blobs and the exact merged revision above, rather
than case-insensitive checkout file contents. It inventories
`.pl`, `.pm`, `.cgi` and Perl shebangs, checks actual first-line
interpreters, and inspects the non-shebang Perl programs separately.
It scans infrastructure, Java and web source, embedded generated
commands, and bundled test options for literal basename and module
import references. Comments, recognition of historical paths, test
fixtures and Python successor aliases are treated as reference leads,
not proof of runtime usage. Independently configured timers, deployed
web services, remote workers and private site options require separate
consumer confirmation. No runtime tests or pruning were performed.
B02 remains with the verification computer.
