# Third-party suites and per-test results

Version 1.1 - December 14, 2026

## 2. Third-party suite integration

Keep acquired suites in their original repositories or versioned archives. Preserve their harness, directives, expected outputs, diagnostic patterns, numerical policies and target-dependent expectations. OpenCTI manages registration and results through an adapter; the skill should not duplicate the harness's semantics.

| Suite profile | Required facts |
| --- | --- |
| Provenance | Suite ID, upstream location, revision/archive digest, local patches and prerequisite files. Preserve applicable distribution/license metadata when copying or sharing inputs. |
| Harness and adapter | Harness/version, adapter/version, entry points, discovery/selection capabilities and supported compiler/worker combinations. |
| Test contracts | Per-case flags, language/mode, fixtures, setup/teardown, timeouts, expected diagnostics/output/exit and numerical comparison rules. |
| Expectations and scope | Target-specific XFAIL/unsupported rules, selection filters, stable-ID/variant mapping, discovered inventory digest and expected selected set. |

### Two honest integration levels

**Suite-level wrapper.** An application wrapper or external command can report one suite invocation and its logs. Label it run-level coverage if the individual cases are not exposed. An overall success must not be presented as evidence that all internal cases passed.

**Per-test adapter.** Reuse a supported adapter or implement the missing boundary within authorization. A DejaGNU-, lit- or other harness-based suite may need such an adapter; do not assume its format is natively imported. Record discovery and verdict semantics explicitly.

### Prepare and enroll an external suite

**1. Prepare an OpenCTI-shaped copy.** Preserve the upstream revision, inputs, and verdict rules. For a custom harness, qualify an adapter for case selection and results.

**2. Review enrollment and qualify the staged unit.** Use [Add tests](https://github.com/open64-compiler/opencti/blob/master/doc/guide/adding-tests.md#review-git-enrollment-in-the-dashboard) to review a Git draft for one unit at a time. Resolve a plan from the staged generation and verify one case and its evidence before expanding coverage.

### Proposed adapter responsibilities

**Discover** cases and supported variants without requiring full execution; **select** the requested subset with stable IDs; **execute** through the original harness and configured worker; **collect** original per-case outputs/statuses; **normalize** with a versioned status mapping; **reconcile** against the frozen selected inventory; and retain replayable inputs/evidence.

Test the adapter with known success, failure, expected failure, unexpected success, unsupported/skip and interrupted/partial output. Preserve case-sensitive names. If required case-level export is absent, return an integration gap or a clearly labeled suite-level pilot, rather than claiming complete per-test management.

Use the deployed CLI or API to carry out the supported adapter operations.

## 3. Per-test results and completeness

A logical case ID should remain stable across compiler builds. Combine a suite namespace, original harness case identity and stable variant key; keep source-content digests and mutable build/run IDs in provenance fields. Preserve original IDs and a mapping for any intentional renames.

| Per-test record | Minimum content |
| --- | --- |
| Identity and scope | Suite/case/variant ID, run and attempt IDs, suite/adapter/inventory versions, and membership in the selected set. |
| Configuration | Compiler profile and product digests, host/target/ABI/runtime, relevant options, worker/toolchain and numerical/expectation policy. |
| Observed outcome | Original harness status and expectation, normalized status plus mapping version, stage, exit/signal/timeout and reason. |
| Evidence and claims | Command/stdout/stderr, expected/actual comparison, relevant IR/assembly/native products and receipt references; separate discovery, compile, execute, correctness and timing. |

### Preserve verdict semantics

Retain PASS, FAIL, XFAIL, XPASS, UNSUPPORTED, SKIPPED and native error/abort distinctions where the harness supplies them. Add explicit blocked, not-run or inconclusive reporting when appropriate. These are conceptual categories; retain the actual native spelling and map it without losing information. XFAIL is not an ordinary PASS, and XPASS needs expectation review under the suite's strictness policy.

### Reconcile before declaring success

Freeze the discovered and selected inventories. Account for each selected case/variant once in the reconciled summary and retain all raw attempts. Record NOT_RUN only when the harness or scheduler confirms the case never started. When execution is unknown or a verdict is missing, record an unresolved outcome or a collection error with its reason. Reconcile the original ticket and collect available output before retrying. Conflicting IDs or incomplete output prevent a complete success claim.

Distinguish discovered, selected, attempted, completed and qualified counts. Outside-selection cases are outside this run's scope; they are not successful tests or silently removed coverage. A job exit of zero cannot override missing or failing case records.

If a wrapper exits successfully with 95 verdicts for 100 selected cases, report five unresolved outcomes pending reconciliation. Mark any of those cases NOT_RUN once there is evidence they never started. These are proposed report statuses.
