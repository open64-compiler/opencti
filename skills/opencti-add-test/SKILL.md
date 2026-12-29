---
name: opencti-add-test
description: Preview, enroll, and verify compiler regression, application, or GPU tests in an OpenCTI Git suite. Use for Add_test, CTI_GROUPS, unit layout, expected-output masters, and parent group enrollment.
---

# Add a test to OpenCTI

Use paths relative to the user's OpenCTI checkout. For a practice run, execute `./tools/add-test-demo --preview-only` from that checkout. Its output shows the reviewed diff and the command to apply it in the same disposable Git suite.

## Choose the enrollment path

- Locate the target `CTI_GROUPS` checkout, relative unit, test name and expected result. Read the unit and parent `tmconfig` and inspect comparable tests before choosing a layout. Use `doc/guide/adding-tests.md` for the supported regression and application contracts.
- For Git-owned suites with native adoption configured, use the reviewed preview and apply workflow in `validation/phase3/README.md` under **Reviewed Git enrollment**. Apply publishes a ready staging generation for explicit selection. For an ordinary Git working-tree change, show the intended file changes and use the suite's documented layout. The legacy Classic CGI add-test form requires a legacy repository integration, including for its dry run, and is not included in the Python-only tree.
- Put regression sources under the unit's `Src/`, use its configured expected-output master convention, and preserve existing masters. Give a new unit a `tmconfig`. Update the parent's `CHILDREN` if the user wants discovery from the parent group. Preserve existing entries and avoid duplicates.
- For application units, preserve the `Makefile.CTI` contract. Verify that `validate` returns zero and writes an empty `compare.results` only after the checks pass. For a CUDA unit with a case registry, follow the checked-in case convention, such as `Src/tests/CASE/case.mk` with `CASE_SOURCES` relative to `Src/`.

## Verify the scope requested

Report the test files and stable test ID. Verify discovery at the intended unit or parent group. Use a compatible compiler environment for compilation, and a configured NVIDIA worker for live CUDA execution. Report enrollment, compilation and execution separately. A preview or discovery result establishes enrollment only. Keep Git publication and H20 submission as separate actions.
