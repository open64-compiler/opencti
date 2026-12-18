# Configuration and option precedence

[Documentation home](index.md)

## Three kinds of configuration

| File | Format | Reader |
| --- | --- | --- |
| `lib/CTI_global.env`, `dtm/lib/DTM_global.env` | Assignment files interpreted by Perl loaders; not arbitrary shell programs | `CTI_lib.pm`, `DTM_lib.pm` |
| `conf/default.conf`, user `.opt` files | Shell code sourced by `/bin/ksh`; values must be exported | `Scripts/saveOpt2Env`, called by `loadOptions` |
| Group/unit `tmconfig`, `tmconfig.env`, test `.tmconfig` | CTI assignment records, optionally preprocessed; not shell scripts | Driver configuration modules |
| `.sched` | Executable Perl creating `TestInfo` records, ending with a true value | `bin/tm-schedule.py`, web reporting code |

## Run-level loading order

[TM.pl](../../bin/TM.pl) and [tmUtilities.pl](../../Scripts/tmUtilities.pl) implement this sequence:

1. Load global definitions while importing `CTI_lib`; already defined environment values are preserved by its definition loader.
2. Establish host metadata and load `conf/default.conf` through `Scripts/saveOpt2Env`.
3. Apply `-px NAME=value` assignments.
4. Load the `-f` options file, if supplied.
5. Load the `-xf` options file, if supplied.
6. Apply CLI-derived work/log, distributed, mail, skip, and native/cross settings and host defaults.
7. Apply `-x NAME=value` and bare `NAME=value` assignments.
8. Select units; drivers subsequently apply group/unit/test customizations.

An unqualified `-x OPT_LEVEL=2` wins at the run level, but a unit's `tmconfig` can still replace it later. Use a level-specific override when you need to override that unit's setting. Explicit `-w` and `-l` beat `-id` regardless of position; a final `-x TEST_WORK_DIR=...` or `-x LOG=...` can replace them again.

## Selection and test discovery

`CTI_GROUPS` is the root containing `Regression`, `Applications`, and `Perf`. `SELECTIONS` contains whitespace-separated relative group/unit paths. A directory with `Src/` is a unit. Other directories expand only through their `CHILDREN` configuration; simply creating a subdirectory does not enroll it in a group run.

The root `.all.` selection reads root `CHILDREN`, which is absent from this distribution. Use explicit groups. Classic accepts whitespace between selections and children. Overlapping groups and units schedule each unit once. Relative selections accept `./` and repeated or trailing slashes. The summary records an invalid selection, group cycle, or empty campaign.

`SKIP_SELECTIONS` excludes fully qualified groups, units, or cases. Excluding a group also excludes a descendant selected separately. `TESTS` narrows regression and script cases by exact unqualified name. The qualified skip takes precedence. For a scoped `CHILDREN` override, replace the path separators with underscores and keep the group name's punctuation.

[collectTests.pm](../../Scripts/drivers/lib/collectTests.pm) discovers regular sources and lists, including symlinks to files. `LANG_TYPE` and `EXT_TO_FE` accept whitespace-separated entries. The `EXT_TO_FE` mapping uses complete `extension:frontend` entries for both discovery and compile dispatch. Explicit `.list` and `tmconfig.list` definitions can select cases independently of the language filter. Explicit cases keep their declared source order. Multiple cases can share a support file, and a case can use one of its own source filenames as its name. Only automatically discovered standalone entries for those support files are removed.

## Hierarchical customization

[customizeOptions.pm](../../Scripts/drivers/lib/customizeOptions.pm) walks the selected group/unit path from its outer group to its leaf. More specific levels can replace values from earlier levels. Regression tests then apply test-specific settings.

- Group/unit files use `NAME=value` or `NAME="value"`, without `export`. Keep comments on their own lines.
- Unit `tmconfig.env` contains `test-pattern: NAME=value` records matched against a test base name. Leading whitespace is accepted. Use an asterisk for a wildcard. Other punctuation, including brackets, matches literally. A malformed selector reports its file and line.
- Test files are `Src/<test-base>.tmconfig`, with the source extension stripped. Their settings take precedence over matching `tmconfig.env` entries.
- Only names listed in `conf/TestLevelCustomizableOptions.conf`, and the recognized customization variants, are accepted in these files.

