# Retained RISC-V results and remote submissions

[Documentation home](index.md)

Use this workflow to inspect retained Open64 RISC-V GCC regression results on a
MacBook, submit selected cases to an authorized SSH verification computer and
collect new attempts locally. Execution requires a configured remote worker;
importing results alone enables browsing, not execution.

## Import retained results

Run from the OpenCTI checkout, replacing the paths with your retained run,
new native results store and matching GCC testsuite:

```sh
python3 -B -m cti.riscv_import \
  --source /absolute/retained/run/opencti/compile-current \
  --state-dir /absolute/private/riscv-state \
  --suite /absolute/gcc-14.3.0/gcc/testsuite
```

The completed source directory must contain `results.csv`, case receipts and
evidence. `--suite` snapshots the selected source files; without it, remote
submission has no source binding. The importer reads original evidence without
executing tools or changing those files. Repeating the same snapshot is
idempotent; changed bytes create separate attempts. Profile campaigns separate
coverage, ISA, ABI and optimization. Exclusions stay outside pass/fail totals.

Add `--overview-source 'RISC-V=/absolute/private/riscv-state'` to the existing
dashboard command and restart. Open the Run matrix, select the RISC-V source and
inspect results, source, logs, WHIRL, assembly and object artifacts. This is an
inspection snapshot; portable Terminal replay is unavailable until the complete
compiler and runtime dependency closure has been qualified.

[Importer contract and validation](../../validation/riscv_import/README.md)

## Visibility and execution status

Submit tests includes every retained test identity exposed in All tests, including
unrun enrolled tests. Tests without a matching execution plan remain visible and
disabled by default. Results-only services expose this inventory without granting
submission permission. Source filenames use a full-width row, with prerequisite
messages beneath the name. The filter searches both labels and stable IDs.

Select **RISC-V verification computer**. Until SSH is configured, its cases show
**SSH worker not configured**. Configure the private files below, restart the
service with the additional option, and check prerequisites before submitting.
See [Worker readiness and preflight](worker-readiness.md) for status and recovery steps.
Do not substitute local execution on a MacBook for remote verification.

## Configure after SSH setup

Install this OpenCTI checkout with Python 3.9 or later on the authorized verification computer. Keep
configuration outside either source checkout, readable only by its owner.
Export a **candidate** from the imported dashboard store. The exporter includes
only supported recipe fields and captured source hashes. It neither runs tools
nor installs approvals.

```sh
umask 077
candidate=$(mktemp /tmp/opencti-riscv-recipes.XXXXXX)
python3 -B -m cti.riscv_recipes --state-dir /absolute/private/riscv-state > "$candidate"
```

Review the candidate against the cases, source digests, and flags your site
intends to run. Remove entries the site has not approved. Install the reviewed
JSON outside both checkouts on the verification computer, owned by the worker
account with mode `600`. The worker ignores recipes that are absent from this
registry. After changing the approved set, run **Check worker prerequisites**
again. A changed recipe needs a fresh approval.

Create a worker configuration, replacing every example path:

```json
{
  "schema": "opencti.riscv-worker/v1",
  "runner": "/path/open64/test/opencti/groups/Regression/riscv-gcc-regression/regression.py",
  "spool": "/path/private/opencti-riscv-jobs",
  "recipes": "/path/private/approved-riscv-recipes.json",
  "environment": {
    "OPEN64_RV64_CLANG_FRONTEND": "/path/mapclang",
    "OPEN64_RV64_DRIVER": "/path/opencc",
    "OPEN64_RV64_LLVM_CLANG": "/path/clang",
    "OPEN64_RV64_IR_TOOLS": "/path/ir-tools",
    "OPEN64_RV64_PHASE_DIR": "/path/phases",
    "OPEN64_RV64_SYSROOT": "/path/sysroot",
    "OPEN64_CLANG_RESOURCE_DIR": "/path/clang/resource",
    "OPEN64_RV64_LIBCXX_INCLUDE_DIR": "/path/libcxx/include/c++/v1"
  }
}
```

Preserve the existing verified runner's supporting files, imported GCC suite and
host/compiler library environment. The runner's existing `compile_source`
function performs compilation and its recorded inspection/assembler checks on
the verification computer. It does not execute the source on this MacBook.
Neither general DejaGnu semantics nor new QEMU workloads are added by this adapter.

On the Mac, create an owner-only configuration:

```json
{
  "schema": "opencti.riscv-ssh/v1",
  "host": "YOUR_AUTHORIZED_SSH_ALIAS",
  "worker": "/path/opencti/tools/cti-riscv-worker",
  "worker_config": "/path/private/riscv-worker.json",
  "label": "RISC-V verification computer"
}
```

Add `--riscv-worker-config /absolute/private/riscv-ssh.json` to the local service
launcher and restart it. Use `chmod 600` on both configuration files. SSH uses
batch authentication and strict host-key verification; establish the SSH
connection and host key yourself first. The gateway receives registered recipe identities and
resolves compiler arguments from the worker-owned registry. Browser requests
can select a registered test and profile. The worker owns the executable paths,
command construction and spool. See [Remote submission trust boundaries](remote-submission.md)
for SSH account setup and the separate H20 workflow.

