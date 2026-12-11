# Classic filtered baseline promotion qualification

The check runs Classic Test Manager and the native regression harness in separate network-disabled ARM64 Docker workers. Both run the same two executable filters in order. Classic moves the last filter output to the comparison file. Native retains the raw output and both filter stages. The browser previews and stages the exact bytes sent to both comparators.

The check rejects a raw, intermediate, or missing comparison file, a missing or ineligible Classic comparison script, a failed native filter, and changed filter helpers or order. A fresh native plan passes with the promoted baseline. An independent run of the original plan reproduces the mismatch, and the saved evidence and active Git checkout stay intact.

```sh
npm --prefix web ci
npm --prefix web run build
docker build -t opencti:b06-regression validation/regression-suite
python3 -B validation/classic-filtered-promotion/check.py
```

Use the local [Classic validation image](../phase0/legacy/README.md) or set `CTI_CLASSIC_FILTER_IMAGE` to a compatible cached Linux ARM64 image. Set `CTI_CLASSIC_RERUN_IMAGE` for a different cached native Linux ARM64 image and `CTI_CHROME_PATH` for a nonstandard Chromium installation. [Compact evidence](result.json)
