# Classic regression master lookup parity

The check runs Classic Test Manager in three disposable, network-disabled Docker workers. It compares the original Perl module, the Python-first lookup, and a failed Python helper followed by the Perl fallback. The tests exercise output and diagnostic comparisons, qualified master links, ordered relative and absolute search paths, and the missing-master result. Direct calls check the compiler qualifier rule for Fortran, empty search fields, and the original diagnostics for invalid settings.

```sh
python3 -B validation/classic-master-lookup/check.py
```

Use the local [Classic validation image](../phase0/legacy/README.md), or pass `--image` with a cached compatible Linux image. [Compact evidence](result.json)
