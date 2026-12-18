# Legacy dashboard registry migration

Classic Add tests and Show failures link to the native registry at `/registries#options` and `/registries#results`. Both CGI readers have retired. The parity check takes its Python CGI reference from the last deployed tree in Git and the original Perl pages from their historical revision. The four registry files still live in `conf/`. See [site setup](../../doc/guide/scheduling.md#connect-classic-pages-to-registered-react-views).

The registry now declares `APP_LANG` under the name used by the application drivers. The result page treats an empty properties column as `n/a` and omits the extra `@` previously appended to those log labels. The parser also accepts historical three-column result entries. Page values are rendered as text.

Run the comparison from the repository root with Python and Perl available. Both versions run from temporary deployment copies. The check compares the original identifiers, then supplies the same current descriptions to both renderers and compares all rows with the native registry. This keeps intentional documentation changes separate from parser changes.

```sh
python3 validation/registry-cgi/check.py
```

The [compact evidence](result.json) records the result. For an on-premises deployment, the dashboard maintainer owns the cutover and can follow both links in a staging copy. To roll back, redeploy the two CGI scripts and the option registry from the same previous release. Retain `CTI_lib.pm`, `CTI_global.env`, and the Perl runtime for that rollback and for the remaining legacy callers.
