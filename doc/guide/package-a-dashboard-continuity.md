# Package A: dashboard and failure-access continuity

[Documentation home](index.md) | [Prioritized migration plan](legacy-migration-priorities.md)

Implemented on the separate `codex/package-a-dashboard-continuity` branch after PR #32 was updated with the prioritized plan. This work covers LG35, LG36 and LG43 without changing the legacy framework or execution recipes. The implementation is locally fixture-qualified; real Docker/Terminal replay and site acceptance remain pending on the designated verification computer.

## What changes for the user

The run matrix and run list use the same presentation rule: only completed, reconciled, coherent totals count as final results. Queued, running, collecting, incomplete, cancelled, unknown, stale, unavailable and recovering observations remain explicit. Inconsistent or missing final totals show **Needs reconciliation**. Available observed counts and original legacy counts remain contextual data; they are not promoted to final passes.

If one configured store becomes unverifiable, the run matrix and All tests retain access to the other healthy stores and identify the unavailable source. All tests states that its counts cover available stores only. The unavailable store is not silently treated as empty or successful. Existing projection recovery remains separate from browsing; the fixture recovery check verifies that rebuilding the projection leaves journal and evidence records unchanged.

A failure details panel shows its actual campaign, run, test, attempt, compiler/options and baseline identity. A failed optional request for preservation, phases, annotation history, baseline or parent context is identified without hiding accessible metadata and artifact links. If annotation history is unavailable, editing is disabled until history can be loaded.

## Inspect a retained artifact

Click **Preview** beside a log, source, script or other retained artifact. The viewer provides:

- First or last 64 KiB, with the actual byte range and total object size shown.
- Literal, case-insensitive line filtering within that range.
- Refresh of the saved content-addressed object and download of the complete original artifact.
- Side-by-side inspection against the original pinned baseline or another retained artifact, including an alternate master.
- Explicit handling of empty artifacts, binary files and unavailable/unverified objects.

The text panes support inspection only. They do not execute the saved comparator, recompute a verdict or promote a baseline. Refresh does not contact the worker or replace the captured log. The existing backend object-size limit still applies; generalized large-object streaming is package B work. A preview can begin or end inside a multibyte character or log line; download the original for complete bytes.

## Keep original-failure access distinct

The existing **Open in Terminal** or **Open debugging session** action opens the original capture in a private session. An explanation beside the action distinguishes this from rerun and baseline promotion. The action is disabled when a binding/runtime path is unavailable, while artifact access and standalone instructions remain visible.

For a portable replay bundle, download it and run:

```sh
./tools/cti-session open --bundle /path/to/opencti-session.zip
```

Otherwise, a separately retained supported checksummed capture can be opened with:

```sh
./tools/cti-session open --capture /path/to/checksummed-capture
```

An inspected artifact bundle alone is not necessarily a replay bundle. Matching runtime prerequisites are still required. Missing prerequisites must be resolved without changing the original evidence or substituting a different compiler/image silently. See [debugging sessions](debugging-sessions.md) for the existing session lifecycle.

## Optional site-owned legacy dashboard link

Organizations can keep existing actions reachable by explicitly configuring the primary store's legacy dashboard base URL:

```sh
python3 -B -m cti.serve --state-dir /absolute/path/to/state --legacy-dashboard-url https://cti.example/organization/
```

The native results page shows **Open configured legacy dashboard**. The link opens the organization's site in a separate tab; its login, availability and authorization still apply. It does not proxy arbitrary commands, pass local credentials or automatically translate run identities. Queries, fragments and embedded credentials are not accepted in the base URL.

This setting applies only to the primary store. A read-only secondary store is not automatically sent to another source's dashboard. Without configuration, the existing unavailable notice remains. Neither the URL nor the proprietary deployed web directory is hardcoded into OpenCTI. Add the option to the organization's service/launcher configuration when deploying this version; the installer is not changed by this package.

The updated static dashboard also tolerates the older run API before service restart, so a UI refresh does not lose completed counts during an incremental rollout. New backend presentation and legacy-link settings take effect when the service runs the new code.

## Validation and acceptance limits

The [continuity fixture pack](../../validation/package_a/README.md) freezes compile/runtime/comparison failures, an expected-negative pass, annotations and incomplete states. Its compact [qualification receipt](../../validation/package_a/evidence/fixture-qualification.json) identifies the checks and implementation hashes.

This MacBook ran only fixture/API and disposable browser checks. The browser's one session request was mocked; no real Terminal, Docker session, compiler, debugger or GPU job was started. The tests preserve fixture store records, and original repository evidence and private session stores are not used as writable test inputs.

Production acceptance still requires the existing real matrix-to-session check and applicable preserved-capture checks on the other authorized computer. Confirm the actual saved environment and test directory, original-container deletion/mount relocation, independent sessions, native Terminal handoff and prerequisite recovery before declaring G2 passed. Historical production campaign parity cannot be certified without an archive. No production defaults, baselines or legacy components are retired by this work.
