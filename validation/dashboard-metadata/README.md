# Legacy dashboard metadata migration

The legacy Perl entry points keep their existing helper calls. `CTI_lib.pm` passes the fixed operations and their arguments to the Python metadata helper without a shell.

| Migrated helper | Confirmed callers |
| --- | --- |
| Failure abbreviations | Show failures, Update known failures, and the shared log renderer |
| Eight week headings | Show schedule, Show failures, and the standalone cache refresh |
| Known-failure annotation date | Update known failures and Update all known failures |

The helper preserves the legacy local-time and fixed 24-hour stepping rules, including daylight-saving transitions. It preserves the raw result-registry labels that existing cache keys use. An invalid weekday produces an error so an update can stop before storing the cache. The two known-failure editors now call the Python helpers directly.

Run the comparison with Python and the existing Perl CGI dependencies:

```sh
python3 validation/dashboard-metadata/check.py
```

The checker uses both library versions in disposable deployments. It copies the measured Phase 0 cache and logs, freezes the comparison clock, compares page output, and runs single and bulk annotation updates plus the standalone cache refresh against disposable cache files. The test supplies the removed CGI.pm alias to the archived pages. It compares five unchanged responses byte for byte, the editors' selectable cases and their resulting caches. The old bulk list's internal `STATUS` item is excluded. See the [P2 workflow checks](../classic-failure-tools/README.md) for more coverage. [Compact results](result.json)

Follow the [Classic handler deployment guide](../../doc/guide/known-failures.md#deploy-the-python-handlers). The cache layout is shared across both versions. The surrounding Classic report, detailed failure rendering and trusted executable schedule compatibility still use Perl.
