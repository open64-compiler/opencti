# Package A dashboard continuity qualification

[User-facing changes and acceptance status](../../doc/guide/package-a-dashboard-continuity.md)

This fixture pack covers LG35, LG36 and LG43 from the prioritized migration plan. It freezes compile/runtime/compare failure identities, an expected-negative pass, exact-attempt annotation history, group totals and nonfinal/reconciliation states. It imports retained Phase 0 metadata in a private store and checks existing browsing behavior. It does not execute those captured tests.

The Python checks use temporary stores and loopback HTTP. The browser checks use disposable Chrome and synthetic data. The single session POST is intercepted and mocked; no Terminal, Docker, compiler, debugger, simulator, SSH or GPU worker is launched. `check_browser.py` verifies that the stores did not change and no real debug-session directory was created. The fixture scripts are display data, not replayable compiler recipes.

## Run the checks

From the checkout root:

```sh
python3 -B -m unittest validation.package_a.test_continuity validation.phase6.test_local_parity validation.phase6.test_retention validation.phase1.test_import_and_browse
```

Build `web/dashboard.js` using the TypeScript version pinned in `web/package.json`:

```sh
npm --prefix web ci
npm --prefix web run build
```

Set `CTI_CHROME_PATH` to your Chrome executable and, if not using `web/node_modules/playwright-core`, set `CTI_PLAYWRIGHT_MODULE` to an absolute installed `playwright-core` module path. Run:

```sh
python3 -B -m validation.package_a.check_browser --output /tmp/opencti-package-a-browser
```

The output directory holds a compact browser receipt and fixture screenshots. Keep temporary stores and screenshots out of private production/session directories. A compact, source-hashed receipt is retained in [evidence/fixture-qualification.json](evidence/fixture-qualification.json); screenshots and generated stores are local review artifacts.

## Covered contracts

- Completed and per-group counts, expected-negative pass, failed-test filtering and exact-attempt annotation history.
- Queued, running, collecting, incomplete, cancelled, unknown, stale, unavailable and recovering observations; malformed/unreconciled/missing totals never produce green final counts.
- Matrix, All tests and secondary-store navigation retain originating run/attempt/source identity.
- A store becoming unverifiable after service startup does not hide another healthy store; unavailable sources are explicitly excluded from overview totals. Unverified primary-store data remains unavailable rather than being guessed.
- Head/tail byte ranges, empty/binary handling, explicit range limits, literal line filtering, saved-object refresh, original download and pinned/alternate-baseline text inspection.
- One unavailable optional detail endpoint cannot hide accessible attempt metadata, artifact links and phases. Unavailable annotation history disables editing rather than inventing an initial revision.
- Missing runtime/binding retains standalone guidance and artifact access; browsing performs no implicit session launch, rerun or baseline promotion. The mock only verifies the explicit POST identity/UI protocol.
- Updated static UI remains usable with the older run API before the service restarts.
- The optional configured legacy dashboard link applies only to the primary store, does not proxy commands or credentials, and is not silently assigned to a secondary store.
- Corrupt objects are rejected while raw attempt metadata remains readable; projection recovery leaves journal/evidence records unchanged.

## Remaining production gates

The full package A exit gate is not certified by these fixtures. On the designated verification computer, rerun the existing real matrix-to-session check with a compatible pinned worker:

```sh
python3 -B validation/phase6/check_run_matrix.py --image sha256:YOUR_QUALIFIED_IMAGE --output /absolute/new/qualification-directory
```

Supply the actual image and a new output directory, provision the dependencies documented by the Phase 6 check, and retain its receipt. That existing tool compiles real test inputs, opens a real debug session and checks replay; it must not run on this MacBook under the current verification restriction. Also confirm native Terminal handoff, saved environment/test directory, two-session isolation, missing-prerequisite recovery and applicable FT04/FT07/FT09/FT13/FT18 behavior against the actual deployment and retained captures.

Keep those gates pending until there is live evidence. GPU execution and physical laptop-sleep behavior remain outside this local fixture qualification. An optional legacy link is configured navigation, not proof that the proprietary site is online or that all legacy administrative workflows are qualified.
