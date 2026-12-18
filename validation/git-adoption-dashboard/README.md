# Git enrollment in the React dashboard

The check starts the real local dashboard against a disposable Git repository, adoption state, and results store. Chromium opens and reviews the existing Add_test fixture draft, stages the changes, and withdraws the generation. The check verifies the parent group discovers the staged test, the existing master and active Git checkout are unchanged, and the results journal is unchanged.

```sh
npm --prefix web ci
npm --prefix web run build:test-adoption
CTI_CHROME_PATH=/path/to/chromium python3 -B validation/git-adoption-dashboard/check.py
```

The [direct Add tests workflow](../../doc/guide/adding-tests.md#review-git-enrollment-in-the-dashboard) has two additional checks. Run the first with Python, Git and a local C compiler. The second also needs Chromium and the locally built [ARM64 regression image](../regression-suite/README.md).

```sh
python3 -B validation/classic-web-cutover/enrollment_regressions.py -v
CTI_CHROME_PATH=/path/to/chromium python3 -B validation/classic-web-cutover/enrollment.py
```

The regression checks cover source ordering, companion files, parent discovery, rollback, option conflicts, qualified runtime masters and actual compiler diagnostics. The browser check uploads a new case, stages its review and resolves a native plan in a private store. A same-name case without the generation binding must fail the catalog check. A bound plan opens the case in both test lists without submitting it.

[Draft evidence](result.json) · [Direct form and catalog evidence](../classic-web-cutover/enrollment.json)
