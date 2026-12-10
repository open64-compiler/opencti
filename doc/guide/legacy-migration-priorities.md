# Recommended migration priorities and implementation plan

[Documentation home](index.md) | [47-finding audit](legacy-modernization-audit.md)

[Printable prioritized plan](../../output/pdf/legacy-migration-priorities.pdf)

Recommendation date: December 8, 2026. This plan evaluates the audit of source commit `15f5ffdcfa700d4be03692c2053108fc336281f4`, packaged in audit commit `e9d61d84974fbda11d9968489959f81861ea221e`. It is a proposed follow-on roadmap, not a claim that the modernization has restarted or that previously completed phases are incomplete. Phase letters A-E below identify new work packages, separate from the historical Phase 0-6 evidence.

## Recommendation

**Migrate 28 feature groups, retain 15 through external providers or utilities, and retire 4 after explicit disposition.** Prioritize dashboard continuity and reproducible failure investigation before adding more execution features. Do not translate the legacy tree file for file. Preserve its required contracts while replacing the responsibilities of the old Perl framework.

All recommendations are proposed. The original audit's 47 decision fields remain undecided. Neither this document nor the accompanying data authorizes production cutover, deletion of legacy components, repository conversion, baseline promotion or loss of existing dashboard actions.

- **Migrate:** OpenCTI owns the supported native contract, evidence and user workflow. The compiler, debugger or comparator executable may still be an external tool.
- **Retain externally:** a scheduler, host-management system, licensed suite, toolchain package or one-time utility owns the specialized behavior. OpenCTI owns a documented adapter, state/provenance, result ingestion and debugging access. This is not permission to strand users outside the dashboard.
- **Retire:** do not build the historical mechanism into the native core. First inventory real consumers; replace any required behavior or obtain an explicit owner retirement decision. Preserve old results and replay prerequisites.

External retention is not a loophole for permanent Perl dependence. A legacy Perl helper can remain in a pinned compatibility environment during transition. Before a campaign is declared Perl-free, replace that helper with an appropriate supported tool or Python implementation, or retire its contract explicitly. Vendor SDKs, GDB, compilers and the organizational scheduler can remain external without embedding their internals in CTI. Preserve any pinned historical runtime needed to reopen old failures, even if it contains Perl; it must not become a dependency of new native execution or the dashboard.

## Priority and scope

| Priority | Meaning | Findings |
| --- | --- | --- |
| P0 | Blocks switching an affected production campaign if the dashboard, triage, preservation or safe rerun contract is not met. Existing qualified native campaigns need not wait for unrelated features. | 10 |
| P1 | Core compiler-test and daily workflow coverage; deliver before broad adoption by campaigns that need it. | 19 |
| P2 | Useful or specialized capability; implement after an active user, representative suite and acceptance fixture are identified. | 14 |
| P3 | Proposed retirement; no native implementation by default, but no deletion without dependency review and owner disposition. | 4 |

No historical campaign archive or representative licensed suite was supplied. Site usage of vendor harnesses and old report formats remains unknown. Do not invent an adoption count or treat absence of supplied evidence as proof of disuse. Multi-worker scheduling qualification is triggered by an actual campaign requirement, such as multiple H20 nodes or queued CPU work; it is not a prerequisite for the existing laptop/Git pilot.

## User workflow that must remain intact

1. Find a failure in the run matrix or failure list. Keep campaign, run, test, attempt, compiler/options, result category and baseline context visible.
2. Open details to inspect raw and filtered diagnostics, source, generated files, compile/run/compare scripts, artifacts and expected-versus-actual results. Partial collection must show what is missing.
3. Choose **Open original failure** to create a new private debugging session. Open Terminal in the preserved Docker test directory with its saved environment; keep the standalone CLI and portable/offline path available.
4. Reconnect to an existing private session or open a second one. Session edits, recompilation, comparison and debugger use must not change original evidence, another session or an approved baseline.
5. Choose **Rerun** separately. Preview the selected cases and configuration, then create new attempt identities linked to the original. A click to debug must never submit or rerun a test implicitly.
6. Choose **Propose baseline** separately. Review differences and approval authority; promotion creates a new baseline version and leaves every captured attempt pinned to its original version.