The Classic option customizer and saved-environment checks prefer the [Python registry reader](../../Scripts/drivers/lib/read_customizable_options.py) and retain the Perl fallback for older deployments. A key is the literal text before the first `@`. Put comments in the first column and keep every key unique. Duplicate definitions and unreadable registries retain their Classic diagnostics. [Isolated parity check](../../validation/classic-customizable-options/README.md)

Level-specific environment names join path components with underscores. For example, to override `OPT_LEVEL` at `Regression/apo`, set:

```sh
export Regression_apo_OPT_LEVEL=2
```

Use underscores for punctuation in group, unit, and test names. A unique normalized test override takes precedence over a historical literal test override. If two test basenames in one unit normalize to the same key, each uses its exact basename for scoped overrides. This also applies when running a subset of the unit. At the same level, scoped environment values take precedence over the corresponding file assignments.

`EXTRA_PRE_NAME` and `EXTRA_POST_NAME` add text before and after an option. For multi-iteration tests, `NAME_ITERATION_N` and the corresponding pre/post additions carry through the group and unit levels. An explicit empty iteration setting clears the base value before additions. `NAME_QUALIFIERS` and `NAME_XQUALIFIERS` append the final values of the named options, with a dot for the first form and directly for the second.

The loader expands complete `CTI_HOME` and `CTI_GROUPS` references as text, using either bare or braced variable syntax. Conditional `tmconfig`, `tmconfig.env`, and `tmconfig.list` files use `filepp`. Quoted include names resolve relative to the caller as in Classic. A failed invocation rejects its partial output.

## Compiler and execution controls

| Variable | Meaning / default in this checkout |
| --- | --- |
| `CC`, `CXX`, `FC` | C, C++, Fortran compilers; each defaults to `/bin/false` |
| `CTI_OPT_SIGN`, `OPT_LEVEL` | Form optimization flags; Linux defaults use `-` and level `2` |
| `DATA_MODE` | Historical `+DD32` or `+DD64` selector; default `+DD64` |
| `DATA_MODE_MAPPING` | Map selectors to flags using whitespace-separated `selector/flag` entries. The first exact match wins. For example, `+DD32/-m32 +DD64/` passes no data-mode flag for `+DD64` |
| `CC_OPTIONS`, `CXX_OPTIONS`, `FC_OPTIONS` | Additional language-specific compiler options |
| `RUN_TESTS`, `LINK_TESTS` | Compile/run and link controls; both default true |
| `CT_NEG`, `RUN_TESTS_NEG` | Expect compile or execution failure; both default false |
| `CT_DIFF_TESTING`, `CT_DIFF` | Global compiler-output comparison gate and per-test request; true and false respectively |
| `OUTPUT_COMPARE` | Compare runtime output; default true |
| `MASTER_FILE_PATH` | Ordered, whitespace-separated search locations for masters. Relative locations resolve from the unit source directory |
| `TIME_LIMIT` | Per-process phase limit in minutes; defaults to 40, with group overrides |
| `CLEAN` | Driver cleanup control; default true; top-level `run` still replaces the work tree |
| `UNIT_DRIVER` | Selected by groups/units; global default `/bin/false` |
| `CTI_REPORT_PASSES` | Include pass details; default false |

Use `INCLUDE_PATH` and `LIBS_PATH` to pass ordered directories to the regression compiler and linker. Quote a directory containing spaces as a single word inside the option value. Bare relative directories resolve from the unit's `Src` directory. `LIBS_PATH` also accepts explicit compiler-style `-Lpath` and `-L path` entries. Every `$NAME` or `${NAME}` in a directory expands from the recipe environment. The compiler or linker receives the resulting directory as one argument, including any spaces in variable values. A leading variable supplies the directory root. `ALT_LINK_COMPILER` accepts an executable path containing spaces. Supply its options in `ALT_LINK_COMP_OPTIONS`.

The historical [FT11 capture](phase0-ft11-results.md) shows an older negative-runtime verdict issue. New Classic recipes with exit checking enabled record `ExecBadPass` when an expected-failure executable exits zero. Read the recorded verdict and phase outcomes for the individual case when interpreting TM's status.

