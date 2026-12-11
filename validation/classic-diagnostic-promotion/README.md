# Classic diagnostic baseline promotion qualification

The check runs a negative GCC compile and a runtime mismatch through real Classic Test Manager and the native harness in separate network-disabled ARM64 Docker workers. It removes the disposable Classic workspaces after capturing the results. Chromium reviews the saved compiler diagnostic alone, then stages the diagnostic master together with the runtime master from the same Classic summary.

The check rejects missing or altered Classic artifacts, unexpected compiler success, a mismatch at the wrong compiler exit status, and changes to the diagnostic declaration when resolving a future plan. A fresh plan passes its expected diagnostic rejection and runtime comparison. An independent rerun reproduces both original failures. The active Git checkout and the original evidence are compared before and after promotion.

```sh
npm --prefix web ci
npm --prefix web run build
docker build -t opencti:b06-regression validation/regression-suite
python3 -B validation/classic-diagnostic-promotion/check.py
```

Use the local [Classic validation image](../phase0/legacy/README.md) or set `CTI_CLASSIC_DIAGNOSTIC_IMAGE` to another cached compatible Linux ARM64 image. Set `CTI_CLASSIC_RERUN_IMAGE` for the native image and `CTI_CHROME_PATH` for a nonstandard Chromium installation. [Compact evidence](result.json)

Pass `--phase link` to qualify a successful compile followed by an expected linker rejection. This checks that the compiler warning stream stays separate from the linker master, that compile failure and unexpected link success are rejected, and that a later plan preserves the reviewed linker phase. It also opens a fresh Docker debugging session from the saved bundle and verifies the replayed linker diagnostic, original master, and retained bundle checksum. [Linker evidence](linker-result.json)
