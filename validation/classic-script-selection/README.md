# Classic script-suite selection parity

Run the check with the local [Classic Linux validation image](../phase0/legacy/README.md).

```sh
python3 -B validation/classic-script-selection/check.py
```

Three network-disabled Docker runs invoke Classic `TM.pl` with an actual script-suite collector and invoker. The runs compare the previous Perl selector, the Python-first selector, and the fallback after a failing helper emits partial output.

The fixture checks exact `TESTS` selection, unit-qualified `SKIP_SELECTIONS` precedence, and matching enumeration and execution order. The selected cases produce one passing and one mismatching comparison. Direct calls check duplicate case entries and an empty selection. Every lane uses the same read-only suite.

[Compact evidence](result.json)
