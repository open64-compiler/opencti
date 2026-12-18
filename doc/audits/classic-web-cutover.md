# Classic web cutover

The [PR #109 merge](https://github.com/open64-compiler/opencti/tree/b97e255c5dc6db646eadbf06b37ecb17e2ff37d1) had 21 deployed CGI endpoints, 14 Python and seven Perl. Six have retired along with the two grouped-report shell helpers and the public session adapter. **15 endpoints remain in the source checkout**, nine Python and six Perl. The native package uses React views and Python APIs and ships zero CGI endpoints. The release builder also excludes the Python CGI adapter formerly packaged with the file reader.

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

## P1 coverage and retained consumers

The [native browser check](../../validation/classic-native-navigation/result.json) exercises all eight P1 readers. The [caller test](../../validation/classic-web-cutover/callers.json) follows the remaining Classic pages into React and checks the dTM PHP link functions with a staged log. [Deploy the private index](../guide/scheduling.md#connect-classic-pages-to-registered-react-views) to select the native view when the exact item is registered. Refresh the index with the failure export. Site-specific files and sessions stay outside Git.

Four P1 routes still have a live compatibility role. Removing them now would break the following confirmed paths. A site can disable them individually once its registrations and action flows cover those paths.

| Remaining reader | Migrated callers | Why it remains available |
| --- | --- | --- |
| `get-file.cgi` | Schedule, failure, summary and case pages use registered schedule data, TM output, staged logs and individually registered files. The dTM page preserves filter and tail options. | The live case page can open work files which were never staged. Unconfigured build reports and dTM logs also use this reader. Register build pairs and stage the remaining files before disabling it. |
| `get-options-file.cgi` | Schedule, failure, annotation, log, case, action and dTM pages link to registered options and structured caches. | Live options outside the exported schedule and view-specific inputs still require the site viewer. Check every view and include against staged copies. |
| `get-log-file.cgi` | The recorder, Classic rerun submission, schedule, failure, case and dTM pages can open the React summary. It preserves rerun companions and offers links to Classic action forms for registered Classic schedules when a legacy URL is configured. | Unregistered summaries, inline Classic detail controls and new reruns awaiting refresh still use the live page. Confirm log publication and access to both writer forms. |
| `chk_test_errors.cgi` | Failure lists, annotations, summary links and action forms open verified captured cases. Live links reject stale summaries. Immutable bookmarks continue to work. | Uncaptured failures, live repositories and single-case remaster submissions remain with the Classic case page. Qualify capture and the site's baseline writer before disabling it. |

## Remaining workflows in migration order

| Priority and endpoint | Existing native route | Remaining dependency and acceptance check |
| --- | --- | --- |
| P2 `show-schedule.cgi` | [React schedules](../guide/scheduling.md#view-classic-schedules-in-the-react-dashboard), `/v1/classic-schedules` | Convert executable schedules to declarative definitions, replace site menu links and compare dates, counts, versions, actions and permissions. |
| P2 `show-failures.cgi` | [React failures](../guide/scheduling.md#view-classic-failures-in-react), `/v1/classic-failures` | Switch schedule navigation and post-edit returns together. Verify filters, diagnosis, text exports, import and Terminal handoff on the same schedule. |
| P2 `update_cache.cgi` | [Python snapshot refresh](../guide/scheduling.md#refresh-a-classic-failure-snapshot-with-python) | Replace the failure-page refresh action with a registered refresh job or site timer. Compare normal and forced refresh, publication and recovery without overwriting the prior snapshot. |
| P2 `update_known_failures.cgi` | [React editor](../guide/known-failures.md#edit-and-import-classic-annotations-in-react), `/v1/classic-annotations` | Migrate per-case writes from the shared cache to one authoritative store. Verify dates, matching diagnostics, patterns, conflicts and deletion. |
| P2 `update_all_known_failures.cgi` | React bulk editor and import preview/apply | Reconcile grouped edits and cross-schedule imports, then remove the Classic footer links. Preserve cache backups and reject stale previews. |
| P3 `start_tests.cgi` | Registered plan review through `/v1/classic-launch` and Submit tests | Replace the schedule link and configurator reference. Verify site roles, launch identity, notifications, submission, cancellation and collection. |
| P3 `rerun_test.cgi` | [Linked native rerun](../guide/scheduling.md#review-a-linked-native-rerun-from-a-saved-classic-failure) | Register eligible plans for Classic options, including compile-only. Compare selection and flags, preserve prior attempts, and replace the Classic TM and pool handoff. |
| P3 `remaster-test.cgi` | [Git baseline promotion](../guide/scheduling.md#promote-a-saved-output-baseline-in-react) | Move site-owned masters with approval. Verify output and diagnostic suffixes, alternate paths, multi-case review, history and rollback. Keep captured baselines immutable. |
| P3 `addtest.cgi` | [Git enrollment](../guide/adding-tests.md#review-git-enrollment-in-the-dashboard) | No direct shipped link was found. The form still supports non-Git site check-in. Confirm repository ownership and qualify source, master, configuration and discovery in both test lists. |
| P3 `dtmcmd.cgi` | Python dTM provider and `/v1/dtm-pilot/jobs` | `dtm/www/cgi-bin/dTMState.php` controls Classic jobs and pools. Verify scoped operator permissions, locks, machine state and cancellation. Retire the PHP page and commands together. |
| P3 `webserver_run.cgi` | Named, registered provider operations only | Inventory the operations used by `bin/www/webserver_run.pl`. Migrate approved operations individually, reject arbitrary commands and retire both ends of the gateway. |

## Deployment and rollback

1. The dashboard owner should check server access logs, bookmarks, custom schedule menus, published reports and site launchers against the inventory. Old links to the six retired pages do not redirect. Deploy a clean tree so overwritten directories cannot leave handlers installed.
2. Register the corresponding exports, build pairs, site files and triage logs. Compare the selected groups and log bytes. For changes to execution, also compare commands, verdicts and baseline digests, and reopen a failure in an independent workspace. Assign campaign and repository owners before switching writers.
3. If a site still needs an old URL, keep its access-controlled deployment at the last version serving that URL while updating links. Use the PR #110 merge for the most recent three retirements and PR #109 for the previous three. For rollback, switch the web root back to that version with its matching configuration. Leave captures, result stores, masters and private sessions in place.
4. Once the retained callers have moved, remove optional fallback links, deployment templates and web assets together. Keep historical verification inputs pinned to Git revisions. The [native release check](../../validation/perl-free/README.md) verifies that Classic endpoints stay unavailable throughout.
