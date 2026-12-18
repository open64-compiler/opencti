# Legacy dashboard artifact migration

The general file and options-file endpoints share a bounded reader with the native dashboard. [React build and triage links](../../doc/guide/scheduling.md#browse-classic-logs-and-options-in-react) replace both dedicated log CGI endpoints. The parity check reads their original Perl implementations from Git history. The schedule and failures pages can keep their existing links. The new dashboard continues to use its own retained artifact store.

The Python reader opens regular single-link files under the directories configured in the CGI service's `CTI_LEGACY_ARTIFACT_ROOTS`. It accepts files up to 8 MiB and displays them as text. A site with older file links containing raw plus signs can keep using those links. The general file viewer supports basic regular expression filters, tail counts, refresh and links to related run events.

The options page shows nested local option files referenced by literal `.` or `source` directives. It expands simple assignments using values in the displayed files and the service's `CTI_HOME` and `CTI_GROUPS`. It resolves relative includes from the containing file, reports cycles, and bounds the depth, file count and total text. Publish a local copy of a remote ClearCase options file under a configured root before linking it. The new viewer delegates no file lookup to remote tools and evaluates no shell expressions.

## Reproduce and deploy

Run both versions against disposable files using Python, Perl, and the legacy Perl `CGI::Pretty` package.

```sh
python3 validation/artifact-cgi/check.py
```

The [compact evidence](result.json) covers log output parity, nested option expansion, filter and tail behavior, filename handling, and rejected reads. The dashboard maintainer should configure each published log, schedule and option root in a staging service and follow the legacy links before deploying. Keep the previous release available for rollback through the site's established deployment and access controls.

## Remaining callers

| Legacy workflow | Dependency to qualify before replacement |
| --- | --- |
| Run, failure and schedule pages | `show-failures.cgi`, `show-schedule.cgi`, `get-log-file.cgi` and `chk_test_errors.cgi` still serve Classic report links. The latter two use Python behind the existing URLs. Compare the native pages against actual deployed schedules and preserved logs before retiring these routes. |
| Known-failure updates and reports | Review cache-format consumers and the text/grouped report separately. The native known-failures API already manages native annotations. Historical cache import needs a representative archive. |
| Add test, rerun, and baseline promotion | Map these actions to the existing native submission, immutable evidence and Git adoption contracts. Site-specific repository and promotion workflows need their own cutover fixtures. |
| Launch, cache refresh and command execution | Use named native actions for submission and collection. Keep the generic command tool out of the Python replacement. A deployment owner must identify and cut over any local consumers before removing the legacy route. |
