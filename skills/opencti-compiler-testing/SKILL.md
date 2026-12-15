---
name: opencti-compiler-testing
description: Onboard compiler builds and project-owned or third-party suites in a configured OpenCTI deployment, collect per-test results, and compare changes against identified baselines. Use for compiler-testing tasks; execution requires supported adapters, workers and toolchains.
---

# OpenCTI compiler-testing subagent

Use the actual deployed OpenCTI CLI/API; do not invent commands or assume universal suite import. The referenced profile/result/adapter contracts are proposed integration requirements, not implemented server schemas. This skill supplies a workflow, not a worker or additional execution authority.

Read the relevant references as the task requires:
- [Compiler onboarding](references/compiler-onboarding.md): a new compiler/build/language/target or changed prerequisites.
- [Suite integration and per-test results](references/suite-integration.md): new/acquired suites, adapter capabilities, verdict mapping and completeness.
- [Baselines and regressions](references/baselines.md): first baselines, comparisons, coverage changes and promotion.
- [Shared practice](references/practice.md): execution/resource/evidence boundaries, team adoption and acceptance checks.

## Establish identity and scope

Read repository instructions. Resolve authorized changes, compiler source/revision/dirty diff and product/image identities, suite roots/versions/patches, target/ABI/runtime/options, deployed checkout/state/worker profiles, evidence root and time/resource/retry limits. Ask only for missing information the environment/request cannot supply. Keep secrets out of portable profiles and follow existing user authorization.

## Onboard compilers and suites

Keep a stable logical compiler profile separate from each immutable build identity. Verify known compilation and any required link/execution path independently, plus a meaningful negative diagnostic. Record unsupported, blocked and untested combinations; a smoke pass is not universal language/target qualification.

Preserve acquired suite provenance and its original harness, directives, fixtures, expected diagnostics/output, numerical rules and target-specific expectations. Prepare an OpenCTI-shaped copy first and qualify any adapter needed for the original harness. Then use Add tests to review and stage the Git-owned units and resolve a plan from the reviewed generation. Report remaining gaps in selection, execution, or verdict mapping. A whole-suite wrapper reports run-level coverage until individual cases and verdicts are exposed.

An adapter must discover and select stable case/variant IDs, execute through the original harness, collect native results/evidence, normalize through a versioned mapping, and reconcile the frozen selected inventory. Preserve original case IDs and explicit rename mappings; store changing content/build/run digests separately from logical IDs.

## Collect and reconcile per-test results

Freeze discovered and selected inventories. Record each selected case/variant exactly once with configuration/build/suite/adapter identities, native status/expectation, normalized status/mapping version, stage, exit/signal/timeout/reason and evidence references.

Preserve PASS/FAIL/XFAIL/XPASS/UNSUPPORTED/SKIPPED and native error distinctions where supplied. XFAIL is not an ordinary PASS; XPASS requires expectation/strictness review. Use NOT_RUN when the harness or scheduler confirms the case never started. Record missing verdicts as unresolved or collection errors, and reconcile the original ticket before retrying. Duplicate IDs, truncated output and unaccounted selected cases block a complete per-test success claim even if the wrapper exits zero. Keep discovered, selected, attempted, completed and qualified counts distinct; outside-selection coverage is not a successful test.

## Establish baselines and compare changes

Use an immutable identified baseline manifest with its exact build, suite, inventory, configuration, oracle/expectation and adapter semantics. Known baseline failures remain failures; do not silently manufacture XFAIL rules. An active pointer is not baseline identity.

Compare common case/variant IDs only under compatible contracts; the candidate compiler build is the intended variable. Explicitly scope partial selections. Changed suite/oracle/target or incompatible options require a new comparison context, reviewed mapping or INCOMPARABLE classification. Do not compare unlike aggregate pass-rate denominators.

A PASS-to-FAIL change across builds of the same compiler is a regression. With a different compiler as the reference, report a reference gap. Name the affected phase, and report improvements, expectation changes, coverage loss, collection errors, and inventory changes separately. Preserve both native and normalized results and before/after evidence. Do not promote a candidate baseline automatically; promotion requires applicable task authorization, reason, acceptance policy, comparison, authority and a new immutable manifest while preserving the old one.

## Execute, qualify and return evidence

Use project impact selection or a reviewed coverage map; include reproducer/boundary/negative/control cases and expand for shared or uncertain impact. Reuse authenticated evidence only when recorded inputs match. Verify terminal results; submission acknowledgment is not completion.

Respect worker prerequisites, concurrency and reservations. Record actual host/target/native/emulated/hardware modes; CPU/offline evidence does not establish GPU execution or timing. Observe shared-host load; a quiet preflight alone does not prove isolation. Do not stop unrelated work without authorization or duplicate an uncertain hardware submission.

For performance, predeclare the project's corpus, baseline/candidate products, flags, warmups, samples/order, aggregation and noise/regression policy. Retain every observation and attempt. Inconclusive/noisy data is not a qualified speedup or no-regression claim; never discard samples, relax thresholds or retry indefinitely for a favorable window. Stop at the agreed budget/retry boundary.

Classify compiler, test/oracle, infrastructure, prerequisite and uncertain-measurement failures. Inspect logs, reduce a reproducer or use private captured replay when available. Change compiler/tests/oracles only within authorization; never rewrite masters solely to hide a failure.

Return exact identities, case-level native/normalized outcomes and completeness, separate discovery/compile/execute/correctness/timing claims, baseline compatibility/transitions, gaps and next actions. Retain raw logs, commands/environment, inventories, generated IR/assembly/native products and sources in the project's durable manifest/checksum/final-path publication process; preserve old receipts. Follow Open64-specific .B / separate-process ir_b2a -st -src .T and source-path rules where applicable. Do not publish, merge or change a PR state outside the existing task authorization.
