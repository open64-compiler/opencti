# Phase 3 implementation plan — native harness and Git-primary adoption

[Documentation home](index.md) · [Modernization roadmap](modernization-plan.md) · [Phase 0 readiness](phase0-readiness.md)

This guide describes the work and acceptance criteria proposed for Phase 3 of the OpenCTI modernization. Milestone IDs identify proposed changes. Record implementation and qualification separately as each milestone is completed.

## Phase 3 - native harness and Git-primary adoption

### P3-01 - resolve native catalogs and effective options

Owner H; reviewers R and T; dependency P2-06. Scope: source adapters for `.opt`, group/unit/test `tmconfig`, extension mapping, parent `CHILDREN`, direct selections, skips, auxiliary files and multi-source lists. Preserve option origins and pin the resolved result. Execute trusted legacy option/cache logic through the isolated compatibility reader where needed; avoid pretending general shell/Perl configuration is declarative data.

Acceptance: compare enumerated IDs and resolved options with the same legacy fixture snapshot, including the prepared two-source case, per-test override, exclusion and direct/group enrollment. Component files are not extra tests. Saved rerun settings reproduce the same options; a rerun creates a new attempt, closing P0-D03's resolver subset. Unsupported configuration blocks with a named reason. Rollback: keep that unit routed to the legacy resolver until characterized.

### P3-02 - implement native phase execution and verdict semantics

Owner H; reviewers R and T; dependency P3-01. Scope: phase dependencies, argument vectors, environment/cwd, exit/signal/timeout capture, expected rejection, comparator invocation and structured events using the proven backend/store. Emit readable reproduction scripts and retain originals separately. Resolve verdicts from both expectations and observed outcomes.

Acceptance: use FT11/FT16 controls for ordinary failure, expected compile/runtime rejection, absent unit/test results, unknown tags, timeout/cancellation and interrupted collection. The negative-runtime legacy false pass becomes a documented corrected native outcome with raw legacy evidence retained, closing P0-D02 for the declared case. A zero launcher status never overrides failing tests. The FT19 diagnostic SIGSEGV and observed process signal remain separate facts on import; general native DSL compilation is Phase 4. Rollback: switch the unit's execution route to legacy as a new attempt; preserve native history.

### P3-03 - implement the regression adapter

Owner H; reviewer T; dependency P3-02. Scope: compile/link/run/compare recipes, negative compile handling, source grouping, support dependencies, master qualifiers, output padding and comparator/filter rules. Keep compiler and linker flags explicit at their actual invocation sites.

Acceptance: execute SA02 across direct/group selection, multi-source, override/skip, compile-only/link-disabled, negative compile and runtime mismatch controls. Match characterized source/flag/master behavior and document intentional verdict corrections. Reopen an adapter-produced failure after input relocation through the Phase 2 retained environment. Same-basename C/C++ attempts never overwrite one another. Initially qualify the small supported C/C++ subset; Fortran, simulator and vendor environments need their own fixtures before routing.

### P3-04 - implement the application wrapper adapter

Owner H; reviewer T; dependency P3-02. Scope: preserve `MAKEWRAPPER`, actual compiler/flag/library/`UNIT_MAKEVARS` propagation, setup hooks, run-generator arguments and `compile`/`validate` behavior. Keep existing wrappers as interfaces instead of translating upstream build systems.

Acceptance: SA03/FT15 controls cover compile failure, nonzero validation, missing/nonempty/fresh-empty comparison markers and a custom generator. A stale empty marker plus failed run cannot pass, closing P0-D04. Preserve raw marker files and the actual phase status; record a fresh marker's relationship to the attempt rather than relying only on file existence. Verify initial/generated state and independent replay with the FT08 fixture. Rollback: keep a nonqualified application on the legacy driver with its original wrapper intact.

### P3-05 - implement the external script-suite adapter

Owner H; reviewer T; dependency P3-02. Scope: bounded collection, stable file/directory test identities, auxiliary inputs, invoker lookup, saved environments, output comparison and explicit iteration capabilities. Preserve characterized legacy stdout-then-stderr concatenation when comparing a compatibility oracle.

Acceptance: SA04/FT15 exercises successful/empty/failed/hanging collectors, enumeration side effects, local `./` invokers, file and directory cases and exit 7 with both exit-check settings. A collector timeout is an explicit collection failure. Unsupported iterations are rejected before execution; enabling new iteration semantics requires a separate fixture/version decision. Mark disabled exit checking visibly and preserve actual exit status even when a compatibility verdict follows output. Close P0-D10 for the supported route. Rollback: retain legacy hooks and the original lookup layout.

### P3-06 - add reviewed Git adoption transactions and SVN routing

Owner H; reviewers M and T; dependencies P3-03, P3-04 and P3-05. Scope: native preview/apply plans for regression, application and script suites; source/master/settings/parent-enrollment diffs; content preconditions; conflict detection; exact-path rollback; and declared repository authority. Apply writes only a transaction-owned staging checkout, never the active campaign checkout or approved baseline in place. A durable adoption journal outside that checkout records transaction/plan identity, base revision, owned paths, before/after hashes, completed steps and prepared/staging/ready/aborted state. Only a fully verified staged generation can acquire the atomic ready-generation reference; discovery continues using the previous complete generation until an explicit eligible-generation selection. Keep readiness separate from production-route authorization, Git commit/push and approved-baseline promotion.

Acceptance: SA01/SA05/SA07 works with SVN absent for Git-owned scopes. Preview performs no test execution, mail, check-in or baseline mutation. Modify a precondition after preview and require a new review; replaying an applied transaction is idempotent. ADP-01 verifies the durable plan/journal and ready-generation boundary. ADP-02 kills apply before its first write, after every source/master/settings/parent-enrollment write, before/after ready-reference publication and before acknowledgement. Restart/retry produces either the complete reviewed generation exactly once or an aborted transaction with the previous generation unchanged; concurrent discovery never sees mixed enrollment. ADP-03 rejects missing/corrupt journals and mismatched plan reuse, and preserves intervening user edits in staging by blocking destructive recovery. Roll back only owned unchanged paths; original evidence, approved masters and unrelated sentinels survive with matching hashes. API-01/API-03 run against actual preview/apply routes and reject unauthorized, forged-origin, invalid-intent or GET/HEAD apply without creating staging or domain mutations. Reject legacy SVN writers on Git-owned paths. Test pinned SVN metadata/properties/externals and explicit unavailable-backend behavior with synthetic fixtures. Activate a live SVN reader/bridge only after separate configured-repository qualification. SA-G1/SA-G5 receive native treatments; live SVN/vendor availability remain conditional.

### P3-07 - qualify campaign routing and reversible cutover

Owner M; reviewers H, O, T and P; dependency P3-06. Scope: explicit campaign/unit capability routing, separate shadow workspaces, comparison reports, release records and a reversible default-route change for a small named CPU campaign. Maintain one writer for enrollment, annotations, baseline promotion and repository publication in each scope.

Acceptance: legacy and native attempts use the same immutable sources, resolved options, baseline and compatible worker; compare test identities, commands/flags, raw/normalized outcomes, artifacts and preservation state. Catalogue every difference as a bug, expected correction or blocked prerequisite. Qualify SA01-SA07 only for their declared scope; demonstrate SA06 missing vendor/SDK/UTM prerequisites without a false pass or fabricated performance result. Revert routing and recover history/private sessions without rewriting evidence. Native routes remain opt-in until approvals are recorded. Whole-framework Perl retirement, broad dashboard mutation parity, DSL execution and remote GPU production rollout retain later phase gates.
