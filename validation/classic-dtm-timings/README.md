# Classic dTM timing sorter parity

Run this check from the checkout with the [Classic Linux validation image](../phase0/legacy/README.md) available locally:

```sh
python3 -B validation/classic-dtm-timings/check.py
```

Three network-disabled Docker runs invoke the real `TM.pl -s` in scratch work directories. They compare the merged Perl caller, the current Python-first caller, and the current caller when the Python sorter fails. A fixture includes different history sizes, duplicate selections, malformed log lines, missing history, and an unselected unit. The check compares the scheduled unit order and actual compiler test verdicts, and verifies that the input history is unchanged. Perl ties are compared within their equal-score group. The Python order within that group is checked explicitly.

[Compact run evidence](result.json)