The [generated catalog](reference.md) contains the complete declared test-level names and result types. Its descriptions are copied from the configuration metadata and can contain historical language. The configuration files remain authoritative for declared keys; driver code determines actual behavior.

`conf/SavedOptions.conf` adds environment names captured for reproduction. Test-level customizable options are also saved, except entries explicitly excluded by `conf/UnsavedOptions.conf`.

Whitespace separates baseline qualifier names and master search locations. Repeated delimiters add no search locations. Fortran master names omit the `COMPILER_VERSION` qualifier.

## Classic comparison and saved replay

The alternate comparison workspace stager uses `stageCompareWorkspace.py`. It creates private copies of saved regular files and in-tree dependencies, preserves executable bits, and leaves linked evidence targets untouched. The Python auxiliary builder is selected automatically for `TEST_AUXMODDIR`. Existing options that select the former stock auxiliary hook name resolve to the Python entry point.

New Classic deployments select `errDiff.py` and `outDiff.py` in the default configuration. The historical stock comparator names `errDiff.pl`, `outDiff.pl`, `diffCompare.pl` and the three `HPT/hpt*Diff*.pl` names still resolve to their corresponding Python executables when selected by existing options. The resolver recognizes only the stock installation paths. Custom absolute comparator paths retain their existing meaning. Existing sealed evidence continues using its recorded commands and original image; pinned compatibility images can still provide their original Perl comparators.


For a saved regression build, run `./case.sh` in a writable copy of the test directory. Arguments such as `'-DREPLAY_VALUE=two words'` reach the compiler and linker as single arguments. The top-level and phase recipes report a load error if the saved `.env` is unavailable or returns a shell error. The compiler phase does this before opening its diagnostic outputs. Classic publishes new environment snapshots as complete files.

With an active `TIME_LIMIT`, a configured `EXTRA_POST_TIME_LIMIT='*2'` doubles the minutes supplied to the limiter for the generated steps. Replay passes the effective value directly to the limiter and keeps the saved environment file intact.

`ERROR_FILTERS` and `OUTPUT_FILTERS` list filters in execution order. Quote paths that contain spaces. Existing unquoted literal names, including apostrophes, can be used alongside quoted paths. Relative filter and comparator names resolve under `Scripts/utils`. Absolute paths select the named executable.

Run a saved `.compare-err.sh` or `.compare-out.sh` in a writable copy of the test directory. Pass an alternate diagnostic or output file as the first argument, for example `./case.compare-out.sh "/path/to/new output.out"`. The script prints the replay directory. Read its `<test>.result` and comparison artifacts there. Stock comparators use the replay's private inputs and master. Site comparators run in the replay's `workspace/` directory, with copies of saved files and in-tree directory dependencies. Their relative reports and edits stay in that workspace.

Each filter reads a disposable input copy. A failed filter keeps the original output, raw capture, earlier stages, and partial filter output. A missing master records `NoMasterErr` or `NoMasterOut`. A comparator can exit successfully with no stdout for a match or with a single Classic verdict tag for a difference. Tool failures and malformed replies retain diagnostics and report `CompareInternalError`. Previously generated recipes retain the behavior of the version that created them.

## Classic campaign paths and post-processing

New Classic options use `Scripts/limit.py`, which preserves the attached `-m`, `-s`, `-f`, `-p`, `-P`, signal and exit-status flags. `Scripts/limit` forwards old shell recipe invocations to Python. Use `Scripts/killtree.py` for standalone process-tree signalling or preview. Saved scripts that directly invoke a retired Perl implementation can use their original pinned worker image.

Classic `TM.pl run` replaces a previous run at the selected `-w` path. TM rotates the old workspace into a unique directory for background cleanup and removes the old selected log. If the log path names a directory, TM stops before cleanup. This preserves both the previous workspace and the log directory when it matches the previous `.clean` path. Use a different work root to keep a prior run. Set `DTM_SAVE_MSGS_DIR=true` to keep the new run's `TMmsgs` directory and `log.header`.

