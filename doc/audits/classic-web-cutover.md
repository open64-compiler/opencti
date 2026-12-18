# Classic web cutover

The [PR #109 merge](https://github.com/open64-compiler/opencti/tree/b97e255c5dc6db646eadbf06b37ecb17e2ff37d1) had 21 deployed CGI endpoints, 14 Python and seven Perl. Seven have retired along with the two grouped-report shell helpers, the public session adapter and the general web command client. **14 endpoints remain in the source checkout**, nine Python and five Perl. The native package uses React views and Python APIs and ships zero CGI endpoints. The release builder also excludes the Python CGI adapter formerly packaged with the file reader.

The [caller inventory](classic-web-inventory.tsv) compares both trees. It counts web handlers under the main and dTM deployments. It excludes historical captures and tests. A source reference can be a link, configuration entry or browser adapter. It cannot establish whether a site uses a bookmark, a custom menu or an external script. [Reproduce the scan and checks](../../validation/classic-web-cutover/README.md)

New dashboard work belongs in React and the Python API. Make a CGI exception only for a confirmed active deployment with a named consumer and a compatibility requirement. A Python implementation behind the same URL still requires a CGI deployment.

## Retired together

| Prior URL | Native replacement | Evidence and limits |
| --- | --- | --- |
| `bucketize.cgi` | [Classic failures → Group known failures](../guide/scheduling.md#view-classic-failures-in-react), `GET /v1/classic-failures/{schedule}/groups?ascii=1` | Neither the URL nor its two AWK helpers have a remaining shipped caller. The [browser check](../../validation/classic-native-actions/result.json) compares overall and per-options counts with both archived helpers. The download uses the current schedule, bucket and code filters, without the old 1,000-row display cap or temporary files. |
| `get-triage-log-file.cgi` | [Classic schedules → Triage log](../guide/scheduling.md#register-triage-logs-in-react), `GET /v1/classic-files/{schedule}/{id}` and `/download` | No shipped caller. The operator registers each file. [Original log contents](../../validation/artifact-cgi/result.json) and [React navigation, download and denied reads](../../validation/classic-native-navigation/result.json) were checked on disposable logs. A request cannot supply a file path. |
| `get-build-log.cgi` | [Registered build pairs](../guide/scheduling.md#register-build-output-and-site-files) | The only shipped producer was `docVarTestPostRunHook.pl`. It now generates stable schedule and unit links or uses the general Classic file viewer for an unconfigured site. Both links were followed after relocating the build files. The [historical reader comparison](../../validation/artifact-cgi/result.json) checks the original bytes. |
| `cti-session-identity.cgi` | [Private Terminal bindings](../guide/debugging-sessions.md#enable-the-existing-cti-dashboard) | React and the remaining Classic forms use a private catalog. The browser receives a verified registration URL. The public JavaScript adapter and identity endpoint are gone. |
| `describe-test-results.cgi` | `/registries#results` and `GET /v1/registries/results` | Both failure views use the native definitions. Historical labels and properties match the [registry comparison](../../validation/registry-cgi/result.json). |
| `describe-cti-options.cgi` | `/registries#options` and `GET /v1/registries/options` | Both Classic Add tests help links now use the searchable site registry, including saved and unsaved groups. |
| `webserver_run.cgi` | Approved, named actions only | The sole shipped client was `bin/www/webserver_run.pl`. Neither had another shipped caller. Both are retired. The [installed package check](../../validation/classic-web-cutover/result.json) rejects GET and POST. There is no general dashboard command executor. |

## P1 coverage and retained consumers

The [native browser check](../../validation/classic-native-navigation/result.json) exercises all eight P1 readers. The [caller test](../../validation/classic-web-cutover/callers.json) follows the remaining Classic pages into React and checks the dTM PHP link functions with a staged log. [Deploy the private index](../guide/scheduling.md#connect-classic-pages-to-registered-react-views) to select the native view when the exact item is registered. Refresh the index with the failure export. Site-specific files and sessions stay outside Git.

Four P1 routes still have a live compatibility role. Removing them now would break the following confirmed paths. A site can disable them individually once its registrations and action flows cover those paths.

| Remaining reader | Migrated callers | Why it remains available |
| --- | --- | --- |
| `get-file.cgi` | Schedule, failure, summary and case pages use registered schedule data, TM output, staged logs and individually registered files. The dTM page preserves filter and tail options. | The live case page can open work files which were never staged. Unconfigured build reports and dTM logs also use this reader. Register build pairs and stage the remaining files before disabling it. |
| `get-options-file.cgi` | Schedule, failure, annotation, log, case, action and dTM pages link to registered options and structured caches. | Live options outside the exported schedule and view-specific inputs still require the site viewer. Check every view and include against staged copies. |
| `get-log-file.cgi` | The recorder, Classic rerun submission, schedule, failure, case and dTM pages can open the React summary. It preserves rerun companions and offers links to Classic action forms for registered Classic schedules when a legacy URL is configured. | Unregistered summaries, inline Classic detail controls and new reruns awaiting refresh still use the live page. Confirm log publication and access to both writer forms. |
| `chk_test_errors.cgi` | Failure lists, annotations, summary links and action forms open verified captured cases. Live links reject stale summaries. Immutable bookmarks continue to work. | Uncaptured failures, live repositories and single-case remaster submissions remain with the Classic case page. Qualify capture and the site's baseline writer before disabling it. |

## P2 campaign cutover

The five P2 workflows can run together without CGI on a registered dashboard. [Switch a single campaign](../guide/scheduling.md#move-a-classic-report-to-react) after qualifying its data and choosing one annotation store. The [isolated check](../../validation/classic-web-cutover/workflows.json) followed actual bookmarks and removed all five handlers from the copied deployment before exercising the native views. The [installed package](../../validation/classic-web-cutover/result.json) rejects all five URLs.

The repository retains each handler for the fallback consumers below. A private navigation index routes registered readers to React. Adding `--cutover-state` selects the native report and editors for an exact schedule. Old write forms cannot replay a pending change against the migrated report. No CGI conversion is needed for new installations.

| Endpoint | Confirmed caller and native destination | Consumer to check before retiring the deployed file |
| --- | --- | --- |
| `show-schedule.cgi` | The failure page opens `/classic-schedule` with the schedule and older-log selection. The matrix uses `/v1/classic-schedules`. | Failure pages for schedules with no registered export, executable schedules and site menus. |
| `show-failures.cgi` | The schedule matrix, editor returns and import bookmarks use `/classic-failures`, `/v1/classic-failures` and the React import review. | Schedules without a matching failure export, shared-cache import forms and read-only alternate cache reports. |
| `update_cache.cgi` | The failure matrix offers an authenticated weekday refresh through `POST /v1/classic-failures/{name}/refresh`. A link alone cannot refresh. | Sites that publish a shared Classic cache for other readers. The private JSON refresh never publishes to that cache. |
| `update_known_failures.cgi` | Cell and known-column links open `/classic-known-failures` for the registered bucket and optional day. Preview and apply use `/v1/classic-annotations`. | Classic editors writing the shared cache, including view-specific and diagnostic matches. |
| `update_all_known_failures.cgi` | The report's schedule-wide edit action opens the same editor without a bucket. Import review uses a registered source. | Sites whose bulk edits and imports still have to be visible to external cache consumers. |

The [annotation comparison](../../validation/classic-annotations/result.json) checks ten write operations against Classic. The [browser check](../../validation/classic-web-cutover/workflows.json) also verifies filter and Terminal identity, weekday scope, normal and forced dates, stale requests, restart and recovery after failed publication. Retire the five files together from a site once its old callers are gone. Keep its cache backup and private state separate for rollback.

## P3 actions and retained consumers

The dashboard now offers five workflows with different site prerequisites. [Reproduce the action checks](../../validation/classic-web-cutover/README.md#site-actions-and-registration). The unregistered site actions still need a Classic deployment.

| Endpoint | Confirmed caller and dashboard destination | What a site must check before removal |
| --- | --- | --- |
| `start_tests.cgi` | The schedule link can open [Start tests](../guide/scheduling.md#start-tests-from-a-schedule). A registered native campaign can also open Submit tests. | Qualify site SSH accounts, trusted schedule revisions, expanded TM commands, notifications and live status. Compare the standalone form with Submit tests before retiring the Classic choice. |
| `rerun_test.cgi` | Eligible single-case summary links open [native rerun review](../guide/scheduling.md#review-a-linked-native-rerun-from-a-saved-classic-failure) with the exact captured attempt. | Compare settings, flags, pool selection, multi-case submissions and collection for site TM reruns. An unbound case still needs the site form. |
| `remaster-test.cgi` | Approved summary links offer [Git baseline review](../guide/scheduling.md#promote-a-saved-output-baseline-in-react). The source attempt stays unchanged. | Check site-owned master locations, suffixes, bulk forms, publication rights and rollback. |
| `addtest.cgi` | The Classic form can link to [React Add tests](../guide/adding-tests.md#classic-and-react-add-tests). On a dashboard configured only with a Classic URL the site form remains reachable. | Check non-Git check-in, inherited environment display, site options, author notifications and shared catalog registration. |
| `dtmcmd.cgi` | A dedicated pilot deployment can route `dTMState.php` bookmarks to [registered pilot jobs](../guide/distributed.md#open-a-classic-dtm-bookmark-in-the-pilot-dashboard). | Retain Classic machine and pool administration, locks, global queue actions and permissions. This pilot covers only registered tickets. |

## Deployment and rollback

1. The dashboard owner should check server access logs, bookmarks, custom schedule menus, published reports and site launchers against the inventory. Old links to the seven retired pages do not redirect. Deploy a clean tree so overwritten directories cannot leave handlers installed.
2. Register the corresponding exports, build pairs, site files and triage logs. Compare the selected groups and log bytes. For changes to execution, also compare commands, verdicts and baseline digests, and reopen a failure in an independent workspace. Assign campaign and repository owners before switching writers.
3. If a site still needs an old URL, keep its access-controlled deployment at the last version serving that URL while updating links. PR #112 is the last tree containing the web command gateway. Check site scripts and replace any remaining gateway use with named operations before upgrading. Avoid restoring general command access. PR #110 contains the last three P1 retirements' original files and PR #109 contains the first three. For rollback, switch the web root back to that version with its matching configuration. Leave captures, result stores, masters and private sessions in place.
4. Once the retained callers have moved, remove optional fallback links, deployment templates and web assets together. Keep historical verification inputs pinned to Git revisions. The [native release check](../../validation/perl-free/README.md) verifies that Classic endpoints stay unavailable throughout.
