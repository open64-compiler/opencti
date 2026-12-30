# Classic shell audit verification

Run the Python operator parity suite on loopback and disposable results stores. It checks the Classic selector's status codes, finite candidate traversal, busy fallback, and the documented direct Python command.

```sh
python3 -B validation/python-operator-tools/check.py
```

Use the existing Linux ARM64 legacy fixture for the shell syntax inventory and runtime checks. These commands run with a read-only source mount, private temporary storage, no external network, and a non-root user. The characterization invokes the host sweeper only with an explicit disposable scratch root. It checks the Python sweeper as an executable, through the Python interpreter, and through a site-style symlink. The fixtures cover top-level and nested dTM protection, roots inside dTM, case-insensitive aliases when the filesystem supports them, unchanged preview reports, the completed-day cutoff, and a read-only report root with a writable child.

```sh
shell_syntax_capture=$(mktemp)
git ls-files '*.sh' | docker run --rm -i --pull=never --network none --read-only \
  --tmpfs /tmp:rw,exec,nosuid,mode=1777 --user "$(id -u):$(id -g)" \
  --mount "type=bind,source=$(pwd -P),target=/src,readonly" \
  --entrypoint /usr/bin/python3 opencti:phase0-legacy-ft01-ft03 \
  -B /src/validation/classic-shell-audit/inventory.py --syntax-only > "$shell_syntax_capture"
python3 -B validation/classic-shell-audit/inventory.py --linux-syntax "$shell_syntax_capture"
rm "$shell_syntax_capture"

docker run --rm --pull=never --network none --read-only \
  --tmpfs /tmp:rw,exec,nosuid,mode=1777 --user "$(id -u):$(id -g)" \
  --mount "type=bind,source=$(pwd -P),target=/src,readonly" \
  --entrypoint /usr/bin/python3 opencti:phase0-legacy-ft01-ft03 \
  -B /src/validation/classic-shell-audit/characterize.py
```

The launcher checks use a disposable command with spaces in its path, a mock ClearCase client that runs the quoted command through `/bin/sh`, and a dummy driver reached through the Classic schedule command. The load-daemon checks invoke a copied dispatcher through a `loadd` symlink and exercise zero and empty arguments, exit status, missing and non-executable variants, and simulated HP-UX mapping. The [ARM64 observations](arm64-results.json) record these checks. These fixtures use neither a ClearCase server nor a running load daemon.

The [audit](../../doc/audits/classic-shell-audit.md) gives the cutover priorities. The [inventory](../../doc/audits/classic-shell-inventory.tsv) combines the Linux checks with the macOS interpreter checks and source references. Syntax checks do not execute the audited scripts.

## Classic SSH and real-hardware recipes

Run the mock-worker scenarios in the same container. The test invokes the Python SSH adapter directly, through the interpreter, and through a site-style symlink, checks literal arguments and client status for binary and executable-text clients, then generates and executes the saved performance recipe, uses the checked-in Perf/ex1 run and comparison helpers, and exercises the Classic Perl limiter. Its SSH, copy, and lock-service executables are local stubs. The mock maps worker operations to a private directory and records calls and lock state there.

~~~sh
docker run --rm --pull=never --network none --read-only \
  --tmpfs /tmp:rw,exec,nosuid,mode=1777 --user "$(id -u):$(id -g)" \
  --mount "type=bind,source=$(pwd -P),target=/src,readonly" \
  --entrypoint /usr/bin/python3 opencti:phase0-legacy-ft01-ft03 \
  -B /src/validation/classic-shell-audit/remote_recipes.py
~~~

The [ARM64 results](remote-recipes-arm64.json) cover literal arguments, parallel copies and comparison, lock denial and bypass, directory collisions, interrupted staging, nonzero benchmarks, retained worker evidence, and failed cleanup and lock release. The lock-race cases send `SIGTERM` to the isolated recipe process group during a grant and during a denial. They verify one release after a grant and no worker staging in either case. The abort case terminates the benchmark with `SIGABRT` and checks the local stdout, stderr and timing files, the synthetic crash artifact on the worker, and lock release. The HP-UX scenario exercises the alternate command shape with local stubs in Linux. A live Classic host, SSH/SCP authentication, and the real scheduler lock service need separate site checks.

## Classic workspace hooks

Run `python3 -B validation/classic-shell-audit/workspace_hooks.py` on macOS or in the offline Linux ARM64 fixture. The checks invoke each executable Python hook with the Classic unit, workspace and report arguments. Fixtures check file contents and permissions after failed, canceled, mixed, missing, and partially reported results, and exercise successful profile moves, object cleanup, and lossless gzip output.

