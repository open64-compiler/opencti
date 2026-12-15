# OpenCTI compiler testing standard

Version 1.1 - December 14, 2026

[PDF](../../output/pdf/compiler-testing-standard.pdf) | [Portable skill](../../skills/opencti-compiler-testing/SKILL.md) | [Skill ZIP](../../output/skills/opencti-compiler-testing.zip)

## OpenCTI compiler testing standard

From a new compiler and acquired suites to per-test regression evidence

A new compiler developer supplies a compiler and project-owned or third-party tests. The testing subagent establishes verified compiler and suite profiles, uses supported execution adapters, collects individual case results and compares compatible runs against immutable baselines. OpenCTI is the test-management and evidence system; the skill supplies the operating procedure.

| Owner | Responsibility |
| --- | --- |
| Developer / parent agent | Set the testing goal, provide the candidate build and delegate a bounded task. Own compiler changes and baseline promotion within the project's authorization. |
| Testing subagent | Onboard identities and prerequisites, select cases, use adapters/workers, reconcile per-case results, triage failures and return reproducible evidence. |
| OpenCTI / suite adapters | Use deployed catalog, launch, result and replay services. Preserve the original harness and expose supported case-level discovery and result mapping. |

### The new-developer journey

> Introduce compiler -> onboard suites -> verify per-test collection -> establish baseline -> test changes -> classify regressions -> retain evidence.

Manage all tests as an inventory with explicit support and coverage states. This does not mean every test can execute on every worker or every change must rerun the entire inventory. Keep compile-only, execution, numerical and performance claims separate.

### Status and scope of this design

Version 1.1 adds compiler onboarding, third-party suite integration, a per-test result contract and baseline/regression management. The companion skill implements instructions and references. Profile fields, adapter operations and report contracts below are proposed integration requirements, not a claim that a deployed OpenCTI API already accepts them.

Existing documented capabilities include test enrollment/discovery, compatible native-worker registration, configured H20 launch/reservation paths, results and captured-failure sessions. Availability depends on the deployment. No universal importer, new service, installation or live execution is delivered by this document.

Version 1.1 | December 14, 2026 | Agent-neutral practice; Codex installation is an example. This revision extends the initial workflow with onboarding and per-test baseline contracts.

## 1. Compiler onboarding

Input: a source checkout and build, or supplied compiler products, plus intended languages and targets. Output: a versioned compiler profile, an immutable tested-build identity, a prerequisite report and retained smoke evidence. A display name or --version string alone is insufficient.

| Profile field | Contract |
| --- | --- |
| Profile and build identity | Keep a stable logical compiler/profile ID. Record the exact revision, dirty diff, product/library digests or immutable image identity separately for each build. |
| Invocation | Record compiler/driver paths, working directory, argument vectors, language modes, optimization/debug options, environment and response-file inputs. Preserve the normal driver path. |
| Host and target | Identify host architecture/OS, target ISA/triple, ABI, data model, sysroot, linker/binutils and runtimes. Distinguish native, cross-compiled, emulated and hardware execution. |
| Dependencies and capability | Record plugins, auxiliary tools, supported modes and worker/toolchain profiles. A missing runtime blocks execution claims, not necessarily compilation. |
| Operational settings | Declare checkout/state/evidence locations, resource limits, reservations where required, time/retry budget and authorized mutation scope. Keep secrets outside shared profiles. |

### Verify before registering large suites

**1. Resolve identity.** Inspect the actual products and inputs. If a rebuild is authorized, record its source/options and resulting products; otherwise preserve the supplied build and identify gaps.

**2. Probe the claimed path.** Use a known source and expected result to check invocation and compilation. Check link and execution independently when required and available. Verify a known expected-diagnostic/negative case so a zero process exit cannot hide a broken oracle.

**3. Record readiness.** Mark each language/target/mode as verified, unsupported, blocked or not yet tested. Do not extrapolate one smoke result to all optimization levels, ABIs or target hardware.

**4. Freeze and reuse.** Associate the verified profile with the exact build identity and evidence. Revalidate affected prerequisites when products, dependencies, options or targets change; reuse authenticated evidence only when its recorded inputs still match.

