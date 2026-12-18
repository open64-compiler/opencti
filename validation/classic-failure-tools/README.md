# P2 Classic failure commands

The [Perl audit](../../doc/audits/remaining-perl-audit.md) classified these four
commands as Classic web administration. The reference is the merge of PR #106,
`7424474981811d29487e07bad733bcf2b81850fe`. The historical inventory stays
pinned to its audit revision. This batch reduces the production Perl count
from 111 to 107. Fifteen of the original 19 Classic web administration paths remain.

| Confirmed caller in `www/cgi-bin/show-failures.cgi` | Python entry point | What the checks cover |
| --- | --- | --- |
| Day footer | [update_cache.cgi](../../www/cgi-bin/update_cache.cgi) | Normal and forced refresh of the copied daily cache |
| Day cell and known column | [update_known_failures.cgi](../../www/cgi-bin/update_known_failures.cgi) | Filtered detail links, dates, comments, matching diagnostics and patterns, deletions |
| Known-failures footer | [update_all_known_failures.cgi](../../www/cgi-bin/update_all_known_failures.cgi) | Multi-selection, shared comments and removal by log and test |
| Import POST | [import_known_failures.py](../../bin/www/import_known_failures.py) | Replaces `bin/www/import_known_failures.pl`, maps options basenames to today's logs and saves seven backups |

The [React fallback links](../../cti/classic_failures.py) keep the same CGI URLs.
Both editors use the [shared annotation rules](../../cti/classic_annotations.py).
Classic edits write site caches under a lock. React's opt-in editor continues to
write to the local dashboard state directory. Site operators should follow the
[deployment and import guide](../../doc/guide/known-failures.md#deploy-the-python-handlers).
For rollback, pause edits, restore the four entry points and report from the
reference release, and restore a cache backup only if the data needs reverting.

## Run the checks

Use a checkout with the referenced Git history, Python 3.9 or later, Classic
Perl CGI modules and the local [Phase 0 image](../phase0/legacy/README.md)
`opencti:phase0-legacy-ft01-ft03`. Run from the repository root.

```sh
python3 -B validation/classic-failure-tools/check.py
python3 -B validation/dashboard-metadata/check.py
```

The [check](check.py) runs the archived entry points and the new entry points
against reset copies of the same Phase 0 fixtures. A frozen clock controls
dates. The original Perl cache reader checks the records after each of ten
operations. The test follows a report link containing literal plus signs,
spaces and an ampersand, submits a multipart form, and checks repeated
selections. It also tests a failed import, missing and stale selections,
cache links, backup rotation and the actual report-to-importer invocation.

From the per-test links, the check selects the captured Friday alpha cases.
It extracts the original work and input archives in disposable filesystems
inside a network-disabled container running as an unprivileged user.
The saved recipes use their historical limiter and comparator. They reproduce
a compiler diagnostic, a nonzero program exit and a comparison failure.
The check verifies hashes of the schedules, source annotations, logs and
archives after replay. See [compact results](result.json).

The [React browser check](../classic-annotations/README.md) and
[two-account cache check](../shared-perl-utilities/README.md) exercise adjacent
consumers. This batch covers the declarative schedule and cache subset.
Pattern matching uses Python regular expressions. The internal `STATUS`
record is excluded from bulk selection. Dynamic site schedules, production
access controls and live B02 verification remain outside these fixtures.

## Review regressions

The first command runs these regressions before the parity and Docker checks.
To run just the regressions with individual test names, use
`PYTHONPATH=. python3 -B -m unittest discover -s validation/classic-failure-tools -v`.

| Fixture | What would fail the check |
| --- | --- |
| [Import publication](test_import_safety.py) | Treating two names for one file as independent caches, losing a backup on seven failed retries, rotating through an obstructed slot, losing rollback history after a rename failure, or reporting a committed import as failed on cleanup |
| [Editor and import validation](test_editor_safety.py) | Duplicate cross-day controls, removing the wrong log, accepting stale edits, replacing a cache from malformed input, or losing a literal plus sign or a non-ASCII comment |
| [Summary verification](test_annotation_logs.py) | Reading unrelated summaries, imposing the web preview limit on Classic edits, skipping checks for expanded matches, or accepting a changed or linked summary |
| [Alternate cache reports](test_cache_override.py) | Editing, refreshing or pruning a snapshot through the report, changing live files when viewing a snapshot, or disabling actions on the configured cache |

The case-alias CLI test runs on a case-insensitive filesystem. A directory
alias test runs on either filesystem. The failure injections cover ordinary
I/O exceptions during staging and publication. They do not simulate a power
loss or a second filesystem failure during rollback.
