# Phase 6 local release candidate

Phase 6 in the [modernization plan](../../doc/guide/modernization-plan.md) requires native parity and reversible retirement of legacy modules. This candidate covers a Perl-free Open64 CPU campaign, local scheduling, and specific dashboard operations. The [parity matrix](parity.md) tracks the full release gate, including the site workflows that still need qualification.

The [December 2 laptop qualification](evidence/laptop-qualification.json) records the agreed Git and CGI-style results scope. It includes the two-project browser drill-down, archived replay, Perl-free CPU run, scheduling, Git adoption and reversible routing. The two-project run used a deliberately changed shared compiler flag to exercise a regression. SVN is outside this release and multi-machine dTM is deferred.

## Perl-free Open64 CPU campaign

Use a local `linux/amd64` Docker engine, a pinned Open64 image, and a private OpenCTI store. The native profile accepts literal `run.opt` and `extra.opt` settings, the supported C/C++ regression enrollment and hierarchy, negative compiler and runtime expectations, and the standard whitespace-insensitive output comparison. The standard comparator produces the original difference artifact and distinguishes a mismatch from a comparator error. Resolve selects the native profile explicitly and pins the resolved options with the test packet. Custom filters, unsupported drivers, and dynamic stock option evaluation require a separately qualified route.

```sh
python3 -B -m cti.native_catalog --state-dir "$state" resolve \
  --archive "$packet" --image "$image" --native-only
python3 -B -m cti.native_catalog --state-dir "$state" prepare PLAN_ID --run-key cpu-pilot
python3 -B -m cti.native_harness --state-dir "$state" run cpu-pilot
```

The existing campaign router also accepts `--route native --native-only`. Its approval still binds a default switch to the exact campaign scope, image ID, and plan digest. Restoring the compatibility route uses `set-default legacy` and the original stock image. Retained results and replay bundles stay in the OpenCTI store.

The qualification build strips the stock harness, interpreter, modules and libraries in a disposable stage. It audits the flattened final filesystem and package database before tagging the worker. Build it using an already available local Open64 worker tag. Use the image ID printed by `docker image inspect` in the acceptance command.

```sh
docker build --platform linux/amd64 --network none --pull=false \
  --build-arg OPEN64_IMAGE=opencti-revision-pilot:open64-amd64 \
  -t opencti-native-phase6:open64-amd64 -f validation/phase6/native-worker.Dockerfile tools
image=$(docker image inspect opencti-native-phase6:open64-amd64 --format '{{.Id}}')
phase6_check=$(mktemp -d)
python3 -B validation/phase6/check_native_cpu.py --image "$image" --output "$phase6_check/run"
python3 -B -m unittest discover -s validation/phase6 -p 'test_*.py'
```

The runner uses four retained regression cases and modifies a disposable positive case to exercise whitespace-only differences. It observes an expected compiler rejection, a corrected unexpected-zero runtime result, and a real output mismatch. It restores the native store, moves the original packet, and reopens the retained mismatch for independent compile, run and compare. It then previews and dispatches one local schedule and verifies that a repeat produces the same run and history.

## Schedule pinned native tests

Create a private configuration file with permissions `0600`. The schedule names map to existing plan IDs in the selected store. Use an IANA timezone and local time in `HH:MM` format.

```json
{
  "schema": "opencti.native-schedules/v1",
  "timezone": "America/Los_Angeles",
  "schedules": [
    {"name": "morning-cpu", "plan": "<64-character plan ID>", "weekdays": ["mon", "wed", "fri"], "at": "08:00"}
  ]
}
```

```sh
python3 -B -m cti.schedule --state-dir "$state" --config "$schedule" preview
python3 -B -m cti.schedule --state-dir "$state" --config "$schedule" run-due
```

Preview reports each test and due time without preparing a run. `run-due` runs eligible schedules for the current date in the selected timezone. It resumes an existing planned or running slot and reuses a completed slot. The returned `dashboard_path` opens the original run. Invoke `run-due` from an approved local timer for recurring execution. If the laptop misses an entire local date, the next call evaluates the new date. Pause a schedule by removing its rule from the configuration or stopping the timer. Local schedules cover pinned native CPU and DSL plans.

## Dashboard

Keep using **All tests** for trends across configured result stores. **Reference** shows the checked-in customizable, saved and unsaved options and result tags. It displays the malformed `APP_LANG` row as recorded in the source file.

Use **Run matrix** for the spreadsheet-style view. **By date** shows the latest run for each group on each date. **By run time** shows the actual run timestamps. The most recent seven recorded dates or times are shown. Runs without a retained start time appear under **Undated**. A purple passed count means at least one test changed from a pass to a failure in its preceding comparable completed run. Clicking that count opens the failing tests for the exact run and, for a project row, for that group. Regressed tests are marked in the failure list.

Select a failed test to view its logs, original master and preserved phases. Start the local dashboard with `--enable-replay` to create a verified replay session from a retained bundle. The button provides a Terminal attach command. Add `--open-replay-in-terminal` to attach automatically on macOS when local automation is available. Each configured store that will open replay sessions must be writable for the session journal. Results with inspection-only evidence can still be opened for logs and artifacts.

Add `--enable-annotations` to `cti.serve` to edit known-failure notes in the primary store. Open a failed attempt, enter an editor and reason, and select **Mark known**. The **Known failure** filter includes marked attempts. **Download known failures** exports full identities and notes for the selected run grouped by result tag. **Withdraw mark** disables the local mark and requires a reason. The recent revisions and times remain in the journal. A mark applies to the selected attempt. Imported known-failure classifications remain visible and the original raw verdict and evidence stay attached to the attempt. The read-only archive views also display their retained notes.

The browser check in `browser.cjs` accepts an attempt URL and a fresh output directory. Run it against a disposable store with annotations enabled and a failing result with tag `DiffPgmOut`. Set `CTI_PLAYWRIGHT_MODULE` and `CTI_CHROME_PATH` when using a local Playwright or Chrome installation outside `web/node_modules`.

## Test a single compiler build across projects

Build the compiler with all selected project changes applied, put that exact compiler and runtime in one local worker image, and resolve one plan for all applicable test units. Use the same test IDs, expected outputs and runtime target for both the reference and candidate runs. Include the selected project inputs in the same test packet. For C/C++ regression units, list the units together in `run.opt`:

```sh
export SELECTIONS='Regression/ProjectA Regression/ProjectB'
export CC=/opt/open64/bin/opencc CXX=/opt/open64/bin/openCC
```

With that compiler image and packet, use the native `resolve`, `prepare` and `run` commands above. Choose a distinct run key for each compiler build and keep the results in the same store. Every test in a run uses the same pinned worker image. The matrix shows the combined result and each unit's counts, and the run page shows the worker image ID. Use a new plan for a changed compiler build. Run H20 and DSL workflows through their qualified backends with the same candidate compiler provenance. Those backends have their own input manifests and execution controls.

Run `check_run_matrix.py` with the qualified CPU worker image to verify the full browser workflow. Its two groups use one compiler image. A deliberately changed shared compile flag makes one group fail so the purple cell, group-filtered failure list and independent replay can be verified.
