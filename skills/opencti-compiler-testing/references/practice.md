# OpenCTI compiler testing: shared practice

Version 1.1 - December 14, 2026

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

OpenCTI: [README](https://github.com/open64-compiler/opencti/blob/master/README.md); [existing add-test skill](https://github.com/open64-compiler/opencti/blob/master/skills/opencti-add-test/SKILL.md); [Test your own compiler](https://github.com/open64-compiler/opencti/blob/master/doc/guide/web-dashboard-quickstart.md#test-your-own-compiler); [suite/wrapper contracts](https://github.com/open64-compiler/opencti/blob/master/doc/guide/adding-tests.md); [captured-failure sessions](https://github.com/open64-compiler/opencti/blob/master/doc/guide/debugging-sessions.md); [H20 reservations](https://github.com/open64-compiler/opencti/blob/master/tools/cti_reservation/README.md). Verify deployed interfaces when adopting.

Codex: [skill structure, discovery and invocation](https://learn.chatgpt.com/docs/build-skills); [skills and tool responsibilities](https://developers.openai.com/plugins/concepts/skills). Agent-neutral contracts above are design requirements, not framework API spellings. Version 1.1 reviewed December 14, 2026.
