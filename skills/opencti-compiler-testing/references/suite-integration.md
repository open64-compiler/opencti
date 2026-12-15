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

### Proposed adapter responsibilities

**Discover** cases and supported variants without requiring full execution; **select** the requested subset with stable IDs; **execute** through the original harness and configured worker; **collect** original per-case outputs/statuses; **normalize** with a versioned status mapping; **reconcile** against the frozen selected inventory; and retain replayable inputs/evidence.

Test the adapter with known success, failure, expected failure, unexpected success, unsupported/skip and interrupted/partial output. Preserve case-sensitive names. If required case-level export is absent, return an integration gap or a clearly labeled suite-level pilot, rather than claiming complete per-test management.

These are design responsibilities, not new executable subcommands or endpoint names. Use the actual deployed CLI/API and its authorization; no universal adapter implementation is supplied in this package.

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

Freeze discovered and selected inventories before execution. Account for every selected case/variant exactly once in the reconciled result set. A missing record becomes explicit NOT_RUN or collection error with a reason; duplicate IDs, malformed/truncated records and unaccounted selection prevent a complete per-test success claim. Keep raw records; do not fabricate a harness verdict.

Distinguish discovered, selected, attempted, completed and qualified counts. Outside-selection cases are outside this run's scope; they are not successful tests or silently removed coverage. A job exit of zero cannot override missing or failing case records.

Illustration: 100 selected cases, 95 collected verdicts and a successful wrapper exit still leave five cases unaccounted. Return an incomplete collection with five explicit unresolved/not-run entries, not a 100-test PASS. The report contract is a proposed integration boundary, not a new OpenCTI wire schema.
