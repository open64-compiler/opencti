# Legacy dashboard registry migration

The legacy Add test and Show failures pages link to `www/cgi-bin/describe-cti-options.cgi` and `www/cgi-bin/describe-test-results.cgi`. Both URLs now use Python and read the same registries as the native dashboard. The two handlers no longer load `lib/CTI_lib.pm` or initialize dTM. The data still lives in `conf/`, including the saved and unsaved options lists.

The registry now declares `APP_LANG` under the name used by the application drivers. The result page treats an empty properties column as `n/a` and omits the extra `@` previously appended to those log labels. The parser also accepts historical three-column result entries. Page values are rendered as text.

Run the comparison from the repository root with Python and Perl available. Both versions run from temporary deployment copies. The check compares the original identifiers, then supplies the same current descriptions to both renderers and compares all rows with the native registry. This keeps intentional documentation changes separate from parser changes.

```sh
python3 validation/registry-cgi/check.py
```

The [compact evidence](result.json) records the result. For an on-premises deployment, the dashboard maintainer owns the cutover and can follow both links in a staging copy. To roll back, redeploy the two CGI scripts and the option registry from the same previous release. Retain `CTI_lib.pm`, `CTI_global.env`, and the Perl runtime for that rollback and for the remaining legacy callers.
