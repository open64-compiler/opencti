# Remote submission trust boundaries

[Documentation home](index.md)

A dashboard submission selects a registered test, a target, and a supported
compiler profile. The deployment operator owns the worker configuration and
the commands that can execute. Imported results are evidence. Importing a
result adds it to the inventory and does not authorize its execution.

| Input | Owner | Treatment |
| --- | --- | --- |
| Test IDs, configured target, preset, and supported overrides | Dashboard user | The service checks the selection against registered bindings. |
| RISC-V test recipe and expected source digest | Verification worker operator | The worker matches the test ID, profile and recipe digest against its private approved registry. |
| H20 entry point, fixed arguments, input paths, CUDA toolchain and Slurm routing | Dashboard deployment operator | The service snapshots the site-owned files into a pinned packet. The worker invokes the declared entry point and validates CUDA override options. |
| SSH identity, host keys, toolchain, registry and spool paths | Site operator | The operator configures these outside the source checkout. |
| Older results, failure logs and baseline history | Results store | OpenCTI keeps these available for inspection. They provide no executable authority. |

## RISC-V setup and upgrades

Generate a candidate from the retained store and review it before installing
it with the worker account, as described in the [RISC-V setup guide](riscv-regression.md#configure-after-ssh-setup).
The gateway requires an approved registry before enabling a profile. A missing
approval blocks that case. A different source hash, flag, optimization, ABI or
coverage changes the recipe identity and needs a matching approval.

Update both OpenCTI checkouts. The MacBook now sends case identities and
recipe digests over SSH. The remote command is fixed by the local service
configuration and reads structured JSON on standard input. At execution time
the worker reloads its registry and uses the registered recipe to build
compiler arguments. It rechecks the exact source bytes and worker tools before
starting compilation. The transport never carries a command or flag override
for new RISC-V submissions.

Existing ticket identities remain valid. An older request containing a full
descriptor can only resolve to an exact matching approved recipe. The worker
runs the approved entry. If the previous recipe is missing or was withdrawn,
preflight stops before compilation and records an unrun attempt with the
diagnostic. Already collected results stay available for inspection.

For a dedicated RISC-V SSH identity, use a separate unprivileged worker account
and an SSH key restricted to the fixed worker gateway command. On OpenSSH,
a site administrator can set both `restrict` and a fixed `command=` on that key,
with absolute paths to the Python interpreter, worker entry point and
configuration. The forced command should ignore `SSH_ORIGINAL_COMMAND` and
accept only the structured request on standard input. Keep the approved
checkout, registry, and toolchain outside paths writable by dashboard users.
The worker uses a private spool for new output. This setup scopes the SSH
credential itself. An unrestricted shell credential retains the privileges of
its remote account.

## H20 boundaries

The dashboard's H20 bindings select operator-provided recipes. The compiler
option allowlist is checked in the launcher, when creating a packet, and
inside the worker before running the entry point. Site-owned launch scripts
and their fixed arguments are executable deployment configuration. Review
them before registration and keep their source directories protected from
untrusted modification.

Standalone reservation and staging tools serve site operators and have a
different trust boundary. The dashboard does not expose their general job
arguments. A Slurm reservation protects access to the allocated hardware.
Use site account permissions and isolation to control what the approved
workload can access within that allocation.
