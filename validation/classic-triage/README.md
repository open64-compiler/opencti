# Classic summary, case details and operator actions

The [P2 inventory](../../doc/audits/remaining-perl-audit.md) counts these four
web commands at the original audit revision. The parity oracle is the merged
PR #108 revision `7a627a297be3a466c10abd6fd39291958c3af55c`.

| Confirmed caller | Python entry at the existing URL | Preserved behavior |
| --- | --- | --- |
| [Failure report](../../www/cgi-bin/show-failures.cgi) and [log generator](../../Scripts/drivers/lib/recordTestResult.pm) | [get-log-file.cgi](../../www/cgi-bin/get-log-file.cgi) | Summary and case links, per-section lookup limits, change notes, diagnostics, options, TM output and inline previews |
| Failure report, summary, [annotation editor](../../lib/classic_failure_cgi.py) and [React fallback](../../cti/classic_details.py) | [chk_test_errors.cgi](../../www/cgi-bin/chk_test_errors.cgi) | Working and source files, host, linked masters, PID cores, Terminal adapter and single-case remaster actions |
| [Log navigation](../../lib/classic_log_page.py) | [rerun_test.cgi](../../www/cgi-bin/rerun_test.cgi) | Pass and failure groups, checkboxes, saved flags, two options files, pool selection, preview and launch |
| Log navigation and manual log entry | [remaster-test.cgi](../../www/cgi-bin/remaster-test.cgi) | Manual lookup, group selection, initiator, comment, preview and multi-case handoff |

## Repeat in an isolated checkout

Use a full Git history, Python 3.9+, Perl with CGI.pm and CGI::Pretty for the
historical comparison, Node.js, Chrome or Chromium and the cached local `opencti:phase0-legacy-ft01-ft03`
image used by the [previous batch](../classic-failure-tools/README.md).
Run from the checkout root. Set `CTI_CHROME_PATH` to the browser executable
if you use a different location from the default macOS Chrome or Playwright Chromium.

```sh
npm --prefix web ci --ignore-scripts
python3 -B -m unittest discover -s validation/classic-triage -v
python3 -B validation/classic-triage/check.py > /tmp/opencti-triage.json
diff -u validation/classic-triage/result.json /tmp/opencti-triage.json
```

The [check](https://github.com/open64-compiler/opencti/blob/e08e0d748afa4cdd493e7a063fd1e333e861418c/validation/classic-triage/check.py) exercises the real report and editor links, compares the
Perl and Python selection fields, checkbox state, submit controls and preview
semantics, and follows the links to copied case evidence. The old preview writes
an options file in a separate throwaway directory. The new preview writes none.
The intentional selection change is checked separately. With `ALL=1`, the Perl
forms also selected passes. Python selects failures only. The [browser
check](browser.cjs) clicks both rendered forms offline and checks the submitted
field names for seven sections. It distinguishes groups sharing `CF`, `PE` or
`UNK` and preserves an explicitly selected pass when clearing all failures.

The [result](result.json) includes three fresh saved-recipe verdicts and two
independent reruns. The Docker runs use a read-only filesystem, unprivileged
identity, private tmpfs and no network. The [rerun worker](https://github.com/open64-compiler/opencti/blob/e08e0d748afa4cdd493e7a063fd1e333e861418c/validation/classic-triage/worker.py) substitutes
a local transport for SSH, runs the image's actual Classic TM for D.c only,
checks the fresh output diff and reopens the new case page. The second rerun
retains `LINK_TESTS=false` and `RUN_TESTS=false` while discarding an obsolete
selection. It reopens the object-only result and checks that no link, runtime
or output comparison artifacts were created. The test compares
the original summary and input and case bytes before and after replay.

The [action tests](https://github.com/open64-compiler/opencti/blob/e08e0d748afa4cdd493e7a063fd1e333e861418c/validation/classic-triage/test_actions.py) record SSH arguments for batch, single
and alternate remaster. They submit the controls rendered for custom output
and diagnostic suffixes with separate master directories, check a missing
master and reject ambiguous or unavailable actions. They check dTM host selection, stale revisions,
changed work paths, reused filenames and failure responses. The rerun test
follows the live log link from the submission response before refresh, checks
that the native API rejects the unregistered file and reads the same output
through the dashboard link after refreshing the export. No live dTM, SSH,
mail, ClearCase, repository writes or B02 hardware are required. Site-specific
SCM behavior, external mail delivery and live handoffs remain deployment checks.

## Cutover and rollback

Follow [Classic failure triage and operator actions](../../doc/guide/installation.md#classic-failure-triage-and-operator-actions).
Existing report and React URLs stay valid. Stage any required views locally.
The new pages escape evidence as text, honor `lookup=0`, bound previews and
require approved artifact roots. The new forms include a summary digest.
Reload pre-cutover forms to get the current digest and failure-code fields.
The separately administered Classic worker and SCM helpers remain in Perl.

For rollback, disable actions, reconcile any in-flight jobs or repository changes
and redeploy the four CGI entry points and matching libraries from the reference
revision under the previous site access controls. Keep existing captures, logs,
rerun files and repository history intact.
