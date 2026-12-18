# P0 Perl entry-point retirement

The [remaining Perl audit](remaining-perl-audit.md) identified 20 existing
Python successors and five retirement candidates at revision
`e514eb87547a94fba1627e947185285682fafef1`. This batch removes 24 Perl
implementations while preserving four filenames as executable Python
symlinks. Twenty paths disappear from the source tree. The system
information probe remains as one qualified exception.

| Disposition | Count |
| --- | ---: |
| Retire old path and use Python | 15 |
| Preserve binary entry path as Python symlink | 4 |
| Retire unused candidate | 5 |
| Retain platform-dependent implementation | 1 |
| **Reviewed** | **25** |

The source audit counted 141 production Perl files before this batch. After
the removal of 24 implementations, 117 remain, including the 33 production
Perl modules and 14 Perl CGI endpoints. The four Python aliases have Perl
filename suffixes and are excluded from the implementation count. The 11
vendor and 18 legacy validation/evidence Perl paths remain in their original
scope.

## Operator command changes

| Old command | Supported command | Disposition |
| --- | --- | --- |
| `configure.pl` | `configure.py` | Removed |
| `bin/check_test_times.pl` | `bin/check_test_times.py` | Removed |
| `bin/generate_SPEC_CTI_options.pl` | `bin/generate_SPEC_CTI_options.py` | Removed |
| `bin/get_load_info.pl` | `bin/get_load_info.py` | Removed |
| `bin/show_regressions.pl` | `bin/show_regressions.py` | Removed |
| `bin/tm-schedule.pl` | `bin/tm-schedule.py` | Removed |
| `dtm/bin/dtm.pl` | `dtm/bin/dtm.py classic` | Removed |
| `dtm/bin/getlock.pl` | `dtm/bin/getlock.py` | Removed |
| `dtm/bin/releaselock.pl` | `dtm/bin/releaselock.py` | Removed |
| `dtm/bin/dtm_runUTM.pl` | `dtm/bin/dtm_runUTM.py` | Python symlink |
| `dtm/bin/dtm_killPS.pl` | `dtm/bin/dtm_killPS.py` | Python symlink |
| `dtm/bin/recycle_logs.pl` | `dtm/bin/recycle_logs.py` | Python symlink |
| `dtm/bin/cleanup_by_day.pl` | `dtm/bin/cleanup_workdirs.py` for Classic scratch; `dtm/bin/cleanup_by_day.py` for native results | Python symlink to scratch cleaner |
| `dtm/bin/get_sys_info.pl` | `dtm/bin/get_sys_info.py` for rebuilt Linux/macOS monitor | Retained for old binaries and historical OS coverage |
| `Scripts/utils/diffCompare.pl` | `Scripts/utils/diffCompare.py` | Removed |
| `Scripts/utils/errDiff.pl` | `Scripts/utils/errDiff.py` | Removed |
| `Scripts/utils/outDiff.pl` | `Scripts/utils/outDiff.py` | Removed |
| `Scripts/utils/HPT/hptDiffCompare.pl` | `Scripts/utils/HPT/hptDiffCompare.py` | Removed |
| `Scripts/utils/HPT/hptErrDiff.pl` | `Scripts/utils/HPT/hptErrDiff.py` | Removed |
| `Scripts/utils/HPT/hptOutDiff.pl` | `Scripts/utils/HPT/hptOutDiff.py` | Removed |

The current source of the Java task control, pool cleanup, log recycler and
load monitor already selects Python names. Bytecode inspection found
`UnitTask.class`, `Pool.class`, `PerfTask.class`,
`TestMachineMonitor.class` and `dTMServer.class` still launch the old
executable names. Three shipped Linux load-daemon binaries still name
`get_sys_info.pl`. They are compatibility consumers. Deploy the four
symlinks together with their targets, and rebuild the shipped binaries
before removing their aliases. The Perl system-information implementation
also handles HP-UX, SunOS and Cygwin. The current Python probe provides the
Linux/macOS contract. Requalify other platforms before removing that
implementation.

The older Java log-maintenance invocation omits its XML option; the Python
recycler reads the configured `DTM_CONF` when no explicit option is given.
The current rebuilt Java invocation supplies its XML path explicitly.
A Classic scratch alias operates on named directories. Native database
cleanup requires its state directory and the protected-result preview/apply
contract.

New Classic configuration and native options select Python stock comparison
names. The Classic resolver maps only the six exact historical stock
comparator paths to the Python executables. The compatibility adapter
chooses the available stock implementation in the pinned worker. Bundled
regression options retain historical identifiers so older pinned Classic
images can still use them. The stock native-only output comparator
recognizes both spellings and uses its existing native comparison phase.
Codegen, disassembly and perennial comparison callers use Python directly.
Historical saved evidence keeps its original commands and baseline. Reopen it
with its recorded image or the matching archived framework.

The existing Python operator replacements still use some Classic
dependencies. `show_regressions.py` needs the Classic cache updater and the
schedule exporter; timing reports and Classic scheduling need the exporter.
The full Classic configurator checks Perl modules for the remaining Classic
runtime. These dependencies are covered by the P1/P2 dispositions rather
than this entry-point batch.

## Removed retirement candidates

The tracked caller review and accessible local configuration scan identified
no active selections of the following paths. The original bytes are
available in the [pinned archive](https://github.com/open64-compiler/opencti/tree/e514eb87547a94fba1627e947185285682fafef1).

- `Scripts/drivers/dummy.pl` (example stub driver).
- `Scripts/remove_norecovery_option` (HP compiler option rewrite).
- `Scripts/utils/display-test.pl` (standalone Classic option inspection).
- `bin/ckill` (old process-tree termination).
- `bin/www/compare_cache.pl` (standalone Classic cache comparison).

The local scan covered 56,859 accessible configuration-like files, with
no candidate-name matches. The local user's crontab had no matches. External
options, timers, bookmarks and service definitions remain site-owned.
Deployments using one of these old commands can retain the prior Git
revision until their operator workflow has moved.

## Verification and observed differences

The [compact validation record](../../validation/perl-retirement/result.json)
summarizes the local and isolated ARM64 checks. The archived comparator,
configuration, operator and dTM programs are obtained from pinned Git
snapshots in disposable directories. The fixtures retain the original
master files, logs, modes and replay evidence. Targeted cancellation uses
only processes created by the fixture. The checksum-verified native release gate
also passed on a local controller and worker without Perl, including
dashboard submission, failure collection and private-session replay.

Two historical behaviors differ from the current Python implementations.
The archived scratch cleanup references the unavailable `Test_lib::epochsecs`
namespace. Its Python replacement selects aged scratch entries, protects
keep lists and leaves external symlink targets intact. The archived
fixed-column process listing parser can omit target descendants or the root
on modern Linux. The Python replacement identifies the complete selected
process tree and cancels the disposable parent and child. Neither historical
defect is required for parity.

The retained system probe is outside the locally qualified legacy OS
scope. B02 live verification remains with the verification computer.
