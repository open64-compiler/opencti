# Run the Git tutorial examples

Run the [GitHub Actions check](../../.github/workflows/compiler-testing-docs.yml) from the root of a trusted OpenCTI checkout.

```sh
python3 -B validation/git-tutorial/test_check.py -v
python3 -Bu validation/git-tutorial/check.py
```

The first command checks flag handling and cleanup errors without Docker. The second runs the examples. Use Python 3.9 or newer, Git, Bash, curl, `shasum` and a local Linux ARM64 Docker engine. On native Linux, use a Docker engine that maps container root to the owner of the private bind mounts. Docker Desktop on Apple silicon supports these mounts directly. The host needs network access to download the checksum-verified GCC 13.3.0 test and build the [practice image](../dashboard-triage/Dockerfile). Test containers run with networking disabled.

GitHub Actions runs the check in a [controller container](controller.Dockerfile) on a disposable ARM64 runner. Only that controller has access to the Docker socket. It shares a temporary directory with the engine so the controller and worker can use owner-only files. The Alpine controller includes `perl-utils` for the tutorial’s `shasum` command. This image is separate from the OpenCTI release.

The check executes shell and Dockerfile examples from the [Git tutorial](../../doc/guide/git-test-tutorial.md). It uses a temporary Git repository, results store, enrollment cache, session directory and unique Docker tags. It calls the dashboard's Git and triage services directly and submits the registered plans through the native harness. No dashboard server, browser, remote worker or existing OpenCTI configuration is needed.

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
