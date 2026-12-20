# Run the Git tutorial examples

Run the same checks as [GitHub Actions](../../.github/workflows/compiler-testing-docs.yml) from the root of a trusted OpenCTI checkout. Each pass creates its own temporary Git repository, results store, enrollment cache, session directory and unique Docker tags.

```sh
python3 -B -m unittest discover -s validation/git-tutorial -v
python3 -Bu validation/git-tutorial/check.py
```

The first command checks the guide's setup variables, compiler flags, saved run state and cleanup behavior without Docker. It also simulates a changed artifact digest at dashboard shutdown and requires the lab to stop before submitting the scheduled run. The second command runs the [tutorial examples](../../doc/guide/git-test-tutorial.md) through the Git and triage services and the native harness. Use Python 3.9 or newer, Git, Bash, curl, `shasum` and a local Linux ARM64 Docker engine. On native Linux, use a Docker engine that maps container root to the owner of the private bind mounts. Docker Desktop on Apple silicon supports these mounts directly. The host needs network access to download the checksum-verified GCC 13.3.0 test and build the [practice image](../dashboard-triage/Dockerfile). Test containers run with networking disabled.

The runner clears inherited values of `cti`, `suite`, `state`, `adoption` and `config`. It runs the guide's assignments, checks each path before `git init` and passes the verified values to later commands. A missing assignment fails even if your shell already has the right value.

## Exercise the dashboard in Chromium

Use Node.js 20 or newer, npm and an installed Chrome or Chromium. In a disposable checkout, run the following commands with `CTI_CHROME_PATH` set to your browser executable.

```sh
npm ci --prefix web --ignore-scripts --no-audit --no-fund
export CTI_CHROME_PATH="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
NODE_PATH="$PWD/web/node_modules" python3 -Bu validation/git-tutorial/check.py --dashboard
```

The [browser test](browser.cjs) opens a private loopback dashboard in a fresh browser profile. It uses the shipped pages and real Docker workers. No running OpenCTI service or existing user configuration is needed.

1. Open **Add tests → From Git**, browse the repository and commit, discover the expected case and enroll it. Confirm the case is listed in **All tests**. The full GSL unit must remain visible in **Submit tests** with a reason while it has no plan.
2. Use the tutorial's operator CLI to register the plan for the exact source review. Follow the enrollment receipt to **Submit tests**. Check the local target and image, select the case and submit it.
3. Run `Regression/lno/bug15841.c` a second time from **Start tests** using the same approved plan. Check both schedule paths described below.
4. Follow each submitted run through **Run matrix → Run progress → Attempt details**. Require **Completed** and the correct totals for the submitted run. A passing attempt can appear before the launcher finishes cleanup. Check the saved run for launcher errors and match the verdict, phases, Git revision, input packet and image to the plan.
5. Open the saved GSL failure after the passing commit has been restored and the checkout and cache have gone offline. Use **Triage failure → Replay in a fresh workspace** and check the original diff, replay receipt and evidence integrity.
6. Close the browser and stop the dashboard. Start a new dashboard process on the same results store and find the original failure from **Run history** in a fresh browser. Replay it again as described below.

### Start tests

