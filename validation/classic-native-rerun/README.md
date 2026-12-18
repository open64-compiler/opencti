# Classic selected-case rerun qualification

The check runs a native regression with a deliberate output difference in local ARM64 Docker. It captures two disposable Classic log slots for the same test and source. One saved output master matches the native attempt and the other differs. It removes the live Classic logs and workspaces before opening Chromium.

```sh
npm --prefix web ci
npm --prefix web run build
docker build -t opencti:b06-regression validation/regression-suite
python3 -B validation/classic-native-rerun/check.py
```

Set `CTI_CHROME_PATH` if Chromium is outside the usual macOS application path. Set `CTI_CLASSIC_RERUN_IMAGE` to reuse a compatible local validation image. The checker exercises the saved-case link, the changed-master block, the review before submission, and the retained native parent and baseline. It exports a private Terminal registration, resolves the React URI to the registered attempt and downloads the verified replay bundle. The session CLI opens the bundle in a fresh local container with no interactive attachment. The expected phase exits are compile 0, run 0 and comparison 1. The test removes the private session and never installs a URL handler or opens Terminal. It reads the original archive and attempt again to verify they remain intact. [Compact run evidence](result.json)
