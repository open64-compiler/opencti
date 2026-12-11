# Browse and submit tests from the shared catalog

[Documentation home](index.md)

**All tests** and **Submit tests** use the same logical test IDs. A test can
appear before its first run and stay visible when there is no available
execution plan. The catalog includes tests registered for the current service
and tests retained in its primary and secondary result stores. In live mode
it also lists checkout tests, including cases still using a legacy harness.
Demo mode has its sample registrations and the attached result stores.

## Find a test and choose a worker

1. Open **All tests** and search by filename, test ID, campaign, or group.
   A registration outside the result stores has **No result**. A known test
   may also have multiple history rows, one for each campaign and store.
   The Tests total counts unique IDs. Regression and fix totals describe
   history rows, where comparisons stay within their campaign and store.
2. Open **Submission options** next to the test. OpenCTI opens **Submit tests**
   with that test in the filter and its group expanded.
3. In **Submit tests**, use the name filter above the list. **Availability**
   defaults to **All tests**, including cases with disabled checkboxes.
   Choose **No runnable worker** to find cases with no eligible configuration
   on any worker, or **Runnable with these settings** to narrow the list to
   the selected target, compiler, and preset. Choose **Compile-only plans** to
   find cases that can build locally. The counts reflect the filters.
   Read the reason below an unavailable case. A case registered for another
   worker can show that worker's prerequisite message even when a different
   target is selected.
4. Use **Check worker prerequisites** where the target offers that action.
   It updates what the catalog knows about that configuration. A verified
   prerequisite check is distinct from a passing test result.

| Provider | What a selectable case means | What can keep it unavailable |
| --- | --- | --- |
| Local Docker | A compatible native plan is registered. Docker and compiler checks also run at launch. | No plan for the selection, an unsupported plan, or an observed engine or image failure. Check the worker again after restoring the image or daemon. |
| H20 / Slurm | The site registered a recipe for that machine and CUDA profile. The case can queue. | No recipe for that binding. The allocated worker checks the actual GPU and toolchain before executing. |
| RISC-V SSH | A fresh check found an approved recipe with matching source bytes and declared profile prerequisites. | A missing worker, approval, source snapshot, or prerequisite. A mismatched source or expired check also disables the case. |
| Demo | The case has a registered simulated recipe. | A retained case without a demo recipe stays available for browsing. |

If a case offers **Use compile only**, select it to load the qualified local
cross-build profile. Confirm with **Submit compile-only run**. The result
records the compiler and compile checks without a target runtime. For a
supported retained RISC-V GCC case, the
[local compile-only guide](riscv-regression.md#compile-a-retained-case-locally)
shows how to register that build profile.

A results-only service exposes the inventory while disabling submission.
If a result store is temporarily unavailable, the dashboard identifies the
missing history and continues to show the available stores and registrations.

## Provider contract

The same catalog response used by **Submit tests** supplies the inventory
and eligibility for **All tests**. Results are grouped by logical ID for
membership and linked to the original store when displaying attempt details.
Providers identify supported choices by test ID, machine, compiler profile,
and preset. Case checks provide a state, a reason code and a user-facing
message. Providers can also supply a target-specific reason for tests with
no matching binding. The catalog reserves no resources and runs no compiler
when opened. Submission independently validates the selected configuration.

See [worker readiness](worker-readiness.md) for the checks and
[remote submission](remote-submission.md) for the approved recipe boundary.
