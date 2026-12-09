# Legacy functionality migration audit

[Documentation home](index.md)

[Printable PDF](../../output/pdf/legacy-modernization-audit.pdf)

Audited on December 8, 2026 against OpenCTI commit `15f5ffdcfa700d4be03692c2053108fc336281f4`. The fetched `origin/master` matched this revision. This is a static source audit, with no compiler, Docker, runtime or GPU verification on this MacBook. Decisions below are deliberately **undecided**; this report does not authorize migration or retirement.

## Findings

The Python/TypeScript system covers the central retained-results and debugging workflow, but does not reproduce the whole legacy infrastructure. This audit identifies **47 migration decisions**: **16 missing**, **24 partial**, and **7 legacy-dependent** contracts. These are feature groups, not counts of failed tests. A missing feature can be an intentional release-scope decision, particularly site-specific dTM, SVN or vendor integrations.

- **Missing:** no native equivalent was found for the described contract.
- **Partial:** a native replacement exists, with the specific limits described below.
- **Legacy-dependent:** the workflow needs old/external utilities or a compatibility route; generic script execution alone does not implement its semantics.

The highest-impact candidates for evaluation are compiler diagnostic comparison, custom output oracles, regression hooks/auxiliary modules, multi-iteration/PGO, compiler core/automatic-triage capture, realistic resource/dataset limits, reusable known-failure signatures, remaster approval, and general scheduling. Specialized vendor suites and obsolete platforms should be decided from actual organizational usage.

## Scope and method

The pinned Git tree contains 319 legacy infrastructure paths under `Scripts`, `bin`, `lib`, `conf`, `dtm`, `cti_perf`, `cti_regression`, `www`, plus `configure.pl`. Source families include Perl, shell, Java, C, PHP, CGI, make/configuration files and paired compiled/media artifacts. Modern comparison covers 80 paths under `cti`, `tools` and `web`, including handwritten JavaScript as well as Python and TypeScript. Compatibility code is classified separately from a Perl-free replacement.

The bundled `cti_groups` tree contains 2328 paths. This audit additionally inventories 27 suite-integration candidates: tmconfig files, application/performance make wrappers, performance helper paths and script/option/schedule files. C/C++/Fortran application algorithms and output masters are test payload; migrating the framework does not imply rewriting those programs in Python. Existing validation evidence and parity documents were used as corroboration, not substituted for implementation traces or treated as fresh runtime proof.

The analysis follows entry points through option resolution, recipe construction, execution, collection, dashboard/API actions and administration. Explicit rejection branches are stronger evidence than a name search. For specialized utilities, the old tool's contract is compared with native adapter and route capabilities; absence findings mean no equivalent was found in this pinned source tree, not a mathematical proof that no composition of user scripts could implement it.

Supporting files:

- [Machine-readable decision list](../audits/legacy-modernization-findings.json): descriptions, exact source anchors and undecided migration questions.
- [Full scoped file inventory](../audits/legacy-modernization-source-inventory.json): Git modes/object IDs, legacy files, suite integrations and modern files. Enumeration is not a per-file semantic equivalence certificate.
- [All registered test-option names and lexical native references](../audits/legacy-option-lexical-coverage.tsv): lexical references are navigation aids, not coverage claims. An accepted, stored or displayed option can have no execution effect. Conversely, dynamic key construction can implement an option without spelling its complete name.
- [Existing release parity limits](../../validation/phase6/parity.md) and [Perl-free packaging boundary](../../validation/perl-free/README.md).

## Functionality already present

The audit does **not** classify the following as wholly missing:

- Bounded regression compilation/link/run/exit checks, negative compile/link/runtime expectations, basic FC command generation, and application/script recipes with supported harness contracts.
- Pinned input/baseline objects, result journal/projection/recovery, managed retention and available-evidence collection.
- Failed-attempt artifacts, independent preserved Docker sessions, saved environment and dashboard-to-Terminal access; supported portable captures can preserve declared symlink closure.
- Run matrix, All tests, filters/pagination, scoped reference/trend comparison, grouped text exports and exact-attempt known-failure annotation history.
- Git enrollment preview/apply/rollback, native installation, and bounded local CPU/DSL schedules.
- Persistent SSH/Slurm H20 submission/reservation, status/cancellation, collection retries and replay. This MacBook has not runtime-verified them.
- Registry/display support for legacy result names. Displaying a tag is not implementation of every specialized oracle that originally produced it.

The source-checkout compatibility route can still read stock options through Perl and invoke some legacy helpers. `native_only`/Perl-free execution has stricter boundaries. Therefore a successful compatibility workflow does not establish that Perl can be removed from that workflow.

## Decision index