The MacBook remains the native dashboard and evidence owner. Use it for plan/schema review, documentation and static/UI work. Actual compiler execution, Docker replay, core/debugger checks and GPU verification are assigned to the other verification computer and its authorized workers. A disconnected worker must not block browsing locally collected results. Local inability to reach the GPU is neither a passing runtime test nor grounds to remove GPU workflows.

## Release gates for every increment

- **G1 - Dashboard:** fixture identities, counts, categories, applied filters and run/attempt context reconcile; raw, partial, unknown and stale states stay visible. Required existing actions remain reachable through a working native or explicitly configured compatibility route.
- **G2 - Triage:** a captured failure opens from the dashboard and standalone CLI after original containers and source/baseline paths are removed. Its compile/run/compare phases reproduce the captured outcome with pinned tools, dependencies and environment. Two sessions remain isolated.
- **G3 - Evidence:** original source, generated state, scripts, raw outputs, tool versions, baseline and manifests remain immutable. Transfers verify content before cleanup; interruption, corruption, quota pressure and duplicate events cannot turn missing evidence into success.
- **G4 - Actions:** rerun, annotation, cancellation and baseline changes have explicit scope, durable identities and an audit trail. Preview matches the action; rule/baseline changes do not rewrite raw test verdicts.
- **G5 - Operations and rollback:** route only opted-in, qualified campaigns to each new capability. Exercise rollback to the prior provider without deleting new results, reverting evidence formats or merging attempts. Unknown provider state is displayed, not guessed.

Use existing FT01-FT19 fixtures as regression inputs where applicable, then add representative active-suite fixtures. The prior evidence is a reference, not a substitute for verification of changed code. Physical Mac-sleep, inaccessible remote/GPU and unavailable licensed-tool checks remain pending until exercised on the designated systems. Preserve a valid original attempt even when replay prerequisites are unavailable and provide a named recovery path.

No cutover should rely on a fake successful button or an assumed live legacy service. If a compatibility service is configured, keep the working action reachable until replaced. If it is unavailable, retain artifact/standalone access and display the unavailable action clearly; do not claim full parity for that campaign.

## Recommended dispositions for all 47 findings

The primary disposition is assigned per audit group. The recommendation column describes mixed cases, such as migrating a cancellation contract while retiring dTM server handoff. Phase identifies the main implementation work, not the point at which an existing workflow may disappear.

### Harness

