# Web cutover verification

The [decision table](../../doc/audits/classic-web-cutover.md) covers all 21 original endpoints. Run from a full checkout with the merged PR #109 history. The inventory reads tracked sources and non-ignored working files. It checks literal names and the two Python URL builders used by native fallback links. The reference columns include link checks and deployment references. External site traffic, custom menus and arbitrary dynamically assembled filenames require a site inventory.

```sh
python3 -B validation/classic-web-cutover/inventory.py > /tmp/opencti-web.tsv
diff -u doc/audits/classic-web-inventory.tsv /tmp/opencti-web.tsv
```

Use the local browser and Docker prerequisites in [native actions](../classic-native-actions/README.md) and [navigation](../classic-native-navigation/README.md). The Perl oracle uses CGI.pm and CGI::Pretty on copied fixtures. Neither is a runtime dependency of the native dashboard.

```sh
npm --prefix web ci --ignore-scripts
npm --prefix web run build
export CTI_CHROME_PATH=/path/to/chromium
for suite in artifact-cgi registry-cgi classic-native-actions classic-native-navigation classic-details classic-schedule classic-failures classic-annotations classic-triage classic-native-rerun
do
    python3 -B "validation/$suite/check.py" > "/tmp/opencti-$suite.json" || exit 1
    diff -u "validation/$suite/result.json" "/tmp/opencti-$suite.json" || exit 1
done
python3 -B doc/tools/build_docs.py --check
```

The [artifact check](../artifact-cgi/result.json) compares registered build and triage logs against their original Perl output. The [private replay check](../classic-native-rerun/README.md) needs a local ARM64 image. It follows the saved registration and replays the React download after deleting the fixture workspaces. The [browser](../classic-native-navigation/result.json) opens two registrations, checks the file bytes and rejects invalid registrations, missing files and replaced symlinks. The [grouping check](../classic-native-actions/result.json) runs both original scripts only from Git history in an isolated fixture. It follows the native registry link, checks the filtered text download and submits a pinned application plan to the local ARM64 worker. The [triage regressions](../classic-triage/result.json) leave the original evidence unchanged.

The [navigation test](../classic-native-navigation/result.json) opens a generated rerun header and checks its options and TM output downloads. The [ARM64 replay test](../classic-shell-audit/runtime-replay-arm64.json) generates two real core dumps. It verifies that ordinary capture stores neither dump through a linked marker or renamed log and that explicit core capture saves both byte for byte.

## Remaining P1 callers

Run the current web build and the following check from a complete checkout with the same browser and Perl prerequisites as navigation. The PHP container runs offline. The check lints the page and executes its link functions in isolation, leaving the live scheduler untouched.

```sh
docker pull php:8.3-cli-alpine
python3 -B validation/classic-web-cutover/readers.py > /tmp/opencti-readers.json
diff -u validation/classic-web-cutover/callers.json /tmp/opencti-readers.json
```

