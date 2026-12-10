# Classic per-test failure details parity

The check runs the Classic details CGI from the merge of PR #55 against disposable copies of the Phase 0 failure fixtures. It supplies a regression work directory and an application-style case directory with saved scripts, sources, logs, masters, and named core files. The Classic view-start command is stubbed locally. The React archive is captured with the real CLI and registered on a local dashboard.

```sh
npm --prefix web ci
npm --prefix web run build
CTI_CHROME_PATH="/path/to/chromium" python3 -B validation/classic-details/check.py
```

The browser compares the Classic artifact inventories and metadata, and checks anchored previews, complete downloads, missing and binary artifacts, navigation from the failure matrix and editor, and exact Terminal URI binding. It moves the copied work and source roots and reuses the copied summary log slot. The saved page still shows the original bytes. The browser also verifies that a corrupt archive object is refused and that the read-only API accepts only registered case and artifact identifiers. It checks the Terminal handoff URL without launching Terminal or Docker.

[Compact run evidence](result.json)
