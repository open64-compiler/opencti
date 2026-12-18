# Classic web cutover

The [PR #109 merge](https://github.com/open64-compiler/opencti/tree/b97e255c5dc6db646eadbf06b37ecb17e2ff37d1) had 21 deployed CGI endpoints, 14 Python and seven Perl. Two have now retired with both shell helpers that produced grouped reports. **19 endpoints remain in the source checkout**, 13 Python and six Perl. The native package uses React views and Python APIs and ships zero CGI endpoints. The release builder also excludes the Python CGI adapter formerly packaged with the file reader.

The [caller inventory](classic-web-inventory.tsv) compares both trees. It counts web handlers under the main and dTM deployments. It excludes historical captures and tests. A source reference can be a link, configuration entry or browser adapter. It cannot establish whether a site uses a bookmark, a custom menu or an external script. [Reproduce the scan and checks](../../validation/classic-web-cutover/README.md)

New dashboard work belongs in React and the Python API. Make a CGI exception only for a confirmed active deployment with a named consumer and a compatibility requirement. A Python implementation behind the same URL still requires a CGI deployment.

## Retired together

| Prior URL | Native replacement | Evidence and limits |
| --- | --- | --- |
| `bucketize.cgi` | [Classic failures → Group known failures](../guide/scheduling.md#view-classic-failures-in-react), `GET /v1/classic-failures/{schedule}/groups?ascii=1` | Neither the URL nor its two AWK helpers have a remaining shipped caller. The [browser check](../../validation/classic-native-actions/result.json) compares overall and per-options counts with both archived helpers. The download uses the current schedule, bucket and code filters, without the old 1,000-row display cap or temporary files. |
| `get-triage-log-file.cgi` | [Classic schedules → Triage log](../guide/scheduling.md#register-triage-logs-in-react), `GET /v1/classic-files/{schedule}/{id}` and `/download` | No shipped caller. The operator registers each file. [Original log contents](../../validation/artifact-cgi/result.json) and [React navigation, download and denied reads](../../validation/classic-native-navigation/result.json) were checked on disposable logs. A request cannot supply a file path. |

## Remaining endpoints in migration order

Each row lists the functionality to verify before removing the caller and its endpoint. Native coverage varies with the campaign's registration, evidence and authority to write to a repository or scheduler.

| Priority and endpoint | Existing native route | Remaining dependency and acceptance check |
| --- | --- | --- |
| P1 `get-build-log.cgi` | Registered artifact viewer and case downloads | `docVarTestPostRunHook.pl` writes two URLs. Register harness output and report together, switch the generator, and reopen both after relocation. |
| P1 `get-file.cgi` | `/classic-file` for registered logs and TM output | Classic pages and dTM PHP link to arbitrary approved files. Verify event links, timed refresh and filter behavior for each source before cutting those links. The native text filter is literal. |
| P1 `get-options-file.cgi` | `/classic-file` with literal includes, structured cache downloads | Classic log, schedule, annotation and dTM links use site paths and views. Stage those files locally and compare nested includes, limits and cache snapshots. |
| P1 `get-log-file.cgi` | React summary log, TM output, options, case links | Change the URL emitted by `recordTestResult.pm` and the dTM and Classic navigation. Check pass lists, inline diagnostics, action links, stale slots and saved reports. |
| P1 `chk_test_errors.cgi` | [Captured details](../guide/scheduling.md#view-saved-classic-failure-details-in-react), `/v1/classic-details` | Capture cases before workspace removal, check side files, symlinks, cores, baseline identity and debugger access. Uncaptured cases still use a configured site URL. |
| P1 `cti-session-identity.cgi` | Registered Terminal bindings and the session CLI | Remove the `www/js/cti-sessions.js` dependency only after a verified private session opens from React with the original summary digest. Reject reused slots. |
| P1 `describe-test-results.cgi` | `/registries#results`, `/v1/registries/results` | The native failure page now opens the local registry without a site URL. Check custom site labels and properties before removing Classic failure-page links. |
| P1 `describe-cti-options.cgi` | `/registries#options`, `/v1/registries/options` | Classic Add tests links to the deployed registry. Compare custom definitions and saved and unsaved option lists as part of its cutover. |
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

1. The dashboard owner should check server access logs, bookmarks, custom schedule menus, published reports and site launchers against the inventory. Old links to the two retired pages do not redirect. Deploy a clean tree so overwritten directories cannot leave handlers installed.
2. Register the corresponding exports and triage logs. Compare the selected groups and log bytes. For changes to execution, also compare commands, verdicts and baseline digests, and reopen a failure in an independent workspace. Assign campaign and repository owners before switching writers.
3. If a site still needs an old URL, keep its access-controlled deployment at the PR #109 merge while updating links. For rollback, switch the web root back to that version with its matching configuration. Leave captures, result stores, masters and private sessions in place.
4. Once the retained callers have moved, remove optional fallback links, deployment templates and web assets together. Keep historical verification inputs pinned to Git revisions. The [native release check](../../validation/perl-free/README.md) verifies that Classic endpoints stay unavailable throughout.
