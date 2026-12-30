# Python operator tools parity

Run the Classic, dTM and database fixtures with Python 3. The wire fixtures use loopback sockets.

\`\`\`sh
python3 -B validation/python-operator-tools/check.py
python3 -B -m unittest validation.phase6.test_retention
\`\`\`

Fixtures cover schedules, generated compiler options, scratch cleanup, cache refreshes, worker protocol records, private state, and simulated load responses.

See the [Perl-free qualification gate](../perl-retirement/README.md) for the isolated Linux tests.
