# Known failures and result annotations

[Documentation home](index.md)

The web reports maintain known-failure annotations in cached data. An annotation classifies an observed failure for reporting; it does not make the test pass, change its expected output, or establish that the underlying defect is fixed.

## Edit and import Classic annotations in React

Follow [Classic schedule registration](scheduling.md#view-classic-failures-in-react). Use `--editable-failures` in place of `--failures` for each schedule you want to edit or use as an import source. Use the same atomic export replacement procedure when Classic caches refresh.

```sh
./tools/export-classic-schedule --editable-failures /absolute/path/local.sched \
  > /absolute/path/private/local-failures.json
```

Start the dashboard with its schedule and failure registrations and add `--enable-classic-annotations`. This option enables a local editor for the editable exports. Regular failure exports keep their Classic links. To also refresh the report from registered logs and switch the old bookmarks, [move the report to React](scheduling.md#move-a-classic-report-to-react). **Back to failures** keeps the schedule and applied report filters.

From **Classic failures**, use **Edit known** in a day cell to annotate that bucket. Enter comments for individual failures or choose **Same diagnostic** to extend them to the day's matching failures. **Diagnostic pattern** takes one commented example and searches that day's diagnostics across buckets. It accepts Python regular expressions. The literal `no core dump` also matches failures without recorded diagnostics and uses that literal as their comment. Use **Preview add** to review the affected tests before applying. The editor checks the summary log and failure type before adding an annotation and provides debugging links for verified failures.

Select saved annotations to remove them. In a bucket, you can also extend removal to other annotations with the same diagnostic or comment. Use **Edit known failures** at the top of the matrix for the schedule-wide editor. Select a reference day and check individual failures to give them a shared comment, or remove selected saved records. **Preview delete** lists the actual removals.

**Import known failures** takes a second registered editable schedule. The importer matches options-file basenames and writes the imported annotations to the destination's current weekday slots. As in Classic, import replaces the destination list. The review shows removals, additions, and the number of unmatched source annotations. The editor reports ambiguous matches before writing anything. Select **Replace destination annotations** to confirm. Each replacement saves the prior destination as `classic-annotations/NAME.before-import.json`. To undo that import, stop the dashboard, back up the current `NAME.json`, and replace it with the saved copy before restarting.

The first save seeds the schedule's local annotations from the editable export. Subsequent saves use `classic-annotations/` in the dashboard state directory. React reads that local list after a save, including when the failure export is refreshed. Keep a backup of the state directory with the schedule registrations. The original Classic caches, run logs, verdicts, and replay evidence remain undisturbed. Use the Classic editor to make edits for sites that still publish their own cache; React changes are local to the configured dashboard state.

[Isolated editor and import parity check](../../validation/classic-annotations/README.md)

## Edit annotations on a Classic deployment

From the Classic failure report, choose **ukf** on a day cell to open the [bucket editor](../../www/cgi-bin/update_known_failures.cgi). Follow the report link so the schedule, view, options and cache directory match. Use the known-failures column for deletions without selecting a day. The [schedule-wide editor](../../www/cgi-bin/update_all_known_failures.cgi) accepts multiple selections and one shared comment. It lists real failures and omits the cache's internal status row.

The Python editors update the Classic site's cache. Before adding an annotation they read the affected summaries, including summaries larger than 8 MiB, and check the test name and failure type. A missing log in another bucket only matters if the action extends to that bucket. Opening the report with old logs enabled lets the [refresh link](../../www/cgi-bin/update_cache.cgi) process older results.

If the editor reports a conflict (HTTP 409), reload it and review the current failures and comments before saving again. Each new form includes a revision. A changed summary, diagnostic, or annotation can invalidate that revision. Already-open legacy CGI multipart forms can still add a new note. Reload before replacing notes, deleting them or expanding a match. The editor accepts older Latin-1 comments, preserves literal plus signs in names such as `C++.opt`, and saves Unicode comments in a format both readers understand.

**Alternate caches are read-only.** Opening the report with `cache_dir` set to a different directory displays its cached totals and annotations. The report skips automatic refresh and cleanup and hides edit, refresh and import controls. Remove the override to work on the cache configured by the schedule.

- To add individual failures, enter comments in their fields and select Add.
- To include failures with identical error messages, choose the same-message add mode. The code collects messages from commented records and applies the associated comments to matching cached failures.
- To add by diagnostic pattern, select **Python pattern**, enter a Python regular expression, and comment exactly one seed failure. Check any saved regular expressions before reusing them. More than one comment in this mode is rejected. Matching entries receive the shared comment.
- The exact pattern `no core dump` has special handling for entries with no error-message field and assigns that same comment.

Pattern and same-message expansion can cover multiple log buckets in the day's cache, rather than just one visible test. Review the resulting set before relying on the classification. Annotation updates replace previous instances for related logs and record the comment date.

### Delete annotations

The bucket editor gives each test one checkbox. **Delete for all days** removes that test's annotations for every day in the bucket, including filtered records. The same-diagnostic and same-comment modes can extend the deletion to other buckets. To delete one day's note while keeping the others, open the schedule-wide editor, select the specific log and test, and choose **Delete**.

Matching in [classic data](../../lib/classic_data.py) compares recorded error messages when a message is present; otherwise it compares the error type. This allows some normalization of diagnostic text, so matching is not simply raw string equality in every reporting path.

### Import annotations between Classic schedules

Use **Import known failures** on the Classic failure report or run [import_known_failures.py](../../bin/www/import_known_failures.py) on the configured web server.

```sh
bin/www/import_known_failures.py -from /site/release.sched -to /site/current.sched
```

**Import replaces the destination list.** Check the options-file basenames first. Matches land in the destination's current weekday logs. The command reports unmatched entries. It rejects malformed source records, ambiguous mappings, empty matches and source and destination paths that identify the same file. This includes case aliases on a case-insensitive Mac.

Each successful import saves the previous destination as `errors.known_failures.cache.bak1` and keeps seven generations. Ordinary edits leave those backups in place. The importer stages both files before rotating backups and reverses the rotation if publication fails. If the importer reports success with a cleanup warning, inspect the indicated retired backup instead of retrying the import. To undo an import, pause writers, save the current cache, restore the desired backup with its group access intact, and reopen the report.

### Deploy the Python handlers

Deploy the report, its three CGI handlers and the importer together with the checkout's `lib`, `cti`, `conf` and `tools` directories. Keep the CGI URLs and site access controls. The CGI service needs Python 3.9 or later, read access to the schedules and logs, and shared write access to the cache directory. Set `CTI_LEGACY_ARTIFACT_ROOTS` to trusted absolute schedule and artifact directories separated by colons. When unset, these handlers accept schedules under `CTI_HOME`. The separate file viewers still require explicit roots. Configure `WEB_SERVER` for imports.

The handlers read declarative Classic schedules and literal cache data. They reject executable legacy expressions. Sites with dynamic schedules should qualify a declarative copy before switching. The surrounding Classic report still uses the Python compatibility reader. See the [isolated parity and replay checks](../../validation/classic-failure-tools/README.md).

## Match a future native failure

New verified native failures show a versioned signature in Results. Compare
the signature digests for failures of the same test and worker image. The
signature includes the failing phase and process result, normalizes workspace
paths and addresses in diagnostics, and includes the retained diff where
available. Raw diagnostics and the test verdict remain individually
inspectable.

A reviewer can create or withdraw rules for up to 40 retained attempts at a
time. Review the scope and revisions printed by **preview**, then pass the
review digest to **apply**. Each rule selects the test ID, pinned image and
signature digest. A mark matches runs started after approval, and a withdrawal
removes that active match. The dashboard displays the rule separately from
exact-attempt notes and the recorded verdict.

```sh
python3 -m cti.failure_analysis --state-dir STATE preview mark ATTEMPT_A ATTEMPT_B
python3 -m cti.failure_analysis --state-dir STATE apply mark ATTEMPT_A ATTEMPT_B \
  --review PREVIEW_DIGEST --reviewer REVIEWER --reason REASON
```

Use **withdraw** in both commands to withdraw rules. A changed revision blocks
the whole batch. Each applied revision records the reviewer, reason and
source attempts.
