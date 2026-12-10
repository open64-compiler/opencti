# Git enrollment in the React dashboard

The check starts the real local dashboard against a disposable Git repository, adoption state, and results store. Chromium opens and reviews the existing Add_test fixture draft, stages the changes, and withdraws the generation. The check verifies the parent group discovers the staged test, the existing master and active Git checkout are unchanged, and the results journal is unchanged.

```sh
npm --prefix web ci
npm --prefix web run build:test-adoption
CTI_CHROME_PATH=/path/to/chromium python3 -B validation/git-adoption-dashboard/check.py
```

[Compact run evidence](result.json)
