# Phase 6 parity and retirement gates

This matrix uses the [dashboard feature ledger](../../doc/guide/dashboard-feature-ledger.md), the [adoption gate](../../doc/guide/modernization-plan.md#adoption-acceptance-gate) and the retained Phase 0–6 evidence. A verified slice describes the specific path exercised. Full Phase 6 requires acceptance or an explicit site disposition for each applicable workflow, a tested rollback, and owner review before changing production defaults or retiring components.

Current scope from Shin on December 2, 2026 includes the CGI results workflow on the laptop and Git-owned testing. SVN integration is outside this release. Multi-machine dTM operation is deferred until multiple H20 nodes are in use. The historical rows remain available as an inventory for future compatibility work.

## Dashboard and operations

| Acceptance | Verified path | Remaining for full parity |
| --- | --- | --- |
| DA01 / DF01, DF03, DF06 | Imported alpha and beta run counts and per-test classes reconcile. The native run matrix displays passed/total for recent dates or run times, including individual groups and a combined suite. Purple counts link to failing tests in the selected run and group. | Legacy view/options controls and any missing historical campaign archives. |
| DA02 / DF02, DF03, DF37 | Unfinished imports retain raw counts and unavailable reconciled totals. Native and H20 partial/cancelled/unknown states keep their last verified observation. | Legacy setup, stale logs, administrative overrides and malformed-cache cases. |
| DA03 / DF04, DF05, DF36 | Run links retain context and the originating store. Compiler/options and retained logs are accessible. H20 demo retains compile/run wall time. | Full cross-run elapsed/cumulative duration, saved menu behavior and site-specific launch links. |
| DA04 / DF07–DF09 | Category and known-failure inclusion/exclusion, sorting and bounded pagination are exercised. | Legacy bucket controls, failure priority and large historical overlap fixtures. |
| DA05 / DF10–DF11 | Latest/previous comparison skips incomplete runs and distinguishes changed result tags. Open64 post-build retains approved reference comparison. | Legacy message matching and comparisons across independent schedules. |
| DA06 / DF12–DF15 | Logs, sources, baselines, phase scripts, artifacts and portable replay are available for verified evidence. The matrix failure list can open a verified native debug session. Native CPU mismatch replay passes without the original packet location. | General legacy tail/filter/refresh tools, alternate-master inspection and any historical evidence absent from the archive. |
| DA07 / DF16–DF17 | Exact-attempt annotations keep reason, editor, timestamp, revision history and raw verdict. | Same-message and pattern expansion with the legacy FX04 controls. |
| DA08 / DF18–DF20 | Individual withdrawal and grouped text download preserve full test identity and notes. | Scheduled/bulk deletion, normalized matching, legacy annotation import and cross-schedule mapping. |
| DA09 / DF21 | Reopening or refreshing a verified journal updates the view. Archive restore and guard tests verify that raw evidence is preserved. | Forced legacy old-log reprocessing and site cache parity. |
| DA10 / DF22–DF23 | Named local schedules preview and dispatch pinned native plans. Repeating the same date uses one durable run. | Live multi-campaign launch, host/account/view/mail behavior and scheduling authorization at a reference site. |
| DA11 / DF24–DF25, DF36 | Pinned-plan reruns create distinct attempts. Standalone replay preserves original evidence. | Dashboard preview and launch of arbitrary selected subsets with site pool/work-root semantics. |
| DA12 / DF26–DF27 | Git adoption preview, apply and rollback run in disposable repositories. Open64 approval retains its historical reference. | General dashboard remaster workflow and site promotion with the exact authority, reviewer and historical baseline. |
| DA13 / DF28 | Native options and result catalogs checked against the tracked registries and both legacy CGI renders. All 48 result tag keys match. The native view preserves empty properties and omits the extra `@` that the legacy renderer adds to 38 labels with empty properties. It exposes the malformed `APP_LANG` row as a parse issue. | Review the parser discrepancies before any registry source correction. |
| DA14 / DF29–DF30, DF33 | H20 usage page reads Slurm queue/accounting and GPU activity. The native attempt shows its reservation and Slurm job status. | dTM pool/user/machine semantics and live performance reservation fixtures. |
| DA15 / DF31–DF32, DF34 | H20 cancellation, expiry and resource recovery are exercised on the single pilot node. | Isolated live dTM fixtures for host maintenance, group cancellation and rescheduling, with appropriate operator authorization. |
| DA16 / DF35 | The legacy generic command endpoint is accounted for in the ledger. | Site operator inventory and a reviewer-approved decision about the legacy endpoint or named replacements. |
| DF38 | Native archive-only CPU and DSL replay plus compatible H20 numerical mismatch replay pass in measured cases. | Physical laptop-sleep, cross-account GPU policy, and broader operator access scope. |

## Adoption scenarios and audit gaps

| Gate | Current disposition |
| --- | --- |
| SA01 | The historical source audit covers 266 tracked entries, including modes and symlink targets. Current retirement still requires site-installed inventory. |
| SA02 | Native regression discovery, scoped options, multi-source discovery, negative tests and retained replay are qualified in the Phase 3 fixtures. The four-case C pilot also completes without Perl in Phase 6. |
| SA03 | Tested on the Phase 3 application make-wrapper fixture with the compatible runtime. Current production wrappers and provider prerequisites need their own qualification. |
| SA04 | Tested on the Phase 3 external script fixture, including bounded collector and invocation behavior. Site filters, hooks and collectors must be qualified with their own dependencies before switching. |
| SA05 | Native Git adoption tested in disposable repositories, including conflict, unacknowledged apply and rollback exercises. Legacy repository workflows remain under their declared authority. |
| SA06 | Depends on the site's declared UTM, specialized or performance prerequisites. Single-node H20 correctness and reservation lifecycle have qualified controls. |
| SA07 | Git-owned scope has been exercised without SVN. Live SVN retrieval, publication or a repository migration requires a named repository, revision policy and owner. |
| SA-G1 | Native Git preview, apply and rollback cover reviewed source/master/settings/enrollment changes in the measured scope. |
| SA-G2 | Pinned Linux compatibility images preserve the measured workflows. The bounded CPU profile is independently qualified in an image with Perl and stock Test Manager removed. |
| SA-G3 | Perennial/RogueWave/vendor SDK and UTM dependencies are named and report unavailable when absent. Their use remains site-dependent. |
| SA-G4 | Bounded collector, legacy invocation semantics and stale-marker correction are covered by measured Phase 3 adapter cases. Production scripts require case-specific qualification. |
| SA-G5 | Git preview and rollback are exercised without production repository writes. Legacy preview side effects remain part of compatibility evidence for the legacy path. |

## Operational decisions before retirement

1. Identify the active campaigns, enabled legacy services, suite repository authorities and owners. The laptop qualification covers only the retained campaign and fixtures in this record.
2. Provide representative live legacy histories and an isolated operator environment for the applicable open dashboard and dTM scenarios. For any optional integrations in use, provide the approved test repository, tools or vendor inputs. Record an explicit owner disposition for workflows the site does not use.
3. Review the remaining native implementation gaps alongside those inputs. Verify each selected migration and exercise its rollback against a backup before recording the release decision for exact campaign, plan, runtime and mutation authority.
