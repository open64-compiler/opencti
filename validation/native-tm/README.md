# Local TM parity in Docker

Run from the repository root on a Docker host with both Linux ARM64 images already loaded.

```sh
python3 validation/native-tm/check.py \
  --stock-image opencti:phase0-legacy-ft01-ft03 \
  --native-image opencti:b06-regression
```

The [cutover fixture](../native-release-cutover/README.md) supplies two tracked `Regression/lno` cases and their baselines. The checker verifies that both workers use the same GCC version, builds and installs the native package in a temporary directory, and invokes the packaged `bin/TM.py` with Perl absent both on the controller's PATH and inside the native worker. The stock oracle runs the configured `TM.pl` in its own disposable Docker worker.

The first run compares two passes. A separate run skips the second case and changes only the first case's baseline in the disposable packets. The check compares selected tests, essential compiler and runtime arguments, output bytes and result tags. It checks the retained baseline digest, repeats the same run key without writing new records, and replays the mismatch in a private Docker session after removing the original input archive. See [the recorded results](result.json).
