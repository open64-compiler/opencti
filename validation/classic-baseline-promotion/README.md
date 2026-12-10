# Classic baseline promotion qualification

The check runs native output mismatches in ARM64 Docker and captures separate Classic cases in a disposable archive. It removes the original Classic workspace, starts the local dashboard, and opens a promotion from the saved failure in Chromium. It rejects mismatched actual or baseline bytes, a raw output from a filtered comparison, and unreviewed source or baseline edits. It requires an explicit review before staging and reopens the ready generation.

The check then resolves a new native plan using the staged generation and verifies that the comparison passes. An independent rerun with the original plan reproduces the original mismatch. The archive, original evidence manifest, active Git checkout, and Git HEAD remain unchanged. A new plan pinned to the staged baseline remains usable after the generation is withdrawn.

```sh
npm --prefix web ci
npm --prefix web run build
docker build -t opencti:b06-regression validation/regression-suite
python3 -B validation/classic-baseline-promotion/check.py
```

Set `CTI_CHROME_PATH` for a nonstandard Chromium installation. Set `CTI_CLASSIC_RERUN_IMAGE` to use a locally cached compatible Linux ARM64 image. [Compact evidence](result.json)
