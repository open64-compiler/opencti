# Compiler-testing standard v1.1 validation

Scope: documentation, portable skill instructions and generated distribution
artifacts. No compiler, worker, scheduler, runtime adapter or baseline service
implementation changes. Live execution is not certified by these checks.

## Reproduce

With ReportLab installed in the documentation Python environment:

```sh
python3 doc/tools/build_docs.py --check
python3 doc/tools/build_compiler_testing_standard.py --check
```

Regenerate with the same commands without `--check`. The PDF is built from
`doc/guide/compiler-testing-standard.md`; the ZIP is built from the maintained
`skills/opencti-compiler-testing/` Markdown files. PDF metadata and ZIP entry
metadata are fixed for reproducibility. The checks compare actual bytes and
do not rewrite outputs in check mode. ReportLab is an optional documentation
build dependency, not an OpenCTI runtime requirement.

## Recorded checks

- All 60 generated documentation files pass existing local-link/fragment and
  stale-output checks.
- Repeated PDF and ZIP generation produces identical bytes. A deliberately
  stale ZIP causes `--check` to fail; restoring it returns the check to PASS.
- The skill format validator passes; four referenced documents exist.
- ZIP CRC, exact five-entry census, source-byte agreement, fixed permissions,
  timestamps and safe paths pass.
- All eight PDF pages contain the expected sections; text is within page
  bounds. All pages were rendered and visually inspected, including the final
  installation and report examples. No clipping or overlap was observed.
- File-by-file review verifies portable paths, documented build instructions,
  native verdict preservation, complete per-case accounting, baseline
  compatibility and authorized promotion, and clear implementation limits.

`report.json` records product hashes, tooling and results. The skill/document
checks do not establish that a deployment supports arbitrary third-party
harnesses. The design's proposed adapter and profile contracts still require
implementation and live acceptance where unavailable.

The PR stages explicit documentation/skill/artifact paths. Case-colliding
legacy OpenMP checkout files on macOS are outside this change, as are existing
edits in the original checkout.
