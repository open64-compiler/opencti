# RISC-V submission and shared inventory

Every retained test represented in All tests is now included in Submit tests,
including unrun enrolled tests and results-only cases. Logical IDs remain stable;
source labels and profile histories are exposed separately. The default view
includes unavailable cases, with disabled checkboxes and prerequisite messages.
Demo execution remains available only for sample tests; importing history never
grants execution permission.

Results-only dashboards also expose the shared inventory, with all execution choices disabled.
Filenames occupy their own row width; prerequisite messages appear underneath.

[User guide](../../doc/guide/riscv-regression.md)

## This MacBook

The existing launcher remains in demo mode with read-only RISC-V history attached.
The new target **RISC-V verification computer** lists the real tests but stays
unavailable until SSH and the worker configuration are supplied. No connection
alias or toolchain paths have been guessed. Select that target and use **Check worker prerequisites** after configuration. Successful checks expire after
five minutes and are scoped to the selected profile and captured case descriptors.
The check reports gateway connectivity, declared tool/header prerequisites, and
source matching separately. See the [readiness guide](../../doc/guide/worker-readiness.md).

## Configure after SSH setup

Install this OpenCTI checkout with Python 3.9 or later on the authorized verification computer. Keep
configuration outside either source checkout, readable only by its owner.
Create a worker configuration, replacing every example path:

```json
{
  "schema": "opencti.riscv-worker/v1",
  "runner": "/path/open64/test/opencti/groups/Regression/riscv-gcc-regression/regression.py",
  "spool": "/path/private/opencti-riscv-jobs",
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
connection and host key yourself first. The gateway accepts structured case
requests, not browser-supplied shell commands. No configuration or credentials
are copied into imported evidence or checked into Git.

## Submit and collect

1. Open Submit tests. Unavailable tests stay listed. Select the RISC-V target.
2. Choose the fixed coverage/ISA/ABI/optimization profile and check prerequisites.
3. Select up to 40 cases and submit. Generic flag/optimization overrides are
   disabled because the captured case descriptor owns these settings.
4. A durable local request records original-attempt IDs, exact descriptors and
   source hashes. The remote gateway pins the preflight tool hashes and compares source snapshot bytes before
   execution. A mismatch blocks execution rather than silently testing a changed
   source suite.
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

## Local verification

```sh
python3 -B -m unittest validation.riscv_submission.test_submission validation.riscv_submission.test_worker validation.riscv_import.test_import
python3 -B -m unittest validation.riscv_submission.test_http
```

These checks mock SSH, process creation and compiler invocation. They cover
inventory inclusion, disabled/unconfigured execution, idempotency, lost SSH,
source drift, a blocked profile on a connected gateway, per-case eligibility,
receipt expiration, final preflight diagnostics, digest-bound collection and
unchanged original evidence. Live SSH,
compiler/toolchain prerequisites, persistent job recovery and real result
collection still require qualification after the connection is configured.
