# Verify the packaged compile-only cutover

Each qualification uses Git-pinned sources and tracked compile-only settings.
Stock Test Manager and the installed native schedule use the same GCC version
on Linux ARM64. The check compares selections, compiler arguments, verdicts
and the phase list. The 71-case schedule also reconciles the three SYNC
schedules against all 81 tracked C sources at the pinned revision.

Use the network-disabled local ARM64 worker and the Classic image documented
in the [release qualification](../native-release-cutover/README.md). Install
Playwright's web development dependency and use a local Chromium executable.

```sh
npm --prefix web ci
CTI_CHROME_PATH=/absolute/path/to/chromium python3 -B validation/sync-native-cutover/check.py
CTI_CHROME_PATH=/absolute/path/to/chromium python3 -B validation/sync-native-cutover/check.py --family fetch-and-add
CTI_CHROME_PATH=/absolute/path/to/chromium python3 -B validation/sync-native-cutover/check.py --family regression-sync-remaining-gcc
CTI_CHROME_PATH=/absolute/path/to/chromium python3 -B validation/sync-native-cutover/check.py --family regression-fe-c-compile-gcc
CTI_CHROME_PATH=/absolute/path/to/chromium python3 -B validation/sync-native-cutover/check.py --family regression-wopt-compile-gcc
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
compiler exit status and exact diagnostic bytes. The journal and original
evidence retain their hashes. The compile recipe has no runtime or output
baseline prerequisite.

Set `CTI_SYNC_NATIVE_IMAGE` and `CTI_SYNC_STOCK_IMAGE` to override the cached
image tags. The production Open64/dTM settings have their own cutover scope.
B02 live verification belongs on the separate verification computer. [Add-and-fetch evidence](result.json) · [Fetch-and-add evidence](fetch-and-add-result.json) · [Remaining SYNC evidence](remaining-sync-result.json) · [FE evidence](frontend-result.json) · [WOPT evidence](wopt-result.json)