When `MIN_WORKDIR_SPACE` is set, TM checks the selected work root before enumeration. A failed or unreadable disk-space probe stops the run before any test launches.

`POST_PROCESS_CMD` lists executable hooks in the order TM should run them after recording the test results. Relative names resolve under `Scripts/utils`. Quote a name within the list if it contains spaces. For example, an options file can use `export POST_PROCESS_CMD="summary.sh '/srv/cti/write report.sh'"`. Hooks run from the selected work directory. TM reports a hook's failure, keeps the test verdicts, and continues with the next hook.

### Classic saved campaign reports

Keep `DTM_SAVE_MSGS_DIR=true` when saving a Classic campaign for later reporting. Run `bin/genTestLog -w WORKDIR` to rebuild the report from the numbered enumeration, result, and cancellation files. The reporter uses the recorded log path when working in the original campaign. In a copy, it defaults to `WORKDIR/log`. Use `-l FILE` to select a different output path.

Completion markers in `TMmsgs` preserve Missing verdicts when a finished worker returned only some of its results. For older campaigns, keep the completed summary with the saved work directory as `log` or at its recorded location inside the copy. The reporter verifies the summary header before using it as evidence of completion. `TMUnits` defines campaign membership. If a listed unit is missing its enumeration, the command reports the affected unit and preserves the prior summary.

A saved report counts the test cases it can see in worker results and leaves unreported cases running until their unit is complete. Classic treats a cancellation marker as the verdict for that unit. Prepared reports replace the previous summary after successful publication, so a refresh failure leaves the last available report intact.

## Classic unit and application hooks

Set `PRE_RUN_HOOKS`, `POST_RUN_HOOKS`, or `APPLICATION_SETUP_HOOKS` to an ordered, whitespace-separated list of executable hook names under `Scripts/utils`. Classic passes the unit name and the active unit work directory to each hook. Pre-run and post-run hooks also receive a file path under `TMmsgs`. Append report text to that file for inclusion in the campaign log.

| Hook | When it runs | What a failure does |
| --- | --- | --- |
| `PRE_RUN_HOOKS` | Before the unit driver starts | Classic finishes the pre-run hook list, then reports `PreRunHookError` for the unit and skips the test phases. |
| `APPLICATION_SETUP_HOOKS` | In the populated application workspace before recipe generation | Classic stops setup, records `ScriptInternalError` for the application, and keeps the workspace for diagnosis. |
| `POST_RUN_HOOKS` | After the unit driver records the case results | Classic logs a warning, runs the remaining post-run hooks, and keeps the recorded case verdicts. |

The campaign log identifies the hook and reports an explicit exit, a terminating signal, or an unavailable executable. On scratch workers, Classic returns the hook reports and warning messages to the saved campaign directory.

## Classic driver workspace retention

Classic regression and file-based script drivers move retained case files into the saved unit directory. This includes short dotfiles and symlinks. If a filename is already present, Classic keeps the earlier file in place, retains the new entry under a `.cti-relocate.*` directory, and reports its location in the campaign log. Relative links follow their own targets between the unit and staging directories. A symlink can share the earlier entry when both links address the same target outside the case. Keep the full unit directory when copying evidence for replay. Directory-based script cases retain their own directories.

With `CLEAN=true`, passing cases can be removed after their verdicts are recorded. Application cleanup uses the exact application workspace path. Failed cases retain their evidence.

Classic application and directory-based script drivers stage source trees as links. Directory-based script cases can select a source directory through an alias. Nested symlinks remain links to the source tree, including entries that are dangling in the original fixture. Keep the source tree available when replaying a saved recipe that uses those links.

The Classic meta-driver applies debugger access permissions within the selected work root. It makes legacy `core` files readable and workspace directories group-writable. Local runtime recipes manage cores inside their own run archives.

### Classic driver debug launchers

Set `CTI_DEBUG_META_DRIVER=true` to capture a launcher that reruns the meta-driver, including the unit's pre-run hooks. Set `CTI_DEBUG_UNIT_DRIVER=true` to capture a launcher for the unit driver after meta-driver preparation. TM records `DebugDriverRun` for the captured unit.

