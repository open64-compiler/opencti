# Compiler-testing standard v1.1 validation

Scope covers the standard, skill, downloadable artifacts, and the dashboard
walkthrough. The runtime smoke test uses one isolated local ARM64 case.
Third-party adapters, remote hardware, and B02 require separate verification.

## Reproduce

Use a documentation Python environment and install the pinned build dependency.

```sh
python3 -m pip install -r doc/tools/compiler-testing-requirements.txt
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

- All 60 generated pages pass the local link, fragment, and byte checks.
  Hosted links keep their Markdown URLs in generated HTML.
- PDF and ZIP generation produces identical bytes on repeated builds. The
  compiler-testing documentation workflow runs the artifact check. The
  checked-in bytes matched on macOS and Ubuntu 24.04 x86-64 with ReportLab
  4.4.10. A deliberate stale change in either download makes the check fail.
- The five skill Markdown files match the checked-in sources after extraction
  into a temporary personal skills directory. ZIP CRC, paths, and metadata
  also pass.
- All eight PDF pages were rendered and visually inspected. The ZIP and
  checkout commands fit on the installation page.
- The existing Add tests demo stages a Git draft and discovers the new case.
  This validates enrollment and discovery.
- One bundled C test was registered with the native resolver, checked and
  submitted through Java dTM on isolated local ARM64 Docker, and verified in
  Run matrix and saved run progress. The verdict was `SuccessExec`.
- The guide and skill distinguish confirmed nonexecution, unresolved collection,
  same-compiler regressions, and gaps against a different reference compiler.

`report.json` records product hashes, tooling, and results. General third-party
harness support and the proposed report contracts still require implementation
and qualification in the intended deployment.

The PR stages explicit documentation/skill/artifact paths. Case-colliding
legacy OpenMP checkout files on macOS are outside this change, as are existing
edits in the original checkout.
