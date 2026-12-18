# Dashboard failure triage

Use this check with an isolated Linux ARM64 Docker worker and headless Chrome. It creates a temporary Git repository and results stores. It does not require a configured laptop dashboard, private checkout, remote worker or GPU.

## Run the checks

From the OpenCTI repository root, run the Python tests first.

```sh
python3 -B -m unittest discover -s validation/dashboard-triage
python3 -B -m unittest discover -s validation/run-progress
```

Build the React assets with the versions pinned in `web/package-lock.json`. Set `CTI_CHROME_PATH` if Chrome is outside its standard macOS location. Use a local ARM64 image with Bash, GCC, G++, Make, Python 3 and standard GNU utilities, or build the fixture image.

```sh
(cd web && npm ci && npm run build)
docker build --platform linux/arm64 -t opencti:triage-arm64 -f validation/dashboard-triage/Dockerfile validation/dashboard-triage
python3 -B validation/dashboard-triage/check.py --image opencti:triage-arm64
```

To verify a packaged dashboard, add `--package /absolute/path/to/extracted/opencti` to the last command. The test uses the installation's Python runtime and static web assets. The checked-out test fixtures and Playwright driver stay outside the package.

## What is verified

1. Enroll the original `Perf/ex1` source and a deliberately invalid C case through the Git enrollment service. Pin the selected compiler versions and move the Git checkout and enrollment state offline.
2. Capture a real `DiffPgmOut` with `SPECIN=test` and `SPECOUT=train`. The setup hook prepares the Classic generator and leaves workspace cleanup to OpenCTI. Capture a separate `CompileErr` from GCC at `-O0`.
3. Open **Triage failure** from Run progress and check the compiler, Git revision, command and full logs. Check the links in All tests and Attempt details. Verify the 390-pixel layout and disabled actions in a secondary store with a missing environment and script.
4. Reject unauthenticated replay requests and attempts to supply a different command. Keep a private Terminal session open for each case while replaying it twice. Check all six workspace IDs for uniqueness, the exact failing steps, the diagnostic matches, and the captured files in the Terminal sessions. Automatic macOS window activation stays disabled during this test. The test uses the attach-command fallback.
5. Remove the test sessions, rebuild the projection and verify the original attempts, manifests and pinned input and result digests. Terminal creation appends separate session records. Automatic replay writes no result or session records.

The [user guide](../../doc/guide/debugging-sessions.md#triage-a-failure-in-the-local-dashboard) explains the difference between fresh replay and interactive inspection. [Compact evidence](result.json) contains the two test outcomes without session IDs, local paths, credentials or archives.

## Local API

- `GET /v1/attempts/{id}/triage` inspects a failed attempt. It reads verified objects and returns the recorded context, preview positions, log digests and available actions.
- `POST /v1/attempts/{id}/triage-replay` takes an empty JSON object and no query parameters. It requires `--enable-replay` and the existing write authorization and browser intent checks. It validates the pinned recipe, observation, environment and scripts before running the saved steps in a disposable session.
- `POST /v1/attempts/{id}/session` retains the existing private interactive debugging workflow. All three routes also honor the selected `/sources/{index}` prefix.

The replay result describes script exits through the failed step. The original harness verdict remains in the store. Missing, incomplete or unsupported captures give an explanation and retain available inspection links.