The unit's parent directory contains the launcher and a private `<unit>.env` file. Keep them together when copying the launcher. Each invocation creates a fresh `.cti-debug.*` work root beside the launcher and prints its path. The meta-driver writes results under `TMmsgs`. The unit driver writes `driver.cmsgs`. When data collection is enabled, each replay writes its logs under `collection/` in its private workspace. The launcher uses the saved Classic installation and source paths.

When a run uses worker scratch, Classic copies unit messages and artifacts to the saved work root independently. A copy failure records `CopyFailNoDisk` when disk space is exhausted, or `CopyFailUnknown` when the probe fails or the cause is unknown. The other copy still runs. Classic keeps the worker scratch and any files already published, and reports the scratch path in the campaign log.

### Classic KEEP directories

Set `TRIAGE=true` for an application unit or an individual regression case to capture an automatic KEEP directory and a saved triage recipe. Explicit `HP_BE_DEBUG` settings and multiple iterations take precedence over automatic triage. KEEP paths accept named directory references such as `$KEEP_ROOT` and `${PWD}`. Saved phase scripts capture configured directory values and use the current phase directory for `PWD`. Within the option value, escape a dollar as `\$` to keep it literal.

After a pass, Classic removes the automatic KEEP directory inside the case. After a failure, the driver keeps the build log, build inputs, and symlink payloads while pruning regenerable files. This includes targets referenced by symlinks inside hidden directories. Explicitly configured KEEP directories stay under the operator's control. Scratch collection updates the build log to the saved location, which includes the retained case name for a directory-based script.

## Classic workspace cleanup and compression

Select these hooks by name in `POST_RUN_HOOKS`. They need Python 3.9 or later on the worker, and Linux workers need `/proc/self/fdinfo` to identify workspace mount boundaries. The Classic meta-driver supplies the workspace under `TEST_WORK_DIR/<unit>` and the path to its unit result messages. The hooks check for the task's `dtm_cancel.<id>` marker in both the worker and saved campaign `TMmsgs` directories. Cancellation takes precedence over a passing result.

When dTM uses worker scratch, the hooks read `enumfile.<id>` from the original campaign's `SAVED_TEST_WORK_DIR/TMmsgs` directory as well as from the worker if a copy is present. Cleanup requires an exact `SuccessExec` for every enumerated test or an explicit whole-unit pass. Per-test pass records require an enumeration to prove completion. Failed, mixed, canceled, and incomplete runs keep their artifacts.

| Hook | Operation on a passing workspace |
| --- | --- |
| `cleanupFlowCollectHook.py` | Moves regular `run/flow.data*` files into the existing `run/00000001` before pruning the other visible scratch entries. Existing profiles, links, and core files are protected. A missing profile or conflicting destination leaves the scratch in place. |
| `removeDotOsHook.py` | With `REAL_HARDWARE_REMOVE_DOTOS=TRUE`, grants group access to directories under `run`. With `CLEAN=FALSE` it also removes regular `.o` and `.mod` files. Set `CTI_SAVE_MODS=true` to keep the modules. |
| `gzipSomeFiles.py` | Compresses regular `all.s` and `all.list` files at the unit root. Existing archives stay in place. The original is removed after the new archive is published. |

In Classic site options, replace the historical `cleanupFlowCollectHook.sh`, `removeDotOsHook.sh`, and `gzipSomeFiles.sh` names in `POST_RUN_HOOKS` with the corresponding Python filenames in the table. Change an older `gzipAllDotSHook.sh` selection to `gzipSomeFiles.py`. Preserve the order of the hooks. The list contains executable hook filenames under `Scripts/utils`, for example:

```sh
POST_RUN_HOOKS="removeDotOsHook.py gzipSomeFiles.py cleanupFlowCollectHook.py"
```

Each Python hook receives the unit name, workspace and optional hook report path directly from Classic. Install Python 3 on the worker and keep `classic_workspace_hooks.py` beside the hook entry points.

The hooks leave symlink targets, shared hard-linked files, and nested mounts alone. When you invoke a hook by hand with a real unit workspace and without Classic result messages, put the exact `SuccessExec` verdict in the unit's `<name>.result` file to enable cleanup. [Isolated verification](../../validation/classic-shell-audit/README.md)
