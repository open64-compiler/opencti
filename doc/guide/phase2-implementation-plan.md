# Phase 2 implementation plan — Docker execution and recoverable debugging

[Documentation home](index.md) · [Modernization roadmap](modernization-plan.md) · [Phase 0 readiness](phase0-readiness.md)

This guide describes the work and acceptance criteria proposed for Phase 2 of the OpenCTI modernization. Milestone IDs identify proposed changes. Record implementation and qualification separately as each milestone is completed.

## Phase 2 - Docker execution and recoverable debugging

### P2-01 - introduce a bounded local Docker backend

Owner H; reviewers O and T; dependency P1-06. Scope: submit/poll/cancel/collect backend operations, validated run-plan API and worker capability requirements. Wrap the legacy runner without changing its drivers. Select explicit OS/architecture/image identity, CPU/memory/time/resource limits and allowed mounts. Preflight Docker/image/dependency availability before creating an attempt that can execute.

Acceptance: submit the small regression control through the controller and observe it through the same native API/dashboard. Run API-01/API-03 against the real run-plan/submission routes: missing/invalid authorization or browser intent and GET/HEAD requests cannot create attempts or Docker resources. Missing image, wrong architecture and unavailable interpreter produce prerequisite errors without fallback. Planning/browsing remains usable with Docker stopped. Use the FT09 and FT13 controls and preserve native/emulated execution labels. Rollback: disable submissions for the new backend; existing evidence and legacy direct execution remain available.

### P2-02 - snapshot sources, baselines and mounted dependencies

Owner H; reviewers O and T; dependency P2-01. Scope: immutable source/configuration/dirty-patch inputs, initial build state, baselines, toolchain/runtime/comparator closure and a mount graph. Materialize execution in a case-sensitive Linux workspace using full test identity. Pin image/runtime content; represent unavailable objects as prerequisites, not replay-ready references.

Acceptance: reproduce FT04-FT08/FT17 controls. Change source, master, compiler, runtime, dirty header and comparator at their original locations after capture; the attempt still resolves its recorded versions. Two overlapping sessions share immutable inputs but not writable work. C/C++ case pairs retain distinct identities; a host extraction collision blocks before writing. Reviewed promotion creates a new baseline version, preserving the failed attempt's original oracle, closing P0-D01/P0-D05 for this backend. Rollback: materialize from an earlier immutable input record as a new attempt; never rewind an existing attempt in place.

### P2-03 - make dispatch and cancellation durable

Owner H; reviewers R, O and T; dependency P2-02. Scope: persist a job/attempt before dispatch, label owned resources, use a unique submission key and reconcile controller restart against worker identity. Record pending/running/disconnected/completed/cancel-requested/confirmed states separately from phase outcomes. Bound process trees and preserve partial streams.

Acceptance: repeat one submission, restart the controller before and after worker creation, disconnect status polling and reconnect without duplicate execution. Exercise cancellation before start and during a child process, stock timeout and forced worker loss using FT12/FT14/FT16 controls. API-01/API-03 reject unauthorized or forged-origin cancellation and non-mutating method requests without changing job/attempt state. Report cancellation only after confirmation; report unresolved/lost work honestly. Remove only resources owned by this attempt. Rollback: stop new dispatch, reconcile every live job, drain or explicitly cancel it and preserve its spool before returning routing to legacy.

### P2-04 - collect verified artifacts with retry and retention rules

Owner R; reviewers H, O and T; dependency P2-03. Scope: staged transfer, content/manifests validation, resumable local collection, durable acknowledgement, object pins and cleanup policy. Keep execution outcome and collection state orthogonal. A successful process with missing required evidence remains incomplete.

Acceptance: FT10-style duplicate events/transfers produce one installed attempt; corrupt/truncated bytes are rejected; disk exhaustion preserves available partial evidence and a useful cause; restart resumes collection without rerunning the test. Neither success nor failure cleanup removes pending data before verified acknowledgement. Baseline, original scripts and required dependency objects stay pinned through later cleanup. Extend RCV-01/RCV-02 to collection acknowledgements and retention pins added after the backup checkpoint: restore the complete metadata tail and native objects before allowing cleanup. Rollback: disable garbage collection and retain the verified spool/object/journal inventory until reconciliation finishes.

### P2-05 - integrate portable debugging sessions

Owner H; reviewers D, O and T; dependencies P2-04 and P1-05. Scope: export a portable manifest/bundle, reconstruct a private session, expose independent compile/run/compare entry points and reconnect supported sessions. Preserve `cti-session/v1` compatibility or supply a reviewed explicit conversion. Edited-session export needs its own versioned derived artifact, leaving original evidence immutable.

Acceptance: open from the new dashboard and from a standalone command after stopping the controller/dashboard. Inspect source, execute each applicable phase and compare new developer output with the original baseline. Show dependency mounts and inspection/replay readiness. API-01/API-03 reject unauthorized, foreign-origin, invalid-intent and GET/HEAD session creation at the real session endpoint, with unchanged container/volume and domain-transaction inventories. Removing a private container and reconnecting preserves declared private volumes; removing a session only removes its owned resources. FT18 anchor/identity guards and original-evidence hashes remain valid. Rollback: withdraw the converter/new button while keeping original session specs and standalone recipes.

### P2-06 - execute the destructive Phase 2 recovery gate

Owner T; reviewers M and P; dependency P2-05. Scope: a disposable end-to-end acceptance environment and recorded deletion/relocation transcript. Combine failures from FT01-FT08 with interruption, filename and prerequisite controls; use original sources and retained toolchain snapshots rather than regenerating the failure evidence.

Acceptance: delete original containers and disposable execution volumes, move source/master/toolchain backing locations and stop the controller. RCV-03 first deletes only derived search/query caches and rebuilds them from the retained SQLite projection; a separate control deletes SQLite as well, restoring a verified authoritative checkpoint plus the complete committed journal tail and retained objects. Seed acknowledged mutations after the checkpoint. Restore exact run/test/attempt/event identities, annotation versions, resolved options, baseline references, collection states/acknowledgements, retention pins and session references, not merely aggregate counts. Preserve checkpoint/journal/object/runtime inputs throughout; a missing/corrupt tail blocks equivalent-state and replay-readiness claims. Reconstruct debugging work from those retained artifacts and runtime, then compile, run and compare independently where applicable. Verify original evidence/baseline unchanged, case-distinct and shared-harness inputs complete, failed versus incomplete state accurate, and no original mount needed. Record the passed local CPU scope and prerequisites. Remote SSH, real Mac sleep, physical GPU leases and broader FT14 remain unqualified until their targets exist.
