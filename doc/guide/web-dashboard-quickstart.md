# Test your compiler from the OpenCTI web dashboard

## Test your own compiler

Start with one known-passing test. Have a compiler build, the test source and dependencies, the command and flags, and the expected output or diagnostic. Install OpenCTI or use your existing dashboard and results store.

1. **Choose a worker and register the test.** For the standard Linux x86-64 example, [pin your image and resolve a native plan](#2-register-one-cpu-test-with-your-compiler). On Apple silicon, use a checkout or package with the Java dTM provider to [start the scheduler and register a qualified ARM64 plan](dtm-native-provider.md#start-the-scheduler). For a cross compiler with no target runtime available, [register a qualified compile-only plan](riscv-regression.md#compile-a-retained-case-locally). [H20 setup](#3-register-one-gpu-test-on-h20) is available when you need GPU execution.
2. **Submit one case.** Open **Submit tests**, select the worker, compiler, and preset, and run **Check worker prerequisites** where available. Select the case and submit. If it stays disabled, read the reason shown beside it. A compile-only run verifies the configured compile checks. Target execution needs its own qualified worker.
3. **Verify the result.** Open **View run in Run matrix**, then **Run progress** or **Results**. Confirm the case has a final verdict and the intended compiler and phase were exercised. For a failure, choose **Triage failure** to see the diagnostic and saved command.

### Bring in a suite

1. Commit the source, supporting files and reviewed answers in a registered Git repository. Keep an existing [OpenCTI unit layout](adding-tests.md#layout-and-enrollment) or map a plain source directory to a unit during discovery.
2. In [Add tests → From Git](adding-tests.md#add-tests-from-git), review the revision, discover the cases and enroll the intended selection. Register a plan for the source review and verify one case before expanding coverage.

Try the [GCC, GSL and SPEC CPU2017 tutorial](git-test-tutorial.md) for sample repositories, worker plans and a failure you can replay. For a new upload or proposed change, use the [Git draft workflow](adding-tests.md#review-git-enrollment-in-the-dashboard).

The [compiler-testing standard](compiler-testing-standard.md) covers adapter qualification and baseline comparisons.

## 1. Install OpenCTI

On the machine that will host your dashboard, open a terminal with Git, `curl`, and Python 3.9 or later. Run this once to download the framework and create a private results store.

```sh
opencti="$HOME/opencti-live"
(opencti_setup=$(mktemp) && trap 'rm -f "$opencti_setup"' EXIT &&
  curl -fsSL https://raw.githubusercontent.com/open64-compiler/opencti/master/tools/setup-opencti -o "$opencti_setup" &&
  python3 "$opencti_setup" --install-dir "$opencti")
state="$opencti/state"
```

Change to the **Checkout** directory printed by setup. If you already have a dashboard, use its installed package or checkout and set `state` to its results directory. Keep the compiler and tests in your own repositories. To practice the browser controls with simulated tests first, use the [laptop demo](installation.md#one-command-laptop-setup).

## 2. Register one CPU test with your compiler

The Local Linux worker requires a native `linux/amd64` Docker engine on the dashboard host. Use a locally available `linux/amd64` image containing your compiler, its runtime libraries, and the OpenCTI worker tools. The current C/C++ regression worker also checks for Open64 during preflight. For another compiler, start from a compatible worker image with your executable added and verify one test before enrolling the rest. [CPU worker requirements](../../validation/phase3/README.md#native-execution-and-replay)

Check the Docker engine with `docker version --format '{{.Server.Os}}/{{.Server.Arch}}'`. If it reports a different architecture, use a Linux x86-64 dashboard host for these CPU tests.

For a simple C/C++ regression, arrange a copy of one case like this under `$HOME/compiler-tests/cti-cpu`.

```text
cti-cpu/
  run.opt
  groups/Regression/MyCompiler/tmconfig
  groups/Regression/MyCompiler/Src/hello.c
  groups/Regression/MyCompiler/Masters/hello.out
```

Put the expected stdout in `hello.out`. In `run.opt`, replace the compiler paths with paths inside the Docker image.

```sh
export SELECTIONS=Regression/MyCompiler
export CC=/opt/my-compiler/bin/cc
export CXX=/opt/my-compiler/bin/c++
export LANG_TYPE="C CXX"
```

Put these settings in `groups/Regression/MyCompiler/tmconfig`.

```text
UNIT_DRIVER=regression.pl
MASTER_FILE_PATH=../Masters
OUTPUT_COMPARE=true
RUN_TESTS_CHECK_EXIT=true
RUN_TESTS_PAD_OUTPUT=false
```

Run the following from the OpenCTI checkout. Replace `my-company/compiler:build-123` with the local Docker image tag. A successful resolver prints a JSON plan with your test and saves the plan in `$state`.

```sh
cpu_inputs="$HOME/compiler-tests/cti-cpu"
cpu_packet="$opencti/cpu-inputs.tar"
COPYFILE_DISABLE=1 LC_ALL=C tar -C "$cpu_inputs" -cf "$cpu_packet" run.opt groups
image=$(docker image inspect 'my-company/compiler:build-123' --format '{{.Id}}')
python3 -B -m cti.native_catalog --state-dir "$state" resolve \
  --archive "$cpu_packet" --image "$image" --native-only
```

Repeat the registration when the input files or compiler build change. For an application with its own build system, use an application unit and its [Makefile.CTI wrapper](adding-tests.md#application-wrapper-contract).

## 3. Register one GPU test on H20

Ask your site operator for the approved H20 target and reservation profile, your SSH access to the submit host, the shared staging directory, and the CUDA toolkit path. Check SSH access from the machine hosting the dashboard. [H20 SSH setup and prerequisites](h20-gemm-quickstart.md#before-submitting-live-h20-jobs)

Save the site's launch configuration as `$opencti/h20.json`, outside the checkout. Add an entry to its `tests` object like the one below. Replace the source path with a directory on the dashboard host and use the machine and toolkit IDs from your site's configuration. [Complete H20 configuration example](../../validation/test-launch/README.md#h20-target-machines)

```json
"CUDA/MyCompiler/smoke": {
  "source": "/home/you/compiler-tests/h20-smoke",
  "entry": "run.sh",
  "inputs": ["run.sh", "smoke.cu"],
  "baseline_inputs": ["smoke.cu"],
  "targets": {"h20-lab": ["cuda-13"]}
}
```

Make `run.sh` executable and list all files it needs under `inputs`. The script runs on the GPU worker and creates an empty `compare.results` after successful validation. Run `chmod 600 "$opencti/h20.json"` after saving the configuration.

The H20 Compiler version menu selects the worker's CUDA toolkit. If your own compiler generates CUDA, stage that generated file for the test, or have the registered script invoke your compiler where it is installed. Include the compiler build and emitted CUDA in the test evidence so you can verify which build was exercised. [Open64-to-CUDA example](h20-gemm-quickstart.md)

## 4. Start the dashboard and submit a test

Run the command from the OpenCTI checkout or installed package. If you registered a local image, add `--compiler-label "$image=My compiler build 123"` for a readable build name. For H20, add `--h20-launch-config "$opencti/h20.json"`. For Java dTM, pass the [scheduler spool option](dtm-native-provider.md#register-plans-and-enable-submit-tests).

```sh
python3 -B -m cti.serve --state-dir "$state" --port 8765 \
  --enable-launcher --enable-replay
```

1. Keep the terminal open. Open `http://127.0.0.1:8765/launch` in a browser on the dashboard host. For a dashboard running on a remote host, run `ssh -N -L 8765:127.0.0.1:8765 dashboard-host` on your laptop with the real SSH host name, then open the same URL on your laptop.
2. Select the worker and build you registered, then follow [the walkthrough](#test-your-own-compiler) to submit and check the case. If the test is missing, check that its plan was saved in the store named by `--state-dir`. For an H20 job, select your configured machine and CUDA toolkit.
3. Once the smoke test passes, register the rest of the intended cases. Use **Save as group** to reuse the selection and **By run time** in the Run matrix to compare results.

Press Ctrl-C in the server terminal to stop the web service. Start it later with the same state directory to reopen the results.

To compare a Local Docker or Java dTM submission against an approved reference compiler, select either or both named baselines and check coverage before submitting. [Register, use, and administer compiler baselines](compiler-baselines.md)

## Watch a local run and reopen a failure

Select several local tests on **Submit tests**, then open **Run progress** from the submission row. The page updates the counts and individual test rows from the saved run as verdicts are collected. You can reload or bookmark its URL to return to the same run. The view shows recorded attempt states such as **Queued**, **Running**, and **Failed**. Local Docker workers also report individual phases, including **Compile**, **Run**, and **Compare**. These updates are saved in the run journal, so opening the run URL in a new tab or browser restores the latest recorded phase. Final verdicts and debugging sessions become available after evidence collection.

Choose **Triage failure** on a failed row, or **Triage** beside a failed result in **All tests**. Check the failing step, command, compiler and Git revision. For a comparison failure, start with the highlighted line and column in **Expected** and **Actual**. For a compiler error, start with the file and line in **Compiler diagnostic**. Open a full log to read past the preview.

Choose **Replay in a fresh workspace** to try the saved steps through the original failure. Repeat it without clearing earlier outputs. Each replay shows its own exit codes and, when available, whether the diagnostic matches. **Open in Terminal** gives you a separate working copy for editing or debugging. If the page says **Inspection only**, check the reason and the missing items before trying to restore a capture. [How triage and replay work](debugging-sessions.md#triage-a-failure-in-the-local-dashboard)

Once a failure's replay inputs are saved, choose **Open debugging session** from that test row. The dashboard opens a private Docker workspace while the remaining tests continue. If the server has `--open-replay-in-terminal` enabled on macOS, it can also open Terminal. Otherwise, use the attach command displayed on the page. **Attempt details** opens the existing dashboard view for the captured logs, baseline and replay bundle. [Debugging sessions](debugging-sessions.md)
