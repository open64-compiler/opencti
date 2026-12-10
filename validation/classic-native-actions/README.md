# Native Classic actions qualification

The check compares React grouping against both Classic grouping scripts on a disposable known-failure report. It registers a Classic schedule with one approved native application plan, alongside a second plan for the same test and image. The browser verifies that review selects the approved plan and does not queue work, and then submits that selection through the existing Local Docker provider.

```sh
npm --prefix web ci
npm --prefix web run build
# Build the existing B05 fixture image if it is not available locally.
docker build -f validation/cutover/Dockerfile -t opencti:cutover-local validation/cutover
CTI_CHROME_PATH="/path/to/chromium" python3 -B validation/classic-native-actions/check.py
```

The checker verifies the retained plan lineage, pinned limits, passing comparison, and retained 9 MiB artifact. The two original Classic tools run only on scratch data. B02 live verification is outside this check.

[Compact run evidence](result.json)