| ID | Functionality | Priority | Recommendation | Phase | Scope and reason |
| --- | --- | --- | --- | --- | --- |
| [LG01](legacy-modernization-audit.md#lg01) | Full option language and selection semantics | P1 | migrate | B | Implement declarative hierarchy, selectors, qualifiers and provenance. Offer a separate conversion/preview tool for dynamic .opt files; retain trusted legacy evaluation only for opted-in compatibility campaigns. |
| [LG02](legacy-modernization-audit.md#lg02) | Multi-iteration tests and per-iteration controls | P1 | migrate | D | Add named iteration graphs with per-iteration inputs/options/artifacts. Do not model PGO training and use as anonymous repeat counts. |
| [LG03](legacy-modernization-audit.md#lg03) | Regression hooks and shared auxiliary modules | P0 | migrate | B | Add versioned regression hook and auxiliary-build contracts with argv, working directory, environment, declared dependencies and generated outputs. Preserve current application/script contracts. |
| [LG04](legacy-modernization-audit.md#lg04) | Compiler diagnostic golden files and error filters | P1 | migrate | B | Implement compile/link diagnostic oracles, qualified error masters, filters, opt-level gating and explicit compile-exit policy. Keep expected diagnostic rejection distinct from compiler crashes. |
| [LG05](legacy-modernization-audit.md#lg05) | Custom runtime comparison and ordered filters | P0 | migrate | B | Add a comparator/filter plugin contract with versioned configuration, declared tool dependencies and ordered transformations. Port comparators used by initial campaigns first. |
| [LG06](legacy-modernization-audit.md#lg06) | Automatic compiler triage and keep-directory generation | P1 | migrate | B | Orchestrate automatic compiler triage in Python through compiler-specific plugins; preserve supported keep files, generated triage commands and budget outcomes. Keep manual session opening available throughout. |
| [LG07](legacy-modernization-audit.md#lg07) | Core-file collection and core-based result checks | P0 | migrate | B | Add opt-in per-worker core capture and postmortem metadata with size/retention limits; always retain signal status even when a core is unavailable. |
| [LG08](legacy-modernization-audit.md#lg08) | Full Fortran and assembler test profiles | P1 | migrate | D | Add required Fortran application/module and assembler profiles. Keep language discovery separate from compiler selection; preserve new DSL adapter interfaces. |
| [LG09](legacy-modernization-audit.md#lg09) | General compiler and execution-platform profiles | P1 | migrate | B | Replace implicit single-image assumptions with declared toolchain/worker profiles and capability checks. Start with current Open64 Linux CPU and GPU/DSL paths; add other targets only when a real campaign needs them. |
| [LG10](legacy-modernization-audit.md#lg10) | Shared-library targets and legacy linker selection | P1 | migrate | D | Add explicit executable/shared-object/direct-link recipes for active tests, including separate linker argv and expected-failure semantics. |
| [LG11](legacy-modernization-audit.md#lg11) | Full suite environment and resource settings | P0 | migrate | B | Introduce typed environment and resource profiles with per-phase limits. Replace hard pilot caps through reviewed settings; save required variables and referenced dependencies without retaining credentials. |
| [LG12](legacy-modernization-audit.md#lg12) | Large suites, datasets and artifact streams | P0 | migrate | B | Introduce manifest-driven large inputs and resumable content-addressed artifact transfer with quotas and retention. Preserve small-packet support. |
| [LG13](legacy-modernization-audit.md#lg13) | Native submission of link-rich and case-sensitive trees | P0 | migrate | B | Support logical case-sensitive path identities, executable modes and declared symlink closure in native enrollment, packets and outputs. Materialize case pairs on a compatible filesystem or Docker volume. |
| [LG14](legacy-modernization-audit.md#lg14) | Custom unit drivers and external UTM delegation | P2 | retain externally | D | Retain active UTM/custom drivers as explicitly provisioned external adapters. Do not port an entire external test manager into OpenCTI. |

### Specialized tests

| ID | Functionality | Priority | Recommendation | Phase | Scope and reason |
| --- | --- | --- | --- | --- | --- |
| [LG15](legacy-modernization-audit.md#lg15) | SPEC speed/rate and real-hardware performance campaigns | P2 | retain externally | D | Keep SPEC runners, licensed data and hardware-specific performance setup outside the core; integrate immutable plans, measurements and evidence through an adapter. |
| [LG16](legacy-modernization-audit.md#lg16) | Cycle and initiation-interval performance oracles | P2 | migrate | D | Implement small cycle/II metric plugins only for active compiler campaigns; retain measured values, threshold policy and raw source data. |
| [LG17](legacy-modernization-audit.md#lg17) | DWARF, debug strings, line tables, macros and unwind checks | P2 | retain externally | D | Use standalone debug-format/unwind validators owned with the toolchain; OpenCTI pins their versions and interprets a structured result contract. |
| [LG18](legacy-modernization-audit.md#lg18) | Debugger-driven variable/symbol tests and simulator testing | P2 | retain externally | D | Keep GDB assertion suites and any still-supported simulator in toolchain-owned packages; provide an adapter rather than embedding debugger/simulator internals. Interactive debugger attachment remains an earlier mandatory gate. |
| [LG19](legacy-modernization-audit.md#lg19) | ABI, codegen .z and disassembly harnesses | P2 | retain externally | D | Keep ABI/codegen/disassembly harness packages external and versioned; migrate only the collector/invoker/result boundary needed by active suites. |
| [LG20](legacy-modernization-audit.md#lg20) | Commercial suite support adapters | P2 | retain externally | D | Keep commercial suites, SDKs and their licensed support packages outside the core repository. Register provider requirements and port only active glue. |
| [LG21](legacy-modernization-audit.md#lg21) | Unicomp Fortran collectors and result interpretation | P2 | retain externally | D | Retain Unicomp collection and oracle packages only where a site runs them, behind a declared script-suite provider. |
| [LG22](legacy-modernization-audit.md#lg22) | Profile-guided optimization and flow-data lifecycle | P1 | migrate | D | Add a native profile-training/collection/use workflow with pinned profile objects, compiler revision and compatibility metadata. Keep instrumentation tools themselves external. |
| [LG23](legacy-modernization-audit.md#lg23) | IR-to-C round trips and runtime-checking protocols | P2 | retain externally | D | Keep IR2C and runtime-checker programs as external toolchain adapters; standardize their phase graph and evidence contract rather than rewriting the tools. |
| [LG24](legacy-modernization-audit.md#lg24) | CodeAdvisor and specialized compiler report checks | P3 | retire | E | Do not build new HP CodeAdvisor/.dotS/.dotout-specific native features by default. Retire after confirming no active campaign; an identified user can instead retain an external report adapter. |

### Scheduling and operations

| ID | Functionality | Priority | Recommendation | Phase | Scope and reason |
| --- | --- | --- | --- | --- | --- |
| [LG25](legacy-modernization-audit.md#lg25) | General distributed CPU unit scheduling | P1 | retain externally | D | Use the organizational batch scheduler for CPU/GPU placement, queue policy and priorities. OpenCTI owns job identity, submission/collection/cancellation adapters and dashboard state, not a new dTM scheduler. |
| [LG26](legacy-modernization-audit.md#lg26) | Machine pools, health and administrative controls | P1 | retain externally | D | Keep host inventory, health and enable/disable authority in the scheduler or host-management system. Preserve CTI dashboard status and required named operator actions through that provider. |
| [LG27](legacy-modernization-audit.md#lg27) | Group/user cancellation, rescheduling and server handoff | P1 | migrate | D | Implement user/group run selection, cancel and resubmit semantics with durable lineage; delegate queue operations externally. Retire dTM foreground/background-server handoff after rollout. |
| [LG28](legacy-modernization-audit.md#lg28) | General performance reservation policies | P1 | retain externally | D | Delegate exclusive hardware allocation and fairness to the batch scheduler; generalize resource-profile inputs rather than reproducing dTM performance locks. |
| [LG29](legacy-modernization-audit.md#lg29) | Historical runtime ordering | P3 | retire | E | Do not reproduce the dTM median-runtime longest-first algorithm by default. Retain duration measurements for users and let the external scheduler own placement. |
| [LG30](legacy-modernization-audit.md#lg30) | Full campaign schedule configuration | P1 | migrate | C | Extend declarative campaigns/schedules with plan identity, resource/profile selection and documented retry policy. Let an external timer trigger durable due-run dispatch. |
| [LG31](legacy-modernization-audit.md#lg31) | Completion and administrative email | P2 | retain externally | C | Expose durable completion/collection/operator events and hand delivery to organizational email/webhook infrastructure. Keep transport credentials outside captured test environments. |

### Enrollment and baselines

| ID | Functionality | Priority | Recommendation | Phase | Scope and reason |
| --- | --- | --- | --- | --- | --- |
| [LG32](legacy-modernization-audit.md#lg32) | Non-Git source-control workflows | P3 | retire | E | Keep Git as the native repository authority; do not add native SVN/RCS/ClearCase backends. Retain any still-authoritative site repository externally until an explicit conversion/cutover. |
| [LG33](legacy-modernization-audit.md#lg33) | General remaster and golden-file approval | P1 | migrate | C | Implement general golden-file proposal/diff/review/approval with source-control authority, expected baseline digest and immutable baseline versions. Cover both diagnostic and runtime output. |
| [LG34](legacy-modernization-audit.md#lg34) | Interactive test enrollment form | P2 | migrate | C | Build a guided enrollment UI over the existing reviewed Git adoption API after CLI/API contracts are stable. |

### Dashboard

| ID | Functionality | Priority | Recommendation | Phase | Scope and reason |
| --- | --- | --- | --- | --- | --- |
| [LG35](legacy-modernization-audit.md#lg35) | Full legacy run-matrix controls and presentation | P0 | migrate | A | Preserve matrix counts, run/group/options context, result navigation and meaningful status/color cues. Carry forward used menu/view controls; phase decorative site preferences after core parity. |
| [LG36](legacy-modernization-audit.md#lg36) | Legacy setup/stale/cache-administration states | P0 | migrate | A | Represent queued/running/collecting/partial/stale/unavailable/recovery states natively. Replace executable cache-rebuild semantics with safe projection recovery and explicit import diagnostics. |
| [LG37](legacy-modernization-audit.md#lg37) | Cumulative campaign timing and elapsed-time reports | P2 | migrate | C | Add cross-campaign elapsed/phase/queue/collection timing with explicit units, clock provenance and unknown values. |
| [LG38](legacy-modernization-audit.md#lg38) | Legacy bucket/filter/order combinations | P1 | migrate | C | Add reviewed bucket/filter/priority combinations and stable pagination for active failure-analysis workflows. |
| [LG39](legacy-modernization-audit.md#lg39) | Normalized-message and independent-schedule comparisons | P1 | migrate | C | Implement versioned failure signatures and explicit cross-run/campaign comparison scopes. Preserve raw messages alongside normalized ones. |
| [LG40](legacy-modernization-audit.md#lg40) | Known-failure rules that match future attempts | P1 | migrate | C | Add reviewed reusable known-failure rules with version, scope and provenance. Retain exact-attempt annotations as a separate mechanism. |
| [LG41](legacy-modernization-audit.md#lg41) | Bulk known-failure maintenance and cross-schedule import | P1 | migrate | C | Add bulk preview/apply/undo and bounded import of known-failure annotations/rules, using explicit case/run mapping and revision checks. |
| [LG42](legacy-modernization-audit.md#lg42) | Legacy ASCII/bucket report formats | P2 | retain externally | C | Provide read-only export/conversion adapters only for confirmed external consumers. Do not duplicate every awk-era format in the dashboard. |
| [LG43](legacy-modernization-audit.md#lg43) | File tail/filter/refresh and alternate-master inspection | P0 | migrate | A | Add evidence-scoped streaming/tail/filter/refresh, compare views and alternate-master inspection where authorized. Preserve artifact download and standalone access. |
| [LG44](legacy-modernization-audit.md#lg44) | Full start/rerun selection and override workflow | P0 | migrate | C | Add selected-case rerun preview and launch with validated plan/resource overrides. Keep Open original failure distinct from Rerun and Promote baseline. |
| [LG45](legacy-modernization-audit.md#lg45) | General web command execution | P3 | retire | E | Retire the arbitrary web-command endpoint after enumerating its used actions and replacing required ones with named, validated operations. Never add it to the new service. |

### Migration and maintenance

| ID | Functionality | Priority | Recommendation | Phase | Scope and reason |
| --- | --- | --- | --- | --- | --- |
| [LG46](legacy-modernization-audit.md#lg46) | General historical campaign/log import | P2 | retain externally | E | Treat production historical import as a separate read-only migration utility when an archive becomes available. Keep old archives/viewers accessible; do not recreate an executable legacy cache engine. |
| [LG47](legacy-modernization-audit.md#lg47) | Global temporary-directory and legacy daemon maintenance | P1 | retain externally | B | Keep global /tmp sweeping and daemon supervision with host administrators. Extend native retention only for OpenCTI-owned objects, sessions and confirmed worker scratch. |

## Phased implementation plan

The dependency order is **A, then B, then C and selected D work, then E per campaign**. C and D can advance independently after their prerequisites pass. A site can adopt an already-qualified subset without waiting for optional vendor suites. No calendar dates are promised before active-suite selection and verification capacity are agreed.

### A - Lock dashboard and failure-access continuity

**Findings:** LG35, LG36, LG43. **Primary roles:** dashboard/API maintainer and failure-session maintainer; creator reviews acceptance.

Create one continuity fixture pack covering compile, runtime and comparison failures; expected failure; partial/cancelled/unknown runs; annotation history; and available native/legacy captures. Freeze expected run/attempt identities and count/filter behavior. Preserve matrix-to-details-to-Terminal navigation, artifact downloads, standalone CLI access and explicit prerequisite recovery. Add native states for stale/incomplete/recovery rather than recreating executable Perl cache files.

Keep file navigation and Terminal opening as separate explicit actions. Add artifact-scoped log tail/filter/refresh and baseline comparison without accepting arbitrary server filesystem paths. Use meaningful existing colors/status labels; put decorative preferences behind functional parity.

**Exit gate:** G1 and G2 pass on the applicable retained cases; unavailable-worker and missing-prerequisite controls retain artifact access; no raw failure is hidden by annotation or incomplete collection. Establish the current baseline before changing execution recipes.

### B - Complete the reusable execution and evidence contracts

**Findings:** LG01, LG03-LG07, LG09, LG11-LG13, LG47. **Primary roles:** Python controller/worker maintainer and toolchain maintainer; verify on the designated other computer.

Deliver in small dependency-ordered slices:

1. Worker/toolchain profiles, explicit compatibility checks, saved environment and configurable phase/resource limits (LG09, LG11).
2. Manifest-based source/dependency/generated-file preservation, logical case-sensitive paths and symlink closure; resumable large-object collection and quota handling (LG12, LG13). Host cleanup retains its external ownership (LG47).
3. Comparator/filter plugins with pinned inputs, original baselines and raw/transformed output (LG05).
4. Hook/auxiliary build graphs and declarative option/selection semantics with provenance (LG03, LG01).
5. Compile/link diagnostic comparison and expected-failure semantics (LG04).
6. Opt-in bounded core capture with matching binary/symbol/library closure (LG07).
7. Optional automatic compiler triage and compiler keep-file plugins, preserving private derivative outputs (LG06).

Profiles describe commands, tool versions, required interpreters/libraries, environment, work directory, phase graph, target/capabilities, resource limits and debugging requirements. Files and tools are either preserved or identified as a named reprovisionable prerequisite; mutable host paths alone are insufficient provenance. Do not silently fall back to a different image/compiler when a captured prerequisite is unavailable.

**Exit gate:** compile/runtime/compare failure outcomes replay after container deletion, mount relocation and dependency changes; original baseline promotion has no effect; overlapping sessions are isolated; incompatible workers, missing dependencies, cancellation/loss and storage pressure preserve available evidence. All configured output limits and incomplete collections are visible. G1-G5 pass for the opted-in campaign.

### C - Finish daily dashboard, rerun and review workflows

**Findings:** LG30, LG31, LG33-LG34, LG37-LG42, LG44. **Primary roles:** dashboard/API maintainer and source/baseline authority owner.

Prioritize selected-case rerun preview/launch (LG44), then normalized signatures and explicit comparison scope (LG39), reusable known-failure rules (LG40), and bulk annotation preview/apply/undo (LG41). Keep annotations and matching-rule revisions separate from raw verdicts and immutable evidence.

Implement general baseline proposal/diff/review/publication with expected-version checks (LG33). Add declarative campaign/schedule fields without arbitrary web commands (LG30). Add enrollment wizard and timing/report controls once the underlying APIs and data semantics are stable (LG34, LG37, LG38). Keep message delivery and legacy-format conversion as external providers (LG31, LG42); surface their failures separately from test status.

**Exit gate:** dashboard preview exactly matches rerun selection and effective plan; new attempts are linked; known-failure matching is explained and reversible; concurrent edits/approvals are detected; promotion cannot alter historical failures; filters/counts/export membership reconcile. No implementation of annotations or normalization may reclassify an unavailable or partial raw outcome as a pass.

### D - Qualify languages, multi-pass tests and external providers

**Findings:** LG02, LG08, LG10, LG14-LG23, LG25-LG28. **Primary roles:** suite/toolchain owner and scheduler administrator, supported by adapter maintainer.

First qualify native iteration/PGO, Fortran modules/applications and linker/assembler profiles against active compiler requirements (LG02, LG08, LG10, LG22). Add cycle/II plugins only if an active campaign requires them (LG16). Keep each iteration and its profile inputs independently identifiable and replayable.

Next generalize the existing scheduler adapter only when multiple workers or queued CPU work are required (LG25-LG28). Preserve dashboard job/group visibility, cancel/resubmit lineage and resource-release status. Delegate placement, host maintenance, fairness and exclusive reservations to the organizational scheduler; avoid rebuilding the Java dTM server architecture in Python.

Qualify each active external provider separately: UTM/custom drivers, SPEC, debug-format or debugger suites, ABI/codegen, commercial suites, Unicomp, and IR2C/runtime-checker packages (LG14, LG15, LG17-LG21, LG23). Provider packages declare version, license/prerequisites, commands, inputs, expected result mapping and replay closure. Rewrite Perl glue only when it is required by the accepted provider contract.

**Exit gate:** one representative failing case and valid control per selected provider/language replay independently. Remote scheduler qualification includes concurrent allocation, lost connection, duplicate submission/collection, cancellation, expiry and actual resource release. GPU and physical sleep tests run on the authorized verification systems; neither is claimed from MacBook mocks. Unsupported optional providers remain unavailable without blocking unrelated qualified campaigns.

### E - Cut over per campaign and retire mechanisms carefully

**Findings:** LG24, LG29, LG32, LG45 and optional historical import LG46; retire dTM-specific handoff/daemon internals from LG27/LG47 only after their consumers move. **Primary roles:** project creator/reviewer, site campaign owner and operator.

For every campaign, record required findings, current/new providers, repository authority, retained runtime prerequisites, passed acceptance evidence, known exclusions and rollback route. Shadow the candidate recipe against the same pinned input plan in isolated workspaces; reconcile results and evidence, then opt in a limited campaign. Exercise rollback before expanding the default. Keep old result viewers and old capture prerequisites available throughout their agreed retention period.

Do not build native CodeAdvisor-era features, longest-first dTM ordering, non-Git SCM backends or a generic web-command endpoint by default. If real usage appears, retain a declared external adapter or migrate the specific contract before retiring the old action. Disable the generic command endpoint only after active named actions have replacements or explicit retirement decisions.

Historical ingestion remains a separate read-only utility until a real archive is supplied (LG46). Reconcile a supplied archive before declaring it migrated; never fabricate historic counts or discard unsupported records. No archive is currently available, so new operation need not wait for this optional import, but history parity remains unverified.

**Exit gate:** owner/creator accepts each applicable disposition; G1-G5 and the rollback exercise are recorded for the exact campaign/plan/runtime; old failed attempts still open; no active suite requires unaccounted-for Perl; unused services can be removed without deleting evidence or breaking baseline/source authority.

## First implementation increments

1. **Continuity fixtures and dashboard actions:** freeze the run/failure navigation and preservation checks from A. No execution default changes.
2. **Explicit worker/resource/environment profiles:** replace silent pilot assumptions and add capability errors without breaking current qualified profiles.
3. **Complete evidence manifests and collection:** support required source/dependency/link/generated-file closures and large objects with retry/integrity/retention gates.
4. **Comparator/filter contract:** migrate the first active comparison chain and prove compare-only replay against its original baseline.
5. **Hook/auxiliary build contract:** migrate the first active module/hook dependency graph and prove isolation.

After these foundations, diagnostics/core capture and selected-case reruns are the next delivery priorities. This ordering addresses the most consequential execution restrictions without delaying dashboard visibility. Each increment needs both the relevant failure fixture and a working control, with deliberate unsupported/unavailable cases; a happy-path demo alone cannot satisfy its gate.

## Review and implementation ownership

Use the project creator as the peer reviewer, consistent with the earlier review preference. Assign named implementation owners for controller/worker, dashboard, toolchain/suites and site scheduling before execution; role names here are proposed responsibilities, not claims that particular peers have accepted work.

The [machine-readable recommendations](../audits/legacy-migration-recommendations.json) map every finding to its proposed disposition, priority, phase, prerequisites and acceptance condition. Review P0/P1 first, then ask each site to identify active P2 providers and any consumer of the four proposed retirements. Preserve approved dispositions and qualification evidence in the campaign record. The original audit remains a dated factual baseline.

This update is planning/documentation only. It performs no compiler, Docker, runtime or GPU verification and changes no framework defaults, original evidence or private sessions.

## Rebuilding the PDF

With ReportLab installed, run `python3 -B doc/tools/build_audit_pdf.py --document priorities` from the checkout root. This renders this Markdown plan to `output/pdf/legacy-migration-priorities.pdf`, preserving hyperlinks and bookmarks. The six-column web tables become individual recommendation cards for legible printing; every ID, title, priority, disposition, phase and scope statement is retained. The default command without `--document priorities` continues to generate the original audit PDF. ReportLab is an optional documentation dependency, separate from the framework and standard HTML documentation build.

## B13 campaign retirement ledger

Fill in the site record for each deployed campaign before changing a
dependency. The project creator reviews the disposition. The campaign owner,
cutover operator and rollback operator are site assignments.

| Finding | Consumers to verify with the site | Replacement and retained material | Cutover owner / rollback owner | Production disposition |
| --- | --- | --- | --- | --- |
| [LG24](legacy-modernization-audit.md#lg24) CodeAdvisor reports | Compiler suites using HP CodeAdvisor hooks, dot-file checks, or scripts consuming those reports | Save representative reports and the legacy image. If still used, hand the report contract to the toolchain owner for an external adapter and compare it with a frozen oracle. | Compiler suite owner / toolchain operator | Awaiting site inventory and named owners |
| [LG29](legacy-modernization-audit.md#lg29) Historical runtime ordering | Campaigns depending on median-runtime longest-first placement or its runtime cache | Keep past runtime records and use monotonic native durations for inspection. The site scheduler owns CPU placement and fairness. Compare campaign completion and workload coverage before switching. | Campaign scheduler owner / scheduler operator | Awaiting site inventory and named owners |
| [LG32](legacy-modernization-audit.md#lg32) Non-Git source control | SVN, RCS and ClearCase users who enroll, remaster or retrieve tests | Preserve authoritative revision history with the repository custodian. Validate reviewed Git adoption on a disposable target where migration is approved. Preserve the old revision mapping for rollback. | Repository custodian / source-control operator | Awaiting site inventory and named owners |
| [LG45](legacy-modernization-audit.md#lg45) General web command endpoint | Bookmarks, scripts and site workflows invoking the legacy CGI | Map each required operation to an authorized named action for submit, replay, adoption, or retention. Preserve the consumer list and route configuration before retiring a deployment route. | Dashboard owner / web deployment operator | Awaiting site inventory and named owners |
| [LG47](legacy-modernization-audit.md#lg47) Host cleanup and daemon maintenance | Root cron, shared temporary directories, scheduler sockets, and legacy dTM service or log scripts | Use scoped OpenCTI retention and provider-owned scratch cleanup. Keep host service management with the site operator. Preserve host policies and ownership mappings in the site runbook. | Host service owner / site operator | Awaiting site inventory and named owners |

For each campaign, record the campaign ID and owner, the observed consumers
and last use, the approved replacement and its validation receipt, the
dated cutover approval, and the named rollback operator with tested restore
steps. Export the campaign's retained plans and replay prerequisites before
switching the route. Keep the previous configuration or authoritative archive
available under the site's access controls until the rollback window closes.

The isolated qualification campaign uses exact native plans, the named
Results and Submit tests routes and a private evidence store. Its rehearsal
verified that the retained plan and results remained readable, the legacy CGI
path returned 404 on the modern dashboard, and the journal stayed intact.
Legacy source files remained present. This verifies the local boundary and
leaves production retirement decisions with each site. [Reproduction and evidence](../../validation/cutover-b11-b13/README.md).
