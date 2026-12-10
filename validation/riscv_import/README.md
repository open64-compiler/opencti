# Retained RISC-V GCC screen importer

Run from the OpenCTI checkout:

```sh
python3 -B -m cti.riscv_import --source /absolute/retained/run/opencti/compile-current --state-dir /absolute/new/native-store --suite /absolute/gcc-14.3.0/gcc/testsuite
```

The source is a completed GCC-screen directory containing results.csv, case result.json receipts and evidence. `--suite` additionally snapshots each original source; without it, source closure is unavailable. Tools are never executed. CSV/receipt contradictions, duplicate IDs, escaping paths, symlinks, unsupported verdicts and oversized objects reject the import before publication. Per-object limit is 8 MiB and total limit is 256 MiB; no files are silently truncated. Inputs are reread/hashed before commit. This is a content snapshot, not an authenticated certification of the producer's assertions.

Coverage, ISA, ABI and optimization define separate campaigns. Original CTI tags and coverage/outcome/native-object metadata remain visible. Exclusions are preserved as data and excluded from pass/fail totals. Receipt revisions and timestamps are preserved when available. Identical bytes produce the same idempotent import; changed bytes create distinct attempts and leave previous imports intact.

Add `--overview-source 'RISC-V=/absolute/native-store'` to the existing dashboard launch command. Secondary sources expose read-only browsing: no annotation edits, submission or replay are enabled by this importer. The MacBook launcher now includes its separate `riscv-state` source. Existing demo submissions remain simulated.

Inspect logs, source, .B/.T, assembly and object artifacts through the matrix and case details. Complete evidence remains in the native content-addressed store after original source relocation. This import does not preserve/qualify all compiler, sysroot, include-file or runtime dependencies and does not construct a portable replay bundle. Terminal replay stays unavailable; use the verification computer and original harness for execution. No baseline or known-failure matching is inferred.

Tests: `python3 -B -m unittest validation.riscv_import.test_import`.

The first MacBook import retained 113 cases (9 recorded passes, 104 failures: 101 backend and 3 frontend), 898 exclusions and four profile campaigns. These are historical results, not new runtime verification. Snapshot: `6e0c2a91338b374cc0155a6ca723342f0754f468211ce76c59a34815906133b7`. Original retained evidence was read only; data archives and private stores are not checked into Git.
