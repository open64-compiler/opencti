# P0 Perl entry-point retirement validation

See the [25-path disposition](../../doc/audits/perl-entry-retirement.md) and
[compact validation results](result.json).

The parity fixtures use the historical Git revision instead of keeping the
retired commands in the installation. On a full checkout, the shared oracle
helper extracts the pinned Git paths into a disposable directory. The
standard local checks are:

```sh
python3 -B Scripts/tests/check_diff_compare.py
python3 -B Scripts/tests/check_hpt_compare.py
python3 -B validation/python-operator-tools/check.py
python3 -B validation/dtm-log-maintenance/check.py
python3 -B validation/configurator/check.py --docker-image opencti:dtm-pilot-isolated
PYTHONPATH=. python3 -B validation/cutover-b11-b13/check.py
```

The Linux targeted process-tree check uses fixture-created processes and
exercises actual cancellation through the old executable symlink. The
macOS suite skips that Linux process-layout test. The operator checks
exercise the old and current scheduler request/reply contracts with local
loopback listeners. The recycler checks compare log contents and modes,
including the historical executable name with `DTM_CONF` and the rebuilt
Java invocation using its explicit XML option.

For an offline Docker comparison, prepare the pinned oracle separately.

```sh
old=$(mktemp -d)
git archive e514eb87547a94fba1627e947185285682fafef1 Scripts bin dtm lib conf configure.pl | tar -x -C "$old"
chmod 755 "$old"
```

Use the [configured Classic container setup](../classic-shell-audit/README.md#classic-workspace-hooks).
Add a read-only mount of the extracted directory as `/oracle` and set
`OPENCTI_PERL_ORACLE=/oracle`. Run
`-B /src/validation/perl-retirement/check.py` to exercise the current stock
compatibility adapter, its old and new comparator spellings and the path
dispositions. Then replace only the `/opt/cti/Scripts/utils` mount with
`$old/Scripts/utils` and run the same command with `--archived-image`.
This exercises actual comparison in both worker generations. Execute
`-B /src/validation/classic-shell-audit/comparison_evidence.py --classic-home /opt/cti`
in the current-image configuration for the Classic comparison replay and
evidence checks.

The old scratch cleanup program is invoked only in preview mode in a
disposable directory to observe the missing namespace error. The current
scratch and database cleanup tests verify their respective contracts.
Remove the temporary oracle directory after the fixture containers exit.
B02 remains assigned to the verification computer.
