# Known failures and result annotations

[Documentation home](index.md)

The web reports maintain known-failure annotations in cached data. An annotation classifies an observed failure for reporting; it does not make the test pass, change its expected output, or establish that the underlying defect is fixed.

## Edit and import Classic annotations in React

Follow [Classic schedule registration](scheduling.md#view-classic-failures-in-react). Use `--editable-failures` in place of `--failures` for each schedule you want to edit or use as an import source. Use the same atomic export replacement procedure when Classic caches refresh.

```sh
./tools/export-classic-schedule --editable-failures /absolute/path/local.sched \
  > /absolute/path/private/local-failures.json
```

Start the dashboard with its schedule and failure registrations and add `--enable-classic-annotations`. This option enables a local editor for the editable exports. Regular failure exports keep their Classic links.

From **Classic failures**, use **Edit known** in a day cell to annotate that bucket. Enter comments for individual failures or choose **Same diagnostic** to extend them to the day's matching failures. **Diagnostic pattern** takes one commented example and searches that day's diagnostics across buckets. It accepts Python regular expressions. The literal `no core dump` also matches failures without recorded diagnostics and uses that literal as their comment. Use **Preview add** to review the affected tests before applying. The editor checks the summary log and failure type before adding an annotation and provides debugging links for verified failures.

Select saved annotations to remove them. In a bucket, you can also extend removal to other annotations with the same diagnostic or comment. Use **Edit known failures** at the top of the matrix for the schedule-wide editor. Select a reference day and check individual failures to give them a shared comment, or remove selected saved records. **Preview delete** lists the actual removals.

**Import known failures** takes a second registered editable schedule. The importer matches options-file basenames and writes the imported annotations to the destination's current weekday slots. As in Classic, import replaces the destination list. The review shows removals, additions, and the number of unmatched source annotations. The editor reports ambiguous matches before writing anything. Select **Replace destination annotations** to confirm. Each replacement saves the prior destination as `classic-annotations/NAME.before-import.json`. To undo that import, stop the dashboard, back up the current `NAME.json`, and replace it with the saved copy before restarting.

The first save seeds the schedule's local annotations from the editable export. Subsequent saves use `classic-annotations/` in the dashboard state directory. React reads that local list after a save, including when the failure export is refreshed. Keep a backup of the state directory with the schedule registrations. The original Classic caches, run logs, verdicts, and replay evidence remain undisturbed. Use the Classic editor to make edits for sites that still publish their own cache; React changes are local to the configured dashboard state.

[Isolated editor and import parity check](../../validation/classic-annotations/README.md)

## Edit annotations on a Classic deployment

Open the known-failure editor from the failure report for the intended schedule/options set. The [editor CGI](../../www/cgi-bin/update_known_failures.cgi) requires the schedule, option identifier, and cache directory; use report-generated links so the context is correct.

- To add individual failures, enter comments in their fields and select Add.
- To include failures with identical error messages, choose the same-message add mode. The code collects messages from commented records and applies the associated comments to matching cached failures.
- To add by Perl regular expression, choose the pattern mode, enter a pattern, and comment exactly one seed failure. More than one comment in this mode is rejected. Matching entries receive the shared comment.
- The exact pattern `no core dump` has special handling for entries with no error-message field and assigns that same comment.

Pattern and same-message expansion can cover multiple log buckets in the day's cache, rather than just one visible test. Review the resulting set before relying on the classification. Annotation updates replace previous instances for related logs and record the comment date.

### Delete annotations

Select records and choose Delete. The editor supports deleting only the selected records, expanding by identical error message, or expanding by identical comment. These operations write the known-failure cache.

Matching in [CTI_lib.pm](../../lib/CTI_lib.pm) compares recorded error messages through `cmp_err_msg` when a message is present; otherwise it compares the error type. This allows some normalization of diagnostic text, so matching is not simply raw string equality in every reporting path.

[import_known_failures.pl](../../bin/www/import_known_failures.pl) copies classifications between schedules using `-from` and `-to`. Review its behavior and target cache before running it. Keep a backup when changing production classifications.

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
