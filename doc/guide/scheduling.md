# Schedules and performance runs

[Documentation home](index.md)

## Run the native Regression/lno GCC schedule

The native package can prepare and dispatch the qualified two-case **regression-lno-gcc** campaign from its bundled Git inputs. The dispatcher returns a Results link for the scheduled run. The native dashboard opens saved failures in Docker with their original baseline. [Install and run the native campaign](../../cti_regression/README.md)

The native package also includes **regression-sync-add-fetch-gcc** and **regression-sync-fetch-add-gcc**. Each ARM64 GCC schedule covers five tracked cases, preserves compile-only execution, and reopens failures with their saved compiler command and diagnostics. [Add-and-fetch campaign](../../cti_regression/README.md#run-the-native-regressionsync-add-and-fetch-campaign) · [Fetch-and-add campaign](../../cti_regression/README.md#run-the-native-regressionsync-fetch-and-add-campaign)

Use `cti_regression.native_local_schedule` for the other qualified local GCC campaigns. These cover the 71 remaining SYNC cases, two FE cases, one WOPT case and a separate LNO runtime case. The three SYNC schedules cover the complete tracked unit. [Local campaign commands](../../cti_regression/README.md#run-the-remaining-qualified-local-gcc-campaigns)

## Schedule format

A Classic schedule is executable Perl, loaded with `do`, which creates `TestInfo` objects. Copy [cti_regression.sched](../../cti_regression/cti_regression.sched) or [perf.sched](../../cti_perf/perf.sched), then update all site-specific paths and settings. Finish the file with `1;`.

```perl
TestInfo->new(
    DAYS        => ["mon", "tue", "wed", "thu", "fri"],
    MACHINE     => "",
    DISTRIBUTED => 0,
    OPTIONS     => "/absolute/path/local.opt",
    ACTIONS     => "-nomail run",
    WORKDIR     => "/absolute/path/results/work.DAY.local",
    LOGNAME     => "/absolute/path/results/log.DAY.local",
    KEY         => "local",
);
1;
```

`MACHINE` is the launch-host field for non-distributed tests; an empty value selects the current host. Distributed records construct a `TM.pl -d` command on the launcher. `DISTRIBUTED => 0` constructs `TM.pl -nod`. `ACTIONS` contains TM arguments and subcommands, not arbitrary newer test-runner commands. Unless actions explicitly request mail, `TestInfo` adds `-nomail`.

`DAY` is replaced in the supported path positions with the selected weekday, not a full calendar date. Reusing a weekday can reuse and replace the same work directory. Keep separate copies when retaining multiple weeks of evidence.

## Validate and launch

```sh
python3 "$CTI_HOME/bin/tm-schedule.py" -s ./local.sched -validate
python3 "$CTI_HOME/bin/tm-schedule.py" -s ./local.sched -no_match -run -dryrun
python3 "$CTI_HOME/bin/tm-schedule.py" -s ./local.sched -no_match -run
```

Validation reports missing options, work directories, and logs. The launcher stops on a schedule read or parse error. The Python exporter reads declarative Classic records, literal variables, arrays and the bounded option-list loops in the bundled schedules. Other executable site definitions use the retained trusted Perl reader even in validation or dry-run mode. Use only trusted Classic schedules. A dry run prints the command with \`test_setting\` in place of the run action and leaves the log directories alone.

The scheduler filters records by day, view/work-root tag, and optional key. `-no_match` avoids requiring the current view/work-root tag to match a record. `-day mon` selects a day; `-key local` filters by key; `-ignore_days` bypasses the record's day constraint. A sibling `<schedule>.frozen` file prevents invocation. `-run` waits for the launched child commands. Launcher output is redirected to `<LOGNAME>.tmout`, separately from TM's summary log.

The Python launcher invokes the configured Classic \`TM.pl\` for the test itself. For a Perl-free local Docker regression, use the [native TM entry point](../../bin/TM.py) with a qualified packet or retained plan. The full Classic checkout provides \`tm-schedule.py\` and the trusted schedule exporter. [Python launcher](../../bin/tm-schedule.py) · [Classic exporter](../../tools/export-classic-schedule)

## Compare timings and failure caches

Use the two reports on a configured Classic checkout with trusted schedules and caches.

\`\`\`sh
python3 "$CTI_HOME/bin/check_test_times.py" -s /srv/cti/daily.sched -day mon,tue
python3 "$CTI_HOME/bin/show_regressions.py" -between /srv/cti/reference.sched -and /srv/cti/daily.sched -day mon
\`\`\`

The timing tool reads each log's first \`TIME_TAKEN\` record and reports the span from the earliest start to the latest finish per day. It accepts comma-separated paths and glob patterns in \`-s\`. The regression report matches log basenames across the two schedules and lists new failure keys. Add \`-refresh\` to rebuild the two daily Classic caches with the configured updater before comparing them. Each publication keeps a backup of the previous cache.

For Classic SPEC CPU2006, source the suite's \`shrc\` so \`runspec\` is on \`PATH\`, then generate an options file.

\`\`\`sh
python3 "$CTI_HOME/bin/generate_SPEC_CTI_options.py" -config my.cfg -tune base -benchmark int > spec.opt
\`\`\`

Add \`-profile\` to select the profiling pass. [Parity checks](../../validation/python-operator-tools/README.md)

## View Classic schedules in the React dashboard

On the Classic deployment, export a schedule you already trust and operate. Run the export in the same environment that normally loads the schedule so its site settings and paths resolve correctly.

```sh
./tools/export-classic-schedule /absolute/path/local.sched > /absolute/path/private/local-schedule.json
```

Start the dashboard with the exported file. Repeat `--classic-schedule NAME=PATH` to add other schedules. Set `TZ` to the Classic deployment's timezone when its local time differs from the dashboard host.

```sh
./start-dashboard \
  --classic-schedule local=/absolute/path/private/local-schedule.json \
  --legacy-dashboard-url https://cti.example.org/CTI
```

Open **Classic schedules** from the Run matrix or campaign dashboard. Choose a schedule and use **Display** to show older logs, setup gaps, compiler versions, run durations, the Actions column, or Classic row colors. You can bookmark the selected schedule and display settings. The matrix refreshes from the registered log files, which must be readable on the dashboard host. Run the export again and restart the dashboard when the schedule definition changes.

The Python exporter reads supported declarative schedules without Perl. Unsupported executable site schedules use the retained trusted Perl compatibility exporter. The React view uses the resulting JSON and registered logs. **Show failures** opens the React report when the schedule has a matching failure registration. A configured Classic base URL provides fallback links for unregistered reports, files and actions. [Isolated parity check](../../validation/classic-schedule/README.md)

## View Classic failures in React

On the Classic deployment, refresh its failure caches and run the same export tool with `--failures`. Run it as an operator who already trusts the schedule and its caches. Keep both JSON exports outside the source checkout and make them readable to the dashboard.

```sh
failure_export=/absolute/path/private/local-failures.json
tmp_export=$(mktemp "${failure_export}.XXXXXX")
if ./tools/export-classic-schedule --failures /absolute/path/local.sched > "$tmp_export"; then
  mv "$tmp_export" "$failure_export"
else
  rm "$tmp_export"
fi
```

Use the same registration name for the schedule and its failure export. Run the generated launcher from your installation directory with both options.

```sh
./start-dashboard \
  --classic-schedule local=/absolute/path/private/local-schedule.json \
  --classic-failures local=/absolute/path/private/local-failures.json \
  --legacy-dashboard-url https://cti.example.org/CTI
```

Choose **Show failures** on the React Classic schedules page. Filter by failure code, view, options filename, or schedule keyword. Enter comma-separated values for multiple matches. **Group known failures** counts matching failure codes and comments across all visible options files or for a selected options file. Exclude code `KF` to hide known failures. Use **Display** for the known-failure column, known failures only, older logs, compiler versions, and reruns. **Apply filters** saves the selection in the page URL so you can reopen or share the view with someone who has the same registration.

To replace a `bucketize.cgi` bookmark, select **Group known failures** and choose **Download all groups by options file**. The text report contains the overall counts followed by a section for each matching options filename. It uses the applied bucket and code filters and all matching annotated rows, regardless of the matrix display limit. The options selector narrows the table on screen only. The separate **Download known failures** action exports individual entries. Without a Classic site URL, **Failure codes** opens the local Results registry.

For a captured case, **Details** opens the [React per-test details view](#view-saved-classic-failure-details-in-react). Other cases link to the Classic per-test page when a Classic base URL is configured. Run logs, rerun logs, cache refresh, and known-failure actions open their Classic pages by default. To edit and import annotations locally, [enable the React editor](known-failures.md#edit-and-import-classic-annotations-in-react). To add **Open in Terminal**, [install the native handler and register the preserved captures](debugging-sessions.md), then pass `--classic-failure-links /absolute/path/private/session-links.json` for the exported link catalog. Each Terminal link is bound to the Classic site, summary log, and case. The dashboard verifies the current log against the export and checks the recorded digest in the capture registration. If a weekday slot is reused, refresh the export and register the new capture when it is available.

The dashboard reads JSON and summary logs. It does not execute the Perl schedule or caches, refresh Classic caches, or edit captured evidence. If Classic owns the cache, re-export after a refresh or edit. Replace the failure JSON atomically as shown above and the open page will pick it up on its next refresh. To let the dashboard manage updates, [move the report to React](#move-a-classic-report-to-react). [Isolated parity check](../../validation/classic-failures/README.md)

## View saved Classic failure details in React

After a failed run, capture its details while the original work directory is available. Use the same schedule and failure JSON files you register for the React failure matrix. Give the exporter the specific directories it may read for working files and linked sources, options, or masters. The flags can be repeated for several roots or cases.

```sh
python3 -m cti.classic_details \
  --schedule /absolute/path/private/local-schedule.json \
  --failures /absolute/path/private/local-failures.json \
  --output /absolute/path/private/local-details \
  --work-root /absolute/path/results \
  --source-root /absolute/path/test-sources \
  --day fri --test Regression/Example/broken.c
```

The exporter checks the summary log digest and the failure type before copying files. Rerun it after a cache refresh to add new failures. Repeat captures keep the original archive entry for the same log digest and test. Keep the archive outside the original evidence roots. It may contain private test scripts, environment values, diagnostics, and baseline files, so keep it with your private dashboard data. The archive is for viewing and downloading artifacts. For runnable evidence, follow [the debugging-session guide](debugging-sessions.md).

Add `--classic-details local=/absolute/path/private/local-details` to the launcher, using the same registration name as `--classic-schedule` and `--classic-failures`. **Details** in the failure matrix and in the React known-failure editor opens the saved page for captured cases. The page shows the summary log, work directory, options and view, worker host, core filenames, working files, and linked source and masters. Select a filename to jump to its preview or download the complete saved artifact. Files with missing links or targets outside the declared roots are listed with their status. The exporter saves files up to 16 MiB each. By default, only core names are listed. Windows shortcut files can be downloaded as captured. Source lookups that require a Classic repository service stay in Classic.

Core capture is off by default. The collector checks the requested name, the resolved path and the file header. Links to cores, secondary options pointing at cores and renamed ELF or Mach-O core dumps receive no preview, download or stored object through ordinary artifact capture.

For **new** captures, pass `--include-cores` to `python3 -m cti.classic_details` only when the private archive and everyone with dashboard access may receive process memory. Only the dedicated core collector can save these files, up to 16 per case and 16 MiB each. Shared units require a case-named core or that case's runtime archive. Application directories can also contain a bare core. The collector skips linked and oversized cores. Use a fresh archive to change this choice. Earlier archives remain unchanged. Review access to any archive made with a draft collector before sharing it.

The saved page shows SHA-256 digests for the summary and captured files. It includes change markers and secondary options when available. **Inspection only** means saved files can be reviewed without a verified replay bundle. When a [linked native attempt](#review-a-linked-native-rerun-from-a-saved-classic-failure) passes source, original master and portable evidence checks, choose **Download private replay bundle**. Open it on a compatible Docker host with `tools/cti-session open --bundle /private/path/opencti-session.zip`. Keep the download private.

A bookmarked details page retains its original artifacts after the work directory disappears or a weekday slot is reused. **Open in Terminal** is available when the registered native capture matches the saved summary log and test. **Open Classic details** is available while the original log still matches. [Isolated per-test parity check](../../validation/classic-details/README.md)

## Review a linked native rerun from a saved Classic failure

After qualifying a single-source regression for native execution, a site operator can link its saved Classic output or diagnostic comparison failure to a corresponding retained native failure. Use the `case` value in the Classic details page URL and the attempt ID from the native details page. Register the usual schedule, failure export and details archive on the live launcher, and add this repeatable argument.

```sh
./start-dashboard \
  --classic-schedule local=/absolute/path/private/local-schedule.json \
  --classic-failures local=/absolute/path/private/local-failures.json \
  --classic-details local=/absolute/path/private/local-details \
  --classic-rerun local=CASE_ID=ATTEMPT_ID
```

The dashboard checks both failure identities and verifies byte-for-byte matches for the saved source and comparison master. Choose **Review linked native rerun** to open the corresponding attempt. Select **Preview rerun** to see the pinned image, master digest, and native commands. **Queue rerun** schedules a new attempt linked to the native parent. The saved Classic failure stays available after its original workspace or log slot is gone.

The binding qualifies one Classic case for a native rerun with reviewed native options. Classic pool, view, mail, multi-case rerun and alternate comparator controls still belong to the Classic deployment. Cases without a reviewed binding stay available for saved-artifact inspection. [Isolated rerun qualification](../../validation/classic-native-rerun/README.md)

## Promote a saved output baseline in React

Configure a [Git adoption checkout](adding-tests.md#review-git-enrollment-in-the-dashboard) for the suite. Keep its adoption state outside both the native results store and the Classic archives. On the live launcher, register the schedule, failure export, details archive and linked native attempt.

```sh
./start-dashboard \
  --classic-schedule local=/absolute/path/private/local-schedule.json \
  --classic-failures local=/absolute/path/private/local-failures.json \
  --classic-details local=/absolute/path/private/local-details \
  --classic-rerun local=CASE_ID=ATTEMPT_ID \
  --adoption-config /absolute/path/private/adoption.json \
  --enable-classic-promotion
```

On the saved Classic failure page, select **Review baseline promotion**. Enter your name and reason and select **Preview promotion**. The name is operator-entered provenance. The local dashboard's authorization controls access to the action. Review the exact Git master path and revision, both baseline digests, and the diff. Select **Stage baseline generation** to create a ready Git generation in the adoption staging checkout.

**Open saved generation review** opens the durable review in **Add tests**. Copy the review ID from that page and select it with `--adoption-config` and `--generation` when resolving a fresh native plan. The input packet for that plan must contain the reviewed source and original master. **Withdraw generation** removes it from future selection. Earlier plans and failures keep the master they originally recorded. The active Git checkout is left as it was, so Git publication remains a separate operation.

For a runtime output mismatch, the workflow uses a linked, single-source failure with a standard native comparison and a tracked `Masters/<test>.out` master. The native return must contain the verified bytes supplied to the comparator, and the Classic archive must contain those same actual bytes. The saved Classic and native source and original master must match. Changes to the tracked source, master, file modes or Git revision block staging. [Isolated promotion qualification](../../validation/classic-baseline-promotion/README.md)

For filtered output, register the native regression's ordered `output_filters` and keep the executable helpers tracked under the unit's `Src` directory. The saved native recipe and return must show every filter completing before the standard comparison. The archived Classic `<test>.compare-out.sh` must record the same ordered filter names, the original master, and the stock comparator reading the final result moved to `<test>.out`. That saved output must match the native artifact consumed by the comparator, such as `<test>.out.filter-2`. The review shows the compared artifact and filter order. Preview reads the retained files with no worker execution. A fresh plan using the promoted generation must keep the reviewed filter order, bytes and modes for affected tests. [Isolated filtered promotion qualification](../../validation/classic-filtered-promotion/README.md)

### Promote a compiler diagnostic baseline

This workflow also handles a checked negative C compile with one primary source and a tracked `Masters/<test>.err` master. In Classic, enable `CT_DIFF_TESTING`, `CT_DIFF`, `CT_NEG`, and `CT_CHECK_EXIT`, and set `LINK_TESTS` and `RUN_TESTS` to false. Use the stock `errDiff.pl` comparison with the default diagnostic filenames and leave include paths, hooks, iterations, and diagnostic filters unset. The Classic archive must retain the `DiffCcLdMsg` result, original master, compiler diagnostic, and generated compile, compare and driver scripts. These scripts establish that the diagnostic comparison directly followed the checked negative compile.

In the qualified native regression suite, declare `diagnostic` with the `<test>.err` baseline and the expected negative compiler exit. A retained `DiagnosticMismatch` qualifies when the compile reached that exit and the native compiler stderr matches the saved Classic diagnostic byte for byte. Classic `errDiff.pl` ignores whitespace, and the native diagnostic comparison uses exact stderr bytes. The archive must show a mismatch in each system. The React review shows the stderr artifact and expected compiler exit. A fresh plan using the staged generation must keep the same qualified comparison and exit code. The original attempt retains its original baseline. [Isolated diagnostic promotion qualification](../../validation/classic-diagnostic-promotion/README.md)

### Promote a linker diagnostic baseline

For a checked executable link rejection after a successful single-source C compile, use a tracked `Masters/<test>.err` master. In Classic, enable `CT_DIFF_TESTING`, `CT_DIFF`, `CT_CHECK_EXIT`, `LT_NEG`, `LINK_TESTS` and `LINK_TESTS_EXE`. Set `CT_NEG` and `RUN_TESTS` to false. Use the stock `errDiff.pl` comparison, ordinary compiler-driver link and default diagnostic filenames. Keep the link, compile, comparison and driver scripts, the `DiffCcLdMsg` result, and the diagnostic and original master. Leave hooks, iterations, alternate linkers, explicit include and library search paths, and diagnostic filters unset.

Set `phase` to `link` in the native regression suite's diagnostic declaration. An omitted phase still selects compiler diagnostics.

```json
{"diagnostic": {"phase": "link", "baseline": "negative.err", "exit_code": 1}}
```

Open **Review baseline promotion** for the linked Classic failure. The review requires a successful native compile, the declared linker rejection and matching native linker stderr and saved Classic diagnostic bytes. It shows the compared artifact and expected linker exit. Native compile output remains available separately. A fresh plan using the staged generation keeps the reviewed phase, baseline path and expected exit. A batch review can stage linker diagnostic and runtime masters from the same saved Classic summary. [Isolated linker diagnostic promotion qualification](../../validation/classic-diagnostic-promotion/README.md)

## Promote several baselines from a saved Classic run

Register each failure with its own `--classic-rerun` binding. In **Classic failures**, select a schedule and open **Review baseline promotions**. You can also choose **Review multiple baselines** on a saved details page to start with that case selected. Choose a **Saved run** and select 2–32 linked comparison failures. A batch can include runtime and diagnostic baselines across regression units. The failures must come from the same saved summary and each case must target a distinct Git master. The saved links still work after the original log and work directories are gone.

Enter the reviewer and reason once, then select **Preview promotion**. The review shows each failure, its native attempt, the original and proposed baseline hashes, and the diff for each master. A failed verification blocks the entire review and identifies the case to investigate. After reviewing all diffs, **Stage baseline generation** creates one ready generation. If staging is interrupted, reopen the saved review and resume it. Plans can select the generation only after every verified change is in place.

Resolve a fresh plan with the generation ID and an input packet containing all the reviewed sources, original masters and any tracked output filter helpers. A resolved plan pins its own baseline bytes and still runs after the generation is withdrawn. The original attempts keep their evidence and baselines. [Isolated multi-case qualification](../../validation/classic-batch-promotion/README.md)

## Start tests from a schedule

Use **Start tests** on the dashboard to work with a schedule. **Submit tests** remains available for choosing individual tests and execution providers. **Add tests** [enrolls new cases](adding-tests.md#classic-and-react-add-tests). Opening any of these pages leaves the queue unchanged.

To compare the pages with a simulated worker, run `python3 -B validation/classic-web-cutover/start_browser.py --demo` in the checkout and open the printed URL. The [demo](../../validation/classic-web-cutover/README.md#site-actions-and-registration) uses disposable data. Press Ctrl+C to close it.

1. Choose **Start tests** from Results, Run matrix or Submit tests. The direct address is `/classic-start`. Choose a schedule and check its file path. **Schedule help** explains the launch rules.
2. Keep **The whole list** selected, or clear it and choose one or more rows. Each row pairs the full options path with a view. Two views of the same file can run independently.
3. Choose an action, launch machine, account and optional email from the approved lists. **Remember user and email** keeps the selection for this schedule in the current browser tab after preview.
4. Choose **Preview schedule** to see the exact command locally. Use **Edit selection** to go back. Only the confirmation button contacts the site.
5. Keep the receipt URL. Reloading it checks the same request. Review command output and the exit code, then check **dTM status** or the schedule report for test verdicts. **New request** returns to the selection form.

| Action | What confirmation does |
| --- | --- |
| Site dry run | Sends `-run -dryrun` to print expanded TM commands at the site. The scheduler skips test launches and email. Start here when reviewing a new configuration. |
| Validate schedule | Runs the site checks on the selected rows. Validation can start a configured ClearCase view. |
| Run | Launches the chosen rows with the site's schedule and TM. Manual starts ignore the usual day and current view restrictions through `-ignore_days` and `-no_match`. An approved email address requests the start notification. |

Use **Review native plan** if the operator has also registered a native campaign. It opens **Submit tests** with that plan's own selection. The site selections, account and mail settings stay in Start tests. **Open Classic start form** and **dTM status** appear when the operator supplies the Classic site URL.

### Register a site for Start tests

A dashboard with the launcher enabled displays **Start tests** even before any schedules are registered. A schedule export on its own is read-only. To allow site requests, deploy the matching [Python schedule launcher](../../bin/tm-schedule.py) and its Classic dependencies on the launch machine. The site owns the trusted schedule, its options and its TM installation. Classic runs still invoke the site's TM.pl. The local dashboard and native package require no Perl.

On the site, export a trusted schedule with `./tools/export-classic-schedule /srv/cti/conf/nightly.sched` and run `python3 bin/tm-schedule.py -s /srv/cti/conf/nightly.sched --approval` in the launch account and environment. The command prints two digests without starting a test. Copy the JSON export privately to the dashboard host. Use an absolute path on the site and the same schedule name throughout. Create a private file outside the checkout, owned by the dashboard user with mode 0600. Copy both 64-digit lowercase hex values from the approval output. Existing site configurations need the second digest before the upgraded launcher will accept a request.

```json
{
  "schema": "opencti.classic-start/v1",
  "schedules": {
    "nightly": {
      "tool": "/opt/cti/bin/tm-schedule.py",
      "schedule": "/srv/cti/conf/nightly.sched",
      "sha256": "REPLACE_WITH_SITE_SCHEDULE_SHA256",
      "launch_sha256": "REPLACE_WITH_EXPANDED_LAUNCH_SHA256",
      "machines": {"worker": {"alice": ["alice@example.org"], "bob": []}}
    }
  }
}
```

```sh
./start-dashboard \
  --classic-schedule nightly=/private/cti/nightly.json \
  --classic-start-config /private/cti/start.json \
  --legacy-dashboard-url https://classic.example.org/cti
```

For a source checkout, use `python3 -m cti.serve --state-dir /absolute/path/to/results --enable-launcher` with the same options. Configure noninteractive SSH and verify the host key for each approved alias in advance. Give this private dashboard only accounts its operator may use. The browser cannot add hosts, commands, accounts or recipients. An empty recipient list allows only **No email**. An export must use `opencti.classic-schedule/v1` with distinct absolute options paths and view pairs. Options paths containing commas are ambiguous. Refresh the export and approval together after a schedule change, then restart the dashboard.

The authenticated Python API uses POST for the catalog at `/v1/classic-start`, review at `/{name}/preview` under that route, confirmation at `/{name}/{id}/confirm` and receipt lookup at `/{name}/{id}`. Confirmation rechecks the approval. The worker checks the schedule file, the expanded launch settings and the exact options and view pairs. Reapprove when site variables, work roots or the machine environment change. Use separate schedule registrations if the resolved environments differ. Large selections use compact indices with a digest of the selected pairs. TM refuses linked or special output destinations. It retains an existing regular log under `.tmout.previous-<random>` and opens a fresh file exclusively. Requests and the last 64 KiB of output stay in the private results directory under `classic-start`. A second confirmation of the same request cannot launch it again. If the connection is lost, the 24-hour timeout expires or the dashboard exits during a launch, check the site for running jobs before creating another request. Removing the approval disables site launches after restart. Keep the journal for reconciliation.

## Start a native campaign from a Classic schedule

Bind the schedule name to a retained local Docker plan when starting the live dashboard. Use a resolved plan ID from the primary results store. The binding points to one full campaign plan, including its pinned compiler image, inputs, and test selection.

```sh
./start-dashboard \
  --classic-schedule local=/absolute/path/private/local-schedule.json \
  --classic-launch local=PLAN_ID
```

Use the live launcher started with `--enable-launcher`. If only the native binding is configured, choose **Start tests** on the React schedule page, review the approved plan and selected tests in **Submit tests**, then select **Submit run**. The first click opens the review and leaves the queue untouched. Large selections can be submitted in batches. Use the regular Submit tests controls to narrow the selection. If the registered campaign is unavailable, the review shows its current availability.

The schedule link uses the native submission provider and its durable run receipt. Existing schedules without a native binding can keep their Classic start link during cutover. Scheduled launch, Classic launch-user and mail controls, and other site administration still belong to the configured deployment. [Isolated campaign and grouping check](../../validation/classic-native-actions/README.md)

## Browse Classic logs and options in React

Pass `--classic-artifact-root /absolute/path/results` and repeat the option for the directories that contain the registered options files or permitted includes. Use narrow, private roots. The React schedule and failure pages then link to the registered summary log, Test Manager output, options, rerun log, and structured cache snapshot. The viewer provides line filtering, a tail preview, refresh, literal options includes and byte-for-byte download. File reads are limited to 8 MiB and exclude symlinks. An uncaptured case can still open Classic details if a Classic URL is configured. A rerun link stops working when its original summary no longer matches.

Refresh the Classic failure snapshot after a rerun. Open the rerun summary from the failure listing or its generated log header. For `rerun.123.log`, the viewer looks for `rerun.123.opt` and `rerun.123.log.tmout`, with `rerun.123.out` as the Classic output fallback. A header can also refer to options already registered in the schedule. If several parent summaries claim the same rerun, choose the link in the original failure listing. Reusing the parent log slot invalidates its rerun and companion links.

**Find lines** ignores case by default. Select **Basic regular expression** for case-sensitive grep syntax. Enter a matching-line count or `all`, then choose **Refresh preview**. Click an event number in TM output to isolate its group. **Clear filter** restores all lines. **Refresh every** starts disabled. It refreshes the submitted search on this page only. Large previews keep a bounded head and tail. **Download original** always returns the unfiltered registered file.

The case list is independent of the text filter. It shows failures first and includes recorded passes, 100 cases per page. For matching failure snapshots it shows the diagnostic. Expand **Saved files and changes** for the captured side files, or use **Details** for evidence, replay, rerun review and eligible baseline actions. The dashboard hides stale live actions after a log slot changes.

### Connect Classic pages to registered React views

Use this during a staged migration. The original schedule, failure list, annotation editor and dTM monitor can open the same registered readers as the React dashboard. The link index is private server configuration. The browser receives an opaque file or saved case ID. The dashboard still checks the registration and approved roots on every request.

Start the dashboard with the schedule, failure export and captured details you want to publish. Use the browser-visible dashboard URL when generating the index. In this example the operator has copied a dTM log to a private staging directory. The alias connects the scheduler's original filename to the staged copy. It does not transfer files.

```sh
./start-dashboard \
  --classic-schedule local=/private/cti/schedule.json \
  --classic-failures local=/private/cti/failures.json \
  --classic-details local=/private/cti/details \
  --classic-artifact-root /private/cti/results \
  --classic-artifact-root /private/cti/options \
  --classic-file local=/private/cti/results/server.log \
  --classic-registry-dir /private/cti/conf
```

In another terminal, run the following from the matching checkout or installed release. Use one index per schedule and deployment. Match the registrations above, including each root and staged file. Omit the optional file and alias together if the scheduler is not in use.

```sh
umask 077
index=/private/cti/native-links.json
tmp=$(mktemp "$index.XXXXXX") || exit 1
python3 -m cti.classic_navigation \
  --base https://dashboard.example.org \
  --classic-schedule local=/private/cti/schedule.json \
  --classic-failures local=/private/cti/failures.json \
  --classic-details local=/private/cti/details \
  --classic-artifact-root /private/cti/results \
  --classic-artifact-root /private/cti/options \
  --classic-file local=/private/cti/results/server.log \
  --alias /opt/dtm/log/server.log=server.log > "$tmp" &&
  mv "$tmp" "$index"
```

Give only the appropriate site services read access to the published file. Set `OPENCTI_NAVIGATION_FILE` to its absolute path in the Classic and dTM web service environments. Keep it outside the public web tree. Regenerate and atomically replace it after changing registrations, capturing failures or refreshing reruns. A failed export leaves the previous index intact.

- Open a schedule row and follow its options, summary and TM output. Check the daily cache, known failures, saved details and rerun links on the failure page. A live case link refuses a reused log slot. An immutable bookmark opened from the saved archive still identifies its original attempt.
- Add tests and Show failures use `/registries#options` and `/registries#results`. Without an index, serve the native reference page, APIs and assets on the same origin or configure a reverse proxy. A separate dashboard host requires an index.
- Register each staged dTM server, error or machine lock log. Aliases match the entire path. User and group links apply a literal filter. Machine logs show the last 50 lines and server logs the last 200.
- For new summary headers, Classic rerun submissions and build reports, configure `OPENCTI_NATIVE_URL` and `OPENCTI_SCHEDULE` in the producer environment. To keep access to the existing rerun and remaster forms for a Classic schedule export, set `--legacy-dashboard-url` on the dashboard. Existing authorization checks still apply.
- After submitting a Classic rerun, choose **Open live rerun log** as soon as the worker starts writing the file. This link works without a dashboard registration. A configured producer also offers **Open in dashboard after refresh**. Use that link once the failure export includes the rerun. If the dashboard reports an unregistered file, use the live link while waiting for the next refresh. You do not need to resubmit the test.
- [Register Terminal access](debugging-sessions.md#enable-the-existing-cti-dashboard) separately. The navigation index contains no Terminal registrations.

To move individual action links, add the following switches to the navigation export only after their dashboard destinations are available. Regenerate the index without those switches to restore the Classic links.

- `--start-tests` sends the Classic schedule button to the separate [Start tests page](#start-tests-from-a-schedule) with the schedule selected. `--git-enrollment` offers [Git enrollment](adding-tests.md#configure-git-enrollment) on the Classic Add tests form.
- `--action-state /absolute/path/to/results --classic-rerun local=CASE_ID=ATTEMPT_ID` offers native rerun review for an eligible single-case summary. Use the same binding on the dashboard. The exporter can use `--cutover-state` as its results store when switching the whole report.
- Add `--enable-classic-promotion` on both sides to offer Git remaster review for verified candidates. Configure the dashboard with `--adoption-config` too. The links open a review. They never queue a rerun or update a baseline on navigation. Refresh the export after a log slot or binding changes. Keep the Classic forms available for unregistered actions and multi-case site submissions.

For an unregistered file, uncaptured case or Classic action, keep the access-controlled Classic deployment and its narrowly scoped artifact roots. Unset `OPENCTI_NAVIGATION_FILE` to roll back registered file and case links. The two reference pages and the identity CGI have retired. Remove stale public catalogs and CGI copies when deploying a clean tree. Sites that need the previously deployed endpoints can keep the PR #110 tree during cutover.

### Register build output and site files

Use the same schedule name on the producer and dashboard. For a Classic producer, set `OPENCTI_NATIVE_URL` to the dashboard base URL reachable by readers and `OPENCTI_SCHEDULE` to the schedule ID, here `local`. Make the source checkout's `cti/classic_links.py` and Python 3 available to the producer. The document-variation hook emits two links identified by schedule and unit. Stage regular copies of `docVarGdbTest.err` and `report` together. Their directory can move without changing these links. Summary header links use the exact registered absolute log path. A producer without native settings uses the general Classic file reader for builds and the Classic summary reader for logs.

```sh
./start-dashboard \
  --classic-schedule local=/absolute/path/private/local-schedule.json \
  --classic-artifact-root /absolute/path/results \
  --classic-build local=Regression/Example=/absolute/path/results/build \
  --classic-file local=/absolute/path/results/dtm.log \
  --classic-option-var CTI_GROUPS=/absolute/path/results/groups \
  --classic-registry-dir /absolute/path/private/conf
```

Open **Classic schedules** and choose **Harness output**, **Build report** or the staged **File** link. Repeat `--classic-file` for more files with distinct names. Register another `--classic-build` for each unit. Register the file copies on the dashboard host before sharing the links. No SSH connection is needed.

For **Expand literal includes**, the optional `--classic-option-var` settings supply only `CTI_HOME` and `CTI_GROUPS`. Files can also define simple local variables. Stage site or remote-view files below approved roots. Includes are bounded to 12 levels, 64 references and 8 MiB. Cycles, unavailable paths and expressions requiring a shell produce notices.

**Reference** searches options and result tags. To use site definitions, stage `TestLevelCustomizableOptions.conf`, `SavedOptions.conf`, `UnsavedOptions.conf` and `TestResultTypes.conf` as regular files in one directory. Restart the dashboard after replacing them. This setting changes the reference page and its APIs only. It leaves plan generation and captured verdicts unchanged. Omit it to use bundled definitions.

To enable **Open in Terminal** without a Classic web service, pass `--classic-link-origin https://site.example/CTI` with `--classic-failure-links /private/path/session-links.json`. Match the URL used at registration. This origin selects registrations locally and does not enable Classic fallback links. See [debugging sessions](debugging-sessions.md) for the handler and catalog. A saved bookmark can refer to its original digest after live log reuse.

## Register triage logs in React

To replace `get-triage-log-file.cgi` links, register each log with its schedule on the dashboard host. For example, from an installation built with this feature, run

```sh
./start-dashboard \
  --classic-schedule local=/absolute/path/private/local-schedule.json \
  --classic-artifact-root /absolute/path/results \
  --classic-triage-log local=/absolute/path/results/compiler-triage.log
```

Open **Classic schedules**, select **local**, then choose **Triage log · compiler-triage.log**. Check the file size and modification time, filter lines or refresh the preview. **Download original** retrieves the complete current file. Bookmark the React link. Old CGI URLs do not redirect.

Repeat `--classic-triage-log NAME=PATH` for more files. Use a different filename for each log on the same schedule. Only registered files below an approved root are available. The browser receives an opaque identifier. Use regular, single-link files up to 8 MiB. For original failure evidence, keep a separate immutable capture. This viewer reads the current file, so a reused path can display a later log.

## Move a Classic report to React

Use this procedure to move one schedule, its failure list, weekday refresh and both known-failure editors together. Choose a campaign whose operator can stop writes to its shared Classic cache. If other schedules or tools still update that cache, keep Classic in charge until they can move together.

1. Back up the schedule, shared cache and dashboard state. Create a [schedule export](#view-classic-schedules-in-the-react-dashboard) and a matching [editable failure export](known-failures.md#edit-and-import-classic-annotations-in-react). A [native JSON definition](#define-a-new-schedule-as-json) also produces a compatible pair. Keep exports outside the checkout and web root.
2. Use the installed launcher with the same results directory as before. Register each directory needed for scheduled summaries, work files and reruns. Repeat `--classic-refresh NAME` for each schedule that may refresh its own report. The annotation switch enables editing on **all** registered editable exports in this dashboard. Register a second editable schedule if you need to import from it.

```sh
./start-dashboard \
  --classic-schedule local=/private/cti/schedule.json \
  --classic-failures local=/private/cti/failures.json \
  --classic-artifact-root /private/cti/results \
  --classic-artifact-root /private/cti/work \
  --classic-refresh local \
  --enable-classic-annotations
```

3. Open **Classic schedules → Show failures**. Select **Refresh · FRI** to reread Friday across all scheduled buckets, including rows hidden by filters. The dashboard checks the Classic three-day date window. For an intentionally older run, select **Include older logs**, choose **Apply filters**, then choose **Refresh including older logs · FRI**. A bookmark only selects the view. Refresh requires a deliberate click.
4. Check the diagnosis, reruns, **Open in Terminal** for a registered capture and **Download known failures**. Try **Edit known** on one cell and **Edit known failures** for bulk changes. **Back to failures** restores the applied report filters. Use [preview and apply](known-failures.md#edit-and-import-classic-annotations-in-react) for edits and imports. With refresh alone the report hides links to shared Classic writers.

### Where updates are saved

Refresh reads only registered log paths. The dashboard posts the weekday, the older-log choice and the current report revision to `/v1/classic-failures/NAME/refresh`. It saves a private copy under `classic-refresh/` in the dashboard state directory. Other weekdays, the input export, shared caches and captured evidence stay unchanged. The saved annotations in `classic-annotations/` still apply after a refresh or restart. A changed export, schedule or list of roots selects a different copy. Restoring the same inputs selects the earlier copy again.

If the report changed, reload before trying again. A running summary can omit totals, but each counted section must contain all its rows. If a section is incomplete or its counts disagree with the totals, wait for the writer to finish and refresh again. A failed refresh keeps the previous report. An empty slot without a prior summary can remain empty.

The viewer, direct weekday refresh and published snapshot each retain their 8 MiB limit. The report and editor can still verify a larger registered summary by streaming it. **Open in Terminal** requires the registered test, verdict and digest to match. A linked or replaced summary cannot authorize a session. Stage a regular copy and verify its identity before using it.

Refresh checks for newly arrived diagnostics even when the summary is unchanged. Diagnostic files can exceed 8 MiB. The reader skips individual lines longer than 64 KiB and accepts a diagnostic link only within its own work directory and the approved artifact roots. A message-specific annotation needs a matching diagnostic. If a previously captured diagnostic disappears, the same summary and verdict retain the saved message.

If a rerun filename contains invalid characters, correct the name in the staged directory and retry. The dashboard validates the entire candidate before publication. If an older version saved an invalid private snapshot, opening the page uses the registered export and leaves the private file untouched. Preserve a copy for investigation before an explicit refresh replaces it.

### Switch old bookmarks and roll back

Point menus directly to `/classic-schedule?schedule=local` and `/classic-failures?schedule=local`. To honor old bookmarks during the transition, generate the [private navigation index](#connect-classic-pages-to-registered-react-views) with these same registrations and roots. Add `--cutover-state /private/cti/state` to the **index command**, substituting the actual `--state-dir` used by the dashboard. Publish the index only after verifying refresh and both editors. Regenerate it after publishing new reruns. Without that option the index supplies reader links only.

The five registered CGI bookmarks open the corresponding native views. An old refresh link opens the report with a weekday hint. Previously opened edit and import forms receive a conflict response. Reopen the report and review the change again. Alternate cache snapshots remain available for inspection on the Classic site. Keep the shared cache protected against writes by old clients and scheduled jobs during the transition.

New bucket links identify the schedule, options, view and log mapping. Reordering the schedule preserves the selection. If the mapping changes, becomes ambiguous or an old bookmark contains a numeric row, choose **Back to failures** and reopen **Edit known** from the intended row. Review the preview again before applying the change.

**If Classic returns HTTP 503 for report routing**, check that the web service can read `OPENCTI_NAVIGATION_FILE` and regenerate the index with the correct registrations. New indexes include a checksum over the links. A missing, unreadable or damaged configured index blocks shared cache maintenance, edits, imports and explicit refresh. Keep the setting in place during repairs. Only unset it during an intentional rollback. A healthy index still permits Classic operation for schedules outside the cutover.

Once every consumer uses native URLs and no alternate snapshot or unregistered schedule needs the old handlers, remove [all five](../audits/classic-web-cutover.md#p2-campaign-cutover) from that deployment. This also ends its bookmark redirects. For rollback, pause edits, preserve the private state and reconcile any annotations saved since the move. Restore the old web root and navigation index, restart without the refresh and annotation options, then resume the original cache writer. Native edits are never copied back automatically.

## Refresh a Classic failure snapshot with Python

An existing Classic site can perform its trusted `--editable-failures` export once and keep that JSON as the seed. Run this command on the dashboard host or wherever the registered paths are readable.

```sh
python3 -m cti.classic_refresh \
  --schedule /absolute/path/private/local-schedule.json \
  --seed /absolute/path/private/local-failures.json \
  --artifact-root /absolute/path/results \
  --output /absolute/path/private/local-failures.json
```

The command binds each failure to its summary log, keeps existing diagnostics for the same log digest, and reads fresh diagnostics for changed runs from the approved work roots. It preserves exported annotations. Edits made in the React editor still come from the dashboard's local annotation store. Schedule the Python refresh on the site after runs complete. The dashboard reads the updated JSON without running a Classic CGI refresh. Sites that still maintain the old caches can continue using the original tooling and re-export where needed.

## Define a new schedule as JSON

Create a private `local-definition.json`. This example uses the Classic `DAY` placeholder in the summary log path. Use absolute paths. Native schedule definitions describe the dashboard's rows and weekdays. For execution and periodic launch, use your existing native test plans and scheduler.

```json
{
  "schema": "opencti.classic-definition/v1",
  "title": "Local regression",
  "rows": [
    {
      "options": "/absolute/path/suites/local.opt",
      "view": "local",
      "log": "/absolute/path/results/DAY/summary.log",
      "days": ["mon", "wed", "fri"]
    }
  ]
}
```

Generate the two registered JSON files. Choose new output paths.

```sh
python3 -m cti.classic_refresh \
  --definition /absolute/path/private/local-definition.json \
  --schedule /absolute/path/private/local-schedule.json \
  --output /absolute/path/private/local-failures.json \
  --artifact-root /absolute/path/results
```

Register both outputs using the same name with `--classic-schedule` and `--classic-failures`. Add `--classic-artifact-root` for local file navigation and `--enable-classic-annotations` to edit known failures. Subsequent refreshes use the `--seed` command above. [Isolated navigation and cache parity check](../../validation/classic-native-navigation/README.md)

## Web reports

On a configured web deployment, open `cgi-bin/show-schedule.cgi?sched=/absolute/path/local.sched` or `cgi-bin/show-failures.cgi?sched=/absolute/path/local.sched`. The schedule must be readable by the web execution account, as must the relevant logs and cached results.

Report controls include `%SCHED_Menu`, `$SCHED_known_failures`, `$SCHED_old_log`, and `$SCHED_Cache_dir`. They customize reports; a schedule file does not by itself register a periodic operating-system job. Invoke `tm-schedule.py` from your site's scheduler when recurring execution is required.

## Performance templates

The `cti_perf` samples select `Perf/ex1` and set `APPLICATION_RUN_HOOK` to `Scripts/real_hardware_scripts/cti_gen_real_hardware_run_log.sh`. Speed uses one copy; rate uses eight. Both contain site-specific CPU binding commands and a `{PERF_MACHINE_LISTS}` placeholder which is not one of `configure.py`'s replacement variables.

Set real performance hosts, compiler paths, compatible CPU binding commands, copy counts, and runtime libraries before use. Review `REAL_HARDWARE_*`, `PERF_*`, and lock settings in [default.conf](../../conf/default.conf) and the [run generator](../../Scripts/real_hardware_scripts/cti_gen_real_hardware_run_log.sh). Do not interpret sample hostnames or CPU mappings as a usable benchmark deployment. Exclusive machine access and comparable inputs are necessary to interpret timings.
