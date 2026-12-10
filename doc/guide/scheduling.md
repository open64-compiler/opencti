# Schedules and performance runs

[Documentation home](index.md)

## Schedule format

A schedule is executable Perl, loaded with `do`, which creates `TestInfo` objects. Copy [cti_regression.sched](../../cti_regression/cti_regression.sched) or [perf.sched](../../cti_perf/perf.sched), then update all site-specific paths and settings. Finish the file with `1;`.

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
perl "$CTI_HOME/bin/tm-schedule.pl" -s ./local.sched -validate
perl "$CTI_HOME/bin/tm-schedule.pl" -s ./local.sched -no_match -run -dryrun
perl "$CTI_HOME/bin/tm-schedule.pl" -s ./local.sched -no_match -run
```

Review validation output; validation prints warnings and is not a proof of a successful test run. A schedule with syntax errors can produce warnings rather than an immediate abort, so also inspect diagnostics and the reported set of selected tests. Loading a schedule executes its Perl code even in validation or dry-run mode. The dry-run code prints constructed commands and can create log directories; it does not launch TM subprocesses.

The scheduler filters records by day, view/work-root tag, and optional key. `-no_match` avoids requiring the current view/work-root tag to match a record. `-day mon` selects a day; `-key local` filters by key; `-ignore_days` bypasses the record's day constraint. A sibling `<schedule>.frozen` file prevents invocation. `-run` waits for the launched child commands. Launcher output is redirected to `<LOGNAME>.tmout`, separately from TM's summary log.

Evidence: [tm-schedule.pl](../../bin/tm-schedule.pl), [TestInfo.pm](../../lib/TestInfo.pm).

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

The export command is the only new step that evaluates the trusted Perl schedule. The React view uses its JSON and the registered logs. When a Classic base URL is configured, options, summary logs, TM output, failure reports, and Start tests link to the existing Classic pages. [Isolated parity check](../../validation/classic-schedule/README.md)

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

Choose **Show failures** on the React Classic schedules page. Filter by failure code, view, options filename, or schedule keyword. Enter comma-separated values for multiple matches. Exclude code `KF` to hide known failures. Use **Display** for the known-failure column, known failures only, older logs, compiler versions, and reruns. **Apply filters** saves the selection in the page URL so you can reopen or share the view with someone who has the same registration.

With a Classic base URL configured, **Details** opens the original per-test debugger page. Run logs, rerun logs, cache refresh, and known-failure actions open their Classic pages by default. To edit and import annotations locally, [enable the React editor](known-failures.md#edit-and-import-classic-annotations-in-react). To add **Open in Terminal**, [install the native handler and register the preserved captures](debugging-sessions.md), then pass `--classic-failure-links /absolute/path/private/session-links.json` for the exported link catalog. Each Terminal link is bound to the Classic site, summary log, and case. The dashboard verifies the current log against the export and checks the recorded digest in the capture registration. If a weekday slot is reused, refresh the export and register the new capture when it is available.

The dashboard reads JSON and summary logs. It does not execute the Perl schedule or caches, refresh Classic caches, or edit captured evidence. Re-export after Classic cache refresh or a known-failure edit. Replace the failure JSON atomically as shown above and the open page will pick it up on its next refresh. Automate that export on the Classic host if you want regular updates. [Isolated parity check](../../validation/classic-failures/README.md)

## Web reports

On a configured web deployment, open `cgi-bin/show-schedule.cgi?sched=/absolute/path/local.sched` or `cgi-bin/show-failures.cgi?sched=/absolute/path/local.sched`. The schedule must be readable by the web execution account, as must the relevant logs and cached results.

Report controls include `%SCHED_Menu`, `$SCHED_known_failures`, `$SCHED_old_log`, and `$SCHED_Cache_dir`. They customize reports; a schedule file does not by itself register a periodic operating-system job. Invoke `tm-schedule.pl` from your site's scheduler when recurring execution is required.

## Performance templates

The `cti_perf` samples select `Perf/ex1` and set `APPLICATION_RUN_HOOK` to `Scripts/real_hardware_scripts/cti_gen_real_hardware_run_log.sh`. Speed uses one copy; rate uses eight. Both contain site-specific CPU binding commands and a `{PERF_MACHINE_LISTS}` placeholder which is not one of `configure.py`'s replacement variables.

Set real performance hosts, compiler paths, compatible CPU binding commands, copy counts, and runtime libraries before use. Review `REAL_HARDWARE_*`, `PERF_*`, and lock settings in [default.conf](../../conf/default.conf) and the [run generator](../../Scripts/real_hardware_scripts/cti_gen_real_hardware_run_log.sh). Do not interpret sample hostnames or CPU mappings as a usable benchmark deployment. Exclusive machine access and comparable inputs are necessary to interpret timings.
