# Verify the Regression/lno native campaign cutover

This check selects the shipped two-case `regression-lno-gcc` schedule. It
compares the Classic and native profiles on matched GCC workers, then verifies
the campaign using an offline-installed native package. The cutover inventory
supplies the list of excluded CGI and Perl paths and the CGI endpoints tested
against the new dashboard. [Inventory](../classic-cutover-closeout/inventory.json)

Use the local Linux ARM64 B06 worker and the Classic reference image from the
[release qualification](../native-release-cutover/README.md). Install the web
development dependencies and use an installed Chromium executable.

```sh
npm --prefix web ci
CTI_CHROME_PATH=/absolute/path/to/chromium python3 -B validation/lno-native-cutover/check.py
```

The check uses disposable stores and network-disabled Docker. The installed
controller uses a restricted PATH containing Docker and Python. It registers
the schedule from the packaged Git packet, dispatches once, and shows both
passing tests in Results and Submit tests. It reopens a previously captured
failure created by deliberately changing one source in a private copy while
keeping the approved Git master. The browser-created session and a new
standalone session both reproduce the mismatch. The original failure bundle
and the pre-cutover journal entries retain their hashes.

Use `CTI_LNO_NATIVE_IMAGE` and `CTI_LNO_STOCK_IMAGE` to choose cached compatible
ARM64 images. This procedure qualifies the local campaign deployment. B02
live verification belongs on the separate verification computer. [Compact evidence](result.json)

Pass `--extra-case` to qualify the separate `regression-lno-case1-gcc` schedule.
It compares the matched stock and native run for the tracked `bug15855_case1.c`,
then changes the output in a scratch source. Browser and standalone sessions
reproduce the mismatch and match the original retained output and Git master.
[Additional LNO evidence](extra-case-result.json)
