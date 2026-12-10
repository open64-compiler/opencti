# Classic regression list reader parity

Run the check from the checkout with the [Classic Linux validation image](../phase0/legacy/README.md) available locally.

```sh
python3 -B validation/classic-multisource-list/check.py
```

Three network-disabled Docker runs invoke Classic `TM.pl` against copies of the same synthetic regression suite. They exercise the original Perl module, the Python-first module, and the Perl fallback after a helper failure. The multi-source test compiles and links two C source files. The check confirms that the two components do not run independently and that the multi-source and standalone comparison verdicts match.

Direct calls through the same module compare the original token grammar, empty output, and the missing-file diagnostic and exit status. The token fixture includes tabs, comments, CRLF, and a non-UTF-8 filename. The fallback control emits partial output before it fails. The caller discards that output and uses the Perl reader.

[Compact run evidence](result.json)
