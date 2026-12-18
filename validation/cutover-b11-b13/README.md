# B11–B13 isolated qualification

Run from the repository root with the [B06 local Docker image](../regression-suite/README.md).

~~~sh
PYTHONPATH=. python3 -B validation/cutover-b11-b13/check.py
~~~

Pass **--browser** to verify the Results phase order and timing in Chrome or
Chromium. Use the web Playwright dependency and set **OPENCTI_BROWSER** to the
local browser executable when needed.

The check uses a separate temporary store and private Docker workspaces with
networking disabled. The positive control verifies both cases against their
frozen masters. The negative control changes only the masters and verifies
comparison failures. It removes the original input archive and creates fresh
sessions from the retained bundles with read-only baselines.

- **B11** compiles, trains and uses a real GCC profile. The replay first
  compiles directly from the saved profile, verifies that removing the profile
  makes GCC reject the use compile, then reruns the pinned stage sequence and
  reproduces the original comparison failure. The check verifies recorded
  phase durations, shared inventory membership and the dedicated PGO scope.
- **B12** uses the registered DWARF hook and filter in [fixtures](fixtures).
  GNU readelf emits the raw debug dump. The hook checks the named subprogram,
  and the filter appends its normalized report to the existing runtime result.
  A missing declared tool blocks resolution. The fresh session verifies the
  retained tool and baseline requirements and reproduces the mismatch.
- **B13** exercises the [campaign retirement ledger](../../doc/guide/legacy-migration-priorities.md#b13-campaign-retirement-ledger)
  in a private modern dashboard. The rehearsal reads the retained run and named
  catalog, checks route absence with a read-only request, and verifies that the
  journal and retained compatibility sources remain intact. It also verifies
  that retired Classic shell paths, the general web command client and its CGI endpoint are absent. The Python host sweeper and SSH adapter must still be present. Deployment cutover and rollback
  owner assignments remain site-specific. [Shell retirement record](../../doc/audits/classic-shell-audit.md#retired-shell-paths)

See the [compact results](result.json). General iterations, Fortran and
assembler profiles, shared-library links, and additional campaign views are
separate qualification candidates. Other specialist integrations require an
owner and a frozen input and oracle. B02 live verification stays with the
verification computer.