## Submit and collect

1. Open Submit tests. Unavailable tests stay listed. Select the RISC-V target.
2. Choose the fixed coverage/ISA/ABI/optimization profile, then click **Check worker prerequisites**. OpenCTI enables cases whose source and profile checks pass.
3. Select up to 40 cases and submit. Generic flag/optimization overrides are
   disabled because the captured case descriptor owns these settings.
4. A durable local request records original-attempt IDs, exact descriptors and
   source hashes. The remote gateway resolves approved recipe identities, pins the
   preflight tool hashes and compares source snapshot bytes before
   execution. A mismatch creates a preflight diagnostic with no compiler verdict.
5. The worker starts a persistent, separate job directory and copies the installed suite into a private, hashed source snapshot before compiling. Repeated SSH requests
   with the same ID return the same job. Different contents cannot reuse an ID.
   SSH loss marks the local job unknown; polling resumes against that same ID.
6. Completed files return over SSH with byte digests and identity/profile checks.
   Collection creates new local attempts in **RISC-V verification submissions**.
   Original imported attempts and their artifacts remain unchanged. The matrix's
   recent submissions link to the new results.

Source, commands/diagnostic logs, WHIRL/assembly/object files emitted by the runner,
original-attempt linkage and worker tool hashes are retained. Returned source
bytes must match the submitted snapshot. Result objects are bounded to 8 MiB each
and the SSH response to 64 MiB; oversized or unverified results remain remote and
show an explicit error/unknown state instead of a fabricated pass. Remote spool
files are never automatically deleted after transfer. A worker that dies before
publishing completion stays unknown and requires operator reconciliation; no
fresh execution is silently substituted.

This collection is inspection-capable but does not qualify complete independent
replay: sysroots, libraries, include dependencies and compiler runtime closure
are not automatically bundled. Terminal replay remains disabled for these new
attempts. Baselines and known-failure rules are not promoted by submission.

## Validation and remaining gates

The retained local reference import contains 113 cases: 9 recorded passes and 104
failures, with 898 exclusions and four profile campaigns. These are historical
producer outcomes, not new runtime verification. The live dashboard catalog
contained all 113 RISC-V cases among 140 retained/demo identities.

Local validation covers import consistency, unchanged originals, shared inventory,
authenticated write intent, unavailable workers, duplicate submission, lost SSH,
source drift and digest-checked collection using simulated worker/compiler calls.
Browser checks cover disabled submissions, readable desktop/mobile filenames and
absence of horizontal overflow. No real SSH, compiler, target runtime or GPU
verification was performed. Live connection, prerequisite, detached-job recovery
and collection acceptance remain pending until the operator configures the worker.

[Submission validation and configuration contract](../../validation/riscv_submission/README.md)

## Compile a retained case locally

The local Linux Docker worker can cross-compile a qualified case when the
RISC-V SSH worker is unavailable. Use a pinned image containing a RISC-V
GCC cross compiler and its sysroot. Save the build settings as a private
JSON file. For example, these settings use an ARM64 build worker and match the retained case's
RISC-V target.

```json
{
  "name": "riscv64-local",
  "platform": "linux/arm64",
  "compiler": "/usr/bin/riscv64-linux-gnu-gcc",
  "sysroot": "/usr/riscv64-linux-gnu",
  "march": "rv64gc",
  "abi": "lp64d"
}
```

Register the local plan against your writable result store, with the
retained store as a separate read-only input. Run from the installed
package or checkout.

```sh
python3 -B -m cti.riscv_compile --state-dir "$CTI_STATE" \
  --retained-state-dir "$RETAINED_RISCV_STATE" \
  --test gcc.target/riscv/amo-table-a-6-subword-amo-add-1.c \
  --image "$PINNED_IMAGE_ID" --compile-profile "$BUILD_PROFILE_JSON"
```

Open **Submit tests**, select **Compile-only plans** in **Availability**,
and find the case by name. **Use compile only** selects the local image
and preset. **Submit compile-only run** records the output and compile
checks under the same test ID as the retained result.

This registration accepts captured single-source C compile cases with
standard optimization flags, matching ISA and ABI, and literal
`scan-assembler-times` mnemonic counts. The example checks one `lr.w`
and one `sc.w`. The result retains the RISC-V object, compiler assembly
and check log. Cases with other GCC directives or toolchain requirements
need a separately qualified plan. Local compile-only results carry their
own scope, and the original retained results remain available.

## Qualify the Open64 RV64 worker

For the seven scalar GCC cases that require individual ISA, ABI or
language settings, use the [Open64 worker qualification](../../validation/rv64-compiler/README.md).
It builds a separate image with the normal Open64 driver and registers
one plan per case under `Compile only · open64-o0-qualified` in a
private results store. The Java dTM run checks the saved RISC-V objects,
ABI flags and assembly against the original profiles. The frozen screen
and GCC baseline remain available with their original verdicts.
