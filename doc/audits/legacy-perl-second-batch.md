# Second Perl migration batch

This batch ports the shared HPT alternate-master comparator to Python and
switches its two tracked callers, **hptOutDiff.pl** and **hptErrDiff.pl**, to
prefer it. The original Perl comparator stays available for workers without
Python and for previously captured commands. These are stock compatibility
entry points. Native regression plans keep their existing comparison policy.

| Behavior | Verified result |
| --- | --- |
| Primary master | Comparison remains exact, including whitespace. A match leaves an empty diff. |
| Alternate masters | A mismatch tries the historical sibling-name pattern beside the master or its symlink target. A matching alternate clears the diff. If all comparisons fail, the final diff and the wrapper's result tag are retained. |
| Missing inputs and setup | A missing primary can still match a retained alternate. A missing observed file, invalid argument, or missing tool directory reports **CompareInternalError**. |
| Wrapper selection | Both wrappers produced identical status, stdout, stderr and diff bytes on the Python and Perl paths in the test fixture. |

The Python implementation passes filenames directly to diff. A Python-only
control verifies filenames containing spaces. Captured Bash recipes and
original masters remain available for replay. This batch qualifies the
two source-tree callers with isolated fixtures. A deployed HPT configuration
still needs its own consumer and cutover review.

Run the [parity check](../../Scripts/tests/check_hpt_compare.py) from the
repository root.

```sh
python3 -B Scripts/tests/check_hpt_compare.py
```

The nine tests passed on the Mac and with the cached
**opencti:phase0-legacy-ft01-ft03** Linux ARM64 image. The Docker check mounted
the source read-only with networking disabled and created fixtures in a
temporary workspace. The first batch's comparator check also passed. B02 live
verification stays with the verification computer.
