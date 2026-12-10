# Worker readiness and preflight

[Documentation home](index.md)

A working connection tells OpenCTI it can speak to a worker. Before enabling a
RISC-V submission, OpenCTI also checks the selected profile and each captured
test source. All known tests remain visible in **Submit tests**, with a reason
beside cases that cannot be selected.

## Check a RISC-V profile

1. Configure SSH and the paired gateway as described in the
   [RISC-V dashboard guide](riscv-regression.md). Update the MacBook and worker
   checkouts together for profile and source checks.
2. Choose **RISC-V verification computer** and select a compiler profile.
   The profile identifies coverage, ISA, ABI and optimization, for example
   `compile / rv64gc / lp64d / -O0`.
3. Click **Check worker prerequisites**. The page shows the connection
   and profile status next to the selected target. For a blocked test,
   read the reason below its filename.
4. Select the cases with enabled checkboxes and submit. The check applies to
   that profile for five minutes. A new profile or changed retained descriptor
   needs its own check. Refresh the catalog or check again if the receipt expires.
5. Use **Run matrix** to follow the ticket. **Checking worker and sources**
   precedes **Running**. If a final check fails, use **Results** on the
   **Preflight failed** row to inspect the new attempt's artifacts.

| What the dashboard says | Meaning | What to do |
| --- | --- | --- |
| SSH worker not configured | The local service has no private worker configuration. | Configure the local worker alias and remote gateway paths. |
| SSH gateway unavailable | The client could not confirm the connection or receive a usable gateway response. | Check the host key, authorization, SSH alias, Python, and gateway path. |
| SSH gateway connected, profile blocked | The gateway replied. The selected coverage, ISA, ABI, or its declared tools or headers did not pass preflight. | Read the profile message and correct the worker installation or choose a supported profile. |
| Recipe is not approved | The worker could not match the test, profile and recipe digest to its registry. | Have the site operator review and install the matching recipe, then check again. |
| Worker source differs or is missing | The profile passed its declared checks, but that test's source differs from the retained bytes or is absent. | Restore the matching GCC suite on the worker. Other eligible cases in the profile remain selectable. |
| No retained source snapshot | The imported result has no captured source to bind a new attempt to. | Reimport with the matching suite using `--suite`. Keep the original import available for inspection. |
| Profile and source checks expired | The previous observation is too old for a new submission. | Check worker prerequisites again. |
| Preflight failed | The job was accepted, but a worker check failed before compilation started. | Open Results and read `preflight.json`. Correct the condition, check again, and submit a new attempt. |
| Connection unknown | An existing job could not be observed. Its outcome is unknown. | Reconnect and let OpenCTI continue polling the same ticket. |

## What each provider checks

**RISC-V SSH.** The gateway checks the supported coverage, ISA, ABI and
optimization combination, the executable paths for that coverage, and the
required headers and directories. For C++ cases it also checks the libc++
include directory. For every case in the selected profile it compares the
installed source with the original captured SHA-256. These are prerequisite
and identity checks. They neither compile a test nor certify instruction
semantics, runtime support, shared-library closure or the contents of the sysroot.
The adapter supports the existing compile and frontend-WHIRL screens.

**Local Docker.** With a registered worker image selected, **Check worker
prerequisites** inspects the local engine and pinned image, including their
platform. The result is advisory. Launch checks the engine and image again and
runs the compiler or harness preflight in the selected worker environment.

**H20 / Slurm.** A test with a registered toolchain and target binding can be
queued. The allocated worker checks the actual node, assigned GPU count, model
and compute capability, and CUDA compiler before starting the workload. The
dashboard describes the allocation check as deferred while browsing or queueing.

## Interaction design for cross compilers

This design applies to future plans that bind a cross compiler to a build
worker and runtime verification to a separate target worker. The current
RISC-V GCC profiles already run compile or frontend-WHIRL checks on their SSH
build worker. They have no runtime phase or automatic fallback. If that SSH
build worker is unavailable, the current profiles remain unavailable.

In **Run settings**, show **Verification scope** with **Compile and run** and
**Compile only**. Show the two prerequisites below it, using the registered
worker name and observed status:

- **Build worker:** Linux build worker · Available · RISC-V cross compiler.
- **Runtime worker:** RISC-V target worker · Unreachable.

Keep **Compile and run** selected if that is what the user requested. Disable
its submit action and show **The RISC-V target worker is unavailable. You can
compile now on the Linux build worker and run the generated program later.**
Offer **Use compile only** as the primary action and **Check runtime worker**
as the secondary action. Selecting **Use compile only** changes the scope and
keeps the compiler, profile and selected cases that have a qualified compile
plan. Show any cases that cannot compile independently and explain why, such
as a test with only a runtime oracle. The user confirms by clicking
**Submit compile-only run**. A saved group still stores the intended cases.

| Build worker | Runtime worker | Submit tests |
| --- | --- | --- |
| Qualified | Qualified | Offer both scopes when the harness supports them. |
| Qualified | Unavailable or unchecked | Recommend compile-only for cases with a qualified compile plan. Keep full verification disabled. |
| Unavailable or incompatible | Any state | Block both scopes and show the build prerequisite that needs attention. |
| Qualified, but no independent compile plan | Unavailable | Keep the case visible and unavailable, with its harness reason. |

A qualified compile-only plan pins the cross compiler, target ISA and ABI,
sysroot or required inputs, and its compile or inspection oracle. It never
sends a run phase to the build worker. Results report the requested scope,
the compile verdict, and **Runtime not run** for omitted runtime phases.
Compile-only results compare with equivalent compile-only history.
Compile-only success cannot replace a runtime baseline or resolve an earlier
runtime failure.

When the target returns, **Run on target** can start a linked attempt from the
verified compiled artifact if its format, ABI and runtime dependencies match.
When the harness cannot use that artifact independently, offer **Submit compile
and run** as a new full attempt with the same case selection. Preserve the
original compile results and show the runtime outcome separately.

## What OpenCTI retains

For RISC-V, local submission verifies a fresh profile receipt, eligible case,
and unchanged retained descriptor. The durable request pins the runner and
relevant executable hashes and the selected source digests. The worker creates
a separate suite snapshot and checks **all** selected sources before starting
any case in the batch. A drifted tool or source stops the batch.

The local results store keeps a new inspection-only attempt for each requested
case when final preflight fails. Its status is **unrun** and the run is
**incomplete**, with no compiler pass/fail totals. `preflight.json` contains the
request identity and diagnostic, and includes observed tool identity when
available. `submission.json` records the original attempt reference and the
submitted case and source digest. Original attempts and baselines are immutable.
A transport failure retains the ticket for polling and has no compiler verdict.

## Provider contract

The catalog can carry a structured status with `state`, `code`, and `message`
on the machine, compiler profile and test case. Case checks identify the
machine and compiler. The browser displays them for the active selection.
The existing `choices` list controls which cases can be selected, but the
server independently checks submission eligibility. A catalog-only service
has no execution choices.

The authenticated RISC-V probe accepts `{"compiler":"PROFILE_ID"}`. An empty
request checks the gateway connection. The controller obtains all case
descriptors and hashes from retained evidence and sends bounded batches of recipe identities to the SSH gateway. The worker
resolves them against its private approved registry. The gateway returns independent connection, profile and case
checks. Its tool identities must agree across batches. The SSH submit action
keeps its durable ticket and returns the same terminal receipt on retry.

See [local validation](../../validation/riscv_submission/README.md) for fixture
coverage and pending live worker qualification.
