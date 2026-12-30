# From a Git commit to a running OpenCTI test

[Documentation home](index.md) · [Download PDF](../../output/pdf/git-test-tutorial.pdf) · [Regression](#1-add-a-gcc-regression) · [Application](#2-add-an-application) · [Benchmark](#3-add-a-benchmark) · [Update a test](#change-a-test-without-changing-its-history)

Start with a source file in Git. Finish with a result you can trace to the source revision, compiler and inputs. You can complete the first two lessons and the benchmark rehearsal with a local Docker worker. The benchmark lesson shows where a site with a licensed SPEC CPU2017 installation connects its own tools.

| What you want to add | What the user selects | How to tell it worked |
| --- | --- | --- |
| One GCC regression | `Regression/GCCCompile/complex-1.c` | GCC compiles the source at `-O0`. This case has no link or execution step. |
| A program with its own build | `Applications/GSLConst` | GNU Make builds an example from OpenCTI's GSL application and compares its output with the saved answer. |
| A benchmark | `Perf/ex1`, then `Perf/CPU2017/505.mcf_r` | First verify the dataset and comparison locally. Then qualify the site wrapper with SPEC's tools. |

## Who does what

The test author commits the source, settings and expected answers. A dashboard user chooses `Add tests → From Git` and enrolls the cases. The worker operator registers an execution plan for that source review and compiler image. You can play all three roles in the practice setup below.

```text
Git checkout on the dashboard host
  → Browse revision and Discover tests     save a private snapshot
  → Enroll selected tests                 list cases in All tests and Submit tests
  → Resolve a worker plan                 pin snapshot, options and image
  → Submit run                            create one fresh workspace per attempt
  → Run progress and Attempt details      inspect the verdict and saved files
```

Keep three identifiers separate. The Git commit identifies the revision. The `Source review` identifies the snapshot of the selected paths at that revision. The `plan ID` identifies how the worker will test it. A case can be visible before a compatible plan exists.

### Already have a dashboard?

If the operator has registered the repositories and worker plans, go straight to [enrollment](#enroll-in-the-browser). The table gives the exact form values used here. The practice rows require the commits created in the lessons. Substitute your registered repository names. For a first run with an existing OpenCTI checkout, start with `bug15841.c`.

| Lesson | Repository | Source path | External destination |
| --- | --- | --- | --- |
| [GCC compile only](#import-a-standalone-upstream-case) | `practice` | `gcc/compile` | `Regression/GCCCompile` |
| [GCC run and compare](#add-execution-and-output-comparison) | `default` | `cti_groups/Regression/lno/Src/bug15841.c` | Leave blank |
| [Full GSL enrollment](#see-how-opencti-stores-gsl) | `default` | `cti_groups/Applications/gsl-1.14` | Leave blank |
| [GSL example run](#prepare-the-smaller-unit-in-git) | `practice` | `cti_groups/Applications/GSLConst` | Leave blank |
| [Benchmark rehearsal](#rehearse-the-benchmark-workflow) | `default` | `cti_groups/Perf/ex1` | Leave blank |
| [CPU2017 wrapper](#enroll-a-spec-cpu2017-benchmark) | `practice` | `wrappers/cpu2017/505.mcf_r` | `Perf/CPU2017/505.mcf_r` |

If you are starting from scratch, [set up the lab](#set-up-a-private-practice-dashboard) and [define the registration function](#register-the-worker-plan) once. Then follow any lesson. The optional [failure exercise](#practice-a-failed-update) builds on the GSL example.

## Set up a private practice dashboard

Use a current [OpenCTI source checkout](https://github.com/open64-compiler/opencti), Git, Bash, Python 3.9 or later, curl and local Docker. Start in the checkout root. Stay in one Bash session so the variables below remain available. Use a checkout that includes `cti/repositories.py` and `validation/dashboard-triage/`. This example targets Linux ARM64 on Apple silicon. It uses new directories and a free loopback port. Your usual dashboard can keep running.

### Prepare the worker

Build the ARM64 Linux image with the [practice Dockerfile](../../validation/dashboard-triage/Dockerfile). To reuse a compatible image, set `worker` to its tag and skip the build. Check for Python 3.9+ at `/usr/bin/python3`, `/bin/bash`, `tar` and the compiler tools. The examples use `gcc`, `g++`, GNU `make` 3.82 or newer, GNU `diff` and `cmp` under `/usr/bin/`.

<!-- copy-command -->
```sh
worker=opencti:git-tutorial-arm64
docker build --platform linux/arm64 -t "$worker" \
  -f validation/dashboard-triage/Dockerfile validation/dashboard-triage
```

Check that the worker reports `linux/arm64`. On native Linux x86-64, use `linux/amd64` consistently in the build, configuration and regression manifests, and `x86_64` for `CTI_TARGET_ARCH`.

<!-- copy-command -->
```sh
docker image inspect "$worker" --format '{{.Os}}/{{.Architecture}}'
image=$(docker image inspect "$worker" --format '{{.Id}}')
docker run --rm --network none "$image" /usr/bin/gcc -dumpfullversion
```

### Create a results store and register two repositories

The `default` repository is this OpenCTI checkout. The new `practice` repository will hold the files you add. Use your normal Git identity for local commits. If your Git identity is configured per repository, set `user.name` and `user.email` for the new repository after `git init` and before the first commit. Nothing here pushes a branch or writes to your usual results store. Keep the printed lab path to find your work later.

<!-- copy-command -->
```sh
cti=$(git rev-parse --show-toplevel)
lab=$(mktemp -d /tmp/opencti-git.XXXXXXXX)
lab=$(cd "$lab" && pwd -P)
suite="$lab/suite"
state="$lab/results"
adoption="$lab/adoption.json"
config="$lab/config.json"
printf 'Practice directory: %s\n' "$lab"
git init -q "$suite"
git -C "$suite" commit --allow-empty -qm "Start the private tutorial suite"
python3 -B - "$cti" "$lab" <<'PY'
import json, secrets, sys
from pathlib import Path
from cti.store import Store

checkout, lab = map(Path, sys.argv[1:])
Store.create(lab / "results")
(lab / "drafts").mkdir(mode=0o700)
settings = {
    "checkout": str(checkout), "state": str(lab / "enrollment"),
    "drafts": str(lab / "drafts"), "client_token": secrets.token_urlsafe(32),
    "repositories": {"practice": {"checkout": str(lab / "suite")}}
}
path = lab / "adoption.json"
path.write_text(json.dumps(settings))
path.chmod(0o600)
(lab / "config.json").write_text(json.dumps({
    "resources": {"local-docker": {"platform": "linux/arm64"}}
}))
PY
```

Keep the private configuration, tokens, enrollment cache, results and debugging sessions outside Git. In a team installation, ask the operator to [register your existing checkout](adding-tests.md#register-repositories). The browser chooses a registered name. It never needs your repository password.

### Start the dashboard

<!-- copy-command -->
```sh
python3 -Bu -m cti.serve --state-dir "$state" --config "$config" \
  --adoption-config "$adoption" --port 0 --enable-launcher --enable-replay &
tutorial_pid=$!
```

Open the `http://127.0.0.1:…` address it prints. Leave the process running. To stop only this practice dashboard later in the same shell, use `kill -TERM "$tutorial_pid"`. The lab is temporary. Move anything you want to keep into a managed repository or durable store before cleaning up.

## Repeat these steps for each example

### Enroll in the browser

1. Choose `Add tests`. Expand `From Git · add a test, suite or benchmark`.
2. Choose the repository given in the lesson. Use `HEAD` for `Branch, tag or commit`, then `Browse revision`. Compare the displayed commit with `git -C "$suite" rev-parse HEAD` for `practice` or `git -C "$cti" rev-parse HEAD` for `default`.
3. Enter `Source path` relative to that repository. Leave `External destination` blank for a tree already under `cti_groups/`. For a plain directory, supply the unit name given in the lesson. OpenCTI maps them to the unit’s `Src/` in the snapshot. The repository stays in its original layout.
4. Choose `Discover tests`. Review the names and file count. All cases start selected. To enroll a subset, use `Clear selection`, filter, then `Select matching`. Filtering alone leaves the other cases selected.
5. Choose `Enroll selected tests` and copy the full `Source review` ID. You can recover it from `Registered sources`. Check `All tests`. A disabled row in `Submit tests` is expected until you register its plan.

### Register the worker plan

Define this convenience function once in Bash. Each lesson creates a directory with `run.opt` and any extra worker files. The function packs those files, combines them with the enrolled Git snapshot and prints a summary of the resulting plan. Enter the source review when prompted. Run each registration block on its own so the prompt can read your reply. Keep `groups/` out of this archive because Git supplies that tree.

<!-- copy-command -->
```sh
register_tutorial_plan() {
  local packet="$1" selector="$2" test_id="$3" review
  read -r -p 'Paste the Source review ID: ' review
  python3 -B - "$lab/$packet" <<'PY' || return 1
import sys, tarfile
from pathlib import Path
root = Path(sys.argv[1])
with tarfile.open(root.with_suffix(".tar"), "w") as archive:
    for item in sorted(root.iterdir()):
        archive.add(item, arcname=item.name)
PY
  python3 -B -m cti.native_catalog --state-dir "$state" --config "$config" \
    resolve --native-only --archive "$lab/$packet.tar" --image "$image" \
    --adoption-config "$adoption" --source-review "$review" \
    "$selector" "$test_id" > "$lab/$packet.plan.json" &&
  python3 -B - "$lab/$packet.plan.json" <<'PY'
import json, sys
from pathlib import Path
plan = json.loads(Path(sys.argv[1]).read_bytes())
print("Git commit", plan["git_source"]["revision"])
print("Plan", plan["id"])
print("Cases", [test["id"] for test in plan["tests"]])
PY
}
```

### Submit and check the result

Return to `Submit tests` from the enrollment receipt, or reload the page and search for the exact test ID. Confirm `Target machine` is the local worker and `Compiler version` matches the pinned image. Keep the plan's options, select the checkbox and choose `Submit run`. Follow `View run in Run matrix → Run progress`. Open `Attempt details` to inspect phases, commands, artifacts and the original master where applicable.

## 1. Add a GCC regression

### Import a standalone upstream case

This [GCC 13.3.0 test](https://github.com/gcc-mirror/gcc/blob/releases/gcc-13.3.0/gcc/testsuite/gcc.c-torture/compile/complex-1.c) exercises complex arguments. Its external functions have no definitions here. Compiling the translation unit is the intended check. Use a private copy for practice. In a shared suite, retain upstream notices, provenance and any local patches under your normal review process.

<!-- copy-command -->
```sh
(
  set -e
  cd "$suite"
  mkdir -p gcc/compile
  base=https://raw.githubusercontent.com/gcc-mirror/gcc/releases/gcc-13.3.0
  url="$base/gcc/testsuite/gcc.c-torture/compile/complex-1.c"
  curl -fsSL "$url" -o gcc/compile/complex-1.c
  expected=f1f2fe9e4782e558a8f24c78885e932998f431b5fc3ad10bc527a0e71f464685
  python3 -c 'import hashlib, pathlib, sys
actual = hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest()
if actual != sys.argv[2]:
    sys.exit("GCC source checksum mismatch")' gcc/compile/complex-1.c "$expected"
  printf '%s\n' "$url" > gcc/UPSTREAM
  git add -- gcc/UPSTREAM gcc/compile/complex-1.c
  git commit -m "Import GCC 13.3.0 complex argument compile regression"
)
```

#### Check the import before enrollment

Run `git -C "$suite" show HEAD:gcc/UPSTREAM` to see where the file came from. Use `git -C "$suite" ls-tree -r --name-only HEAD -- gcc` to check the committed paths.

```text
gcc/
  UPSTREAM              provenance retained in Git
  compile/
    complex-1.c         file selected for the regression unit
```

Enroll with repository `practice`, source path `gcc/compile` and external destination `Regression/GCCCompile`. Expect `Regression/GCCCompile/complex-1.c`. The `UPSTREAM` record stays outside the selected directory. It will not become a test.

If you maintain a GCC Git mirror, you can instead select the individual file at `gcc/testsuite/gcc.c-torture/compile/complex-1.c` there, using the same destination in a fresh catalog.

For cases with local headers, enroll the containing directory and add `export INCLUDE_PATH=.` to `run.opt`. GCC then searches the captured `Src/` tree. The worker copies only the selected sources and declared auxiliary files into the build directory.

### Register the compile-only case

The options disable linking and execution. The registration manifest identifies the exact C compiler, worker architecture and cases permitted in this plan.

<!-- copy-command -->
```sh
mkdir -p "$lab/gcc"
cat > "$lab/gcc/run.opt" <<'EOF'
export SELECTIONS=Regression/GCCCompile
export TESTS=complex-1.c
export CC=/usr/bin/gcc
export CTI_TARGET_ARCH=aarch64
export CTI_TARGET_COMPILER=GCC
export DATA_MODE=
export DATA_MODE_CHECK=false
export OPT_LEVEL=0
export LINK_TESTS=false
export RUN_TESTS=false
export OUTPUT_COMPARE=false
EOF
cat > "$lab/gcc/regression-suite.json" <<'EOF'
{
  "schema": "opencti.regression-suite/v1",
  "unit": "Regression/GCCCompile",
  "worker": {"platform": "linux/arm64", "compiler": "/usr/bin/gcc"},
  "cases": {"complex-1.c": {"allow_overrides": false}}
}
EOF
register_tutorial_plan gcc --source-case Regression/GCCCompile/complex-1.c
```

Submit the case. Look for `Compile` and the equivalent of `/usr/bin/gcc -O0 -c complex-1.c`. A pass here covers compilation only. Keep the GCC source revision and the compiler under test separate. Changing the image or compiler can change the outcome of this same source. OpenCTI does not translate [GCC's DejaGNU directives](https://gcc.gnu.org/onlinedocs/gccint/Test-Directives.html). For target restrictions, expected diagnostics, generated assembly checks or multiple optimization levels, preserve those checks in a qualified plan or run the suite's own harness.

### Follow the file into the test directory

| Location | What happens |
| --- | --- |
| Git `gcc/compile/complex-1.c` | The dashboard reads a committed blob. Uncommitted edits stay in your checkout. |
| `$lab/enrollment/sources/` | Discovery saves the review and content-addressed blobs. Enrollment records which review owns the test ID. |
| `$state/native-work/<attempt-id>/input/` | The controller stages `inputs.tar`, `recipe.json` and the worker program for this attempt. |
| `/tmp/opencti/input/groups/Regression/GCCCompile/Src/` | The worker unpacks the pinned input archive inside Docker. |
| `/tmp/opencti/output/work/Regression/GCCCompile/` | The worker creates the directory, copies `complex-1.c`, writes `complex-1.env` and `complex-1.compile.sh`, and invokes GCC here. |

The worker receives a read-only input mount at `/cti-input/` and has networking disabled. It never runs `git pull`. Each attempt gets a fresh container workspace even when the path inside the container is the same. After verified collection, the temporary workspace can disappear. Use `Attempt details` to find retained evidence.

### Add execution and output comparison

For a complete compile, link, run and compare cycle, use a second case shipped with OpenCTI. This is an OpenCTI regression compiled with GCC. Inspect its [source](../../cti_groups/Regression/lno/Src/bug15841.c), [test settings](../../cti_groups/Regression/lno/Src/bug15841.tmconfig) and [expected output](../../cti_groups/Regression/lno/Masters/bug15841.out).

```text
cti_groups/Regression/
  tmconfig                      shared driver, include and master settings
  lno/
    Src/bug15841.c              program
    Src/bug15841.tmconfig       -O3 and execution settings
    Masters/bug15841.out        reviewed answer
```

Enroll `default` → `cti_groups/Regression/lno/Src/bug15841.c` with the external destination blank. The review includes the surrounding unit and inherited settings. The plan below selects the standalone source. Use `--source-unit` for multi-file cases with `.list` files or `tmconfig.list`.

<!-- copy-command -->
```sh
mkdir -p "$lab/lno"
cat > "$lab/lno/run.opt" <<'EOF'
export SELECTIONS=Regression/lno
export TESTS=bug15841.c
export CC=/usr/bin/gcc
export CTI_TARGET_ARCH=aarch64
export CTI_TARGET_COMPILER=GCC
export DATA_MODE=
export DATA_MODE_CHECK=false
export MASTER_FILE_PATH="../Masters"
export RUN_TESTS_CHECK_EXIT=true
export RUN_TESTS_PAD_OUTPUT=true
EOF
cat > "$lab/lno/regression-suite.json" <<'EOF'
{
  "schema": "opencti.regression-suite/v1",
  "unit": "Regression/lno",
  "worker": {"platform": "linux/arm64", "compiler": "/usr/bin/gcc"},
  "cases": {"bug15841.c": {"allow_overrides": false}}
}
EOF
register_tutorial_plan lno --source-case Regression/lno/bug15841.c
```

Submit `Regression/lno/bug15841.c`. The worker takes the master from `../Masters` relative to `Src` and writes a read-only `bug15841.out.master` in the work directory. The program prints `3` to stderr. With padding enabled, the combined output is `\n3\n\n`. Look for all four successful phases. When adding a new regression, commit its source, test settings and reviewed master together. Add new units to the parent `CHILDREN` list for group-wide discovery.

## 2. Add an application

### See how OpenCTI stores GSL

Enroll repository `default`, source path `cti_groups/Applications/gsl-1.14`, external destination blank. Expect one case, `Applications/gsl-1.14`. An application owns its build and validation. You select the unit once, even though it contains hundreds of source files.

```text
cti_groups/Applications/
  tmconfig                           application driver and child units
  gsl-1.14/
    tmconfig                         MAKEWRAPPER=Makefile.CTI
    Src/
      Makefile.CTI                   OpenCTI entry points
      configure                      upstream configuration
      doc/examples/const.c           one example program
      doc/examples/const.out         expected output
      const/gsl_const_mksa.h         constants used by the example
      ...                            rest of the library
```

Read the [GSL wrapper](../../cti_groups/Applications/gsl-1.14/Src/Makefile.CTI). Its `compile` target configures and builds the project. Its `validate` target runs the upstream checks. The `UNIT_DRIVER=application.py` setting selects the application contract in the native Python resolver.

The full GSL source fits the Git review limit of 25,000 files and 128 MiB. It exceeds the native execution packet limit of 256 entries and 2 MiB of expanded files, including worker inputs. Leave the full unit enrolled. The same enrollment steps work for `cti_groups/Applications/hmmer-2.3.2`, whose full source also exceeds the byte limit. The following exercise runs a single GSL example from the same revision under a separate test ID. A passing example covers just this program.

### Prepare the smaller unit in Git

Read committed files with `git show` so local edits cannot enter the example. Preserve the license, record the source revision, and put the header where the program's include expects it. The local wrapper uses GNU Make's `.RECIPEPREFIX` so the copied commands need no tab characters.

<!-- copy-command -->
```sh
(
  set -e
  rev=$(git -C "$cti" rev-parse HEAD)
  upstream=cti_groups/Applications/gsl-1.14/Src
  cd "$suite"
  unit=cti_groups/Applications/GSLConst
  mkdir -p "$unit/Src/gsl"
  printf 'CHILDREN=GSLConst\nUNIT_DRIVER=application.py\n' > cti_groups/Applications/tmconfig
  printf 'MAKEWRAPPER=Makefile.CTI\n' > "$unit/tmconfig"
  printf 'OpenCTI %s %s\n' "$rev" "$upstream" > "$unit/UPSTREAM"
  git -C "$cti" show "$rev:$upstream/doc/examples/const.c" > "$unit/Src/const.c"
  git -C "$cti" show "$rev:$upstream/doc/examples/const.out" > "$unit/Src/const.out"
  git -C "$cti" show "$rev:$upstream/const/gsl_const_mksa.h" > "$unit/Src/gsl/gsl_const_mksa.h"
  git -C "$cti" show "$rev:$upstream/COPYING" > "$unit/Src/COPYING"
  cat > "$unit/Src/Makefile.CTI" <<'MAKE'
.RECIPEPREFIX := >
.PHONY: compile validate
compile:
>$(CC) $(EXTRA_FLAGS) $(EXTRA_CFLAGS) -I. const.c -o light
validate:
>./light > actual.out
>diff -u --label=const.out --label=actual.out const.out actual.out > compare.results || test $$? -eq 1
MAKE
  git add -- cti_groups/Applications
  git commit -m "Test the GSL light travel time example as one application"
)
```

### Enroll and run the smaller application

Enroll `practice` → `cti_groups/Applications/GSLConst`, leaving external destination blank. If the dashboard still shows the previous commit, choose `Browse revision` again. Expect `Applications/GSLConst`.

<!-- copy-command -->
```sh
mkdir -p "$lab/gsl"
cat > "$lab/gsl/run.opt" <<'EOF'
export SELECTIONS=Applications/GSLConst
export CTI_TARGET_ARCH=aarch64
export CTI_TARGET_COMPILER=GCC
export APP_LANG=C
export CC=/usr/bin/gcc
export RUN_TESTS=true
EOF
register_tutorial_plan gsl --source-unit Applications/GSLConst
```

### Inspect the application run

Submit `Applications/GSLConst`. The worker copies the reviewed `Src/` tree into `/tmp/opencti/output/work/Applications/GSLConst/`. The directory contains `Makefile.CTI`, `const.c`, `const.out`, `COPYING` and `gsl/gsl_const_mksa.h`. The contents of `Src/` land directly in the work directory. The unit settings and `UPSTREAM` stay in the input packet.

1. `Compile` runs `/usr/bin/make -f Makefile.CTI compile` with the plan's compiler and flags. It creates `light`.
2. `Run` invokes `/usr/bin/make -f Makefile.CTI validate`. This writes `actual.out` and compares it with the committed `const.out`. The expected minimum is 4.3 minutes and the maximum is 21.0 minutes.
3. `Attempt details` should show a successful run and an empty `compare.results`. In this contract the comparison happens inside `validate`.

| What the wrapper returns | Meaning to OpenCTI |
| --- | --- |
| Zero and a regular, empty `compare.results` | Validation passed. |
| Zero and a nonempty `compare.results` | Output mismatch, `DiffPgmOut`. The file should explain the difference. |
| Nonzero, or a missing or linked marker | Validation failed to complete correctly. Inspect the execution log. |

The two GNU diff labels suppress changing timestamps so a replay of the same mismatch produces the same diagnostic. The wrapper accepts `diff` exit 1 as a completed comparison with differences. A higher exit code fails the recipe. Never create an empty marker after a failed command.

## 3. Add a benchmark

### Rehearse the benchmark workflow

Use this small benchmark to check that your worker can select an input, build a program, run it and compare the answer. It uses the application contract. No SPEC files are needed.

Enroll `default` → `cti_groups/Perf/ex1`, leaving the destination blank. Expect `Perf/ex1`. Inspect [the unit in Git](../../cti_groups/Perf/ex1/Src/Makefile.perf) and its [parent settings](../../cti_groups/Perf/tmconfig).

```text
cti_groups/Perf/
  tmconfig                            selects Makefile.perf
  bin/                                shared run and comparison helpers
  ex1/Src/
    bin -> ../../bin                  tracked link to the shared helpers
    Makefile.perf, Makefile, ex1.cc    build and validation
    data/test/input/ex1.in            input 10
    data/test/output/ex1.out          expected answer 98
```

The shared directory link is expanded from the same Git commit. The setup hook below gives the existing [recipe generator](../../cti_groups/Perf/bin/run_utils/gen_spec_run_script.sh) the path to the captured sources. It creates a new recipe in the private work directory. Keep `SPECIN` and `SPECOUT` on the same dataset for this run.

<!-- copy-command -->
```sh
mkdir -p "$lab/perf/dependencies"
cat > "$lab/perf/run.opt" <<'EOF'
export SELECTIONS=Perf/ex1
export RUN_TESTS=true
export CTI_TARGET_ARCH=aarch64
export CTI_TARGET_COMPILER=GCC
export APP_LANG=CXX
export CXX=/usr/bin/g++
export UNIT_MAKEVARS="SPECIN SPECOUT"
export APPLICATION_SETUP_HOOKS=/tmp/opencti/input/dependencies/setup-perf.py
export Perf_ex1_SPECIN=test
export Perf_ex1_SPECOUT=test
EOF
cat > "$lab/perf/dependencies/setup-perf.py" <<'PY'
#!/usr/bin/python3
import os, subprocess, sys
from pathlib import Path
unit, workspace = sys.argv[1:]
if unit != "Perf/ex1" or Path.cwd() != Path(workspace):
    raise SystemExit("Unexpected Perf workspace")
src = Path(os.environ["CTI_GROUPS"]) / unit / "Src"
data = subprocess.check_output(
    [src / "bin/run_utils/gen_spec_run_script.sh"],
    env=dict(os.environ, UNITSRCPATH=str(src), SPECIN="test", SPECOUT="test"))
recipe = Path("run.test.sh")
with recipe.open("xb") as stream:
    stream.write(data)
recipe.chmod(0o755)
PY
chmod 755 "$lab/perf/dependencies/setup-perf.py"
register_tutorial_plan perf --source-unit Perf/ex1
```

Submit `Perf/ex1`. In `/tmp/opencti/output/work/Perf/ex1/`, the worker stages the contents of `Src/`, generates `run.test.sh` and builds `ex1`. The validation recipe creates a fresh `run/`, copies the program and inputs, and compares the result against the committed answer. Look for `98` in `run/00000001/ex1.out` and an empty `compare.results`. Keep inputs and expected answers paired under version control. Reusing a previous `run/` directory would mix results from different attempts.

### Enroll a SPEC CPU2017 benchmark

Use [505.mcf_r](https://www.spec.org/cpu2017/Docs/benchmarks/505.mcf_r.html), a C benchmark, as the first case. You can practice Git enrollment with the files below. Running the real benchmark requires an authorized CPU2017 installation and a site adapter. OpenCTI does not supply either. This example checks correctness on the small test dataset. It produces no reportable SPEC score.

#### Decide what belongs in Git

| Location | Keep here | How the worker gets it |
| --- | --- | --- |
| Team Git repository | One wrapper per benchmark, dataset choice, adapter revision, reviewed compiler settings and a manifest identifying the suite release and content digest | OpenCTI snapshots the selected directory and copies it into the attempt. |
| Restricted site storage | Licensed sources, headers, datasets, reference answers, suite tools and any restricted configuration | The operator provisions and verifies these on the approved worker before execution. |
| Private results store | Git review, plan, image ID, approved logs, comparison summary and replay prerequisites | The collector saves the work directory and phase output. Review what the wrapper prints and leaves there. |

If your terms permit a restricted Git mirror of the licensed tree, keep it separate, restrict access and pin its full commit in the site manifest. Otherwise record the release and checksum of the approved installation. The operator materializes that exact version when preparing the worker. Keep credentials, licensed files, build trees and raw run directories out of the shared test repository. Never enroll a directory containing the licensed installation just to pick up its wrapper.

#### Prepare an approved worker

For a local Docker plan, use an approved, pinned image provisioned with the installation, site compiler configuration and adapter. The ordinary tutorial image lacks these files. This worker has no network access or automatic mount of a host SPEC directory. Check [resource limits](resource-policy.md) for temporary space, maximum file size, memory, time and captured evidence before resolving the plan. If the approved installation cannot run under these constraints, keep the case enrolled until an appropriate worker is available.

### Create a small wrapper repository entry

This practice wrapper declares a contract for a site program at `/opt/site/bin/cpu2017-case`. It deliberately fails if the program is absent. Before real use, replace the example installation ID with one that the site adapter verifies against its immutable installation manifest.

<!-- copy-command -->
```sh
(
  set -e
  cd "$suite"
  unit=wrappers/cpu2017/505.mcf_r
  mkdir -p "$unit"
  cat > "$unit/profile.json" <<'JSON'
{
  "installation": "example-cpu2017-installation",
  "benchmark": "505.mcf_r",
  "size": "test",
  "tune": "base",
  "iterations": 1,
  "copies": 1
}
JSON
  cat > "$unit/Makefile.CTI" <<'MAKE'
.RECIPEPREFIX := >
.PHONY: compile validate
export CC EXTRA_FLAGS EXTRA_CFLAGS
compile:
>/opt/site/bin/cpu2017-case build profile.json
validate:
>/opt/site/bin/cpu2017-case validate profile.json
>test -f compare.results && test ! -L compare.results
MAKE
  git add -- "$unit"
  git commit -m "Register the CPU2017 505.mcf_r validation wrapper and test profile"
)
```

Choose `Add tests → From Git`. Set repository to `practice`, source path to `wrappers/cpu2017/505.mcf_r` and external destination to `Perf/CPU2017/505.mcf_r`. Discover and enroll the single case. The review maps both files to `groups/Perf/CPU2017/505.mcf_r/Src/` and supplies a `tmconfig` selecting the application driver and `Makefile.CTI`. Verify the case appears in both catalogs. Leave it disabled until the site worker is ready.

The reviewed input and the site installation meet inside the container. Keep the writable suite output separate so the collector can retain the wrapper and shareable diagnostic without copying the full benchmark tree.

```text
OpenCTI work directory       Makefile.CTI, profile.json, compare.results
Site installation           read-only sources, tools and configuration template
/tmp/cpu2017-config/        writable site.cfg, includes and backups
/tmp/cpu2017-work/           private build and run directories
```

### Give each attempt a private SPEC configuration

`--output_root` moves build and run outputs. SPEC still [requires a writable configuration directory](https://www.spec.org/cpu2017/Docs/runcpu.html) because its tools [update hashes and back up configuration files](https://www.spec.org/cpu2017/Docs/config.html). In Local Docker, build and validation run as separate processes in one container. They share its private `/tmp` until that attempt ends.

#### Prepare the image once

In this example `$SPEC` is `/opt/cpu2017`. In the approved image, keep the entire reviewed `config/` tree, including `site.cfg` and its includes, as a read-only template. Use only directories and regular files. Reject links and references to shared writable files. Add these lines to the site Dockerfile after installing the suite.

```dockerfile
RUN test -f /opt/cpu2017/config/site.cfg && \
    test -z "$(find /opt/cpu2017/config ! -type d ! -type f -print -quit)" && \
    mv /opt/cpu2017/config /opt/cpu2017-config-template && \
    ln -s /tmp/cpu2017-config /opt/cpu2017/config
```

#### Copy once during build

Have `cpu2017-case` run this helper with `build` or `validate` before loading the suite environment. Stop on any helper error. The image supplies the link. The first invocation creates its target and copies the template, including hidden files.

```sh
#!/bin/sh
set -eu
umask 077
cfg=/tmp/cpu2017-config
out=/tmp/cpu2017-work
test "$(readlink /opt/cpu2017/config)" = "$cfg"
case "$1" in
  build)
    mkdir -m 700 "$cfg" "$out"
    cp -R /opt/cpu2017-config-template/. "$cfg/"
    chmod -R u+rwX,go-rwx "$cfg"
    ;;
  validate)
    test -d "$out" && test ! -L "$out" || exit 1
    ;;
  *) exit 2 ;;
esac
test -d "$cfg" && test ! -L "$cfg" && test -w "$cfg" || exit 1
test -f "$cfg/site.cfg" && test ! -L "$cfg/site.cfg" && test -w "$cfg/site.cfg" || exit 1
```

`mkdir` rejects stale directories. Validation reuses the exact copy, including build-time hash updates and backups. Never refresh it between phases. Keep both temporary directories outside the collected workspace. A fresh attempt or replay starts with a new `/tmp`. For manual replay, run the saved compile step before validation.

### Provide the site adapter

On each submission the wrapper and profile start in `/tmp/opencti/output/work/Perf/CPU2017/505.mcf_r/`. The adapter must do the following.

1. Check the installation ID, benchmark, dataset and compiler against the approved profile. Reject unsupported choices. In each invocation, run the [private configuration helper](#give-each-attempt-a-private-spec-configuration), then initialize the suite environment with `shrc` on Unix. Return to the wrapper directory to write results.
2. During `build` use the suite tools to build from the read-only sources. Verify the effective compiler and flags in the build log.
3. During `validate` require the same configuration, output root and binary. Fail if any is missing. Let the suite stage the test inputs and apply its reference answers and tolerances.
4. Verify the benchmark and validation outcome in the suite results. Write an empty regular `compare.results` in the OpenCTI work directory only on confirmed success. For a completed numerical mismatch write a nonempty, shareable difference summary and return zero. Return a failure for setup, build, execution or ambiguous validation errors. Preserve approved diagnostics, including the installation ID and effective compiler version. Avoid printing restricted data into captured stdout or stderr.

These are examples of the [runcpu options](https://www.spec.org/cpu2017/Docs/runcpu.html) inside the site adapter. Both phases use the same private `$SPEC/config/site.cfg` and output root.

```text
runcpu --config=site.cfg --output_root=/tmp/cpu2017-work --tune=base \
  --action=build --size=test --noreportable 505.mcf_r
runcpu --config=site.cfg --output_root=/tmp/cpu2017-work --tune=base \
  --action=validate --nobuild --size=test --copies=1 --iterations=1 \
  --noreportable 505.mcf_r
```

#### Register the approved plan

Use this step only after the site checks above. For this example the site image must match the lab's ARM64 platform and provide the selected GCC. Set `site_worker` to its approved local image tag. The subshell keeps your practice image selection unchanged.

<!-- copy-command -->
```sh
(
  set -e
  image=$(docker image inspect "${site_worker:?Set site_worker to the approved image}" \
    --format '{{.Id}}')
  mkdir -p "$lab/spec"
  cat > "$lab/spec/run.opt" <<'EOF'
export SELECTIONS=Perf/CPU2017/505.mcf_r
export CTI_TARGET_ARCH=aarch64
export CTI_TARGET_COMPILER=GCC
export APP_LANG=C
export CC=/usr/bin/gcc
export RUN_TESTS=true
EOF
  register_tutorial_plan spec --source-unit Perf/CPU2017/505.mcf_r
)
```

Submit one case. Check the revision, compiler, `test` dataset, attempt-specific build and run directories, suite validation and collected summary. Keep the exact approved image available for replay. If a licensed prerequisite cannot be restored, treat the saved files as inspection evidence. Follow the [SPEC run and reporting rules](https://www.spec.org/cpu2017/Docs/runrules.html) before undertaking a performance campaign.

## Change a test without changing its history

### Practice a failed update

Start with the successful `Applications/GSLConst` attempt. Save its run link and note the Git commit. In the private practice repository, change the program on a new branch while keeping its expected answer unchanged.

<!-- copy-command -->
```sh
(
  set -e
  cd "$suite"
  git switch -c practice-output-change
  file=cti_groups/Applications/GSLConst/Src/const.c
  python3 -B - "$file" <<'PY'
from pathlib import Path
import sys
path = Path(sys.argv[1])
source = path.read_text()
assert source.count("minimum =") == 1
path.write_text(source.replace("minimum =", "minimum time ="))
PY
  git add -- "$file"
  git diff --cached
  git commit -m "Demonstrate a changed application answer in the tutorial"
)
```

1. Reopen `Add tests → From Git`. Choose `practice`, `HEAD` and `cti_groups/Applications/GSLConst`. Browse the new commit, discover the same case, enroll it and copy the new source review.
2. Run `register_tutorial_plan gsl --source-unit Applications/GSLConst` again with that review. The existing `$lab/gsl/run.opt` still applies. Check the new commit and plan ID, then submit the same case.
3. Expect `DiffPgmOut`. Choose `Triage failure`. Compare `const.out` with `actual.out` and read `compare.results`. Try `Replay in a fresh workspace` if available. Look for the removed line `minimum = 4.3 minutes` and the added line `minimum time = 4.3 minutes`. The earlier passing attempt should still show the original files.
4. To restore the passing version in the lab, select the full earlier Git commit in `Branch, tag or commit`, enroll the same unit again and register its plan. A change of Git branch alone cannot change an enrolled snapshot.

### Keep a team suite current

On the dashboard host, register the suite checkout once using [Register repositories](adding-tests.md#register-repositories). For a team repository, use a dedicated clone of the approved remote. Contributors keep their own clones. They can use `git switch -c add-case`, `git add -- <paths>`, `git diff --cached` and `git commit`, then submit that branch for review through the project’s usual pull request process. Avoid committing generated outputs or local credentials.

- For a new regression, commit the source, any case-specific `tmconfig` or auxiliary inputs, and the reviewed answer when comparison applies. Extend the plan's test selection and manifest. For a new application or benchmark, test its `compile` and `validate` targets before adding the unit to a shared campaign.
- Record the upstream revision, local edits and reason for any new master. Keep plan templates and hooks in a reviewed operator repository as well. Avoid accepting a new answer solely because the current compiler produced it.
- After merge, update the registered checkout. On an extra repository registered with `--allow-fetch`, choose `Fetch origin` and then `refs/remotes/origin/main`, substituting the actual branch name. Fetch updates remote-tracking refs. Local `HEAD` can still point to an older commit.
- Re-enroll from the same registered repository, register a matching plan and run one case before expanding the selection. Keep the old image and approved dependencies for failure replay. A Git commit alone cannot reproduce a compiler environment.

## If a case does not run

| Symptom | First check |
| --- | --- |
| My file is missing from discovery | Check `git -C "$suite" ls-tree -r --name-only HEAD`. Select the committed path with its exact spelling. Check parent `CHILDREN` for a group. |
| The case is listed but disabled | Check the source review, test ID, worker platform, image and prerequisites in `Submit tests`. Register the plan for the active review. |
| A header, helper or master is missing | Check the snapshot boundary. Include the full unit or its reviewed dependencies. A file on the dashboard host is invisible inside the container unless staged. |
| A large suite enrolls but plan resolution fails | Check expanded file count and bytes. Split it into independently valid units or qualify a worker with pinned dependencies. Increasing the artifact capture limit changes output retention only. |
| The build passed and validation failed | Check the selected dataset, wrapper exit status and `compare.results`. Inspect the saved failure before changing any expected answer. |

For details see [Add tests and Git enrollment](adding-tests.md#add-tests-from-git), [submission and triage](web-dashboard-quickstart.md), [Git snapshot handling](../../cti/repositories.py), [plan resolution](../../cti/native_catalog.py), [application recipes](../../cti/adapters/native_wrappers.py) and [worker staging](../../cti/phase_worker.py).
