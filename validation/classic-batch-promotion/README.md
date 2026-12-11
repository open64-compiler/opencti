# Classic multi-case baseline promotion qualification

This check runs three native regressions in isolated ARM64 Docker containers. It archives separate Classic cases across two test units, then removes the original Classic workspace. Chromium reviews a batch of two baselines from the same saved run. A case with mismatched output, a mixed-run selection, or an intervening source edit blocks staging.

The checker interrupts staging after the first master write and verifies that no ready generation is visible. It reopens the saved review in the dashboard and retries to publish one complete generation. New plans compare against the selected baselines, while independent reruns of the original plans reproduce the original mismatches. The unselected master, active checkout, and original evidence are checked independently.

```sh
npm --prefix web ci
npm --prefix web run build
docker build -t opencti:b06-regression validation/regression-suite
python3 -B validation/classic-batch-promotion/check.py
```

Set `CTI_CHROME_PATH` for a nonstandard Chromium installation. Set `CTI_CLASSIC_RERUN_IMAGE` to use a cached compatible Linux ARM64 image. [Compact evidence](result.json)

Pass `--with-filter` to include one filtered case in the same promotion as an unfiltered case from another unit. [Mixed batch evidence](mixed-result.json)
