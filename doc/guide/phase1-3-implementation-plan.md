# Phase 1-3 implementation plan

[Documentation home](index.md) · [Modernization roadmap](modernization-plan.md) · [Phase 0 readiness](phase0-readiness.md)

## Decision and evidence baseline

Peer-review revision: November 13, 2026. This plan specifies 19 proposed implementation pull requests after a preparation decision, G00. It translates the modernization roadmap into reviewable changes, owners, dependencies and executable acceptance objectives. Milestone IDs are planning identifiers, not existing GitHub pull request numbers. None of the new product APIs, commands or acceptance results described below is claimed to exist already.

The evidence baseline is commit `c6e06a80c7ddb75587ec91d2d3c7b971250b9f7f`, proposed in [PR #17](https://github.com/open64-compiler/opencti/pull/17). The technical Phase 0 package was merged into `master` in `e282fb4`. Formal creator signoff was pending at the planning baseline. Merge and peer signoff are separate decisions. Reconfirm both before authorizing a production route or campaign cutover.

The retained [closeout record](../../validation/phase0/evidence/closeout-001/summary.json) records 29 successful commands, including 185 Python tests, JavaScript checks and 43 generated documentation files at that baseline. Seven additional auditor tests reject fabricated approval/coverage claims. Those results characterize reference tools and fixtures; they do not qualify the native components proposed here. Adding this guide changes the generated-document count; retain the original record unchanged.

Evidence that drives implementation:

| Input | Established reference and implementation consequence |
| --- | --- |
| [Measured reader/CGI corpus](../../validation/phase0/README.md#generate-a-new-measured-dashboard-reference) | Two synthetic campaigns, each with five stable test IDs and previous/current histories. Previous: 5 tests, 3 passes, 2 failures. Current: 5, 2, 3, including 1 known and 2 unknown failures. Aggregate current failures: 6/10; previous: 4/10. A derived partial log exposes negative unknown counts. |
| [Discrepancy register](../../validation/phase0/discrepancies.json) | Ten observed gaps, P0-D01 through P0-D10, remain traceable. Replacement behavior needs explicit tests and reviewed dispositions; preserve raw legacy observations. |
| [Versioned design contracts](../../validation/phase0/contracts/README.md) | Ten proposed JSON Schema records with 24 structural/cross-field tests. Adopt/version these records deliberately; build the transport, persistence and semantic checks around them. |
| [Adoption fixtures](../../validation/phase0/adoption-fixtures.json) | SA01-SA07 have specifications and some observed legacy subsets. Native enrollment, full group/override discovery and live SVN/bridge publication remain acceptance work. |
| [Runtime inventory](../../validation/phase0/runtime-inventory.json) | Native Linux ARM64 reference workers and an emulated AMD64 Open64 CPU lane exist. Historical campaigns, a compatible remote GPU worker, organization services and vendor/UTM environments are unavailable or unqualified. |
| [Session CLI acceptance](../../validation/session-cli/README.md) and [dashboard access acceptance](../../validation/dashboard-session/README.md) | Existing restricted sessions and browser-to-Terminal handoff are reusable assets. Preserve `cti-session/v1`, private workspace isolation and verified identity bindings. Product bundle/mount/completeness views still need implementation. |
| [Coverage catalog](../../validation/phase0/coverage.json) | Preserve all 38 feature IDs and 16 dashboard scenarios. A completed subset does not retire an entire legacy workflow. |

## Ownership and working rules

Each milestone has an accountable implementation role and a required reviewer. Named human assignments are pending; the table assigns responsibility without inventing people. Codex can prepare code, fixtures and review artifacts under maintainer direction. That does not appoint an operational service owner or grant peer approval.

| Role | Accountable responsibility | Assignment and review |
| --- | --- | --- |
| M - Maintainer | Priorities, named owners, compatibility scope, release and campaign-route decisions | Current project maintainer; record the GitHub handle at G00 |
| R - Results/API lead | Record model, ingestion, SQLite migrations, counts, history and query contracts | Named implementer pending; Codex may prepare changes; review by M and T |
| D - Dashboard lead | TypeScript views, navigation, artifact inspection and accessible action states | Named implementer pending; Codex may prepare changes; review by R and T |
| H - Harness lead | Plan resolution, Docker worker, native drivers, adapter compatibility and replay | Named implementer pending; Codex may prepare changes; review by O and T |
| O - Operations lead | Runtime profiles, dependency retention, cleanup, local installation and recovery | Named human operational owner required before ongoing service ownership; review by M and H |
| T - Test/evidence lead | Fixture identity, negative tests, evidence auditing and discrepancy reconciliation | Named implementer pending; Codex may prepare checks; review by the affected component owner |
| P - Designated peer reviewer | Phase-level evidence/design review and recorded signoff | GitHub repository creator, as designated by maintainer; account mapping still unresolved |

An implementation PR changes one boundary, migration or adapter. Its description identifies its milestone, fixtures, exact commands/results, original-evidence before/after hashes, compatibility impact and rollback. Split further when a schema change, controller behavior and independent UI feature would otherwise require separate reviews. Preserve original framework sources, approved masters and existing receipts. Use new outputs for each validation attempt.

G00 records M/R/D/H/O/T/P assignments, the accepted reference commit, schema-version decisions, the declared CPU campaign subset and how legacy actions remain available. Offline design and fixture preparation can proceed while signoff is pending; default routes stay legacy and no production writer changes until the relevant approval is recorded. An unavailable organization endpoint appears as unavailable with a cause, rather than as a successful fallback action.

## Product boundaries and proposed interfaces

Use a Python native service with a TypeScript browser UI, one local metadata writer, a SQLite query projection and a native content-addressed artifact store. The authoritative metadata is a verified checkpoint plus its committed, versioned journal tail, retained outside SQLite alongside referenced artifact objects. SQLite serves the current projection; search indexes and caches are derived. Keep execution in case-sensitive Linux storage. A language adapter resolves phases; a backend dispatches, monitors, cancels and collects them. Workers never update approved baselines or write directly to the Mac database or metadata journal.

Proposed code boundaries are `cti/contracts`, `cti/store`, `cti/ingest`, `cti/api`, `cti/backends`, `cti/adapters`, `cti/adoption` and `web/`. These are target modules, not existing directories. Review the framework/dependency selection, pinned versions and test setup in P1-01; this plan does not require a particular Python HTTP or UI framework.

| Proposed interface | First milestone and contract |
| --- | --- |
| `GET /v1/campaigns`, `/runs`, `/attempts/{id}`, `/attempts/{id}/phases` | P1-03. Stable opaque identities, bounded pagination, filter/sort rules, raw plus normalized statuses and compatibility origin. |
| `GET /v1/attempts/{id}/artifacts`, `/preservation`, `/baseline`; `GET /v1/artifacts/{digest}` | P1-05. Logical names, digest verification, byte ranges where needed, explicit missing dependencies and original baseline identity. A URL never supplies an arbitrary server filesystem path. |
| `POST /v1/run-plans`, `/run-plans/{id}/submissions`; `GET /v1/jobs/{id}` | P2-01/P2-03. Validated immutable plan, stable job identity and idempotent submission. Register the complete request/response/error schemas before enabling writes. |
| `POST /v1/jobs/{id}/cancel`; `POST /v1/attempts/{id}/sessions` | P2-03/P2-05. Cancellation is a request until confirmed. Session creation uses authenticated local intent, pinned evidence and capability checks, then reuses the session runtime contract. |
| `POST /v1/adoption-plans`, `/adoption-plans/{id}/apply` | P3-06. Reviewed path/content preconditions, exact diff and conflict reporting. Applying enrollment and publishing Git/SVN changes are separate operations. |
| Proposed CLI commands `cti import`, `cti serve`, `cti submit`, `cti inspect`, `cti adopt preview/apply` | Add alongside the matching milestone. Preserve existing `tools/cti-session` and dashboard identity bindings; version any new interoperability layer. |

Store campaign/run/test/attempt identities separately. An attempted rerun always gets a new attempt and workspace. Preserve raw legacy tags, source logs and reader exports alongside normalized values; unknown tags stay unmapped. Store known-failure annotations separately from verdicts and baselines. Keep original diagnostic signal, observed process exit/signal and collection status distinct, including the FT19 compiler-crash case. Content installation precedes an acknowledged manifest/index transaction; partial installs are recoverable and never appear fully collected.

Each acknowledged metadata mutation has a stable transaction/event identity and ordered commit record sufficient to reproduce its exact effect, including annotation versions, baseline references, resolved options, collection acknowledgements, retention pins and session references. The writer durably commits the journal record before applying its idempotent SQLite projection and acknowledges only after both are durable. A crash after journal commit but before response is resolved by transaction lookup/replay, not a second mutation. Backup records the checkpoint sequence and verifies the complete committed tail and referenced objects. Missing or corrupt recovery inputs yield an explicit blocked/incomplete recovery state; artifact bytes alone cannot reconstruct absent metadata.

Native APIs bind loopback by default and serve only declared artifact objects. Read-only browsing must not start a worker. Mutating actions require deliberate local authorization, origin/CSRF handling and confirmation appropriate to their effect; a visited link never executes a phase or promotes a master. Shared-user, organization authentication and remote deployment remain separately qualified configurations.

P1-01 owns the authorization/origin/method policy and its reusable negative-test harness. P1-05 owns artifact lookup and browser/session-binding checks, with R reviewing the API boundary. P2-01, P2-03 and P2-05 must run that harness against their real enabled submission, cancellation and session routes; P3-06 must do the same for adoption preview/apply. Rejected requests may create an access-audit entry but cannot create domain transactions, attempts, jobs, sessions, containers, volumes, enrollment or baseline changes. Browser and authenticated non-browser clients have explicitly tested policies; an omitted Origin header is not an implicit bypass. The API-01 through API-03 checks below are release requirements, not optional security follow-ups.

## Milestone dependency map

The critical path is G00 -> P1-01 -> P1-02 -> P1-03 -> P1-04/P1-05 -> P1-06 -> P2-01 through P2-06 -> P3-01 -> P3-02 -> P3-03/P3-04/P3-05 -> P3-06 -> P3-07. Parallel work uses disjoint component scopes and a fixed shared contract.

| Milestone | Deliverable | Depends on | Owner / reviewer |
| --- | --- | --- | --- |
| P1-01 | Contract and native service skeleton | G00 | R / M,T |
| P1-02 | Durable local store and verified artifact installation | P1-01 | R / O,T |
| P1-03 | Read-only legacy import and query API | P1-02 | R / H,T |
| P1-04 | Native history/failure dashboard | P1-03 | D / R,T |
| P1-05 | Evidence, completeness and debugging access | P1-03 | D / R,H,O,T |
| P1-06 | Phase 1 parity subset and operational handoff | P1-04,P1-05 | T / M,P |
| P2-01 | Docker backend and submission contract | P1-06 | H / O,T |
| P2-02 | Immutable execution input/dependency snapshots | P2-01 | H / O,T |
| P2-03 | Durable local dispatch, status and cancellation | P2-02 | H / R,O,T |
| P2-04 | Retry-safe collection and retention | P2-03 | R / H,O,T |
| P2-05 | Portable debugging and session integration | P2-04,P1-05 | H / D,O,T |
| P2-06 | Destructive recovery and Phase 2 acceptance | P2-05 | T / M,P |
| P3-01 | Native discovery and option resolution | P2-06 | H / R,T |
| P3-02 | Native phase execution and verdict engine | P3-01 | H / R,T |
| P3-03 | Regression adapter | P3-02 | H / T |
| P3-04 | Application wrapper adapter | P3-02 | H / T |
| P3-05 | External script-suite adapter | P3-02 | H / T |
| P3-06 | Git-primary adoption transactions and SVN boundary | P3-03,P3-04,P3-05 | H / M,T |
| P3-07 | Campaign routing, shadow comparison and rollback | P3-06 | M / H,O,T,P |

## Cross-cutting acceptance requirements

These nine check IDs refine the existing 19 milestones; they add no new implementation PRs or passing-runtime claims. T owns the evidence matrix and the component owner implements each check. The release runner must list every enabled route and recovery/transaction boundary with an observed result; a stubbed policy check does not qualify a real endpoint.

| Check | Implementing milestone / owner | Required evidence |
| --- | --- | --- |
| RCV-01 | P1-02; R, reviewed by O/T | Restore checkpoint plus post-checkpoint committed tail after deleting SQLite/caches. Reconcile exact identities, versions, options, acknowledgements, pins and session references; retry acknowledged transactions without duplication. |
| RCV-02 | P1-02/P2-04; R, reviewed by O/T | Reject missing, truncated, corrupt or out-of-order committed metadata and missing objects. Report incomplete/blocked recovery and keep cleanup disabled; do not claim restored equivalence from counts alone. |
| RCV-03 | P2-06; T, reviewed by R/M/P | Separate cache-only rebuild from SQLite-loss recovery. Preserve authoritative checkpoint/tail/objects; re-run full identity/state and independent debugging checks after original execution-state deletion/relocation. |
| API-01 | P1-01 then every mutating-route milestone; R and owning lead | Assert loopback default. Test missing/invalid authorization, forged or missing browser origin and missing/invalid anti-CSRF intent; separately test the approved authenticated non-browser policy. Denials cause no domain/resource mutations. |
| API-02 | P1-05; D/R, reviewed by H/T | Malformed/unknown digests, raw paths, encoded traversal and symlink/hardlink escapes cannot read outside-store sentinels or install unsafe members. Enforce actual object/manifest lookup and extraction boundaries. |
| API-03 | P1-05/P2-01/P2-03/P2-05/P3-06; route owner and T | Actual HTTP GET/HEAD, browser prefetch and ordinary navigation/fragment requests cannot execute phases, cancel jobs, create sessions or apply enrollment. Record before/after domain journals, job/session/resource inventories, approved baseline and sentinel digests; valid deliberate authorized mutation controls still work. |
| ADP-01 | P3-06; H, reviewed by M/T | Journal plan identity and owned steps before writes; verify the full staged tree before atomic readiness publication. Previous active/ready generations and approved baselines stay intact; readiness does not authorize publication or cutover. |
| ADP-02 | P3-06; H/T | Kill at every multi-file and readiness/acknowledgement boundary, restart and retry. Recover a complete reviewed generation exactly once or an explicit abort, with no mixed source/master/settings/parent enrollment visible to concurrent readers. |
| ADP-03 | P3-06; H/T | Missing/corrupt journals, reused IDs with different plans, unexpected staging content and intervening edits block unsafe resume/rollback. Preserve original inputs, masters, previous generations and unrelated sentinels; never remove unowned paths. |

P1-06 audits RCV-01/RCV-02 and the enabled Phase 1 API checks. P2-06 carries those checks forward, adds RCV-03 and tests every enabled submission/cancellation/session route. P3-07 adds ADP-01 through ADP-03 and all enabled adoption routes before G3 cutover. Record explicit capability limits for disabled routes; absence of an implementation is not a passing check.

## Discrepancy and coverage commitments

| Phase 0 item | Required milestone and acceptance evidence |
| --- | --- |
| P0-D01 mutable masters | P2-02 immutable baseline; P3-06 reviewed promotion/enrollment boundary |
| P0-D02 negative-runtime false pass | P3-02 explicit expectation/outcome truth table with preserved legacy result |
| P0-D03 rerun options/history loss | P1-02/P1-06 separate attempts; P3-01 pinned effective options; P3-07 routing replay |
| P0-D04 stale application marker | P3-04 status plus attempt-scoped comparison-marker validation |
| P0-D05 same-basename overwrite | P2-02 full identity/case-sensitive workspace; P3-03 regression control |
| P0-D06 anchor rewriting | P1-04/P1-05 real browser fragment versus deliberate launch tests |
| P0-D07 missing product preservation views | P1-05 inspect/mount/completeness/bundle views; P2-05 portable replay |
| P0-D08 negative partial counts | P1-03/P1-04 raw observation plus explicit incomplete normalized state |
| P0-D09 reconstructed IPL provenance | P1-05 imports/displays the limitation; exact original DSL closure stays a Phase 4 requirement |
| P0-D10 collector/iteration limitations | P3-05 bounded collection and explicit capability errors |
| SA-G1 Git importer | P3-06 preview/apply/conflicts/rollback for all three adoption routes |
| SA-G2 deployment portability | P1-01 configuration; P2-01 preflight; P3-07 per-campaign qualification |
| SA-G3 external prerequisites | P2-02 dependency manifest; P3-07/SA06 explicit unavailable state and retained compatibility access |
| SA-G4 script semantics | P3-05 collection/exit/oracle/iteration controls |
| SA-G5 preview side effects | P3-06 isolated transaction with no execution/mail/publication on preview |

DA01-DA06 receive only the measured browsing/navigation subsets in Phase 1. DA07-DA16, including broad annotation mutations, cache/admin actions, rerun/remaster/enrollment UI, live dTM/pool controls and operational behavior, remain tracked individually in the original ledger. Phase 2/3 may supply backend evidence for selected scenarios, but neither phase silently marks all of them passed. Keep the other legacy actions reachable when their actual compatibility deployment is available, or expose an explicit unavailable state. Full mutation/admin parity remains a later release obligation.

FT01-FT13 and FT15-FT18 supply local reference controls for these phases. FT14 contributes the measured isolated lifecycle subset, with WAN/Mac-sleep/GPU behavior still open. FT19 supplies retained CPU crash/import/provenance controls; its separate semantic lane is not evidence that the original crash was fixed or that production DSL compilation is qualified. Preserve native versus emulated execution labels and avoid performance comparisons between them.

## Acceptance records, releases and operational limits

Proposed acceptance entry points are `validation/phase1/acceptance.py`, `validation/phase2/acceptance.py` and `validation/phase3/acceptance.py`, each with `--output` requiring a fresh location. These commands will be implemented by P1-06, P2-06 and P3-07; they are not runnable at this planning revision. Every runner records implementation/schema revisions, fixture and input digests, host/worker capabilities, commands, return codes, browser/replay artifacts, before/after preservation inventories, coverage/discrepancy IDs and reviewer disposition. Publish compact evidence; keep private state and large retained runtimes under documented separate retention.

| Release gate | Required evidence and approval |
| --- | --- |
| G1 - native browsing subset | P1-01 through P1-06 pass; durable import/count/history/evidence results, real browser navigation, RCV-01/RCV-02, enabled API-01/API-02/API-03 checks and assigned local service ownership; M/P record the declared view scope |
| G2 - local Docker backend | G1 plus P2-01 through P2-06 pass; end-to-end submission, fault/retry/cleanup evidence, RCV-03 exact metadata recovery, API safeguards on all enabled routes and independent archive-only replay after deletion/relocation; M/P record target/prerequisite scope |
| G3 - selected native campaign | G2 plus P3-01 through P3-07 pass; adapter/adoption/shadow comparisons, ADP-01/ADP-02/ADP-03 interrupted-apply recovery, adoption API safeguards, reviewed discrepancy dispositions, one-writer transactions and tested routing rollback; M/P approve only the named campaigns |

An unavailable historical campaign archive limits historical comparison; use the measured corpus and record that limitation. A missing runtime or required dependency limits replay, not inspection of retained bytes. Unavailable GPU/remote/vendor/organization infrastructure blocks the affected qualification rather than the independent local CPU implementation. P signs review only through a recorded human decision; automated test counts never set approval fields.

Phase 1 read-only views intentionally precede production mutations. Phase 2 dispatch introduces resource/state effects only after preflight and the established native store. Phase 3 changes verdict/discovery/enrollment behavior only after preserved failure replay is proven. This ordering avoids a new dashboard becoming an unverified replacement for the very debugging and adoption workflows the modernization must retain.

## Evidence references and next action

Use the immutable [Phase 0 proposal](https://github.com/shinmingliu/opencti/tree/c6e06a80c7ddb75587ec91d2d3c7b971250b9f7f/validation/phase0) together with the local [readiness report](phase0-readiness.md), [dashboard ledger](dashboard-feature-ledger.md), [triage acceptance scenarios](failure-triage-acceptance.md), [adoption inventory](../../validation/phase0/adoption-inventory.json), [repository authority map](../../validation/phase0/repository-authority.json) and [runtime inventory](../../validation/phase0/runtime-inventory.json). Retain the original evidence and status fields when producing new implementation results.

The first implementation change is P1-01 after G00 records the scope/owners/review disposition. Prepare P1-02 fixtures and the P1-04 browser acceptance script specification in parallel against that contract; start product data migration only after the contract decision is reviewed. Treat every milestone as a separate reviewable pull request with its own evidence, rather than bundling the entire three-phase implementation into one change.
