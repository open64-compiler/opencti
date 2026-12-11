# Classic customizable option registry parity

Run the check from the checkout with the repository's local [Classic validation image](../phase0/legacy/README.md) already built.

```sh
python3 -B validation/classic-customizable-options/check.py
```

The check runs the same Classic regression with the historical Perl reader, the Python reader, and an unavailable Python reader. It verifies the per-test compiler option, the saved environment value, and the verdict. It also checks the registry's literal byte keys, per-process cache, and duplicate and missing-file diagnostics. The containers use read-only copies of the registry and test inputs with no network.

[Compact evidence](result.json)
