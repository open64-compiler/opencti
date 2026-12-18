# Web cutover verification

The [decision table](../../doc/audits/classic-web-cutover.md) covers all 21 original endpoints. Run from a full checkout with the merged PR #109 history. The inventory reads tracked sources and non-ignored working files. It checks literal names and the two Python URL builders used by native fallback links. The reference columns include link checks and deployment references. External site traffic, custom menus and arbitrary dynamically assembled filenames require a site inventory.

```sh
python3 -B validation/classic-web-cutover/inventory.py > /tmp/opencti-web.tsv
diff -u doc/audits/classic-web-inventory.tsv /tmp/opencti-web.tsv
```

Use the local browser and Docker prerequisites in [native actions](../classic-native-actions/README.md) and [navigation](../classic-native-navigation/README.md). The Perl oracle uses CGI.pm and CGI::Pretty on copied fixtures. Neither is a runtime dependency of the native dashboard.

```sh
npm --prefix web ci --ignore-scripts
npm --prefix web run build
export CTI_CHROME_PATH=/path/to/chromium
for suite in artifact-cgi registry-cgi classic-native-actions classic-native-navigation classic-details classic-schedule classic-failures classic-annotations classic-triage classic-native-rerun
do
    python3 -B "validation/$suite/check.py" > "/tmp/opencti-$suite.json" || exit 1
    diff -u "validation/$suite/result.json" "/tmp/opencti-$suite.json" || exit 1
done
python3 -B doc/tools/build_docs.py --check
```

The [artifact check](../artifact-cgi/result.json) compares registered build and triage logs against their original Perl output. The [private replay check](../classic-native-rerun/README.md) needs a local ARM64 image. It follows the saved registration and replays the React download after deleting the fixture workspaces. The [browser](../classic-native-navigation/result.json) opens two registrations, checks the file bytes and rejects invalid registrations, missing files and replaced symlinks. The [grouping check](../classic-native-actions/result.json) runs both original scripts only from Git history in an isolated fixture. It follows the native registry link, checks the filtered text download and submits a pinned application plan to the local ARM64 worker. The [triage regressions](../classic-triage/result.json) leave the original evidence unchanged.

The [navigation test](../classic-native-navigation/result.json) opens a generated rerun header and checks its options and TM output downloads. The [ARM64 replay test](../classic-shell-audit/runtime-replay-arm64.json) generates two real core dumps. It verifies that ordinary capture stores neither dump through a linked marker or renamed log and that explicit core capture saves both byte for byte.

Test the installed launcher on loopback with a private state directory. This check needs only Python, Git history for the build and local files. It verifies the release contents, initializes a schedule, downloads the registered build pair and triage log, expands a local include, loads the site reference and checks that 1,001 matching annotations survive a one-row display limit. It also checks the archive objects and download routes with core capture off and on, the two rerun output conventions, and rejection of linked companions, ambiguous parents and stale summary slots.

```sh
lab=$(mktemp -d)
python3 -B validation/perl-free/build_release.py --output "$lab/opencti-native.tar.gz" --checksum
python3 -B validation/classic-web-cutover/check.py --archive "$lab/opencti-native.tar.gz"
```

Run the [release check](../perl-free/README.md) and [rollback rehearsal](../classic-cutover-closeout/README.md) on the local ARM64 machine. The release builder rejects CGI, PHP, CGI adapter modules and cgi-bin paths. The installed dashboard must return HTTP 404 for the original CGI URLs and dTM PHP page. The [local native package test](release-gate.json) submits, collects and replays a deliberate comparison failure. Its checksummed build is a local verification artifact. It does not change the published installer pin. The separate rollback check opens the candidate failure from the previous package. [Compact evidence](result.json)