Choose a deployed worker and qualify one test first. The [dashboard quickstart](https://github.com/open64-compiler/opencti/blob/master/doc/guide/web-dashboard-quickstart.md#test-your-own-compiler) covers Local Docker, Java dTM on ARM64, and a qualified local compile-only plan for a retained RISC-V case.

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

## 5. Execute, measure and retain evidence

### Run the smallest sound selection

Use the project's impact selector or reviewed coverage map, including reproducible failures, boundary/negative cases and baseline controls. Expand for uncertain or shared-service impact. Record reuse versus fresh execution. Submission acknowledgment is not completion; retain plan/run/reservation IDs and verify terminal outcomes.

Respect the compiler's phase, numerical and optimization contracts. Distinguish host compilation, target execution, emulation and hardware. Offline assembly or host-only results cannot establish GPU correctness or speed. Missing hardware remains blocked/unsupported for the corresponding claim.

### Resources and performance

Honor configured concurrency and reservations. Coordinate the entire measurement interval and record load before, during and after; a quiet preflight or informal promise alone does not prove isolation. Use deployed hardware reservation identities for recovery from uncertain submission rather than creating duplicate jobs.

Predeclare corpus, baseline/candidate products, flags, warmups, samples/order, aggregation, noise and regression limits. Keep every observation and attempt. A noisy or incomplete window is inconclusive under the declared policy; do not discard samples, relax limits or retry indefinitely for a favorable outcome. Preserve each repeat separately and stop at the agreed budget/retry boundary.

### Failure triage and evidence

Classify compiler, test/oracle, infrastructure, prerequisite and uncertain-measurement failures separately. Inspect the original harness output and expected/actual comparison; reduce a reproducer or use a private captured-failure session. Modify source/tests only within delegated authorization. Preserve genuine expected-behavior changes with semantic justification, never by silently rewriting masters.

Retain source/build/suite identities, exact commands/environment, inventories, native and normalized per-case records, baseline references, raw logs, comparisons, generated products and failure artifacts. Publish complete checksums/manifests to the project's durable review root and reopen/verify final-path evidence. Keep prior accepted receipts immutable.

Open64-specific trace work retains .B, separate-process ir_b2a -st -src .T, source at the DST pathname and requested phase traces. Other compilers use their own IR/evidence contracts. This practice introduces no compiler IR, dependency or option changes.

## 6. Adopt the skill and report the result

### Portable package and configuration

The repository skill and downloadable ZIP contain SKILL.md and focused references for onboarding, suite integration/results, baselines and shared testing practice. The editable design and PDF are generated from the same content. Configure the deployed OpenCTI checkout/state, suite roots, compiler/worker profiles and evidence root. Keep site credentials outside the package.

Install the complete skill folder in the location your coding agent scans. For Codex, use the personal ~/.agents/skills directory or the repository .agents/skills directory.

**From a checkout.** Set opencti_root to the absolute path to your OpenCTI checkout.

```sh
opencti_root=/absolute/path/to/opencti
mkdir -p "$HOME/.agents/skills"
ln -s "$opencti_root/skills/opencti-compiler-testing" \
  "$HOME/.agents/skills/opencti-compiler-testing"
```

**From the ZIP.** Download the [skill ZIP](https://raw.githubusercontent.com/open64-compiler/opencti/master/output/skills/opencti-compiler-testing.zip) and set skill_zip to its location. For a first install, extract the entire folder so SKILL.md and references stay together. For an update, review your existing skill before replacing it.

```sh
skill_zip="$HOME/Downloads/opencti-compiler-testing.zip"
mkdir -p "$HOME/.agents/skills"
unzip -n "$skill_zip" -d "$HOME/.agents/skills"
```

Users of the packaged laptop installation can get the ZIP and instructions from the [hosted compiler-testing guide](https://github.com/open64-compiler/opencti/blob/master/doc/guide/compiler-testing-standard.md).

### New-developer handoff

> Use the OpenCTI compiler-testing skill. Onboard this compiler and these project-owned and third-party suites, preserve their harness/oracle semantics, establish per-test inventory and result collection, and create a reviewed baseline. Then validate changes against that baseline. Report adapter/prerequisite gaps, regressions, improvements, coverage losses and retained evidence separately.

### Required return to the development agent

```text
Candidate: source/change set; compiler profile and product digests
Suites: upstream/version/patches; adapter and inventory identities
Run: selected IDs/configurations; worker; plan/run/reservation IDs
Cases: native + normalized status; completeness; claim stages
Baseline: manifest; comparable scope; per-case transitions
Summary: regressions | improvements | coverage losses | unknowns
Evidence: durable receipt, raw logs, artifacts and limitations
Next action: focused fix, adapter/prerequisite work, or completion
```

The same workflow can be used by one coding agent or a dedicated testing subagent. Follow existing authorization; this package does not install itself, provision workers, change a team's baseline, publish a PR or run live tests. An MCP interface is optional and is not supplied here.

## 7. Acceptance and implementation boundaries

### Pilot the complete lifecycle

**Compiler:** verify a known compilation, a required link/runtime path and an intentional negative diagnostic. Show which language/target combinations remain unsupported, blocked or untested.

**Third-party adapter:** preserve directives and native expectations; check deterministic discovery/selection and case IDs. Exercise PASS/FAIL/XFAIL/XPASS, skip/unsupported, timeout and interrupted output. Verify missing/duplicate results prevent a complete success claim.

**Baseline:** demonstrate PASS-to-FAIL, FAIL-to-PASS, unexpected success, coverage loss, newly covered cases and incompatible configurations. Verify old receipts survive promotion and no baseline is switched without task authorization.

**Evidence:** confirm build/suite identity, per-case source/log joins, final-path manifests, private replay and honest claim levels. Qualify performance handling separately under the project's frozen protocol and actual resource conditions.

| Delivered by v1.1 | Still requires deployment/integration work |
| --- | --- |
| Design, PDF and portable instructions | No universal third-party importer or new backend profile/result schema implementation is asserted. |
| Proposed profile/adapter/result contracts | Use existing supported services; implement and qualify missing adapters or persistence/comparison features in their owning components. |
| Document/format and scenario review | Live compiler onboarding, scheduler, harness adapter and baseline service acceptance must be exercised on the actual deployment. |

### Sources and operating references

OpenCTI: [README](https://github.com/open64-compiler/opencti/blob/master/README.md); [existing add-test skill](https://github.com/open64-compiler/opencti/blob/master/skills/opencti-add-test/SKILL.md); [CPU/H20 quickstart](https://github.com/open64-compiler/opencti/blob/master/doc/guide/web-dashboard-quickstart.md); [suite/wrapper contracts](https://github.com/open64-compiler/opencti/blob/master/doc/guide/adding-tests.md); [captured-failure sessions](https://github.com/open64-compiler/opencti/blob/master/doc/guide/debugging-sessions.md); [H20 reservations](https://github.com/open64-compiler/opencti/blob/master/tools/cti_reservation/README.md). Verify deployed interfaces when adopting.

Codex: [skill structure, discovery and invocation](https://learn.chatgpt.com/docs/build-skills); [skills and tool responsibilities](https://developers.openai.com/plugins/concepts/skills). Agent-neutral contracts above are design requirements, not framework API spellings. Version 1.1 reviewed December 14, 2026.