The [caller evidence](callers.json) covers six actual Classic pages, server-side Terminal binding, reused summaries, the two reference destinations, the original rerun and remaster forms, and PHP links with filename aliases, literal filters and line limits. The fixture opens a browser on loopback. It checks the registered Terminal URI without launching the Mac application. Use the [site guide](../../doc/guide/scheduling.md#connect-classic-pages-to-registered-react-views) to enable the links.

The Classic failure page is also checked at 8 MiB and one byte above it. A copied cache keeps the same failure visible while the test moves the failure record beyond the viewer limit, alters the digest, substitutes symbolic and hard links, and changes the verdict to a pass. A heading embedded inside a long line must never count as a new failure. The [submission test](https://github.com/open64-compiler/opencti/blob/e08e0d748afa4cdd493e7a063fd1e333e861418c/validation/classic-triage/test_actions.py) follows a fresh rerun before and after registration.

## Five P2 report workflows

Use the same checkout, Classic fixture dependencies and browser as the P1 checks. No running Classic site or remote worker is needed.

```sh
python3 -B validation/classic-web-cutover/workflows.py > /tmp/opencti-workflows.json
diff -u validation/classic-web-cutover/workflows.json /tmp/opencti-workflows.json
```

The [workflow check](workflows.json) follows schedule and failure links in both directions. It follows five actual CGI bookmarks into a loopback dashboard, rejects stale edits and imports including an aliased schedule, then unlinks **only the five copied handlers**. Chromium checks report filters, a verified Terminal registration, a real edit, bulk scope, import navigation, text export and a newly published rerun. The [separate write comparison](../classic-annotations/result.json) exercises add, delete and import against Classic.

The refresh test covers an ordinary weekday, an older weekday requiring explicit override, stale revisions, malformed or unauthorized requests and cross-origin rejection. After restart it checks the edit and the saved rerun. Missing, linked and interrupted summaries and simulated storage failure leave the prior private snapshot intact. Operator republication selects the matching view. Original caches, logs, exports and unrelated weekdays are compared byte for byte or as structured entries. [Deployment and rollback](../../doc/guide/scheduling.md#move-a-classic-report-to-react)

### Regression checks for report cutover

Run these checks from the repository root. Use the same local CGI prerequisites as the workflow check. The fixtures own their schedule files, workspaces, cache copies, registrations and dashboard stores.

```sh
python3 -B validation/classic-web-cutover/write_barrier.py > /tmp/opencti-write-barrier.json
diff -u validation/classic-web-cutover/write-barrier.json /tmp/opencti-write-barrier.json
python3 -B -m unittest discover -s validation/classic-web-cutover -p '*_regressions.py' -v
```

- [Write protection](write_barrier.py) starts with valid pre-cutover forms. The [recorded checks](write-barrier.json) cover seven request paths against seven index failures, including a removed cutover key. They compare site files and modification times after every refusal and exercise explicit rollback.
- [Refresh](refresh_regressions.py) checks late, linked and large diagnostics, hidden known failures, partial sections and count mismatches, and recovery from invalid rerun filenames.
- [Terminal access](terminal_regressions.py) follows a real CGI redirect into the report and editor. It tests failures before and beyond the 8 MiB boundary, links, replacement during verification, changed verdicts and the unchanged viewer limit.
- [Editor scope](scope_regressions.py) follows a saved bookmark and an old index after reordering. It verifies load, preview and apply, including rejection of stale scopes and a fresh edit of the intended bucket.

## Site actions and registration

To compare the dashboard's schedule workflow with **Submit tests**, run the following in the checkout. Open the loopback URL it prints. Choose one row or the whole schedule, preview a site dry run and confirm it. Reload the receipt, then open **Submit tests**. The demo replaces SSH with a local simulation, uses temporary results and sends no email. Press Ctrl+C to close it. It uses the checked-in React bundle.

```sh
python3 -B validation/classic-web-cutover/start_browser.py --demo
```

[Start tests screenshot](classic-start.png) · [Add tests screenshot](test-adoption.png) · [Site configuration](../../doc/guide/scheduling.md#register-a-site-for-start-tests) · [Add tests comparison](../../doc/guide/adding-tests.md#classic-and-react-add-tests)

For automated checks, use the same browser and local ARM64 image as the native actions tests. Run the regression discovery command above as well.

```sh
python3 -B validation/classic-web-cutover/start_browser.py > /tmp/opencti-start.json
diff -u validation/classic-web-cutover/start_browser.json /tmp/opencti-start.json
python3 -B validation/classic-web-cutover/enrollment.py > /tmp/opencti-enrollment.json
diff -u validation/classic-web-cutover/enrollment.json /tmp/opencti-enrollment.json
python3 -B validation/classic-web-cutover/action_regressions.py --docker > /tmp/opencti-actions.json
diff -u validation/classic-web-cutover/action_reviews.json /tmp/opencti-actions.json
```

- [Start tests](start_browser.json) covers the three dashboard entry points, disabled schedules, approved identities, subset validation, site dry run and full launch through a mock SSH executable. [Scheduler tests](start_regressions.py) also exercise the actual scheduler's dry run with colliding names, concurrent confirmations, changed approvals, atomic receipt replacement and connection loss.
- [Git enrollment](enrollment.json) follows a local upload through staging, native plan resolution, All tests and Submit tests. An unrelated plan containing the same case fails the generation check. [Input tests](enrollment_regressions.py) exercise source lists, output and diagnostic masters, literal settings and rejected writes.
- [Rerun and remaster](action_reviews.json) follow approved links from a copied summary into native reviews. The index rejects mismatched evidence. Changes to the source attempt or summary invalidate the review. [Multi-case promotion](../classic-batch-promotion/browser.cjs) also refreshes the failure report while editing and checks that one live draft remains.
- The [inventory](inventory.py) verifies that the web command gateway had one shipped client and no remaining callers. [B13](../cutover-b11-b13/result.json) checks the absence of both paths. The installed package refuses GET and POST for every historical CGI route.

### Git sources and replay

Use the [Git enrollment guide](../../doc/guide/adding-tests.md#add-tests-from-git) for operator setup. The checks below use only temporary repositories and stores. The browser checks need the local web dependencies, Chromium and a loopback listener. Set `CTI_CHROME_PATH` if necessary. The Docker checks use local Linux ARM64 images. Set `CTI_CLASSIC_RERUN_IMAGE` for the GCC regression worker and `CTI_BENCHMARK_IMAGE` for the Python and GNU make worker.

```sh
python3 -B validation/classic-web-cutover/repository_regressions.py --browser
python3 -B validation/classic-web-cutover/source_launch.py
python3 -B validation/classic-web-cutover/source_replay.py
```

- [Source discovery](repository_regressions.py) checks the full tracked catalog, shared benchmark utilities, ambiguous aliases, a DSL manifest, external Git branch refresh, one case from a 280-file directory and object integrity. [Publication](publish_regressions.py) uses private bare origins to check approval, competing writes, withdrawal, master promotion and executable modes. Both are part of regression discovery.
- [Browser enrollment](git_sources.cjs) follows a tagged benchmark into both views without a worker and checks stale selections. [Local submission](source_launch.py) advances the Git master after enrollment. The reviewed source still fails as expected in Run progress.
- [Offline replay](source_replay.py) removes the original checkout, opens the service again, resolves a plan and removes the staging cache before execution. It checks the saved source, timing output, comparison, original evidence and independent reruns for both a C regression and a small make-based benchmark. The benchmark fixture needs no proprietary inputs.
- [Compact results](git-verification.json) include the integrated [Java dTM acceptance](../dtm-python-worker/README.md#managed-pool-acceptance). The isolated package runs cover local CPU machines only.


## Installed package

Test the installed launcher on loopback with a private state directory. This check needs only Python, Git history for the build and local files. It verifies the release contents, initializes a schedule, downloads the registered build pair and triage log, expands a local include, loads the site reference and checks that 1,001 matching annotations survive a one-row display limit. It also checks the archive objects and download routes with core capture off and on, the two rerun output conventions, and rejection of linked companions, ambiguous parents and stale summary slots.

```sh
lab=$(mktemp -d)
python3 -B validation/perl-free/build_release.py --output "$lab/opencti-native.tar.gz" --checksum
python3 -B validation/classic-web-cutover/check.py --archive "$lab/opencti-native.tar.gz"
```

Run the [release check](../perl-free/README.md) and [rollback rehearsal](../classic-cutover-closeout/README.md) on the local ARM64 machine. The release builder rejects CGI, PHP, CGI adapter modules and cgi-bin paths. The installed dashboard must return HTTP 404 for the original CGI URLs and dTM PHP page. The [local native package test](release-gate.json) submits, collects and replays a deliberate comparison failure. Its checksummed build is a local verification artifact. It does not change the published installer pin. The separate rollback check opens the candidate failure from the previous package. [Compact evidence](result.json)

### Dedicated dTM pilot bookmark

Run the [dTM regression tests](dtm_regressions.py) with the same PHP image, browser, built dashboard and Perl prerequisites as the reader checks. The PHP image must already be present locally.

```sh
python3 -B validation/classic-web-cutover/dtm_regressions.py -v
```

The checks run PHP in an offline container and use two private ticket receipts. The [browser](dtm.cjs) follows the PHP redirect destination into the local React dashboard. A simulated Java connection records the Python API's cancellation request. The old bookmark names group 42. Only the explicitly confirmed ticket for group 41 receives a cancellation, and group 42 remains queued across reload. Other checks cover malformed addresses, stale commands and the Classic machine controls rendered in isolation. Live pool administration and scheduler recovery are outside this fixture. See the [deployment instructions](../../doc/guide/distributed.md#open-a-classic-dtm-bookmark-in-the-pilot-dashboard).
