# Baselines and regression management

Version 1.1 - December 14, 2026

## 4. Baselines and regression management

A baseline is an immutable, identified result/evidence manifest for a declared compiler build, suite version and execution configuration. It may contain known failures; those remain failures recorded in the baseline. Do not turn them into XFAIL expectations simply to obtain a green starting point.

### Establish a trustworthy comparison

Verify the compiler and adapter first, then run the agreed inventory/configuration matrix. Record known failures, unsupported cases, incomplete collection and unqualified measurements. A candidate comparison names the exact baseline manifest; an active baseline pointer is a convenience, never its identity.

Match common case/variant IDs under compatible suite, oracle, adapter, flags, target, ABI, and runtime settings. Compare two builds of the same compiler to track regressions. When using another compiler as the reference, report observed differences against that reference. Name the failed phase and qualify each claim against that phase. A scoped run reports the selected intersection and its partial coverage.

| Observed transition | Interpretation when contracts are comparable |
| --- | --- |
| PASS -> FAIL, same compiler | Regression in the failed phase. Retain diagnostics, a reproducer, and before/after evidence. |
| PASS -> FAIL, different reference compiler | Reference gap in the failed phase. Verify the oracle and the prerequisites. |
| FAIL -> PASS | Improvement against the prior build or reference. Confirm the oracle and exercised phase. |
| XFAIL -> XPASS | Unexpected success / expectation review. Apply the suite's strictness policy; do not silently rewrite the expectation or label it an ordinary PASS. |
| PASS -> skip/not-run/error | Coverage loss or infrastructure gap; distinguish it from a proven compiler miscompilation. |
| New / absent / changed case | Report added/newly covered, removed/renamed or incomparable cases explicitly; do not silently drop them from denominators. |

### Control baseline changes

Changed suite inputs, oracle, target or incompatible options require a new comparison context, versioned migration mapping or explicit INCOMPARABLE result. Do not compare aggregate pass rates from different selections as if they were identical coverage. Preserve raw and normalized results on both sides.

Baseline promotion is a separate, explicitly authorized action. Preserve the old manifest and record the reason, comparison, acceptance policy, reviewer/authority and new pointer. Never promote a failing candidate automatically to erase regressions. Performance baselines additionally require compatible frozen protocols/resources and qualified noise/uncertainty results.
