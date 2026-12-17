# Python operator tools parity

From the checkout, run the Classic and database fixtures with a Python 3 interpreter and Perl on \`PATH\`.

\`\`\`sh
python3 -B validation/python-operator-tools/check.py
python3 -B -m unittest validation.phase6.test_retention
\`\`\`

The tests use disposable schedules, logs, caches, a loopback loadd socket and a scripted SPEC fake build. They compare \`tm-schedule\` validation, filters, preview commands and an actual child launch with a substitute test manager. They also compare Classic timing reports, regression reports and refresh, load thresholds, SPEC normal and profiling options and the distributed worker PID and return markers. The Java protocol fixtures check pool, lock and release requests, including a scheduler handover with one submitted lock request. Scratch cleanup tests cover regular and symlinked keep lists and verify that a broken keep-list link preserves aging entries. The database check applies scoped retention to an exported copy, including a stale preview, a keep file, a shared artifact, and queued and pruned tickets.

The existing [native TM check](../native-tm/README.md) verifies \`TM.py\` against \`TM.pl\` on Linux ARM64, including replay. The [dTM maintenance check](../dtm-log-maintenance/README.md) compiles the Java scheduler and verifies the Python maintenance invocation in a Perl-free container. Site SPEC2006, ClearCase, Classic production pools, and remote GPU workers are outside these fixtures.