The browser pass covers both [Start tests workflows](../../doc/guide/scheduling.md#start-tests-from-a-schedule).

- **Dashboard restart.** Before stopping the first dashboard, the lab snapshots the original LNO attempt, its phases, artifact manifest and replay information, including the input and baseline digests. It exports a schedule for `lno/run.opt` and restarts the dashboard on the same private results store. The lab checks the original snapshot immediately after restart, before opening the schedule, and again after the scheduled run. Each read verifies the stored objects against their digests.
- **Native plan.** The `unbound` registration offers no native plan. Only `lno` has a `--classic-launch` binding. Site launch stays disabled for both. Choose **Start tests → lno → Review native plan**. In **Submit tests**, verify the plan ID prefix, `Classic schedule · lno` preset and single preselected case. Review must leave the store unchanged. **Submit run** must create exactly one new submission and a distinct attempt using the original Git review, image, inputs, `-O3` and padded master.
- **Classic site.** A [separate fixture](../classic-web-cutover/start_browser.py) replaces SSH with a local recorder. Chromium checks row and account selection, **Validate schedule**, **Site dry run** and **Run**. Preview and edit must make zero site calls. Each confirmation must make one call and return the reviewed command and request ID. Reloading the receipt must restore the output without repeating the command. This fixture uses its own store and sends no email.

Expect nine native submissions in Chromium, including the extra LNO run. Eight pass. The three mock site confirmations exercise the schedule form separately.

### Reopen a failure after restart

The lab saves the failed `Applications/GSLConst` attempt before restoring the passing revision. Both revisions have the same test name. After the first replay, the lab starts the dashboard in a new Python process with replay enabled and Git enrollment and submission disabled. The practice checkout and enrollment cache stay offline.

1. Open **Run history** from the dashboard home page. Choose the failed run by its label, then choose `Applications/GSLConst` in **Attempts**. Check the run and attempt IDs, the failed verdict and `DiffPgmOut`.
2. Preview `compare.results` and open **Triage failure**. The displayed Git revision and diagnostic must match the original failure.
3. Choose **Replay in a fresh workspace**. Compilation must succeed and the run must reproduce the saved diff. The receipt must identify a different session from the first replay. Both sessions must be cleaned up.

The lab verifies the stored records and their referenced objects before and after the restart and both replays. Neither replay may create a submission or change an attempt, its inputs, baseline or artifacts.

### Retry an interrupted replay

If a replay stops before it produces a receipt, restart the dashboard on the same results store with replay enabled. From **Run history**, choose the original failed run, open **Triage failure** and choose **Replay in a fresh workspace** again. A successful reproduction of this example still reports a failed run with the original diagnostic.

The full CI check exercises this retry in a separate lab. It records the interrupted session ID while Docker volume creation is stalled. After cancellation it must confirm that both the browser driver and dashboard server process groups have exited. A released command lock or an empty session registry alone is insufficient. The check verifies that the browser profile and temporary bundle are gone, releases the partial session and checks the saved evidence before starting a fresh dashboard and browser with the real Docker client. The Git checkout and enrollment cache stay offline.

The retry must use a different session and reproduce the same `DiffPgmOut` diagnostic for the original attempt. The lab checks the attempt, phases, manifest, replay inputs and stored objects against the snapshot from before the interruption. It rejects unconfirmed cleanup, an unrelated workspace or changed evidence. Only the test's injected interruption triggers a retry. An operator's stop request still stops the runner.

### Browser and server shutdown timeouts

Two [timeout scenarios](shutdown_timeout.py) run the same interrupted GSL replay in separate controller processes. One simulates a browser driver group that still exists at the shutdown deadline. The other does the same for the restarted dashboard server. Both send the real termination signals. Only the selected group's final existence check has a simulated response.

Each controller must exit with status 143 after one replay request and zero retries. Before accepting that status, CI requires a separate confirmation that the interruption came from the fixture and that the following checks passed.

- The runner skipped Docker cleanup and kept the private lab, original worker image tag and unfinished session record.
- The saved results and referenced objects still match the pre-interruption snapshot, including the failed attempt, phases, manifest, baseline and replay inputs.
- Both real process groups are gone, the stalled volume command released its lock and the browser profile and temporary bundle are gone.

Only after confirming real shutdown and evidence retention does the fixture release its own session and image through normal ownership checks. A missing confirmation fails the test even if the controller exited 143.

With the browser setup above, run just these two cases from the checkout root.

```sh
NODE_PATH="$PWD/web/node_modules" PYTHONPATH="$PWD/validation/git-tutorial" \
  python3 -Bu -m unittest -v ci.DockerRegressionTest.test_browser_shutdown_timeout \
    ci.DockerRegressionTest.test_server_shutdown_timeout
```

To cancel either run, send `SIGTERM` to the parent Python process. It stops the active controller and its helpers, removes the temporary receipt directory and exits 143 without starting the next case. A receipt arriving during cancellation cannot turn the stop into a passing test.

The GCC version and mount checks each use a named Docker worker with a unique owner label. If cancellation arrives during creation, the controller lets the current probe and its cleanup finish before acting on the stop. Each probe has a five-second run budget. No test starts in that interval.

Each timeout scenario has a 300-second limit. On cancellation or expiry the parent sends `SIGTERM` to the controller and allows up to 15 seconds for it to close the browser and server. It sends `SIGKILL` to any remaining members of the controller's private process group and waits up to two more seconds to confirm shutdown. A missed deadline fails the test even if the controller exits 143 during cleanup. If the group cannot be confirmed gone, the runner reports its ID for inspection.

### Cancel only the standalone parent

The [parent cancellation checks](parent_cancel.py) run the two-case `python3 -m unittest` command above twice. Each time the observer sends one `SIGTERM` to the parent PID. The controller and its children receive no signals from the observer.

| When the observer sends the signal | What CI checks |
| --- | --- |
| Docker setup, while the named GCC probe runs | The runner stops before enrolling a case. Even a created container that never started counts as a leak. |
| Browser launch, with the dashboard server, Node driver and Chromium executable running | The lab has reproduced the GSL `DiffPgmOut` failure. Cancellation precedes the fixture's replay interruption and leaves no browser profile. |

Both runs must exit 143 within 25 seconds, skip the second case and leave the shared scratch directory empty. The observer checks every PID in its private Linux namespace before Docker removes the controller. This catches detached and reparented helpers. It also compares Docker inventories before and after each run for new containers in any state, volumes and tutorial image tags. Use a disposable engine without concurrent jobs. The checks never remove unrelated Docker resources.

## Reproduce the complete CI check

To reproduce both controller runs, use the `examples` step in the [workflow](../../.github/workflows/compiler-testing-docs.yml) from a trusted checkout on a disposable Linux ARM64 runner. Set `RUNNER_TEMP` to a fresh absolute directory. The first invocation runs the parent cancellation checks under `docker run --init` with its own PID namespace and scratch directory.

To run the second invocation directly with the browser setup above, use `NODE_PATH="$PWD/web/node_modules" python3 -Bu validation/git-tutorial/ci.py`. The [CI runner](ci.py) runs the offline tests, then exercises six scenarios in separate labs before running both tutorial passes.

- After the worker records a passing attempt, inject a collection error. Chromium must reject the unfinished run and show the launcher error.
- Interrupt the GCC version and mount checks during container creation. Let Docker finish creating each probe without starting it. Confirm the exact container was removed and the runner exited 143.
- Send `SIGTERM` after Docker creates a worker and before the harness records its ID. The runner must preserve exit status 143 and remove the exact worker and its lab.
- [Interrupt and retry the saved GSL failure](#retry-an-interrupted-replay). A stand-in for Docker volume creation holds a lock and ignores `SIGTERM`. The test verifies the retry, then checks that the interrupted runner still returns status 143.
- [Time out the browser and server shutdown checks](#browser-and-server-shutdown-timeouts) independently. Neither run may retry or discard the original evidence.

GitHub Actions runs these checks in a [controller container](controller.Dockerfile) on a disposable ARM64 runner. Only that controller has access to the Docker socket. It shares a temporary directory with the engine so the controller and worker can use owner-only files. The Alpine controller includes Chromium, the dashboard's locked Playwright dependency and `perl-utils` for the tutorial’s `shasum` command. This image is separate from the OpenCTI release.

## Expected results in both passes

| Example | What must happen |
| --- | --- |
| GCC | Compile `complex-1.c` at `-O0` without linking or running it. Compile `bug15841.c` at `-O3`, then link, run and compare with its original padded master. Both cases check the recorded compiler arguments for missing or conflicting optimization flags. |
| GSL | Enroll the full `gsl-1.14` unit and run the smaller `GSLConst` example within the tutorial worker limits. Compare the output byte for byte. |
| `Perf/ex1` | Resolve shared helpers from Git, run the setup hook, produce `98` and match the test dataset. |
| CPU2017 wrapper | Run the tutorial Makefile against a [stand-in](spec/mock.py) that builds a tiny C program. Each attempt must keep its own writable configuration and binary through validation. Missing or linked comparison markers and a reset configuration must fail. |
| Failure replay | Change the GSL output on a practice branch, confirm `DiffPgmOut` and restore the passing revision. Take the checkout and enrollment cache offline. Reproduce the saved diff in a fresh session, verify cleanup and recheck all stored evidence. |

The stand-in uses synthetic files. It needs no licensed SPEC installation and produces no benchmark score.

## Cleanup and interruptions

On normal exit, the lab lets active requests and launchers finish. If you interrupt a replay after restart, the runner tells Playwright to close Chromium and stops the restarted server and its Docker commands. It force-stops any remaining processes in their private groups. The runner owns the temporary browser profile and the directory where the server unpacks replay bundles, so it can remove both even if the server cannot finish cleanup. When running the controller in Docker, use `docker run --init` as in the workflow so orphaned processes are reaped.

If a process group is still present after the shutdown deadline or the runner cannot check it, the runner reports the group ID and retains the private lab, session registry and image tags. It skips Docker cleanup and retry. A `SIGTERM` still exits with status 143. Inspect the reported group and confirm it has stopped before cleaning up the lab.

The lab checks each worker's store, attempt, image, engine and recorded identity before stopping or removing it. If the ID was never recorded, it looks up the expected worker name and verifies ownership before using the inspected ID. It also checks for leftover replay containers and volumes.

If Docker cannot confirm that these resources are gone, the check fails and reports the private lab path. Keep that directory and its image tags until the reported resources can be inspected and cleaned up. The results store and replay registry contain their ownership records.

If Docker cannot remove a tag, the runner reports the tag and reason on standard error. A cleanup failure makes an otherwise successful check fail. An earlier test failure or interruption keeps its original status. Inspect any retained worker with `docker ps -a --filter ancestor=TAG` before retrying `docker image rm TAG` with the reported tag. The check never forces image removal.

When changing a tutorial command, keep the matching snippet selector in [check.py](check.py) unique. A missing or ambiguous selector fails the job. Review the expected results separately when changing an example.
