# Packaged native regression campaigns

## Run the native Regression/lno GCC campaign

The native release includes the **regression-lno-gcc** daily campaign for
`Regression/lno/bug15841.c` and `Regression/lno/bug16160.c`. It uses local Linux
ARM64 Docker with GCC and the existing native dashboard. The packet contains
the sources, per-test settings, and approved masters from Git revision
`2204d66a9d537af16d6cbb494db25e6d2eae48ad`. Building the release derives the
packet from Git. The installed campaign runs with Python, SQLite, and Docker.

## Install and run

Use a native release that includes this campaign, or build and checksum a
candidate from a full source checkout. The older RC1 download predates this
bundled campaign. Set `NATIVE_ARCHIVE`, `CTI_INSTALL`, and `CTI_STATE` to
absolute paths for the archive, installation, and private results store. The
installer prints the installed package directory and the results directory.

```sh
python3 -B validation/perl-free/build_release.py --output "$NATIVE_ARCHIVE"
ARCHIVE_SHA256=$(shasum -a 256 "$NATIVE_ARCHIVE" | cut -d ' ' -f 1)
python3 -B tools/setup-opencti --archive "$NATIVE_ARCHIVE" --sha256 "$ARCHIVE_SHA256" \
  --install-dir "$CTI_INSTALL" --state-dir "$CTI_STATE"
"$CTI_INSTALL/start-dashboard"
```

From the installed package directory, use the full `sha256:…` ID of the
qualified local ARM64 GCC worker. Use a private path for the schedule JSON.
The time is interpreted in the named IANA timezone.

```sh
python3 -B -m cti_regression.native_lno_schedule \
  --state-dir "$CTI_STATE" --image "$QUALIFIED_GCC_IMAGE" \
  --timezone "$SITE_TIMEZONE" --at 02:00 --config "$SCHEDULE_JSON"
python3 -B -m cti.schedule --state-dir "$CTI_STATE" --config "$SCHEDULE_JSON" preview
python3 -B -m cti.schedule --state-dir "$CTI_STATE" --config "$SCHEDULE_JSON" run-due
```

`preview` lists the two qualified cases and the pinned plan. Configure the
site's scheduler to invoke `run-due` periodically from the installed package.
It dispatches once per local day and returns a **Results** link. You can also
launch either case on the qualified worker through **Submit tests**. From a
failed attempt in **Results**, use **Open debugging session** or **Download
replay bundle**. The replay uses a private Docker workspace and the attempt's
original baseline.

## Campaign retirement record

| Retired dependency for `regression-lno-gcc` | Replacement |
| --- | --- |
| Classic schedule authoring and launch through `TestInfo.pm`, `show-schedule.cgi` and `start_tests.cgi` | The packaged Python campaign prepares a named schedule and the native scheduler dispatches the pinned plan. |
| `TM.pl`, its regression driver and Perl options reader | The native regression harness runs two exact cases from the bundled Git packet. The packaged controller rejects both compatibility-reader switches. |
| Classic failure, cache, artifact and Terminal CGI links | Results shows the attempts and retained artifacts. The native browser session action and standalone session CLI open independent replay workspaces. |

The local retirement covers the exact two-case ARM64 GCC schedule. The broad
`cti_regression.sched` and `cti_regression.opt` serve the separate Classic
Open64/dTM configuration, whose selection, compiler and placement differ.
Record the site's scheduler job, old bookmarks and operators before switching
a deployment. The campaign operator owns activation, and the deployment
operator owns restoring the saved launcher and timer. Assign named operators
for the site and preserve the old schedule and results before changing a timer.

