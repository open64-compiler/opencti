# Verify the packaged SYNC add-and-fetch cutover

Each qualification covers five tracked C cases in either the
`regression-sync-add-fetch-gcc` or `regression-sync-fetch-add-gcc` campaign. It
uses their Git-pinned sources and the tracked compile-only configuration.
Stock Test Manager and the installed native schedule run against the same GCC
version on Linux ARM64. The check compares selected cases, primary compiler
arguments, verdicts and the absence of link, run and comparison phases.

Use the network-disabled local ARM64 worker and the Classic image documented
in the [release qualification](../native-release-cutover/README.md). Install
Playwright's web development dependency and use a local Chromium executable.

```sh
npm --prefix web ci
CTI_CHROME_PATH=/absolute/path/to/chromium python3 -B validation/sync-native-cutover/check.py
CTI_CHROME_PATH=/absolute/path/to/chromium python3 -B validation/sync-native-cutover/check.py --family fetch-and-add
```

The check uses a checksum-verified native installation and a disposable
results store. It reads the [cutover inventory](../classic-cutover-closeout/inventory.json)
to verify the Classic scripts are absent from the release and its CGI paths
are unserved. The dashboard displays the scheduled results and lists the
same cases in Submit tests. A second due invocation reuses the saved run.

Both harnesses capture a compiler failure from a deliberately modified scratch
source. The original Git source is used for the passing schedule. The native
dashboard opens the saved diagnostic and starts a private Docker session. A
separate standalone session opens the same saved bundle. Both reproduce the
compiler exit status and exact diagnostic bytes and keep the journal and original evidence intact. The
bundle contains a compile recipe and no runtime or output-baseline prerequisite.

Set `CTI_SYNC_NATIVE_IMAGE` and `CTI_SYNC_STOCK_IMAGE` to override the cached
image tags. This qualification covers the five-case local deployment. The
other SYNC families and production Open64/dTM settings have their own scope.
B02 live verification belongs on the separate verification computer.
[Add-and-fetch evidence](result.json) · [Fetch-and-add evidence](fetch-and-add-result.json)
