# Legacy dashboard metadata migration

The legacy Perl entry points keep their existing helper calls. `CTI_lib.pm` passes the fixed operations and their arguments to the Python metadata helper without a shell.

| Migrated helper | Confirmed callers |
| --- | --- |
| Failure abbreviations | Show failures, Update known failures, and the shared log renderer |
| Eight week headings | Show schedule, Show failures, and the standalone cache refresh |
| Known-failure annotation date | Update known failures and Update all known failures |

The helper preserves the legacy local-time and fixed 24-hour stepping rules, including daylight-saving transitions. It preserves the raw result-registry labels that existing cache keys use. An invalid weekday produces an error so an update can stop before storing the cache. Two forms now use CGI.pm's supported `end_form` method.

Run the comparison with Python and the existing Perl CGI dependencies:

```sh
python3 validation/dashboard-metadata/check.py
```

The checker uses both library versions in disposable deployments. It copies the measured Phase 0 cache and logs, freezes the comparison clock, compares page output, and runs single and bulk annotation updates plus the standalone cache refresh against disposable cache files. For the old form calls, the test supplies the removed CGI.pm alias to compare the rendered output. [Compact results](result.json)

The deployment owner should install `lib/cti_dashboard_metadata.py` with the updated Perl library and verify `python3` is on the CGI service and cache job paths. Rollback restores the previous release's `CTI_lib.pm` and CGI scripts. The cache layout is shared across both versions. The outstanding Perl paths still include schedule evaluation, cache serialization, detailed failure rendering and the CGI controllers.
