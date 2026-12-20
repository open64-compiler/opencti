# Installation

[Documentation home](index.md)

## One-command laptop setup

Use Python 3.9 or later with SQLite and curl on macOS or Linux. Until RC3 is published, download `setup-opencti` from the [published RC2 release](https://github.com/open64-compiler/opencti/releases/tag/native-v0.1.0-rc.2) and run `python3 setup-opencti --demo --start`. To try a staged RC3 build, use the offline instructions below.

Once the [GitHub releases page](https://github.com/open64-compiler/opencti/releases) lists assets for `native-v0.1.0-rc.3`, run this command to install RC3 and start the dashboard with sample submissions and example results.

```sh
(opencti_setup=$(mktemp) && trap 'rm -f "$opencti_setup"' EXIT &&
  curl -fsSL https://github.com/open64-compiler/opencti/releases/download/native-v0.1.0-rc.3/setup-opencti -o "$opencti_setup" &&
  python3 "$opencti_setup" --demo --start)
```

Open **Submit tests demo** or the **Run matrix** using the URLs printed by setup. Ctrl-C stops the dashboard. On macOS, the versioned release, private result store and `start-dashboard` launcher are under `~/Library/Application Support/OpenCTI/laptop`. On Linux, the default is `$XDG_DATA_HOME/opencti/laptop`, or `~/.local/share/opencti/laptop` when that variable is unset.

From a checkout that includes the installer, use the local script to reuse that checkout.

```sh
./tools/setup-opencti --checkout "$PWD" --demo --start
```

Omit `--start` to finish setup and print the launcher command. Omit `--demo` to use your regular results and live submission configuration. Demo runs, groups, and example results live in a separate store. Pass `--state-dir /absolute/path/to/state` to reuse your results or `--install-dir /absolute/path/to/opencti-laptop` to choose a different installation directory. Repeating setup reuses the pinned release and results and refreshes the launcher. Use `--port 0` if you want the dashboard to choose an available port. The service prints the assigned address when it starts.

For a Classic campaign moving to a native release, qualify it with a copy of the results store before switching the launcher. The rehearsal covers offline installation, local submission and collection, and opening a candidate failure after restoring the previous release. [Campaign cutover and rollback](https://github.com/open64-compiler/opencti/blob/master/validation/classic-cutover-closeout/README.md#cut-over-and-restore-one-campaign)

When using a source checkout, demo setup also prints the command for the laptop Add_test example. Try it to preview and enroll a sample test in a disposable Git suite. [Add_test walkthrough](adding-tests.md#try-the-add-test-demo-on-your-laptop)

The installer verifies the published SHA-256 before unpacking the named release. The release includes the test catalog without requiring a checkout of the case-sensitive suites. Keep your test groups separately. For all bundled tests, use a full checkout on a case-sensitive filesystem. Docker and the matching compiler image are needed for local execution or replay. Demo mode prints a checklist for live H20 jobs. Confirm the SSH, Slurm, hardware and reservation settings with your site operator when you are ready to run on H20. [Live H20 prerequisites](h20-gemm-quickstart.md#before-submitting-live-h20-jobs)

## Try RC3 offline

Place `setup-opencti`, `opencti-native.tar.gz` and `opencti-native.tar.gz.sha256` from the same trusted RC3 build in a new directory. Run this command there to verify the archive and start a private demo on an available port.

```sh
read -r digest archive < opencti-native.tar.gz.sha256 &&
  test "$archive" = opencti-native.tar.gz &&
  python3 setup-opencti --archive "$archive" --sha256 "$digest" \
    --install-dir "$PWD/rc3-check" --demo --port 0 --start
```

The installer checks the supplied SHA-256 before unpacking the archive. A mismatch stops installation. The trial uses its own results store and launcher. To roll back, stop the trial with Ctrl-C and use your original RC2 `start-dashboard` launcher.

For RV64 compile-only plans, RC3 includes `tools/open64-rvcc` and `tools/open64-rvcc.Dockerfile`. Supply a compatible pinned Linux ARM64 Open64 worker and your RISC-V inputs separately. The [RV64 worker instructions](https://github.com/open64-compiler/opencti/blob/master/validation/perl-free/README.md#build-a-compile-only-open64-rv64-worker) describe the image layout and compiler probe.

## Practice submitting tests

1. Open **Submit tests** from the demo dashboard. **Demo laptop** is selected and displays sample test checkboxes.
2. Check **AI Optimization** to select GEMM, MLA, and strict softmax, or check individual tests. To make a different group, choose **Save as group** and enter a name.
3. Choose **Demo baseline**, select **Submit demo run**, and open **View run in Run matrix** to follow progress and see the result.
4. Repeat with **Demo candidate** and the same tests to see a sample strict softmax failure. Choose **By run time** to compare both runs.

The demo simulates results using Python on your laptop. Sample submissions and saved groups are stored separately from your regular results.

## Submit live tests from the dashboard

Register your compiler and submit one test on a qualified worker. The hosted [Test your own compiler walkthrough](https://github.com/open64-compiler/opencti/blob/master/doc/guide/web-dashboard-quickstart.md#test-your-own-compiler) covers Local Docker, Java dTM, compile-only, and H20 paths. Use the hosted guide to download and install the optional [compiler-testing skill ZIP](https://github.com/open64-compiler/opencti/blob/master/doc/guide/compiler-testing-standard.md#portable-package-and-configuration).

## Review and prune saved results

The **Run matrix** shows the newest results on the left in both **By date** and **By run time**.

1. Open **Results retention** from the Run matrix and check the displayed results store path.
2. Choose a cutoff date and select **Preview pruning**. The dashboard uses the date each run started in the dashboard host's local time. The cutoff date itself is kept.
3. Review the run count and estimated artifact space. Check the confirmation box and select **Prune runs** when you are ready to permanently remove those results. If the store changes after the preview, preview again.

This manual operation applies to the primary store set by `--state-dir`. Active, incomplete, and undated runs are kept, along with approved baselines and evidence needed by retained regressions and debugging sessions. Files shared with retained records are kept. Additional stores opened with `--overview-source`, remote H20 staging, and standalone result directories are outside the scope of this page. The legacy `CLEAN` setting still controls temporary test work directories.

## Host and tool requirements

There is no top-level compile/install target. Most CTI infrastructure runs directly as Perl or shell scripts; dTM includes Java classes and native load-monitor binaries. Test compilers and application dependencies are external.

| Component | Requirements visible in the code |
| --- | --- |
| Test manager and drivers | Perl; Unix tools; `/bin/ksh` for `Scripts/saveOpt2Env`; a compatible shell for generated scripts |
| Application driver | Linux; GNU make at `/usr/bin/gmake` through `bin/gmake`; application-specific tools |
| Interactive configuration | Perl modules `HTML::Entities`, `HTTP::Request::Common`, `LWP::UserAgent`, `Mail::Internet`, `Mail::Util`, `XML::Simple`; Java checked unconditionally |
| dTM | Java runtime; Perl with `XML::Simple`; SSH or configured remote shell; working native load monitor on each worker; shared installation/results paths |
| Rebuilding dTM | JDK for Java sources, C compiler and pthread support for `loadd.c` |
| Web interface | CGI-capable web server, Perl CGI dependencies including `CGI`, PHP for `dTMState.php` |
| Optional dashboard-to-Terminal adapter | Python 3 on the web service; macOS, Python 3.9+, Docker and the native URL handler on each developer's Mac |
| Documentation build | Python 3 standard library |

The historical driver deployment named Perl 5.8 and Linux/HP-UX. The shipped `bin/gmake` requires Linux, and several legacy scripts require shells that support `[[ ... ]]`. The modern laptop workflow runs the dashboard on macOS and uses a pinned Linux worker for local compiler execution.

Evidence: [configuration checks](../../configure.py), [option loader](../../Scripts/saveOpt2Env), [make wrapper](../../bin/gmake), [application driver](../../Scripts/drivers/lib/applicationDriver.pm).

## Obtain a complete checkout

```sh
git clone https://github.com/open64-compiler/opencti.git
cd opencti
```

Use a case-sensitive filesystem. OpenMP validation tests contain pairs such as `Test_omp_destroy_lock_C.C` and `Test_omp_destroy_lock_c.c`; they cannot coexist in a case-insensitive working tree. A clone may finish with collision warnings and immediately show modified files. A Git archive retains both names, but extracting it onto the same filesystem does not solve the collision.

Choose an absolute installation path without spaces or shell metacharacters. Many infrastructure commands interpolate paths into shell command strings. For dTM, make the installation and test/results paths available at the same locations to the launcher and workers; align user identities and permissions across hosts. NIS and NFS were the original deployment choices, not mandatory named technologies in the local runner.

## Configure a deployment copy

Keep an unconfigured checkout or backup before running the configurator. Run it from the repository root on the intended host:

```sh
python3 configure.py
```

The script prompts for the CTI path, administrator, dTM host/ports, Perl path, Java home/options, load-monitor port, remote-shell command, and web host/account/root. Defaults include dTM ports `6969` and `6968`, load-monitor port `5010`, and SSH at `/usr/bin/ssh`.

Python 3.9 or newer runs the configurator. The six Perl modules listed above still support the legacy workload. The configurator checks those modules and accepts both the historical Java 1.5+ version format and modern OpenJDK version output. This check verifies the executable and version. Sites should qualify their chosen Java version with their dTM workloads.

The substitution list in `configure.py` includes:

- `conf/default.conf`, `lib/CTI_global.env`, and dTM environment/XML files.
- Regression and performance option/schedule templates.
- Web scripts and selected older documentation files.

It replaces literal configuration tokens in place. A second run does not replace values whose tokens were already consumed. Selecting a different Perl path updates references in the legacy runtime directories of the deployment copy. Historical evidence and native worker definitions keep their pinned interpreter paths. The default user web root can create a `public_html/CTI` symlink in the configuring user's home directory. Update any setup script that invokes the historical `configure.pl` to invoke `python3 configure.py` or `./configure.py`. The [configurator parity check](../../validation/configurator/README.md) compares both Python invocation forms with the archived original Perl command.

Check the relevant configuration files afterward:

```sh
rg -n '\{CONFIGURE_' conf lib dtm/conf dtm/lib cti_regression cti_perf
```

Review matches; inactive comments and historical examples can still contain placeholders. Do not run a blanket substitution across bundled application sources.

## Local-only setup

Local execution does not contact dTM when `DISTRIBUTED_TM` is false. The stock configurator still requires Java and web answers. To configure manually for a local deployment, review its substitution list, set installation/tool values in `lib/CTI_global.env` and `conf/default.conf`, and ensure scripts' Perl interpreter paths exist. Also set the installation and scratch settings in `dtm/lib/DTM_global.env` and `dtm/conf/dTM_conf.xml`: local runs bypass the dTM server but still use its configuration/library code to resolve machine scratch storage. Set `CTI_GROUPS` explicitly in your option file. This is a manual alternative, not a separate supported configuration switch.

Use [the local run example](running-tests.md) to inspect settings before executing a small unit. Local runs need neither a running dTM server nor a web server. Do not start services simply to display the docs.

## Optional services

Dashboard hostnames, web roots and deployed filesystem paths are organization-specific configuration for proprietary servers, private infrastructure or on-premises clouds. Keep the distributed source unconfigured and set these values in the organization's deployment copy. The [dashboard-to-Terminal setup](debugging-sessions.md#enable-the-existing-cti-dashboard) describes private user-scoped catalogs, origin checks and rollback. Configure `CTI_SESSION_LINKS_FILE` and `OPENCTI_LINK_ORIGIN` in the Classic web service. Keep exported catalogs outside the web tree.

[Connect Classic pages to registered React views](scheduling.md#connect-classic-pages-to-registered-react-views) with `OPENCTI_NAVIGATION_FILE`. The retired option and result CGI pages now have native destinations at `/registries#options` and `/registries#results`. Set `--classic-registry-dir` to the site's configuration directory to use its definitions. See [registry compatibility checks](../../validation/registry-cgi/README.md).

For the native dashboard, [register build and triage logs](scheduling.md#browse-classic-logs-and-options-in-react), load site reference files and [download grouped reports](scheduling.md#view-classic-failures-in-react). The source checkout retains separate site tools. Review the [web cutover inventory](../audits/classic-web-cutover.md) before replacing a Classic web tree.

The remaining Classic log and options viewers use `lib/cti_artifact_cgi.py` and the shared reader in `lib/cti_artifacts.py`. Set `CTI_LEGACY_ARTIFACT_ROOTS` in the CGI service to a colon-separated list of absolute directories containing the logs, schedules and options you publish. With no configured roots, the viewers return HTTP 403. The viewers require Python 3.9 or newer, and the general file viewer uses `/usr/bin/grep` for its optional log filter. See the [artifact migration notes](../../validation/artifact-cgi/README.md) for nested options, local staging of remote files, and cutover checks.

The legacy schedule, failure and known-failure pages, and `bin/www/update_cache.py`, use `lib/cti_dashboard_metadata.py` for week headings, failure abbreviations and annotation dates. Deploy it beside `lib/CTI_lib.pm`. Both the CGI service and any scheduled cache-refresh jobs need `python3` on PATH. See the [dashboard metadata checks](../../validation/dashboard-metadata/README.md) for the isolated comparison and rollback.

For dTM worker definitions, native load monitors, Java rebuilding, and the web document root, continue with [distributed testing](distributed.md). For application dependencies, inspect the selected unit's `tmconfig`, `Src/Makefile.CTI`, and upstream installation notes.

## Classic failure triage and operator actions

**Which dashboard do you need?** The native package serves [registered logs](scheduling.md#browse-classic-logs-and-options-in-react), [captured failure details](scheduling.md#view-saved-classic-failure-details-in-react), [linked native reruns](scheduling.md#review-a-linked-native-rerun-from-a-saved-classic-failure) and [Git baseline promotion](scheduling.md#promote-a-saved-output-baseline-in-react) in React. It needs no CGI server. Keep the four Python CGI endpoints below only for sites that use Classic report links, uncaptured workspaces, saved Classic options or the site's remaster helper. Changing the implementation language preserves those links. It does not retire the URLs.

Follow a log link from **Show failures**, then choose **Details** or a case name to inspect the saved environment, scripts, diagnostics, linked sources, masters and core names. The [Terminal adapter](debugging-sessions.md#enable-the-existing-cti-dashboard) can open the registered failure in a private workspace. File anchors stay on the case page. The original CGI URLs also serve dashboard links for uncaptured cases.

Deploy the Python programs `get-log-file.cgi`, `chk_test_errors.cgi`, `rerun_test.cgi` and `remaster-test.cgi` together with the checkout's `lib`, `cti`, `tools`, `conf` and configured Classic installation. Keep the CGI service's existing authentication. Set `CTI_LEGACY_ARTIFACT_ROOTS` to the approved summary, work, options and source directories. For example, use `/srv/cti/logs:/srv/cti/work:/srv/cti/groups:/srv/cti/options`. Stage remote files or mount the necessary views before opening the page. GET requests do not start ClearCase views or fetch remote files. Linked artifacts must resolve within the configured directories. The 8 MiB file-viewer limit applies. A case preview shows up to 128 KiB per file, with a link to the full readable text.

From the log, choose **Rerun** or **Remaster**, check individual cases or groups, and choose **Preview it !**. Each group selects only its own section, even when two sections share a result code. **Check/uncheck all failures** and the `ALL=1` link leave passing cases for explicit selection. Preview shows the selected command or options without launching work, writing options or changing masters.

Rerun creates a fresh `rerun.NUMBER.opt`, work directory, log and output alongside earlier attempts. It replaces the old case list and keeps the saved `LINK_TESTS` and `RUN_TESTS` settings, so compile-only runs stay compile-only. Check the linked log for completion.

Remaster uses the site's existing repository helper. Single-file buttons on the case page **submit immediately**. Check the selected filename first. The page reads `OUTPUT_MASTER_SUFFIX` and `ERROR_MASTER_SUFFIX` from the saved case environment and uses each master link's own directory for alternate files. If both suffixes are identical, the page withholds single-file actions because it cannot distinguish output from diagnostics.

### Enable actions on a trusted Classic site

The pages allow inspection and preview by default. For a write, the web server must authenticate the operator, supply `REMOTE_USER` and forward the browser's `Origin` header. Set `CTI_CLASSIC_ACTIONS` to an absolute path to an administrator-managed JSON file outside the web tree and published artifact roots. Keep it read-only for the CGI account. Replace the illustrative digest below with the first field reported by `shasum -a 256 /srv/cti/logs/friday.log` after reviewing the completed campaign.

```json
{
  "origin": "https://cti.example.org",
  "logs": {
    "/srv/cti/logs/friday.log": {
      "sha256": "REPLACE_WITH_64_HEX_DIGITS",
      "rerun": ["operator"],
      "remaster": ["maintainer"],
      "pools": ["Default:worker01"],
      "views": ["review"],
      "wrkroots": ["/srv/cti/review"]
    }
  }
}
```

Each log has separate operator lists for reruns and baseline changes. Omit a list to disable that action. The optional `pools`, `views` and `wrkroots` authorize additional values beyond the recorded defaults. Keep the configured dTM, SSH, worker and repository accounts site-managed. The rerun worker needs the same absolute paths and group read access to the options file. Pool lookup uses the Classic dTM client. Remaster uses the configured dTM server and administrator from `DTM_CONF` or the Classic dTM configuration under `DTM_HOME`. For bulk remaster, enter your authenticated ID and a short plain-text comment.

**Approve only trusted, stable campaign trees.** The digest binds the summary. It does not freeze mutable options, work files, masters or toolchains. Review those dependencies and preserve the original failure before allowing repository changes. The Classic worker still sources trusted options and runs `bin/TM.pl`. The repository helper is still `bin/www/remaster-test.pl`. Neither is included in the Perl-free native package.

Reload any form open during cutover. HTTP 409 means the submitted summary revision is missing or stale. HTTP 403 means the site must check published roots, the approved digest, operator, origin and allowed settings. For a reused log slot, review the new campaign before updating its digest. After a transport error, check the worker or repository before resubmitting. See [isolated verification and rollback](../../validation/classic-triage/README.md).