For rollback, stop the new trigger, record its last run ID and restore the
preserved launcher and original trigger. Keep both stores and all new attempt
records available. The archive-based rollback procedure and the reference
campaign parity are documented separately. [Cutover and rollback](https://github.com/open64-compiler/opencti/tree/master/validation/classic-cutover-closeout) · [Campaign parity](https://github.com/open64-compiler/opencti/tree/master/validation/native-release-cutover)

## Run the native Regression/sync add-and-fetch campaign

The **regression-sync-add-fetch-gcc** campaign covers the five tracked
`__sync_add_and_fetch` C cases, including the explicit 1-, 2-, 4-, and 8-byte
variants. The installed package includes the sources and their original
compile-only unit settings from Git revision
`2204d66a9d537af16d6cbb494db25e6d2eae48ad`. It uses the qualified local Linux
ARM64 GCC worker. The broader Classic Open64/dTM campaign keeps its existing
schedule and toolchain settings.

Use the same offline installation instructions above. From the installed
package directory, set `SYNC_SCHEDULE_JSON` to a new private path and run:

```sh
python3 -B -m cti_regression.native_sync_schedule \
  --state-dir "$CTI_STATE" --image "$QUALIFIED_GCC_IMAGE" \
  --timezone "$SITE_TIMEZONE" --at 02:00 --config "$SYNC_SCHEDULE_JSON"
python3 -B -m cti.schedule --state-dir "$CTI_STATE" --config "$SYNC_SCHEDULE_JSON" preview
python3 -B -m cti.schedule --state-dir "$CTI_STATE" --config "$SYNC_SCHEDULE_JSON" run-due
```

The schedule produces one run per local day. **Results** shows the five compiler
verdicts and **Submit tests** offers the same cases for the selected worker.
Open a failed attempt to inspect its compiler diagnostic and start a private
debugging session. The saved session provides **compile**. The tracked cases
stop before linking and have no runtime result or output master.

The packaged Python schedule replaces the Classic schedule launcher and stock
Perl test manager for this slice. The native dashboard and session CLI replace
the Classic CGI result, log and debugger paths. Use the same site ownership,
timer handoff and rollback procedure as the LNO campaign above. [Isolated qualification](https://github.com/open64-compiler/opencti/tree/master/validation/sync-native-cutover)

## Run the native Regression/sync fetch-and-add campaign

**regression-sync-fetch-add-gcc** packages the unsuffixed
`__sync_fetch_and_add` case and its 1-, 2-, 4-, and 8-byte variants from the
same Git revision and compile-only unit configuration. The isolated cutover
compared both harnesses on ARM64 GCC 13.3. The original sources and compiler
settings are in the release packet.

From the installed package directory, use a private configuration path
distinct from the add-and-fetch schedule.

```sh
python3 -B -m cti_regression.native_sync_fetch_schedule \
  --state-dir "$CTI_STATE" --image "$QUALIFIED_GCC_IMAGE" \
  --timezone "$SITE_TIMEZONE" --at 02:00 --config "$FETCH_ADD_SCHEDULE_JSON"
python3 -B -m cti.schedule --state-dir "$CTI_STATE" --config "$FETCH_ADD_SCHEDULE_JSON" preview
python3 -B -m cti.schedule --state-dir "$CTI_STATE" --config "$FETCH_ADD_SCHEDULE_JSON" run-due
```

Use the Results link from `run-due` to inspect compiler verdicts or open a
saved failure in its own Docker workspace. The replay runs the saved compile
recipe. These cases require no executable, runtime result, or output master.
Use the established timer handoff and rollback steps for this campaign.
[Isolated cutover evidence](https://github.com/open64-compiler/opencti/blob/master/validation/sync-native-cutover/fetch-and-add-result.json)

## Run the remaining qualified local GCC campaigns

The native release packages these campaigns with the same pinned Git revision
and Linux ARM64 GCC 13.3 profile as the earlier local campaigns.

| Campaign | Cases | Saved failure replay |
| --- | --- | --- |
| `regression-sync-remaining-gcc` | 71 cases, including both compare-and-swap families, all other remaining built-ins, and the synchronization barrier | Compile and inspect the exact saved diagnostic |
| `regression-fe-c-compile-gcc` | `Regression/fe/bug585_case1.c` and `bug585_case3.c` | Compile and inspect the exact saved diagnostic |
| `regression-wopt-compile-gcc` | `Regression/wopt/bug707.c` | Compile and inspect the exact saved diagnostic |
| `regression-lno-case1-gcc` | `Regression/lno/bug15855_case1.c` | Compile, run and compare against the preserved Git master |

The three SYNC schedules together cover all 81 tracked SYNC C sources, with
each test in exactly one schedule. Each campaign gets its own daily run key.

From the installed package directory, select a campaign name from the table
and use a new private JSON path for each configuration.

```sh
python3 -B -m cti_regression.native_local_schedule \
  --campaign "$CAMPAIGN" --state-dir "$CTI_STATE" --image "$QUALIFIED_GCC_IMAGE" \
  --timezone "$SITE_TIMEZONE" --at 02:00 --config "$CAMPAIGN_SCHEDULE_JSON"
python3 -B -m cti.schedule --state-dir "$CTI_STATE" --config "$CAMPAIGN_SCHEDULE_JSON" preview
python3 -B -m cti.schedule --state-dir "$CTI_STATE" --config "$CAMPAIGN_SCHEDULE_JSON" run-due
```

Open each Results link to see its recorded case set. Submit tests lists the
same cases and can submit up to 40 at a time. Use the daily schedule to
dispatch the complete batch of 71. Preserve the prior launcher, timer and
results store before switching an approved campaign's trigger. [Local retirement scope and rollback](https://github.com/open64-compiler/opencti/blob/master/validation/classic-cutover-closeout/README.md#local-cutover-disposition)
