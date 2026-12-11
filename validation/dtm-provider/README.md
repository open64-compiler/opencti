# Verify the Java dTM execution provider

The acceptance test registers the seven bundled plans in a scratch store and submits all 87 cases through the same authenticated endpoint used by **Submit tests**. It checks the Run matrix and collected attempts. A separate one-slot exercise cancels one pending Java task and one active Docker run, and reproduces a deliberate comparison failure in a new debugging session.

Build and install a candidate archive in a scratch directory using the [native release instructions](../perl-free/README.md). Build the [dTM scheduler image](../../doc/guide/dtm-native-provider.md) and identify a qualified Perl-free ARM64 GCC worker by its immutable image ID. Run from the checkout, with the installed package on `PYTHONPATH`.

```sh
PYTHONPATH="$NATIVE_PACKAGE" python3 -B validation/dtm-provider/check.py \
  --package "$NATIVE_PACKAGE" --scheduler opencti:dtm-scheduler \
  --worker "$QUALIFIED_GCC_IMAGE" --output "$NEW_PRIVATE_DIRECTORY"
```

The driver starts isolated loopback-only services, creates its own configuration and stores, and writes a compact receipt to `result.json` in the validation directory. The cancellation and comparison fixtures change copies of the LNO input packet. They leave the packaged packet and approved baseline intact.

Run the admission and recovery checks with `python3 -B -m unittest discover -s validation/dtm-provider -p 'test_*.py'`.
