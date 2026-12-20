# Run the Git tutorial examples

Run the same checks as [GitHub Actions](../../.github/workflows/compiler-testing-docs.yml) from the root of a trusted OpenCTI checkout. Each pass creates its own temporary Git repository, results store, enrollment cache, session directory and unique Docker tags.

```sh
python3 -B validation/git-tutorial/test_check.py -v
python3 -Bu validation/git-tutorial/check.py
```

The first command checks flag handling and cleanup errors without Docker. The second runs the [tutorial examples](../../doc/guide/git-test-tutorial.md) through the Git and triage services and the native harness. Use Python 3.9 or newer, Git, Bash, curl, `shasum` and a local Linux ARM64 Docker engine. On native Linux, use a Docker engine that maps container root to the owner of the private bind mounts. Docker Desktop on Apple silicon supports these mounts directly. The host needs network access to download the checksum-verified GCC 13.3.0 test and build the [practice image](../dashboard-triage/Dockerfile). Test containers run with networking disabled.

## Exercise the dashboard in Chromium

Use Node.js 20 or newer, npm and an installed Chrome or Chromium. In a disposable checkout, run the following commands with `CTI_CHROME_PATH` set to your browser executable.

```sh
npm ci --prefix web --ignore-scripts --no-audit --no-fund
export CTI_CHROME_PATH="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
NODE_PATH="$PWD/web/node_modules" python3 -Bu validation/git-tutorial/check.py --dashboard
```

The [browser test](browser.cjs) opens a private loopback dashboard in a fresh browser profile. It uses the shipped pages and real Docker workers. No running OpenCTI service or existing user configuration is needed.

1. Open **Add tests → From Git**, browse the repository and commit, discover the expected case and enroll it. Confirm the case is listed in **All tests**. The full GSL unit must remain visible in **Submit tests** with a reason while it has no plan.
2. Use the tutorial's operator CLI to register the plan for the exact source review. Follow the enrollment receipt to **Submit tests**. Check the local target and image, select the case and submit it.
3. Follow the submitted run through **Run matrix → Run progress → Attempt details**. Match the verdict, phases and artifacts to the saved attempt. Verify the launched plan retains the operator plan's Git revision, input packet and image.
4. Open the saved GSL failure after the passing commit has been restored and the checkout and cache have gone offline. Use **Triage failure → Replay in a fresh workspace** and check the original diff, replay receipt and evidence integrity.

GitHub Actions runs both passes in a [controller container](controller.Dockerfile) on a disposable ARM64 runner. Only that controller has access to the Docker socket. It shares a temporary directory with the engine so the controller and worker can use owner-only files. The Alpine controller includes Chromium, the dashboard's locked Playwright dependency and `perl-utils` for the tutorial’s `shasum` command. This image is separate from the OpenCTI release.

## Expected results in both passes

| Example | What must happen |
| --- | --- |
| GCC | Compile `complex-1.c` at `-O0` without linking or running it. Compile `bug15841.c` at `-O3`, then link, run and compare with its original padded master. Both cases check the recorded compiler arguments for missing or conflicting optimization flags. |
| GSL | Enroll the full `gsl-1.14` unit and run the smaller `GSLConst` example within the tutorial worker limits. Compare the output byte for byte. |
| `Perf/ex1` | Resolve shared helpers from Git, run the setup hook, produce `98` and match the test dataset. |
| CPU2017 wrapper | Run the tutorial Makefile against a [stand-in](spec/mock.py) that builds a tiny C program. Each attempt must keep its own writable configuration and binary through validation. Missing or linked comparison markers and a reset configuration must fail. |
| Failure replay | Change the GSL output on a practice branch, confirm `DiffPgmOut` and restore the passing revision. Take the checkout and enrollment cache offline. Reproduce the saved diff in a fresh session, verify cleanup and recheck all stored evidence. |

The stand-in uses synthetic files. It needs no licensed SPEC installation and produces no benchmark score. The check removes its temporary directory and attempts to remove both private Docker tags, including after Ctrl-C or SIGTERM.

If Docker cannot remove a tag, the runner reports the tag and reason on standard error. A cleanup failure makes an otherwise successful check fail. An earlier test failure or interruption keeps its original status. Inspect any retained worker with `docker ps -a --filter ancestor=TAG` before retrying `docker image rm TAG` with the reported tag. The check never forces removal.

When changing a tutorial command, keep the matching snippet selector in [check.py](check.py) unique. A missing or ambiguous selector fails the job. Review the expected results separately when changing an example.
