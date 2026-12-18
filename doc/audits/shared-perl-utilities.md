# P1 shared Classic utilities

The [remaining Perl inventory](remaining-perl-audit.md#p1-selective-shared-dependency-migration)
identified these nine shared paths. This batch starts at
`e01d3ecaef7f95f0d3b9e29eae6ab95a69a74231`, the merge of PR #105.

| Previous implementation | Current primary implementation | Remaining compatibility route |
| --- | --- | --- |
| `Scripts/utils/stageCompareWorkspace.pl` | `Scripts/utils/stageCompareWorkspace.py` | Archived recipe/image |
| `bin/genTestLog` (Perl) | `bin/genTestLog` (Python) | Same executable name |
| `Scripts/limit.pl` | `Scripts/limit.py` | `Scripts/limit` shell forwarding entry for saved recipes |
| `Scripts/killtree.pl` | `Scripts/killtree.py` | Archived recipe/image |
| `Scripts/real_hardware_scripts/dan_limit.pl` | `Scripts/real_hardware_scripts/dan_limit.py` | Older HP-UX workers without Python 3.9 |
| `Scripts/utils/buildAuxiliaryModules.pl` | `Scripts/utils/buildAuxiliaryModules.py` | Historical stock hook option resolves to Python |
| `bin/gmake` (Perl) | `bin/gmake` (Python) | Same executable name |
| `tools/export-classic-schedule` (Perl) | `tools/export-classic-schedule` (Python) | `tools/export-classic-schedule.pl` for trusted executable site definitions |
| `bin/www/update_cache.pl` | `bin/www/update_cache.py` | Retained updater for trusted executable site definitions |

All nine have Python primary implementations and their confirmed caller
routes select Python. Six old Perl implementations are retired. Three
compatibility implementations remain to support existing site-owned
executable definitions and historical worker environments. The production
Perl implementation count decreases from 117 to 111. The native package
continues to use its Perl-free contracts.

## Failure replay and reporting

The Classic comparison generator invokes the Python workspace stager for
custom alternate comparisons. The stager copies the saved unit's regular
files, including dereferenced regular-file links, into a private directory.
It preserves executable bits, prevents copying prior replay directories,
skips directory loops and external directory links, and leaves the original
source and baseline untouched.

The Python `genTestLog -w WORKDIR [-l LOG]` reads `TMUnits`, numbered
enumerations, result and cancellation markers and the saved summary header
as data. It preserves partial progress, completed missing-case verdicts,
cancellation, ordered hook reports, existing log modes and the original
report in a relocated copy. An older matching final summary establishes
campaign completion when individual completion markers are absent. The
report is published atomically.

## Lifecycle and auxiliary builds

New option defaults invoke `Scripts/limit.py`. The compatibility
`Scripts/limit` shell entry point forwards its received arguments directly
to Python, including old invocations that explicitly use a shell. The
limiter keeps the Classic seconds/minutes, file-size, quiet, expected
status, signal and process-tree flags. It creates a separate process
session, bounds elapsed execution time, preserves signal/exit-status
conventions, and cleans the selected process tree on timeout or
cancellation. `killtree.py` provides the original numeric signal and PID
interface, process-group selection and dry run. The Linux process
enumerator checks start ticks before signalling.

The real-hardware generator stages the standalone Python benchmark
limiter with the saved remote recipe. It records the original raw wait
status and preserves the elapsed-time and execution failure conventions.
The HP-UX branch stages both implementations and uses Python when the
worker has Python 3.9 or newer. Its Perl fallback preserves older
deployments. Both branches were exercised with isolated mock workers;
actual historical remote operating systems require site qualification.

The Classic meta-driver selects the Python auxiliary build hook for
`TEST_AUXMODDIR`. The hook preserves explicit file order, compiler option
splitting, source symlinks, executable arguments, diagnostics, unit
error reporting and collision checks. The extensionless Python
`bin/gmake` invokes the same Linux `/usr/bin/gmake` used by the Classic
application and profiling callers, with literal argument boundaries.

## Operator schedule/cache bridge

The extensionless exporter and Python schedule, timing and regression
reports now use the declarative Python Classic reader. It recognizes
literal assignments, arrays and hashes, `TestInfo` records and the bounded
option-list loops used by the bundled regression and performance
schedules. The same tool exports schedule JSON and failure JSON v1/v2,
including known-failure annotations, legacy status lists, log hashes and
rerun links. Numeric zero in a schedule loop expands to `0` in options,
compiler settings, workspaces and logs. The reader accepts Data::Dumper
single-hash caches without evaluating them.

Other executable Classic definitions still have a trusted compatibility
route. The Python exporter and cache updater invoke the corresponding
retained Perl reader when their static parser identifies unsupported
syntax. This preserves the existing administrator-run Classic contract.
Native dashboard routes consume registered inert JSON and native
results. The Perl-free release excludes these Classic executable-input
commands.

The Classic CGI cache-refresh command and Python regression comparison
now call `bin/www/update_cache.py`. Its weekday selection, out-of-date
policy, failure tags, diagnostic extraction, old-format cache output
and Perl-compatible cache reader retain the Classic contract. It locks
each daily cache during refresh, backs up the previous bytes and
publishes atomically. The regression report's fresh refresh uses
`--replace` instead of deleting the cache first. Trusted local cache
refresh streams diagnostic logs and preserves diagnostic bytes, including
logs larger than the dashboard's bounded artifact display. The updater
can read a diagnostic symlink whose final target is a regular file with
a single hard link inside the scheduled work directory. It opens the
resolved path component by component without following further links.
The web viewer continues to reject symlinks and enforce its size limit.

New cache directories use mode `0775`. New lock and daily cache files
use `0664` so operators and the CGI account can refresh the same cache
through their shared group. Existing directory permissions remain under
site control. A readable older `0644` lock can be reused on filesystems
that support exclusive locking of a read-only descriptor.

## Qualification and site boundaries

See [compact results](../../validation/shared-perl-utilities/result.json)
and [reproducer commands](../../validation/shared-perl-utilities/README.md).
The verification uses temporary copies of the exact merged pre-batch
Git archive, offline ARM64 Docker fixtures, mock remote workers and
the existing native local regression checks. It exercised real
Classic comparison/auxiliary/build/reporting paths, captured failures
and replay from relocated workspaces. The metadata fixture compared
seven rendered Classic views and cache behavior, including across
calendar and DST changes.

The remaining Perl compatibility implementations address dynamic
site-controlled definitions and historical HP-UX execution. The
current Classic manager, drivers and CGI-specific in-process functions
still have their own migration boundaries. B02 live verification
remains with the verification computer.