| ID | Area | Functionality to evaluate | Status |
| --- | --- | --- | --- |
| [LG01](#lg01) | Harness | Full option language and selection semantics | legacy-dependent |
| [LG02](#lg02) | Harness | Multi-iteration tests and per-iteration controls | missing |
| [LG03](#lg03) | Harness | Regression hooks and shared auxiliary modules | partial |
| [LG04](#lg04) | Harness | Compiler diagnostic golden files and error filters | missing |
| [LG05](#lg05) | Harness | Custom runtime comparison and ordered filters | legacy-dependent |
| [LG06](#lg06) | Harness | Automatic compiler triage and keep-directory generation | missing |
| [LG07](#lg07) | Harness | Core-file collection and core-based result checks | partial |
| [LG08](#lg08) | Harness | Full Fortran and assembler test profiles | partial |
| [LG09](#lg09) | Harness | General compiler and execution-platform profiles | partial |
| [LG10](#lg10) | Harness | Shared-library targets and legacy linker selection | partial |
| [LG11](#lg11) | Harness | Full suite environment and resource settings | partial |
| [LG12](#lg12) | Harness | Large suites, datasets and artifact streams | partial |
| [LG13](#lg13) | Harness | Native submission of link-rich and case-sensitive trees | partial |
| [LG14](#lg14) | Harness | Custom unit drivers and external UTM delegation | missing |
| [LG15](#lg15) | Specialized tests | SPEC speed/rate and real-hardware performance campaigns | missing |
| [LG16](#lg16) | Specialized tests | Cycle and initiation-interval performance oracles | missing |
| [LG17](#lg17) | Specialized tests | DWARF, debug strings, line tables, macros and unwind checks | missing |
| [LG18](#lg18) | Specialized tests | Debugger-driven variable/symbol tests and simulator testing | missing |
| [LG19](#lg19) | Specialized tests | ABI, codegen .z and disassembly harnesses | legacy-dependent |
| [LG20](#lg20) | Specialized tests | Commercial suite support adapters | legacy-dependent |
| [LG21](#lg21) | Specialized tests | Unicomp Fortran collectors and result interpretation | legacy-dependent |
| [LG22](#lg22) | Specialized tests | Profile-guided optimization and flow-data lifecycle | missing |
| [LG23](#lg23) | Specialized tests | IR-to-C round trips and runtime-checking protocols | legacy-dependent |
| [LG24](#lg24) | Specialized tests | CodeAdvisor and specialized compiler report checks | legacy-dependent |
| [LG25](#lg25) | Scheduling and operations | General distributed CPU unit scheduling | missing |
| [LG26](#lg26) | Scheduling and operations | Machine pools, health and administrative controls | missing |
| [LG27](#lg27) | Scheduling and operations | Group/user cancellation, rescheduling and server handoff | partial |
| [LG28](#lg28) | Scheduling and operations | General performance reservation policies | partial |
| [LG29](#lg29) | Scheduling and operations | Historical runtime ordering | missing |
| [LG30](#lg30) | Scheduling and operations | Full campaign schedule configuration | partial |
| [LG31](#lg31) | Scheduling and operations | Completion and administrative email | missing |
| [LG32](#lg32) | Enrollment and baselines | Non-Git source-control workflows | missing |
| [LG33](#lg33) | Enrollment and baselines | General remaster and golden-file approval | partial |
| [LG34](#lg34) | Enrollment and baselines | Interactive test enrollment form | partial |
| [LG35](#lg35) | Dashboard | Full legacy run-matrix controls and presentation | partial |
| [LG36](#lg36) | Dashboard | Legacy setup/stale/cache-administration states | partial |
| [LG37](#lg37) | Dashboard | Cumulative campaign timing and elapsed-time reports | partial |
| [LG38](#lg38) | Dashboard | Legacy bucket/filter/order combinations | partial |
| [LG39](#lg39) | Dashboard | Normalized-message and independent-schedule comparisons | partial |
| [LG40](#lg40) | Dashboard | Known-failure rules that match future attempts | partial |
| [LG41](#lg41) | Dashboard | Bulk known-failure maintenance and cross-schedule import | missing |
| [LG42](#lg42) | Dashboard | Legacy ASCII/bucket report formats | partial |
| [LG43](#lg43) | Dashboard | File tail/filter/refresh and alternate-master inspection | partial |
| [LG44](#lg44) | Dashboard | Full start/rerun selection and override workflow | partial |
| [LG45](#lg45) | Dashboard | General web command execution | missing |
| [LG46](#lg46) | Migration and maintenance | General historical campaign/log import | partial |
| [LG47](#lg47) | Migration and maintenance | Global temporary-directory and legacy daemon maintenance | partial |

## Detailed contracts and evidence

### LG01

**Full option language and selection semantics — legacy-dependent.**

Legacy behavior: Hierarchical shell-evaluated .opt files, option preprocessing, qualified/iteration overrides and selection aliases.

Native coverage and gap: Native resolver accepts literal assignments and a bounded tmconfig grammar; nested aliases and some legacy selections are rejected. Source-checkout stock/trusted option reading invokes legacy Perl in Docker; Perl-free releases omit that path.

Decision: Keep dynamic configuration, or convert supported sites to declarative data? **Undecided.**

Legacy evidence: [Scripts/drivers/lib/customizeOptions.pm:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/drivers/lib/customizeOptions.pm#L1), [bin/filepp:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/bin/filepp#L1).

Native evidence: [cti/adapters/regression_catalog.py:66](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/regression_catalog.py#L66), [cti/adapters/regression_catalog.py:133](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/regression_catalog.py#L133), [cti/native_catalog.py:74](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/native_catalog.py#L74).

### LG02

**Multi-iteration tests and per-iteration controls — missing.**

Legacy behavior: Repeated builds/runs with iteration-specific options and scripts.

Native coverage and gap: Regression native resolution rejects MULTIPLE_ITERATIONS except empty/1; application/script paths reject configured iterations.

Decision: Are multi-pass optimization and repeated test protocols required? **Undecided.**

Legacy evidence: [Scripts/drivers/lib/generateMetaScript.pm:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/drivers/lib/generateMetaScript.pm#L1), [Scripts/drivers/lib/regressionDriver.pm:336](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/drivers/lib/regressionDriver.pm#L336).

Native evidence: [cti/adapters/regression_catalog.py:275](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/regression_catalog.py#L275).

### LG03

**Regression hooks and shared auxiliary modules — partial.**

Legacy behavior: Pre-compile/run/iteration hooks and once-per-unit auxiliary module builds, including language support modules.

Native coverage and gap: Regression recipe explicitly rejects the listed hooks and TEST_AUXMODDIR. Application setup/run generators and script invokers exist, so hooks are not universally absent.

Decision: Which hook contracts and auxiliary build graphs must become native? **Undecided.**

Legacy evidence: [Scripts/utils/buildAuxiliaryModules.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/buildAuxiliaryModules.pl#L1), [Scripts/drivers/lib/regressionDriver.pm:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/drivers/lib/regressionDriver.pm#L1).

Native evidence: [cti/adapters/native_regression.py:141](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/native_regression.py#L141), [cti/adapters/native_wrappers.py:15](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/native_wrappers.py#L15).

### LG04

**Compiler diagnostic golden files and error filters — missing.**

Legacy behavior: CT_DIFF, optimization-level gating, error filters and qualified compiler-output masters.

Native coverage and gap: Negative compile exit checks exist; ordinary CT_DIFF is rejected and negative compile returns before diagnostic comparison. Native exit checking is not the compiler-message oracle; CT_CHECK_EXIT=false is also explicitly rejected.

Decision: Which compiler diagnostics must match golden output? **Undecided.**

Legacy evidence: [Scripts/drivers/lib/regressionDriver.pm:236](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/drivers/lib/regressionDriver.pm#L236), [Scripts/utils/errDiff.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/errDiff.pl#L1).

Native evidence: [cti/adapters/native_regression.py:167](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/native_regression.py#L167), [cti/adapters/native_regression.py:185](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/native_regression.py#L185).

### LG05

**Custom runtime comparison and ordered filters — legacy-dependent.**

Legacy behavior: Per-test comparator programs and ordered output filtering, including suite-specific normalization.

Native coverage and gap: Perl-free regression output comparison supports the default outDiff meaning through diff -w and rejects custom comparators/OUTPUT_FILTERS. Compatibility mode can invoke retained legacy utilities. A captured non-Perl script can implement its own oracle, but no automatic replacement of these utilities exists.

Decision: Which comparator/filter contracts should be ported and registered? **Undecided.**

Legacy evidence: [Scripts/utils/outDiff.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/outDiff.pl#L1), [Scripts/utils/pfyErrCompare.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/pfyErrCompare.pl#L1), [Scripts/utils/HPT/hptDiffCompare.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/HPT/hptDiffCompare.pl#L1).

Native evidence: [cti/adapters/native_regression.py:106](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/native_regression.py#L106), [cti/adapters/native_regression.py:92](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/native_regression.py#L92).

### LG06

**Automatic compiler triage and keep-directory generation — missing.**

Legacy behavior: HP_BE_DEBUG KEEP capture, generated .triage.sh and budgeted automatic triage of selected failures.

Native coverage and gap: Interactive preserved Docker sessions exist. Native execution does not generate the compiler-specific .keep/triage protocol or run its budgeted candidate selection.

Decision: Retain automated compiler triage in addition to interactive replay? **Undecided.**

Legacy evidence: [Scripts/drivers/lib/generateTriageScript.pm:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/drivers/lib/generateTriageScript.pm#L1), [Scripts/utils/runTriageOnFailure.pl:48](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/runTriageOnFailure.pl#L48), [Scripts/drivers/lib/regressionDriver.pm:732](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/drivers/lib/regressionDriver.pm#L732).

Native evidence: [cti/adapters/native_regression.py:134](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/native_regression.py#L134), [cti/phase_worker.py:165](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/phase_worker.py#L165), [tools/cti_session/cli.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/tools/cti_session/cli.py#L1).

### LG07

**Core-file collection and core-based result checks — partial.**

Legacy behavior: RUN_TESTS_CHECK_CORE detects and renames produced cores and makes them available for debugging.

Native coverage and gap: Signals, exit status and debugging sessions are supported; the local Docker worker sets core=0 and does not implement the legacy core-file oracle/renaming.

Decision: Should selected profiles enable bounded core capture and postmortem debugging? **Undecided.**

Legacy evidence: [Scripts/drivers/lib/regressionDriver.pm:609](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/drivers/lib/regressionDriver.pm#L609).

Native evidence: [cti/backends/docker.py:59](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/backends/docker.py#L59), [cti/phase_worker.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/phase_worker.py#L1).

### LG08

**Full Fortran and assembler test profiles — partial.**

Legacy behavior: Fortran application/module harnesses and explicitly selected assembler frontend, alongside C/C++.

Native coverage and gap: Simple FC regression command generation exists. Fortran application recipes and simulator execution are rejected; explicit ASM frontend is outside the accepted regression frontend set. Auxiliary Fortran modules depend on LG03.

Decision: Which Fortran/module/assembler suites remain active? **Undecided.**

Legacy evidence: [Scripts/utils/buildF90Regression.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/buildF90Regression.sh#L1), [conf/TestLevelCustomizableOptions.conf:59](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/conf/TestLevelCustomizableOptions.conf#L59).

Native evidence: [cti/adapters/regression_catalog.py:279](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/regression_catalog.py#L279), [cti/adapters/native_wrappers.py:23](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/native_wrappers.py#L23).

### LG09

**General compiler and execution-platform profiles — partial.**

Legacy behavior: Configured native/cross compilers, simulators and historical OS/architecture launchers.

Native coverage and gap: C-family worker preflight requires Open64 opencc and a native linux/amd64 Docker engine. Compiler option variables do not create a general GCC/Clang/ARM/simulator profile. Separate DSL and remote GPU routes exist with their own contracts.

Decision: Which supported compiler/host/target combinations need explicit profiles? **Undecided.**

Legacy evidence: [bin/TM.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/bin/TM.pl#L1), [dtm/bin/osarch_exec.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/dtm/bin/osarch_exec.sh#L1).

Native evidence: [cti/backends/docker.py:26](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/backends/docker.py#L26), [cti/backends/docker.py:76](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/backends/docker.py#L76), [cti/adapters/native_dsl.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/native_dsl.py#L1).

### LG10

**Shared-library targets and legacy linker selection — partial.**

Legacy behavior: Non-executable link targets and linker-specific driver behavior.

Native coverage and gap: ALT_LINK_COMPILER/flags and positive/negative executable linking exist; the shared-library branch explicitly requires the legacy route. Legacy LD/LD_OPTIONS selection is not used by this recipe; an explicitly supplied ALT_LINK_COMPILER command is a separate supported route.

Decision: Do any suites validate shared objects or direct ld invocation? **Undecided.**

Legacy evidence: [Scripts/drivers/lib/regressionDriver.pm:482](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/drivers/lib/regressionDriver.pm#L482).

Native evidence: [cti/adapters/native_regression.py:177](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/native_regression.py#L177).

### LG11

**Full suite environment and resource settings — partial.**

Legacy behavior: Suite-defined environment variables and configurable time/file-size/resource limits.

Native coverage and gap: Saved environment is a fixed whitelist plus pinned dependencies. Regression phases cap TIME_LIMIT/LIMIT_OPTIONS at 25 seconds; worker defaults are 1 CPU/512 MiB/128 PIDs with an 8 MiB file limit. These are useful pilot bounds, not equivalent to legacy long application runs.

Decision: Which variables and per-profile resource budgets must be supported? **Undecided.**

Legacy evidence: [Scripts/limit.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/limit.pl#L1), [Scripts/drivers/lib/regressionDriver.pm:596](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/drivers/lib/regressionDriver.pm#L596).

Native evidence: [cti/adapters/native_regression.py:63](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/native_regression.py#L63), [cti/adapters/native_regression.py:46](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/native_regression.py#L46), [cti/backends/docker.py:17](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/backends/docker.py#L17).

### LG12

**Large suites, datasets and artifact streams — partial.**

Legacy behavior: Application trees, support libraries and datasets consumed from configured paths.

Native coverage and gap: Native input archives are limited to 2 MiB/256 entries; ingestion output has separate 8 MiB/4096-entry limits and phase streams are bounded. Large suites need a dependency/dataset contract rather than simply submitting their entire tree.

Decision: What size limits and content-addressed dataset strategy fit real workloads? **Undecided.**

Legacy evidence: [cti_groups/Perf/ex1/Src/Makefile.perf:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti_groups/Perf/ex1/Src/Makefile.perf#L1), [Scripts/drivers/lib/applicationDriver.pm:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/drivers/lib/applicationDriver.pm#L1).

Native evidence: [cti/snapshots.py:13](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/snapshots.py#L13), [cti/ingest.py:17](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/ingest.py#L17), [cti/phase_worker.py:17](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/phase_worker.py#L17).

### LG13

**Native submission of link-rich and case-sensitive trees — partial.**

Legacy behavior: Source/support symlinks, executable scripts and case-distinct filenames on compatible filesystems.

Native coverage and gap: Portable session tooling preserves supported declared symlink closures. Native input/adoption accepts regular files with constrained names/modes, rejects links, and Git adoption rejects case-fold aliases; worker output archiving skips links. This is an inlet/output gap, not absence of all replay support.

Decision: Must native enrollment support symlink graphs and same-directory case pairs? **Undecided.**

Legacy evidence: [Scripts/drivers/lib/regressionDriver.pm:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/drivers/lib/regressionDriver.pm#L1), [doc/guide/phase0-ft17-results.md:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/doc/guide/phase0-ft17-results.md#L1).

Native evidence: [cti/snapshots.py:121](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/snapshots.py#L121), [cti/adoption.py:148](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adoption.py#L148), [cti/phase_worker.py:165](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/phase_worker.py#L165), [tools/cti_session/portable.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/tools/cti_session/portable.py#L1).

### LG14

**Custom unit drivers and external UTM delegation — missing.**

Legacy behavior: UNIT_DRIVER selects additional unit drivers, including delegating to UTM run.

Native coverage and gap: Native catalog supports regression/application/script families and rejects unrecognized drivers. Script invocation is a possible new adapter boundary, not an implementation of the UTM protocol.

Decision: Retain any custom unit-driver protocols or retire them? **Undecided.**

Legacy evidence: [Scripts/drivers/legacyTmUnitDriver.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/drivers/legacyTmUnitDriver.sh#L1).

Native evidence: [cti/adapters/regression_catalog.py:297](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/regression_catalog.py#L297).

### LG15

**SPEC speed/rate and real-hardware performance campaigns — missing.**

Legacy behavior: SPEC input sets, speed/rate copies, NUMA binding, real-hardware run scripts and reference-output diff generation.

Native coverage and gap: Remote H20 correctness cases, timings and GPU reservations exist; they do not implement the SPEC speed/rate campaign or its binding/copy/reporting contracts.

Decision: Are SPEC and comparable CPU benchmark campaigns required? **Undecided.**

Legacy evidence: [cti_perf/perf.speed.opt:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti_perf/perf.speed.opt#L1), [cti_perf/perf.rate.opt:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti_perf/perf.rate.opt#L1), [Scripts/real_hardware_scripts/cti_gen_real_hardware_run_log.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/real_hardware_scripts/cti_gen_real_hardware_run_log.sh#L1), [cti_groups/Perf/bin/run_utils/gen_spec_run_script.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti_groups/Perf/bin/run_utils/gen_spec_run_script.sh#L1).

Native evidence: [cti/post_build.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/post_build.py#L1), [tools/cti_reservation/slurm.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/tools/cti_reservation/slurm.py#L1).

### LG16

**Cycle and initiation-interval performance oracles — missing.**

Legacy behavior: Cycle analysis and software-pipeline initiation-interval comparison with suite-specific thresholds.

Native coverage and gap: Generic process/output result handling is present; no native cycle/II parser or equivalent threshold policy was found.

Decision: Which generated-code performance metrics need regression gates? **Undecided.**

Legacy evidence: [Scripts/utils/cycleCompare.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/cycleCompare.pl#L1), [Scripts/utils/cycleAnalyzeHook.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/cycleAnalyzeHook.sh#L1), [Scripts/utils/iidiff.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/iidiff.pl#L1).

Native evidence: [cti/adapters/native_regression.py:106](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/native_regression.py#L106).

### LG17

**DWARF, debug strings, line tables, macros and unwind checks — missing.**

Legacy behavior: Specialized parsers/normalizers compare compiler debug and unwind structures.

Native coverage and gap: No native implementation of these structural oracles was found; default text diff is insufficient. Capturing an old tool preserves compatibility but does not retire Perl.

Decision: Which debug-format and unwind contracts remain supported? **Undecided.**

Legacy evidence: [Scripts/utils/dwarfDiff.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/dwarfDiff.pl#L1), [Scripts/utils/debugstrcheck.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/debugstrcheck.pl#L1), [Scripts/utils/lineTableSanityCompare.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/lineTableSanityCompare.pl#L1), [Scripts/utils/macinfoCompare.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/macinfoCompare.pl#L1), [Scripts/utils/unwindRegionFilter.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/unwindRegionFilter.pl#L1).

Native evidence: [cti/adapters/native_regression.py:106](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/native_regression.py#L106).

### LG18

**Debugger-driven variable/symbol tests and simulator testing — missing.**

Legacy behavior: GDB symbol/variable checks, simulator wrappers and post-iteration debugger oracles.

Native coverage and gap: Attaching a debugger to a preserved session exists; automated debugger assertions and simulator test harnesses are separate, unimplemented native features.

Decision: Which automated debugger and simulator tests should be retained? **Undecided.**

Legacy evidence: [Scripts/utils/docVarGdbTest.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/docVarGdbTest.pl#L1), [Scripts/utils/gdbsymco.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/gdbsymco.pl#L1), [Scripts/utils/gdbsymcomp.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/gdbsymcomp.pl#L1), [Scripts/utils/runGdbSimWrapper.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/runGdbSimWrapper.sh#L1).

Native evidence: [cti/adapters/native_regression.py:141](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/native_regression.py#L141), [cti/replay.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/replay.py#L1).

### LG19

**ABI, codegen .z and disassembly harnesses — legacy-dependent.**

Legacy behavior: Build/link shared ABI/codegen harnesses, collect .z tests, run specialized scripts and compare disassembly.

Native coverage and gap: Generic external scripts can be captured, but no equivalent native ABI/codegen collector, support build or disassembly oracle was found. Legacy scripts and provisioned external tools remain necessary for these contracts.

Decision: Which ABI/codegen suites and support tools are still used? **Undecided.**

Legacy evidence: [Scripts/utils/buildABIHarness.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/buildABIHarness.sh#L1), [Scripts/utils/buildCodegenRegrHarness.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/buildCodegenRegrHarness.sh#L1), [Scripts/utils/codegen/codegenDotzOutDiff.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/codegen/codegenDotzOutDiff.pl#L1), [Scripts/utils/disassembleDiffCompare.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/disassembleDiffCompare.pl#L1).

Native evidence: [cti/adapters/native_wrappers.py:66](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/native_wrappers.py#L66).

### LG20

**Commercial suite support adapters — legacy-dependent.**

Legacy behavior: Perennial, PlumHall, Modena and RogueWave support builders/linkers, invokers and result parsers.

Native coverage and gap: No dedicated native equivalents were found. Generic application/script support is a foundation, but external licensed suites and old harnesses must be supplied or reimplemented; some shipped scripts contain site placeholders.

Decision: Which licensed suites are deployed and legally available for migration? **Undecided.**

Legacy evidence: [Scripts/utils/buildPeren_CPPHarness.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/buildPeren_CPPHarness.sh#L1), [Scripts/utils/buildPlumHallHarness.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/buildPlumHallHarness.sh#L1), [Scripts/utils/buildModenaHarness.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/buildModenaHarness.sh#L1), [Scripts/utils/RogueWave_Invoker.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/RogueWave_Invoker.sh#L1), [Scripts/utils/perennialOutDiff.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/perennialOutDiff.pl#L1).

Native evidence: [cti/adapters/native_wrappers.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/native_wrappers.py#L1).

### LG21

**Unicomp Fortran collectors and result interpretation — legacy-dependent.**

Legacy behavior: CONVERT/KEYWORD test collection and per-suite semantic, IO, syntax and other output parsing.

Native coverage and gap: Simple FC and generic script support do not reproduce these named collectors and pass/fail parsers. They remain external shell utilities rather than native adapters.

Decision: Which Unicomp suite protocols are required? **Undecided.**

Legacy evidence: [Scripts/utils/Unicomp/CONVERT_collection.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/Unicomp/CONVERT_collection.sh#L1), [Scripts/utils/Unicomp/KEYWORD_invocation.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/Unicomp/KEYWORD_invocation.sh#L1), [Scripts/utils/Unicomp/SEMANTICS_outputDiff.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/Unicomp/SEMANTICS_outputDiff.sh#L1).

Native evidence: [cti/adapters/native_wrappers.py:66](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/native_wrappers.py#L66).

### LG22

**Profile-guided optimization and flow-data lifecycle — missing.**

Legacy behavior: Instrumentation/preprocessing iterations, profile database collection/location, flow cleanup and profile trace filtering.

Native coverage and gap: No native orchestration of the profile-collection/use cycle was found; multi-iteration and regression-hook rejection also blocks the stock workflow.

Decision: Which PBO/PGO data contracts and tool profiles should be preserved? **Undecided.**

Legacy evidence: [Scripts/utils/preprocIterationHook.pm:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/preprocIterationHook.pm#L1), [Scripts/utils/postProfCollectHook.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/postProfCollectHook.pl#L1), [Scripts/utils/flowLocationHook.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/flowLocationHook.sh#L1), [Scripts/utils/dprofCopyDataBase.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/dprofCopyDataBase.sh#L1), [Scripts/utils/spec2kPostProf.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/spec2kPostProf.pl#L1).

Native evidence: [cti/adapters/regression_catalog.py:275](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/regression_catalog.py#L275), [cti/adapters/native_regression.py:143](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/native_regression.py#L143).

### LG23

**IR-to-C round trips and runtime-checking protocols — legacy-dependent.**

Legacy behavior: IR2C compile/link/run round trips, runtime-checking invoker and EDG/negative-test interpretation.

Native coverage and gap: Generic script execution exists; these semantic contracts have no dedicated native recipe/oracle and need their old external utilities or a replacement.

Decision: Which transformation and runtime-checker tests should migrate? **Undecided.**

Legacy evidence: [Scripts/utils/ir2c_hook.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/ir2c_hook.sh#L1), [Scripts/utils/rts_invoker.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/rts_invoker.sh#L1), [Scripts/utils/check_negative_tests-edg.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/check_negative_tests-edg.sh#L1).

Native evidence: [cti/adapters/native_wrappers.py:66](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/native_wrappers.py#L66).

### LG24

**CodeAdvisor and specialized compiler report checks — legacy-dependent.**

Legacy behavior: CodeAdvisor report hooks and .dotS/.dotout checks, with associated compiler-specific filtering.

Native coverage and gap: No native report parser or explicit CodeAdvisor profile was found. External non-Perl commands can be wrapped, but that does not establish preserved report semantics.

Decision: Retain these vendor tools, adapt to modern equivalents, or retire? **Undecided.**

Legacy evidence: [Scripts/utils/HPCodeAdvisorReportHook.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/HPCodeAdvisorReportHook.sh#L1), [Scripts/utils/HPCodeAdvisorU2COMPHook.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/HPCodeAdvisorU2COMPHook.sh#L1), [Scripts/utils/check_dotSfile.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/check_dotSfile.sh#L1), [Scripts/utils/check_dotoutfiles.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/utils/check_dotoutfiles.sh#L1).

Native evidence: [cti/adapters/native_wrappers.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/native_wrappers.py#L1).

### LG25

**General distributed CPU unit scheduling — missing.**

Legacy behavior: dTM schedules many units across machines using pools, users, priorities and load information.

Native coverage and gap: Local native execution is serialized per store; SSH/Slurm H20 jobs exist but are not a general multi-worker CPU scheduler. The current release explicitly defers broad dTM replacement.

Decision: Delegate scheduling to Slurm or build a general worker scheduler? **Undecided.**

Legacy evidence: [dtm/src/TaskScheduler.java:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/dtm/src/TaskScheduler.java#L1), [dtm/src/TaskAssignment.java:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/dtm/src/TaskAssignment.java#L1), [dtm/src/TaskGroup.java:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/dtm/src/TaskGroup.java#L1).

Native evidence: [cti/native_harness.py:369](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/native_harness.py#L369), [cti/remote_gpu.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/remote_gpu.py#L1).

### LG26

**Machine pools, health and administrative controls — missing.**

Legacy behavior: Create/delete pools, add/remove/enable/disable machines, inspect CPU/disk/swap/load and assign launch behavior.

Native coverage and gap: No native dTM-equivalent inventory/health/admin service or page was found. GPU reservation usage is narrower than general host administration.

Decision: Which controls belong in CTI versus the organization scheduler? **Undecided.**

Legacy evidence: [dtm/bin/dtm.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/dtm/bin/dtm.pl#L1), [dtm/src/TestMachine.java:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/dtm/src/TestMachine.java#L1), [dtm/src/TestMachineMonitor.java:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/dtm/src/TestMachineMonitor.java#L1), [dtm/src/loadd.c:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/dtm/src/loadd.c#L1), [dtm/www/cgi-bin/dTMState.php:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/dtm/www/cgi-bin/dTMState.php#L1).

Native evidence: [cti/serve.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/serve.py#L1), [tools/cti_reservation/cli.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/tools/cti_reservation/cli.py#L1).

### LG27

**Group/user cancellation, rescheduling and server handoff — partial.**

Legacy behavior: Cancel by task/group/user, reschedule queued units and maintain foreground/background dTM server handoff/watchdog.

Native coverage and gap: Native cancellation, timeout handling and persistent remote job recovery exist. They do not expose dTM group/user queue operations or foreground/background server semantics.

Decision: Which queue-level operations and availability guarantees are needed? **Undecided.**

Legacy evidence: [dtm/src/RequestManager.java:306](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/dtm/src/RequestManager.java#L306), [dtm/src/WatchdogTimer.java:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/dtm/src/WatchdogTimer.java#L1), [dtm/src/dTMServer.java:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/dtm/src/dTMServer.java#L1).

Native evidence: [cti/docker_jobs.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/docker_jobs.py#L1), [cti/remote_gpu.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/remote_gpu.py#L1).

### LG28

**General performance reservation policies — partial.**

Legacy behavior: dTM performance locks coordinate exclusive real-hardware experiments and waiting tasks.

Native coverage and gap: Python Slurm reservation tools exist with an H20-specific exclusive 1-node/8-GPU profile. They are not the general CPU/GPU performance-lock policy or dTM handoff protocol.

Decision: Parameterize reservations or rely on site Slurm policies? **Undecided.**

Legacy evidence: [dtm/src/PerfScheduler.java:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/dtm/src/PerfScheduler.java#L1), [dtm/src/PerfTask.java:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/dtm/src/PerfTask.java#L1).

Native evidence: [tools/cti_reservation/slurm.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/tools/cti_reservation/slurm.py#L1), [tools/cti_reservation/service.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/tools/cti_reservation/service.py#L1).

### LG29

**Historical runtime ordering — missing.**

Legacy behavior: Sort units longest-first using median historical dTM runtime data.

Native coverage and gap: Native catalog/run iteration does not implement this historical scheduling heuristic.

Decision: Is duration-aware ordering worth preserving at expected scale? **Undecided.**

Legacy evidence: [Scripts/sortUnitList.pm:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/Scripts/sortUnitList.pm#L1).

Native evidence: [cti/adapters/regression_catalog.py:186](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/regression_catalog.py#L186), [cti/native_harness.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/native_harness.py#L1).

### LG30

**Full campaign schedule configuration — partial.**

Legacy behavior: Executable Perl schedules combine test sets, execution accounts/machines, views, mail and site launch options.

Native coverage and gap: Native timezone/weekday/HH:MM JSON schedules and preview/run-due exist for pinned CPU/DSL plans. They require an external timer and do not import or evaluate arbitrary legacy schedules.

Decision: Which campaign fields and scheduling policies should be declarative? **Undecided.**

Legacy evidence: [bin/tm-schedule.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/bin/tm-schedule.pl#L1), [cti_regression/cti_regression.sched:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti_regression/cti_regression.sched#L1).

Native evidence: [cti/schedule.py:26](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/schedule.py#L26), [cti/schedule.py:76](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/schedule.py#L76).

### LG31

**Completion and administrative email — missing.**

Legacy behavior: SEND_LOG and dTM mail writers notify users/operators with run or server information.

Native coverage and gap: No native email delivery/notification policy was found; accepting SEND_LOG in metadata does not send mail.

Decision: Add email/webhook notifications, or rely on external monitoring? **Undecided.**

Legacy evidence: [bin/TM.pl:213](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/bin/TM.pl#L213), [dtm/src/MailWriter.java:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/dtm/src/MailWriter.java#L1).

Native evidence: [cti/adapters/regression_catalog.py:12](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adapters/regression_catalog.py#L12), [cti/serve.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/serve.py#L1).

### LG32

**Non-Git source-control workflows — missing.**

Legacy behavior: SVN, RCS and ClearCase operations for enrollment, views and remaster/check-in.

Native coverage and gap: Git preview/apply/rollback exists. SVN metadata inspection is only a boundary; live SVN and RCS/ClearCase workflows have no native backend. SVN is explicitly outside the present release scope.

Decision: Retire non-Git backends or name sites requiring adapters? **Undecided.**

Legacy evidence: [bin/www/remaster-test.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/bin/www/remaster-test.pl#L1), [bin/www/checkin_subtree.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/bin/www/checkin_subtree.pl#L1), [bin/www/checkin_files.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/bin/www/checkin_files.sh#L1).

Native evidence: [cti/adoption.py:125](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adoption.py#L125), [cti/adoption.py:441](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adoption.py#L441).

### LG33

**General remaster and golden-file approval — partial.**

Legacy behavior: Choose error/runtime master and qualifiers, inspect candidate output, preview edit/check-in with author/comment.

Native coverage and gap: Pinned baselines, Git master-file adoption and approval of a completed Open64 campaign revision exist. These do not provide the general legacy remaster selection/review/publication workflow.

Decision: Which output/diagnostic promotion approvals should the dashboard support? **Undecided.**

Legacy evidence: [www/cgi-bin/remaster-test.cgi:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/www/cgi-bin/remaster-test.cgi#L1), [bin/www/remaster-test.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/bin/www/remaster-test.pl#L1).

Native evidence: [cti/post_build.py:586](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/post_build.py#L586), [cti/adoption.py:125](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adoption.py#L125).

### LG34

**Interactive test enrollment form — partial.**

Legacy behavior: Browser addtest wizard gathers test family/source/options/masters and performs source-control enrollment.

Native coverage and gap: Native adoption API and add-test-demo/Git skill workflows exist, but there is no equivalent general interactive addtest form. This is a UI gap, not absence of test enrollment.

Decision: Is a browser wizard needed beyond CLI/Git review? **Undecided.**

Legacy evidence: [www/cgi-bin/addtest.cgi:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/www/cgi-bin/addtest.cgi#L1), [bin/www/addtest.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/bin/www/addtest.pl#L1).

Native evidence: [cti/adoption.py:21](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/adoption.py#L21), [tools/add-test-demo:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/tools/add-test-demo#L1), [web/launch.js:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/web/launch.js#L1).

### LG35

**Full legacy run-matrix controls and presentation — partial.**

Legacy behavior: Schedule menus, site colors, selected days/views, old-log navigation and detailed cell/context controls.

Native coverage and gap: Native date/time matrix, test groups and cross-store All tests exist; not all SCHED menu/custom color/day/context options are represented.

Decision: Which presentation controls do current users rely on? **Undecided.**

Legacy evidence: [www/cgi-bin/show-schedule.cgi:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/www/cgi-bin/show-schedule.cgi#L1).

Native evidence: [cti/run_matrix.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/run_matrix.py#L1), [web/run-matrix.html:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/web/run-matrix.html#L1).

### LG36

**Legacy setup/stale/cache-administration states — partial.**

Legacy behavior: Differentiate setup/stale/malformed legacy caches, administrator overrides and forced log/cache reconstruction.

Native coverage and gap: Native journal/projection recovery and partial/live results exist. Legacy cache-state semantics and CGI update-cache workflows have no direct equivalent. Decide which remain meaningful under the new store.

Decision: Which operational states require native UI visibility rather than retirement? **Undecided.**

Legacy evidence: [www/cgi-bin/update_cache.cgi:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/www/cgi-bin/update_cache.cgi#L1), [bin/www/update_cache.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/bin/www/update_cache.pl#L1), [www/cgi-bin/show-schedule.cgi:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/www/cgi-bin/show-schedule.cgi#L1).

Native evidence: [cti/projection.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/projection.py#L1), [cti/store.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/store.py#L1), [cti/run_matrix.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/run_matrix.py#L1).

### LG37

**Cumulative campaign timing and elapsed-time reports — partial.**

Legacy behavior: Compare elapsed spans and cumulative timings across schedules/days.

Native coverage and gap: Per-phase/run timing and matrix views exist; no equivalent general cross-schedule timing utility or cumulative legacy report was found.

Decision: Which duration/throughput reports guide resource planning? **Undecided.**

Legacy evidence: [bin/check_test_times.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/bin/check_test_times.pl#L1), [www/cgi-bin/show-schedule.cgi:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/www/cgi-bin/show-schedule.cgi#L1).

Native evidence: [cti/run_matrix.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/run_matrix.py#L1), [cti/catalog.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/catalog.py#L1).

### LG38

**Legacy bucket/filter/order combinations — partial.**

Legacy behavior: Failure bucket include/exclude, bucket sorting, result-priority ordering, suppress-empty and overlapping message filters.

Native coverage and gap: Native tag include/exclude, scope filters, pagination and label sorting exist. They do not expose the complete legacy bucket/message/priority combinations.

Decision: Which filtering combinations should be first-class? **Undecided.**

Legacy evidence: [www/cgi-bin/show-failures.cgi:55](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/www/cgi-bin/show-failures.cgi#L55), [www/cgi-bin/bucketize.cgi:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/www/cgi-bin/bucketize.cgi#L1).

Native evidence: [cti/catalog.py:39](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/catalog.py#L39), [cti/catalog.py:50](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/catalog.py#L50), [web/dashboard.ts:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/web/dashboard.ts#L1).

### LG39

**Normalized-message and independent-schedule comparisons — partial.**

Legacy behavior: Normalize error messages and compare failures between independently chosen schedules/days.

Native coverage and gap: Native overview compares scoped attempt status/raw result tags and supports reference reports; it does not implement cmp_err_msg normalization or arbitrary two-schedule legacy comparison.

Decision: Should identical failure signatures persist across paths, PIDs and schedules? **Undecided.**

Legacy evidence: [lib/CTI_lib.pm:135](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/lib/CTI_lib.pm#L135), [bin/show_regressions.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/bin/show_regressions.pl#L1), [bin/www/compare_cache.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/bin/www/compare_cache.pl#L1).

Native evidence: [cti/overview.py:25](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/overview.py#L25), [cti/catalog.py:211](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/catalog.py#L211).

### LG40

**Known-failure rules that match future attempts — partial.**

Legacy behavior: Known-failure records match error text/patterns and classify later observations.

Native coverage and gap: Native mark/withdraw annotations are versioned and keyed to an exact attempt; they do not constitute a reusable future-attempt matching rule engine.

Decision: Use exact annotations only, or add reviewed signature/rule matching? **Undecided.**

Legacy evidence: [lib/CTI_lib.pm:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/lib/CTI_lib.pm#L1), [www/cgi-bin/update_known_failures.cgi:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/www/cgi-bin/update_known_failures.cgi#L1).

Native evidence: [cti/known_failures.py:10](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/known_failures.py#L10), [cti/known_failures.py:30](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/known_failures.py#L30).

### LG41

**Bulk known-failure maintenance and cross-schedule import — missing.**

Legacy behavior: Mark same-message/pattern groups, bulk/daily deletion and import known failures using schedule mappings.

Native coverage and gap: Single-attempt annotation UI exists; legacy bulk/pattern/import operations are absent from the native API/UI.

Decision: Which bulk actions are needed, with preview and audit history? **Undecided.**

Legacy evidence: [www/cgi-bin/update_known_failures.cgi:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/www/cgi-bin/update_known_failures.cgi#L1), [www/cgi-bin/update_all_known_failures.cgi:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/www/cgi-bin/update_all_known_failures.cgi#L1), [bin/www/import_known_failures.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/bin/www/import_known_failures.pl#L1).

Native evidence: [cti/known_failures.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/known_failures.py#L1), [web/dashboard.ts:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/web/dashboard.ts#L1).

### LG42

**Legacy ASCII/bucket report formats — partial.**

Legacy behavior: Specific awk/grouped ASCII failure reports and bucket-oriented output consumed by humans or scripts.

Native coverage and gap: Native grouped text exports and known-failure reports exist, but do not preserve every legacy format/field/protocol.

Decision: Which external consumers depend on exact report formats? **Undecided.**

Legacy evidence: [www/cgi-bin/awk_show_failures.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/www/cgi-bin/awk_show_failures.sh#L1), [www/cgi-bin/awk_show_failures_group.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/www/cgi-bin/awk_show_failures_group.sh#L1), [bin/genTestLog:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/bin/genTestLog#L1).

Native evidence: [cti/catalog.py:226](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/catalog.py#L226).

### LG43

**File tail/filter/refresh and alternate-master inspection — partial.**

Legacy behavior: Read configured files with tail/filter/refresh controls and inspect build/triage logs or alternate masters.

Native coverage and gap: Attempt-bound artifact preview/download and saved replay exist. General filesystem browsing, tail/filter controls and complete alternate-master tools are absent; arbitrary file access need not be carried forward unchanged.

Decision: Which safe artifact-scoped viewer actions replace old file CGI features? **Undecided.**

Legacy evidence: [www/cgi-bin/get-file.cgi:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/www/cgi-bin/get-file.cgi#L1), [www/cgi-bin/get-build-log.cgi:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/www/cgi-bin/get-build-log.cgi#L1), [www/cgi-bin/get-triage-log-file.cgi:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/www/cgi-bin/get-triage-log-file.cgi#L1), [www/cgi-bin/chk_test_errors.cgi:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/www/cgi-bin/chk_test_errors.cgi#L1).

Native evidence: [cti/catalog.py:22](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/catalog.py#L22), [web/dashboard.ts:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/web/dashboard.ts#L1).

### LG44

**Full start/rerun selection and override workflow — partial.**

Legacy behavior: Select failure subsets with preview, campaign/account/machine/pool/view/work-root overrides and start/rerun controls.

Native coverage and gap: Native registered-plan launches, job cancellation and attempt lineage/reruns exist. They do not expose the full legacy subset/override workflow or dTM pool semantics.

Decision: Which rerun controls should be supported by validated native plans? **Undecided.**

Legacy evidence: [www/cgi-bin/start_tests.cgi:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/www/cgi-bin/start_tests.cgi#L1), [www/cgi-bin/rerun_test.cgi:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/www/cgi-bin/rerun_test.cgi#L1).

Native evidence: [cti/test_launcher.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/test_launcher.py#L1), [cti/native_catalog.py:263](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/native_catalog.py#L263), [web/launch.js:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/web/launch.js#L1).

### LG45

**General web command execution — missing.**

Legacy behavior: CGI endpoint executes a requested command through a configured web account.

Native coverage and gap: No equivalent arbitrary-command HTTP endpoint was found. Native named actions cover specific launch/adoption/retention/replay operations.

Decision: Retire the endpoint or replace required commands with named authorized actions? **Undecided.**

Legacy evidence: [www/cgi-bin/webserver_run.cgi:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/www/cgi-bin/webserver_run.cgi#L1), [bin/www/webserver_run.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/bin/www/webserver_run.pl#L1).

Native evidence: [cti/serve.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/serve.py#L1).

### LG46

**General historical campaign/log import — partial.**

Legacy behavior: Legacy schedules, summary/cache records, result files and known-failure history represent deployed campaigns.

Native coverage and gap: Native import code is specialized to retained Phase 0 fixtures/known bundles. It is not a general arbitrary historical schedule/log/cache migration tool. No historical campaign archive was supplied, so archive compatibility remains unmeasured.

Decision: Need a production importer, or start new stores and retain old dashboards read-only? **Undecided.**

Legacy evidence: [bin/www/update_cache.pl:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/bin/www/update_cache.pl#L1), [lib/CTI_lib.pm:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/lib/CTI_lib.pm#L1).

Native evidence: [cti/ingest.py:311](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/ingest.py#L311), [validation/phase6/parity.md:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/validation/phase6/parity.md#L1).

### LG47

**Global temporary-directory and legacy daemon maintenance — partial.**

Legacy behavior: Root cron cleanup of shared temporary work/sockets and maintenance of legacy dTM logs/services.

Native coverage and gap: Native store retention, protected evidence cleanup and worker resource cleanup exist. They are not a global /tmp sweeper or legacy dTM service/log lifecycle replacement.

Decision: Retire these scripts with dTM, or delegate retained responsibilities to host management? **Undecided.**

Legacy evidence: [bin/CTItmpclean.sh:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/bin/CTItmpclean.sh#L1), [dtm/src/LogWriter.java:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/dtm/src/LogWriter.java#L1), [dtm/src/WatchdogTimer.java:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/dtm/src/WatchdogTimer.java#L1).

Native evidence: [cti/retention.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/retention.py#L1), [cti/docker_jobs.py:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/cti/docker_jobs.py#L1), [tools/setup-opencti:1](https://github.com/open64-compiler/opencti/blob/15f5ffdcfa700d4be03692c2053108fc336281f4/tools/setup-opencti#L1).

## Suggested review order

1. Decide the required test contracts: diagnostics, filters/comparators, hook/module builds, iteration/PGO, core/automatic triage, languages and execution profiles. These determine whether real suites can be enrolled without retaining old helpers.
2. Set practical environment/resource/dataset limits and enrollment rules from representative suites. Treat native input support and portable session preservation as separate acceptance surfaces.
3. Decide operational ownership: CTI versus Slurm/host management for pools, scheduling, health, notifications and cleanup.
4. Choose dashboard workflows that users still need: failure signatures, bulk operations, comparisons, remaster review, rerun selection and log viewing.
5. Inventory deployed vendor suites and source-control/report consumers before retiring their adapters. Prefer explicit named native actions over recreating a general command endpoint.

## Limits and follow-up acceptance

This report changes documentation only. It does not alter the framework, original evidence, private sessions or the pre-existing filename-collision changes. It does not mark any runtime parity gate complete.

There is no supplied historical CTI campaign archive. General production cache/history import and complete historical dashboard behavior therefore cannot be certified from the retained fixtures. Site placeholders and proprietary dependencies also prevent assumptions about deployed usage. Some old utilities target HP-UX/IA64, commercial compilers, simulators or retired source-control systems; their source presence alone is not a reason to port them.

After decisions are made, each retained contract should receive an acceptance fixture on the designated verification computer: legacy and native outcomes, failure artifacts, fresh private replay, and dashboard action parity where applicable. Record intentional retirements alongside those fixtures. No such runtime work was performed for this audit.

## Rebuilding the PDF

The PDF is generated from this Markdown report by [doc/tools/build_audit_pdf.py](../tools/build_audit_pdf.py). With ReportLab installed, run `python3 -B doc/tools/build_audit_pdf.py` from the checkout root. The default output is `output/pdf/legacy-modernization-audit.pdf`. The generator preserves source hyperlinks, adds a linked decision index and PDF bookmarks, and uses fixed PDF metadata for reproducible output. ReportLab is an optional document-generation dependency; it is not required by the framework or the standard HTML documentation build.
