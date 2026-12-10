# Third Perl migration batch

This batch ports two stock Test Manager file operations from
**Scripts/tmUtilities.pl** to Python. The callers in **bin/TM.pl** keep their
existing interfaces. The compatibility bridge prefers Python 3 and retains
the Perl routines for workers without Python and for fallback diagnostics.

| Perl helper | Confirmed caller | Preserved behavior |
| --- | --- | --- |
| **singleLine** | **bin/TM.pl -skip** | Ignore blank and comment lines, join the remaining entries in file order, and preserve bytes and spacing. The resulting **SKIP_SELECTIONS** still controls discovery. |
| **countTotalTests** | **bin/TM.pl** after enumeration | Count newlines across **TMmsgs/enumfile.\***, as with the stock **wc -l** pipeline. Preserve the missing and empty enumeration diagnostics and exit behavior. |

## Verification

The six byte-level and fallback cases passed on macOS and in the isolated
Linux ARM64 legacy Docker image. They exercise comments, whitespace,
non-UTF-8 bytes, missing files, one and multiple enumeration files, and an
unterminated final record. Successful count tests use a PATH with Python
and omit the stock pipeline commands to verify that the Python route ran.

A separate stock Test Manager test ran the same two tracked **Regression/lno**
cases twice. The first container used the original image. The second used a
read-only overlay of the migrated helper files. Both skipped **bug16160.c**,
enumerated one test, and recorded **SuccessExec** for **bug15841.c**. Its
runtime output matched the original Git master byte for byte in both runs.
The test used a private store and disposable, network-disabled containers.

From the source root, run the checks below. The Docker campaign check uses
the local legacy image built for FT01–FT03.

```sh
python3 -B Scripts/tests/check_tm_utilities.py
PYTHONPATH=. python3 -B Scripts/tests/check_tm_campaign.py
```

This qualifies the two confirmed stock callers and their Python helpers.
Legacy option evaluation, scheduling, and the rest of Test Manager remain
separate migration work. B02 live verification stays with the verification
computer.