Use the [Classic campaign collection container setup](#classic-campaign-collection)
to exercise the real meta-driver. Replace its four individual driver module mounts
with the current driver library and utility directories, and mount the current
launcher and support files as shown below.

```bash
root="$(pwd -P)"
docker run --rm --pull=never --network none --read-only \
  --tmpfs /tmp:rw,exec,nosuid,mode=1777 --user nobody \
  --mount "type=bind,source=$root,target=/src,readonly" \
  --mount "type=bind,source=$root/Scripts/drivers/lib,target=/opt/cti/Scripts/drivers/lib,readonly" \
  --mount "type=bind,source=$root/Scripts/utils,target=/opt/cti/Scripts/utils,readonly" \
  --mount "type=bind,source=$root/Scripts/saveOpt2Env,target=/opt/cti/Scripts/saveOpt2Env,readonly" \
  --mount "type=bind,source=$root/Scripts/tmUtilities.pl,target=/opt/cti/Scripts/tmUtilities.pl,readonly" \
  --mount "type=bind,source=$root/Scripts/limit,target=/opt/cti/Scripts/limit,readonly" \
  --mount "type=bind,source=$root/Scripts/limit.py,target=/opt/cti/Scripts/limit.py,readonly" \
  --mount "type=bind,source=$root/Scripts/killtree.py,target=/opt/cti/Scripts/killtree.py,readonly" \
  --mount "type=bind,source=$root/bin/gmake,target=/opt/cti/bin/gmake,readonly" \
  --mount "type=bind,source=$root/Scripts/real_hardware_scripts,target=/opt/cti/Scripts/real_hardware_scripts,readonly" \
  --mount "type=bind,source=$root/bin/TM.pl,target=/opt/cti/bin/TM.pl,readonly" \
  --mount "type=bind,source=$root/bin/genTestLog,target=/opt/cti/bin/genTestLog,readonly" \
  --mount "type=bind,source=$root/bin/filepp,target=/opt/cti/bin/filepp,readonly" \
  --mount "type=bind,source=$root/Scripts/generateUnitList.pm,target=/opt/cti/Scripts/generateUnitList.pm,readonly" \
  --entrypoint /usr/bin/python3 opencti:phase0-legacy-ft01-ft03 \
  -W error -B /src/validation/classic-shell-audit/workspace_hooks.py --classic-home /opt/cti
```

The fixture selects the three Python names in `POST_RUN_HOOKS` for passing
and failing campaigns with shared and worker-scratch directories. All seven
direct fixture groups also passed with the three [archived shell wrappers
and their shared Python implementation](https://github.com/open64-compiler/opencti/tree/455f6378ef5de366b63ef2395581435071804d87/Scripts/utils)
mounted separately in the offline ARM64 container. Successful cleanup and
compression produced identical workspace content and permissions when run on
separate copies with fixed input timestamps.

The scheduler fixtures put `dtm_cancel.<id>` alongside passing results, both in a shared campaign and with results in worker scratch. They verify that the hooks preserve the unit when the saved campaign enumerates an unreported test, including when a shorter enumeration is present in worker scratch. A complete result in a split workspace still runs the hooks.

Run the nested-mount check in Docker with two disposable host directories. The evidence directory is writable and mounted inside the unit workspace on purpose. Both cleanup hooks must preserve its files and permissions.

~~~sh
lab=$(mktemp -d /tmp/opencti-workspace-hooks.XXXXXX)
mkdir -p "$lab/work/campaign work/Perf/case/run/mounted evidence" "$lab/retained"
docker run --rm --pull=never --network none --read-only \
  --tmpfs /tmp:rw,exec,nosuid,mode=1777 --user "$(id -u):$(id -g)" \
  --mount "type=bind,source=$(pwd -P),target=/src,readonly" \
  --mount "type=bind,source=$lab/work,target=/lab" \
  --mount "type=bind,source=$lab/retained,target=/lab/campaign work/Perf/case/run/mounted evidence" \
  --entrypoint /usr/bin/python3 opencti:phase0-legacy-ft01-ft03 \
  -B /src/validation/classic-shell-audit/workspace_hooks.py --mount-case /lab
rm -rf "$lab"
~~~

The [ARM64 results](workspace-hooks-arm64.json) cover the nested writable mount. The [macOS results](workspace-hooks-macos.json) cover the local filesystem fixtures.

## Classic campaign callers

Run `python3 -B validation/classic-shell-audit/campaign_scripts.py` with
Perl, Make, and a C++ compiler on `PATH`. The check copies its sources
and masters to disposable directories. It generates the Classic
comparison using the checked-in LNO options, feeds it controlled
diagnostics, and checks the raw diagnostic and resulting verdict.

The same check builds `Perf/ex1` through its `Makefile.perf`, runs and
reopens recipes for the three recorded datasets, and checks explicit
`SPECOUT`, execution failures, missing masters, recipe publication,
and prior-workspace preservation. Use the existing offline ARM64
Docker command with `campaign_scripts.py --classic-home /opt/cti`
as the Python entry point arguments to also verify the reference case
through the configured Classic application driver. The driver checks
cover input-only overrides for both `test` and `train` and explicit
overrides that intentionally select the other dataset's master. [ARM64 observations](campaign-scripts-arm64.json) · [macOS observations](campaign-scripts-macos.json)

## Classic GSL campaign

Run `python3 -B validation/classic-shell-audit/gsl_scripts.py` for the
disposable shell fixtures. They verify the documented bootstrap tool
order and check that the histogram test retains input, expected output,
raw stdout, and stderr after a failure. An output match accompanied by
exit status `7` or `77` is a failed test. The fixtures also check CRLF
normalization, earlier evidence preservation, and the canonical Linux
ARM64 and x86-64 build names.

Run the same script with `--campaign` in offline ARM64 Docker to build
a copied GSL tree through `Makefile.CTI` with shared libraries disabled.
The check runs the full bundled `make check` suite, verifies the empty
Classic comparison marker, and then exercises the configured Automake
histogram target with a program that prints the expected output and
exits with status `7`. [ARM64 observations](gsl-scripts-arm64.json) · [macOS observations](gsl-scripts-macos.json)

## Classic HMMER campaign

Run `python3 -B validation/classic-shell-audit/hmmer_scripts.py` with
Make and Python 3.8 or newer for the disposable shell fixtures. They exercise the
shipped configure helpers, recursive Make recipes, and SQC runner.
The fixtures check that a failed build stops at its failing stage,
that failed directory changes stop before launching another Make,
and that a failed exercise returns failure with its diagnostic in the
validation log. They also verify that linked and nonempty comparison
markers keep their existing contents.

Add `--campaign` in offline Linux ARM64 or x86-64 Docker to configure, build, and validate
a copy of the shipped HMMER tree through `Makefile.CTI`. The full
application suite passed all 120 bundled exercises and published an empty
comparison marker. A separate run through the configured Classic `TM.pl`
application driver returned `SuccessExec`. [Perl-free x86-64 observations](hmmer-scripts-amd64.json) · [ARM64 observations](hmmer-scripts-arm64.json) · [macOS observations](hmmer-scripts-macos.json)

## Classic campaign collection

The Classic options file can set `CTI_COLLECT_DATA=true` and
`CTI_COLLECT_DATA_LOGDIR` to the desired log root. `TM.pl` creates a directory named
`<options-filename>.collect` there for the case logs. If the root is omitted,
the directory goes beside the TM summary log. Generated campaign recipes
report an unavailable collection directory before they start the test.
A replay writes its own log while preserving earlier logs. If workers reuse
the same process ID on the same day, Classic adds a numeric suffix before
the `.log` extension.

Run the fixture with the configured Classic launcher in an offline ARM64
container. It uses temporary copies of the phase 0 regression cases,
the checked-in Perf/ex1 application and its baseline, and the external
script adoption fixture.

```bash
root="$(pwd -P)"
docker run --rm --pull=never --network none --read-only \
  --tmpfs /tmp:rw,exec,nosuid,mode=1777 --user nobody \
  --mount "type=bind,source=$root,target=/src,readonly" \
  --mount "type=bind,source=$root/Scripts/drivers/lib/generateMetaScript.pm,target=/opt/cti/Scripts/drivers/lib/generateMetaScript.pm,readonly" \
  --mount "type=bind,source=$root/Scripts/drivers/lib/regressionDriver.pm,target=/opt/cti/Scripts/drivers/lib/regressionDriver.pm,readonly" \
  --mount "type=bind,source=$root/Scripts/drivers/lib/applicationDriver.pm,target=/opt/cti/Scripts/drivers/lib/applicationDriver.pm,readonly" \
  --mount "type=bind,source=$root/Scripts/drivers/lib/scriptDriver.pm,target=/opt/cti/Scripts/drivers/lib/scriptDriver.pm,readonly" \
  --entrypoint /usr/bin/python3 opencti:phase0-legacy-ft01-ft03 \
  -B /src/validation/classic-shell-audit/collection_scripts.py --classic-home /opt/cti
```

The fixture compares verdicts with and without collection, checks the
saved recipes and diagnostics, and replays a comparison failure twice under
the same process ID. Both replays preserve their individual logs and the
original attempt's logs. [ARM64 observations](collection-scripts-arm64.json)

## Classic validation verdicts

Use the [Classic campaign collection container command above](#classic-campaign-collection)
with `-B /src/validation/classic-shell-audit/validation_verdicts.py --classic-home /opt/cti`
as the final arguments. The fixture runs both Classic drivers against temporary
case trees. The actual Perf/ex1 run hook uses an offline mock transport and
the checked-in benchmark and comparator.

On application hook replay, the saved run wrapper moves a previous regular
`compare.results` into a unique `.cti-previous-compare.*` directory under the
test workspace and reports that location. Hook completion and status zero
are required before the wrapper accepts a new regular marker. An empty marker
permits `SuccessExec` and a nonempty marker records `DiffPgmOut`. A failed hook
records `ExecErr` with its exit status in the diagnostic. The regression
fixture verifies that a checked negative test retains `ExecBadPass` when the
executable returns zero. [ARM64 observations](validation-verdicts-arm64.json)

## Classic comparison replay

From a writable copy of a saved Classic test workspace, pass the new output
or diagnostic file as the first argument to the saved comparison script.
For example, run `./case.compare-out.sh "/path/to/new output.out"`.
The wrapper prints the path of a private `.cti-compare.*` directory under
the workspace. It copies the file there, applies the configured filters in
order, and uses the captured master for comparison. The intermediate
outputs, any diff, and `<test>.result` remain in that directory. The
replay records either a match, a difference, or a comparison error.
The saved campaign verdict remains in its original file.

The isolated fixture uses the checked-in LNO diagnostic filter, an externally
scripted campaign with two ordered filters, and the unfiltered FT03 regression
case. It checks paths with spaces, quotes, and a leading dash, failure tags,
and unchanged input and baseline bytes.

```bash
root="$(pwd -P)"
docker run --rm --pull=never --network none --read-only \
  --tmpfs /tmp:rw,exec,nosuid,mode=1777 --user nobody \
  --mount "type=bind,source=$root,target=/src,readonly" \
  --mount "type=bind,source=$root/Scripts/drivers/lib,target=/opt/cti/Scripts/drivers/lib,readonly" \
  --mount "type=bind,source=$root/Scripts/utils,target=/opt/cti/Scripts/utils,readonly" \
  --entrypoint /usr/bin/python3 opencti:phase0-legacy-ft01-ft03 \
  -B /src/validation/classic-shell-audit/comparison_scripts.py --classic-home /opt/cti
```

[ARM64 observations](comparison-scripts-arm64.json)

## Classic comparison evidence publication

Use the [Classic workspace hook container setup](#classic-workspace-hooks) with the
[pinned Perl oracle mount](../perl-retirement/README.md) and
`-B /src/validation/classic-shell-audit/comparison_evidence.py --classic-home /opt/cti`
as the final arguments. The current Python stock comparator is exercised alongside
the archived Perl implementation.

The twenty-three checks use live GCC and scripted campaigns and independent saved
workspace copies. They verify argument boundaries, partial evidence after tool
failure, alternate verdict isolation, and both stock diff helpers. Review
regressions cover the cycle-count comparator's sidecar and private dependencies,
in-place filter failures, and legacy literal names in mixed filter lists. [Historical ARM64 observations](comparison-evidence-arm64.json) · [Retirement verification](../perl-retirement/result.json)

## Classic triage replay

When Classic is configured with `TRIAGE=true` and a site analyzer in
`TRIAGE_SCRIPT`, it saves a triage recipe and the compiler's keep directory
for a failed application or regression. Open a writable copy of the
saved test directory and run the recipe there, for example
`./runtime_error.triage.sh`. The recipe uses the saved result to select
compile-time or runtime triage and writes the analyzer transcript to the
test's `.triage.out` file. An analyzer stored outside the workspace still
needs to be available at its configured path.

Use the [Classic comparison replay container command](#classic-comparison-replay)
with `-B /src/validation/classic-shell-audit/triage_scripts.py --classic-home /opt/cti`
as the final arguments. The fixture exercises Classic scratch copy-back
through the application and regression drivers, with a stand-in analyzer
and synthetic compiler build logs. It also checks literal path relocation,
shared and missing metadata, and a transcript replay in a relocated
workspace. An explicit external `HP_BE_DEBUG=KEEP=...` directory keeps its
location during copy-back. Classic updates its regular build log to point at
the saved workspace using an atomic replacement that preserves any other
hardlinks. Symlinked keep directories and build logs keep their links and
target contents. [ARM64 observations](triage-scripts-arm64.json)

## Classic external-script collection and invocation

Classic accepts a script suite's collected case list after the collector
exits successfully. A collection failure during enumeration stops that
campaign. A collection failure during execution records `DriverInternalError`
for the unit and leaves its saved enumeration available for the summary.

Run the saved `<case>.invoker.sh` from a writable copy of the test directory
to invoke the configured glue. The recipe saves stdout followed by stderr in
the case's output file. When `RUN_TESTS_CHECK_EXIT=true`, a nonzero glue exit
status is passed through and records `ScriptTestFailure`. A missing glue
executable or a capture failure reports `ScriptInternalError` regardless
of that setting.

Use the [Classic comparison replay container command](#classic-comparison-replay)
with `-B /src/validation/classic-shell-audit/script_invocation.py --classic-home /opt/cti`
as the final arguments. The fixture checks a failed collector in enumeration
and worker scratch, then replays a saved invoker without running the
collector again. [ARM64 observations](script-invocation-arm64.json)

## Classic auxiliary builds and replay

Classic uses `TEST_AUXMODDIR` to build support sources once per unit before
starting its tests. Set it to a directory under the unit's `Src` directory.
List source filenames in `TEST_AUXMODFILES` to control their order. With
no list, the hook processes the directory's nonhidden regular files in
alphabetical order. The generated objects and compiler diagnostics stay
in the corresponding directory under the unit workspace.

The saved regression case links to those support artifacts by relative
path. To replay a case elsewhere, copy the saved unit with its auxiliary
directory and retain the original source and master dependencies. Failed
auxiliary preparation records `PreRunHookError` before the case starts.
Compiler failures leave their diagnostic files in the unit's auxiliary
build directory.

Use the [Classic comparison replay container command](#classic-comparison-replay)
with `-B /src/validation/classic-shell-audit/auxiliary_build.py --classic-home /opt/cti`
as the final arguments. The fixture builds C support once for two cases,
replays the saved phases after worker scratch removal and relocation, and
checks failures for a missing directory, a compiler diagnostic, and a
linked build destination. [ARM64 observations](auxiliary-build-arm64.json)

## Classic compile and link diagnostic replay

The regression driver generates `<case>.compile.sh` and, when linking is
enabled, `<case>.link.sh`. Replay these from a private copy of the saved
unit. Both phases capture stdout before stderr in `<case>.err`. Compile
starts a new log by default. Link appends to the compile diagnostics,
and later compile iterations append when `MULTIPLE_ITERATIONS_ERR_ACCUM`
is enabled. Each phase publishes its completed log without modifying
linked files in the original workspace.

If the recipe reports `DriverInternalError` while writing diagnostics,
inspect the reported `.cti-build-log.*` directory for the available
streams and combined log.

Use the [Classic comparison replay container command](#classic-comparison-replay)
with `-B /src/validation/classic-shell-audit/build_diagnostics.py --classic-home /opt/cti`
as the final arguments. The fixture uses GCC through the Classic driver
to verify normal and negative verdicts, multi-source and iteration order,
saved replay with linked files, and both a blocked diagnostic path and
a failed publication. [ARM64 observations](build-diagnostics-arm64.json)


## Classic runtime replay and core evidence

In a private copy of the saved local Classic unit, run `./<case>.run.sh`
to replay the program with its saved environment and stdin. The recipe
captures stdout and stderr separately and publishes their combined output
in the workspace, in that order. Output padding, the exit-status line,
and appended `Results/` log content still follow the saved options.

With `RUN_TESTS_CHECK_CORE=true`, look for the runtime evidence directory
printed by the recipe. `.<case>.run.*/cores/` contains all new regular
`core` and `core.<decimal PID>` files under their original names. The
Classic CGI and React failure details list fresh cores for the selected
case. The worker group can read the saved cores. If a fresh core is
hard-linked, the recipe makes a private copy before changing its mode.
`previous-cores/` holds preexisting entries from the session, and the run
directory also keeps stdout and stderr. A later replay uses a new
directory. Core detection records `ExecErr` with exit status 9 if
the configured exit check would otherwise pass. If the exit check already
reports a program failure, the recipe saves the cores and returns that
failure status.

If opening a stream or publishing the combined output fails, the recipe
reports `DriverInternalError` and prints the path to the available streams.
This capture format applies to local regression recipes and to the
Windows-to-Linux and HP-UX-to-Linux Classic branches. The cross-host
driver collects the worker's runtime captures before publishing them
in the saved workspace.

Use the [Classic comparison replay container command](#classic-comparison-replay)
with `-B /src/validation/classic-shell-audit/runtime_replay.py --classic-home /opt/cti`
as the final arguments. The default fixture uses small, deterministic
core-shaped files to exercise detection and retention. To verify two real
ELF core dumps in isolated Linux Docker, add
`--ulimit core=1048576:1048576` to the Docker options and `--kernel-cores` to
the Python arguments. This mode uses the container kernel's `core` filename
pattern, caps each dump at 1 MiB, and checks both failure-details paths.
For the separate debugger account check, run the same offline disposable
container with `--user 0` in place of `--user nobody` and add
`--shared-debugger` to the Python arguments. The fixture runs the replay
and reads the cores as two different unprivileged users in the same group.
[ARM64 observations](runtime-replay-arm64.json)

## Classic generated hooks

Classic reads `RUN_TESTS_HOOKS`, `PRE_ITERATION_HOOKS`,
`POST_ITERATION_HOOKS`, and `PRE_COMPILE_HOOKS` as lists of hook filenames.
Keep the surrounding double quotes of a `tmconfig` value and quote
each filename that contains spaces, for example
`RUN_TESTS_HOOKS="'my campaign/before test.sh' check.pl"`. Filenames are
resolved through the Classic `Scripts/utils` hook locator. Classic uses
the configured shell for `.sh` hooks and the configured Perl interpreter
with `-w` for `.pl` hooks.

Run hooks receive the unit and, for individual tests, the test name.
Iteration hooks also receive the iteration number as their first
argument. Application hooks have no individual test operand.
Pre-compile hooks receive the source basename before each compiler call.

Replay the saved top-level recipe from a copy of the work directory,
including its generated `.cti-hook-*.sh` files. The Classic limiter
launches those wrappers, and each wrapper passes the hook's arguments
as saved. Hook exits, including `142` and `143`, record
`ScriptInternalError` and stop the remaining phases. A failed pre-compile
hook also leaves an exit-status diagnostic in the compiler log.
A genuine timeout keeps the phase-specific verdict, and a limiter setup
error still records `LimitInternalError`. Pre-compile hooks run within the
compile phase's time budget.

The React failure-details capture retains the generated hook recipes
referenced by the selected case's saved driver. Open them under
**Working files** to inspect or download the hook command and its saved
arguments.

Use the [Classic comparison replay container command](#classic-comparison-replay)
with `-B /src/validation/classic-shell-audit/generated_hooks.py --classic-home /opt/cti`
as the final arguments. The fixture runs all three confirmed Classic
driver callers. It tests quoted names, hook order, failure propagation,
real limiter timeouts and setup errors, and case-specific React archive capture.
[ARM64 observations](generated-hooks-arm64.json)


## Classic option loading, limiter, and cross-host replay

Classic TM loads its default settings and the `-f` and `-xf` files in
order. The Korn shell loader sources each file and publishes the
environment only after it succeeds. TM uses a private NUL-separated
snapshot to preserve exported values with embedded newlines. The direct
two-argument `Scripts/saveOpt2Env` command still writes the text snapshot.

Invoke `Scripts/limit` with a command and separate arguments. When the
command needs shell syntax, use an explicit shell, for example
`Scripts/limit -s30 /bin/sh -c 'first && second'`. The launcher preserves
literal arguments under the filesystem size limit and keeps the
Classic process-group and process-tree timeout modes.

A saved Windows-to-Linux or HP-UX-to-Linux recipe uses
`CTI_RUN_HOSTNAME` as its SSH destination, typically an alias from
the site's SSH configuration. Keep the generated `.remote-run.sh`
alongside the saved `.run.sh`, environment, executable, and input files.
The recipe sends only the declared files to a private worker directory.
A completed collection publishes the run output, verdict, and available
core captures in the local work directory. A successful run removes only
its own worker directory. A failed run or transfer prints the worker
path for inspection. A transfer failure preserves the earlier local
output and records `DriverInternalError`. Explicit worker exits `142`
and `143` retain `ExecErr` after collection. A genuine phase timeout
still records `LongExec`. The Windows-to-Linux worker applies
`FILESIZE_LIMIT` to each file the test writes, in 512-byte blocks.

Use the [Classic comparison replay container command](#classic-comparison-replay)
with these four additional read-only mounts before the entry point
options:

- `Scripts/saveOpt2Env` at `/opt/cti/Scripts/saveOpt2Env`
- `Scripts/tmUtilities.pl` at `/opt/cti/Scripts/tmUtilities.pl`
- `Scripts/limit` at `/opt/cti/Scripts/limit`
- `Scripts/limit.py` and `Scripts/killtree.py` at the corresponding `/opt/cti/Scripts/` paths

Pass `-B /src/validation/classic-shell-audit/options_limit_cross_host.py --classic-home /opt/cti`
as the final arguments. The fixture exercises real TM option loading,
file limits, both timeout modes, and both cross-host branches using
local SSH and SCP stand-ins. Real Classic regression runs compare
collected output, distinguish explicit worker exits from genuine
timeouts, and replay from a copied workspace. The Windows worker
fixture verifies that a three-block limit stops a write at 1536 bytes. [ARM64 observations](options-limit-cross-host-arm64.json)

## Classic immediate hooks

Run the [Classic options, limiter, and cross-host container setup](#classic-option-loading-limiter-and-cross-host-replay)
with `-B /src/validation/classic-shell-audit/immediate_hooks.py --classic-home /opt/cti`
as the final arguments. The fixture uses real Classic TM, short C tests,
and an application Makefile in disposable scratch workspaces.

The pre-run hook tests a real child signal and a successful ordered
hook list. Application setup tests exit `142`, verifies that build and
validation stay blocked, and checks that partial setup files survive
`CLEAN=true`. Post-run analysis tests exit `143`, a missing executable,
and a real child signal in the same unit. A later analysis hook still
runs. One pass and one output mismatch remain visible in the Classic
log, and a copied workspace replays the failed case's runtime output.
[ARM64 observations](immediate-hooks-arm64.json)

## Classic driver workspace finalization

Use the [Classic option loading, limiter, and cross-host container setup](#classic-option-loading-limiter-and-cross-host-replay)
with `-B /src/validation/classic-shell-audit/workspace_finalization.py --classic-home /opt/cti`
as the final arguments.

The fixture runs Classic TM with a failing regression case and a
file-based script case. It checks that short dotfiles, literal filenames,
and symlinks survive scratch collection. A previous workspace, an older
report, and a conflicting directory survive the regression case's
relocation. The new conflicting entries stay in staging, and the
campaign log gives their paths. It checks both colliding link pairs,
including two links with identical relative text that lead to different
payloads. Published and staged links resolve within the collected workspace
and within the copied replay. The fixture checks that `CLEAN=true` removes a passing regression case, and
uses a work root named `saved[1]` to verify that application cleanup
preserves the matching sibling workspace in `saved1`.
[ARM64 observations](workspace-finalization-arm64.json)

## Classic source staging and debugger access

Use the [Classic option loading, limiter, and cross-host container setup](#classic-option-loading-limiter-and-cross-host-replay)
with `-B /src/validation/classic-shell-audit/source_workspace_paths.py --classic-home /opt/cti`
as the final arguments.

The application fixture stages a bracketed unit and source directory,
verifies the source links, and reproduces the output mismatch in a copy.
The scripted fixture selects a directory alias, stages a dangling
fixture link, and replays the saved invoker in a copy. The meta-driver
fixture uses `saved[1]` and `saved1` to check that only the selected work
root gets shared debugger permissions. It checks the legacy core mode,
group directory access, and the modes of an archived core and a linked
core target. [ARM64 observations](source-workspace-paths-arm64.json)

## Classic meta-driver workspace

Use the [Classic option loading, limiter, and cross-host container setup](#classic-option-loading-limiter-and-cross-host-replay)
with `-B /src/validation/classic-shell-audit/meta_workspace.py --classic-home /opt/cti`
as the final arguments.

The fixture runs both Classic driver debug launchers twice from copied
recipes with data collection enabled. It verifies exact environment bytes,
private collection logs, and preservation of the original campaign result
and collection directory. A separate empty-unit run writes its
enumeration marker to the literal work root and leaves a matching
neighbor's enumeration alone. The two scratch scenarios check
`TMmsgs` and unit artifacts independently, then reopen the failure in a
copy. The disk-pressure scenario uses the Classic copy fault flag and
checks both the published evidence and the retained worker scratch.
Two additional runs fail the message copy, then exercise a failing `df`
command and an invalid disk-space report. Both runs collect and replay
the artifacts, record `CopyFailUnknown`, and log the retained scratch path.
[ARM64 observations](meta-workspace-arm64.json)

## Classic TM campaign paths

Use the [Classic option loading, limiter, and cross-host container setup](#classic-option-loading-limiter-and-cross-host-replay)
and bind-mount `bin/TM.pl` read-only at `/opt/cti/bin/TM.pl`. Pass
`-B /src/validation/classic-shell-audit/tm_campaign_paths.py --classic-home /opt/cti`
as the final arguments.

The fixture repeats a selected campaign while preserving neighboring
workspaces and logs, verifies that an invalid `.clean` log directory
and the previous campaign survive rejection, launches a unit whose bracketed name has a
wildcard match in the launch directory, and exercises a failed disk probe
that produced numeric output. It also checks the order and exit status of
literal post-processing hooks and verifies that message preparation,
retention, and cleanup apply to the selected work root.
[ARM64 observations](tm-campaign-paths-arm64.json)

## Classic triage KEEP paths

Use the [Classic option loading, limiter, and cross-host container setup](#classic-option-loading-limiter-and-cross-host-replay)
with `-B /src/validation/classic-shell-audit/triage_keep_paths.py --classic-home /opt/cti`
as the final arguments.

The fixture qualifies unit-local application triage, case-local regression
triage, and an explicit external KEEP path with spaces, brackets, quotes,
escaped dollar signs, and an unescaped directory reference. It checks that passing cleanup preserves
a neighboring KEEP directory, failing cleanup keeps visible and hidden symlink payloads, and
a directory-script build log follows the case into its saved directory.
The application, regression, and directory-script scenarios replay from
isolated copies. [ARM64 observations](triage-keep-paths-arm64.json)

## Classic result reporting

Use the [Classic option loading, limiter, and cross-host container setup](#classic-option-loading-limiter-and-cross-host-replay)
and bind-mount `bin/genTestLog` read-only at `/opt/cti/bin/genTestLog`. Pass
`-B /src/validation/classic-shell-audit/result_reporting.py --classic-home /opt/cti`
as the final arguments.

The nine isolated fixtures cover case verdicts, completed unit reconciliation,
file-backed progress, cancellation-only results, standalone reports, campaign
membership, hook ordering, and summary publication. They verify that Missing
verdicts survive a copy with only the saved messages or an older final report.
Extra message files cannot contribute results, and missing enumeration or
invalid TMUnits entries leave the existing summary intact.
[ARM64 observations](result-reporting-arm64.json)

## Classic configuration and test discovery

Use the [Classic result reporting container setup](#classic-result-reporting)
with `-B /src/validation/classic-shell-audit/option_layers.py --classic-home /opt/cti`
as the final arguments. The fixture runs the existing `/opt/cti/bin/filepp`.
The eight cases cover literal preprocessor arguments, failed preprocessing,
assignment parsing, per-test pattern selection, explicit multi-source cases,
scoped environment names, normalized-key collisions, and per-iteration options.
The GCC collision fixture checks full and filtered runs and a literal override
for the dashed case. The multi-source fixture rebuilds a saved compile recipe
from a copy.
[ARM64 observations](option-layers-arm64.json)

## Classic selection, compiler maps, and master lookup

Use the [Classic configuration and test discovery container setup](#classic-configuration-and-test-discovery)
and bind-mount `Scripts/generateUnitList.pm` read-only at `/opt/cti/Scripts/generateUnitList.pm`.
Pass `-B /src/validation/classic-shell-audit/selection_masters.py --classic-home /opt/cti`
as the final arguments.

The ten checks cover root and overlapping selections, subgroup skips, scoped
children, invalid hierarchy, source discovery, case filtering, compiler maps,
qualifiers, and ordered master selection. The fixtures use local GCC and
Classic script campaigns, force the Perl fallback for case and master lookups,
and replay a comparison in a disposable copy.
[ARM64 observations](selection-masters-arm64.json)

## Classic build environment and worker scratch

Use the [Classic selection and master lookup container setup](#classic-selection-compiler-maps-and-master-lookup)
with `-B /src/validation/classic-shell-audit/build_environment.py --classic-home /opt/cti`
as the final arguments.

The ten checks run actual Classic regression campaigns with GCC, saved recipes,
and disposable worker scratch. They cover literal search directories, expansion of multiple named variables
within one include or library argument, alternate
linker paths, saved arguments, exact data-mode mappings, atomic environment
publication, environment load errors, repeatable time limits, scratch allocation,
and collection of a newline-bearing artifact and its symlink. Replays use copies.
[ARM64 observations](build-environment-arm64.json)

## Closeout inventory

Run the syntax inventory commands [above](#classic-shell-audit-verification)
from the reviewed checkout. Compare the tracked paths with the
[path-by-path disposition](../../doc/audits/classic-shell-disposition.tsv).

```sh
lab=$(mktemp -d)
git ls-files -- '*.sh' | LC_ALL=C sort > "$lab/tracked"
tail -n +2 doc/audits/classic-shell-disposition.tsv | cut -f1 | LC_ALL=C sort > "$lab/disposition"
diff -u "$lab/tracked" "$lab/disposition"
```

The retirement check copied the shipped `Regression/lno` unit to a
disposable ARM64 workspace and ran the Classic `collectTests` reader twice with
the stock compiler extension map and all languages. Omitting
`Src/struct_split_regression.sh` produced identical case-to-source mappings for
all six cases. The shipped Classic Add tests command sent both a source
and a master to an offline mock SVN client with the old ClearCase wrapper
absent. The B13 fixture checks its retired paths and retained compatibility
sources, including the Python host sweeper and SSH adapter. The gzip and selector retirement checks compare the archived alias and\nwrapper against their canonical replacements in disposable campaign workspaces\nand on loopback TCP fixtures. Deployment checks use the
[closeout handoff](../../doc/audits/classic-shell-audit.md#site-handoff-and-rollback).

The host and worker caller audit exercised the archived positional UTM launcher
and compared it with the shipped Classic manager's `-unit` invocation.
The archived launcher reached the external UTM only with its original
positional arguments. The stock regression driver enumerated and passed the C
fixture. The host cleanup and SSH wrapper checks still cover their active
compatibility contracts. [Caller audit](../../doc/audits/classic-shell-audit.md#retired-shell-paths)
