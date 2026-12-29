# Run native regressions through Java dTM

The **Java dTM · Local ARM64 Docker** target schedules qualified native regression plans from **Submit tests**. The Java scheduler handles one to four concurrent plan jobs. Each job runs its selected cases through the same Python harness, pinned Linux ARM64 compiler image, resource policy, and result store as **Local Linux worker**. A selection spanning several plans becomes several dTM jobs. Cases within a plan job run in sequence. Submit up to 40 cases at a time.

## Start the scheduler

Use a Linux ARM64 Docker engine, including Docker Desktop on Apple silicon. Build the scheduler image from an OpenCTI source checkout or an installed native package containing this provider.

```sh
docker build --platform linux/arm64 -f tools/dtm-provider.Dockerfile -t opencti:dtm-scheduler .
umask 077
mkdir -p "$HOME/.opencti-dtm"
docker run --rm --name opencti-dtm --platform linux/arm64 --network none --read-only \
  --user "$(id -u):$(id -g)" --cap-drop ALL --security-opt no-new-privileges \
  --tmpfs /tmp:rw,nosuid,nodev \
  --mount "type=bind,source=$HOME/.opencti-dtm,target=/bridge" \
  opencti:dtm-scheduler --slots 4
```

Keep the scheduler running in its terminal. The spool is private to the operator and belongs to one configured dashboard. Use a canonical path outside the checkout and results directory. Only the spool is mounted into the scheduler. Java listens on loopback inside the container. The Python dashboard on the MacBook runs the actual compiler containers through its local Docker engine. The scheduler and regression worker images are separate.

## Register plans and enable Submit tests

Use a qualified Linux ARM64 compiler image ID. The [bundled campaign guide](../../cti_regression/README.md) lists the shipped packets. Register approved packets in your existing results store. Existing registrations for the same inputs and image can be reused.

```sh
python3 -B -m cti.native_catalog --state-dir "$CTI_STATE" resolve \
  --archive cti_regression/lno-inputs.tar --image "$QUALIFIED_GCC_IMAGE" --native-only
```

Start the dashboard with its current settings and add the dTM spool option. For the installed laptop launcher, append the option when you start it.

```sh
"$HOME/Library/Application Support/OpenCTI/laptop/start-dashboard" \
  --dtm-provider-root "$HOME/.opencti-dtm"
```

In **Submit tests**, select **Java dTM · Local ARM64 Docker**, choose a compiler and preset, and select the cases. **Check worker prerequisites** checks the scheduler and the pinned local image. The catalog reports why the target is unavailable when the scheduler is stopped. Test names and existing results remain visible.

## Follow a run, cancel, and reopen a failure

After submitting, open **View run in Run matrix**. The submission records each child run and its Java task ID. **Cancel submission** requests cancellation for its queued and running child jobs. A queued cancellation releases the queue entry without starting a compiler container. A running cancellation ends the current worker process and retains available phase output. A run that already completed keeps its verdict.

Open **Results** to inspect case artifacts. Use **Open debugging session** on a replayable failure. The new Docker workspace uses the captured source, scripts, environment, baseline, and pinned compiler image. Replay uses the local debugging session and remains available after the scheduler stops.

The [execution-provider API](execution-providers.md) exposes capabilities, checks, submission, status, cancellation, and results under `/v1/execution-providers/java-dtm`. Submissions are durable in the laptop results store. Reconnecting the dashboard to the same spool resumes observation. If the Java process is replaced before it confirms a job, that ticket is marked **Connection unknown**. Review its saved state before submitting another run. Java’s in-memory queue cannot be recovered from the spool. Keep the spool for diagnosis and keep retained results in their existing store.

The [fixed-fixture dTM pilot](dtm-native-pilot.md) remains available for testing the Java scheduler in isolation. This provider is for qualified local ARM64 regressions. Site dTM pools, SSH workers, Slurm allocations, and B02 follow their own deployment and verification procedures.


## Administer a managed local pool

Managed pools support direct Linux workers and Docker workers. See [automatic worker selection](#automatic-worker-selection-and-target-matching) and [direct Linux setup](#run-directly-on-linux). The following example uses Docker. The controller keeps up to two idle workers per granted machine ready and starts additional containers on demand. Java chooses the machine for each unit. The controller checks the worker identity and runs all cases from that unit in a single-use container.

```text
React pool page or TM.py → authenticated Python API on the controller
                                ↕ inventory, grants, groups and cancellation
                      Docker scheduler running Java
                   TaskScheduler → TaskAssignment → UnitTask
                                ↓ machine per unit
                   Python controller and dtm_runUTM.py
                        ↙ packet and recipes ↘
             Local Docker worker A        SSH Docker worker B
              Python + GCC                 Python + GCC
            compile, run, compare        compile, run, compare
                        ↘ phase evidence ↙
               Python verifier → local results store → Run matrix
                                      ↓ captured failure
                           Fresh private Docker replay
```

The scheduler and worker containers have networking disabled. The controller uses private pipes for local workers and Docker over SSH for remote workers. Workers use a read-only root and private temporary storage. They receive no bind mounts, store access, credentials or Docker socket. SSH runs on the controller outside the containers. The example below starts locally. See the two-machine procedure below for SSH deployment.

Rebuild the scheduler image from the same checkout as the controller. Managed protocol version 6 checks task reservations, pauses and slot readmission under the Java scheduling lock. Direct Linux compiles the matching Java sources at startup. Older managed scheduler images fail the startup check. Prepare a fresh directory outside the checkout and the results store. The following example defines two local profiles, initially disabled with no grants. The managed importer reads explicit machine profiles, pool memberships and protected user defaults. It ignores Classic commands and paths.

```sh
umask 077
export POOL_ROOT=$(mktemp -d)
export SCHEDULER_IMAGE=$(docker image inspect --format '{{.Id}}' opencti:dtm-scheduler)
export QUALIFIED_GCC_IMAGE
cat > "$POOL_ROOT/site.xml" <<'XML'
<dTM>
  <machine><host>builder-a</host><os>Linux</os><arch>aarch64</arch><cpus>1</cpus><service>native</service></machine>
  <machine><host>builder-b</host><os>Linux</os><arch>aarch64</arch><cpus>1</cpus><service>native</service></machine>
  <pool><name>Default</name><host>builder-a</host><host>builder-b</host></pool>
</dTM>
XML
python3 - <<'PY'
import json, os, pathlib, secrets
settings = {"scheduler_image": os.environ["SCHEDULER_IMAGE"],
            "worker_image": os.environ["QUALIFIED_GCC_IMAGE"],
            "admin": {"actor": "operator", "token": secrets.token_urlsafe(32)},
            "client": {"actor": "tester", "token": secrets.token_urlsafe(32)}}
with (pathlib.Path(os.environ["POOL_ROOT"]) / "config.json").open("x") as stream:
    json.dump(settings, stream)
PY
python3 -B -m cti.serve --state-dir "$CTI_STATE" --port 0 --dtm-pool-root "$POOL_ROOT"
```

Retain the pool directory across restarts. Use a private local filesystem, mode 0700 for the directory and 0600 for the credential file. Bind it to one store and worker image. Run one controller per spool. The scheduler container has networking disabled and communicates over private standard streams. The controller probes each configured engine and pinned image.

1. Follow **Run matrix → dTM pools** at the printed loopback address. Use the separate administrator token from the private file. Keep credentials out of URLs and command arguments. Browser writes also require the dashboard origin and intent.
2. Choose **Grant slots** for each host, enter one slot for this small demonstration and a reason, then **Enable** each machine. A blank expiry gives permanent capacity. Check that the applied revision matches the requested revision and each machine shows a distinct Docker ID. Add a pool and select **Add member** to share a host. The same grant covers all memberships. An extra registration requires an approved, previously removed XML profile.
3. Sign out and use the client token. Under **Submit tests** enter a retained regression plan ID, a pool and a stable run key. One compatible group contains one Java task per nonempty unit. A v1 regression-suite packet covers one unit. For several units, use `opencti.regression-suite/v2` with a common worker, omit the top-level unit and key each case by its full ID such as `Regression/First/check.c`. The selection and source tree must match. See the [two-unit fixture](../../validation/dtm-python-worker/managed.py).
4. Follow per-unit assignments, Docker IDs, tags and result links. The recorded ID stays with each task after its worker exits. **Evidence verified** means the controller checked the transfer manifest and published the child run. Check the verdict separately. The controller records the scheduler and grant generations, task mapping, dispatch log and per-unit receipt. It checks the returned file sizes and SHA-256 hashes in `units/N/transfer.json`, the child journal, objects, pinned plan, recipes and test identities before committing the child run to the dashboard store. Each child can be collected once. The parent job tracks totals. A failed comparison is a completed dispatch.
5. Use **Drain** to stop placements while preserving active work. Expiry, grant reduction and revocation also leave running work intact. Detach changes one membership and refreshes queued selection. For global removal, disable, wait for active work to finish and revoke the grant. Keep Default and all configured user defaults.

For CLI submission, provide the client token through `OPENCTI_DTM_TOKEN` and use the same state directory as the dashboard. A fallback can be specified as `Primary/Secondary`. The CLI returns 0 for success, 1 for completed test failures and 2 for incomplete work or a submission error.

```sh
python3 -B bin/TM.py --state-dir "$CTI_STATE" run --plan "$PLAN_ID" \
  --provider java-dtm --pool Default --dtm-port "$PORT" --run-key nightly-001
```

### Automatic worker selection and target matching

With `backend` omitted or set to `auto`, local macOS uses Docker. A Linux controller with provisioned `linux_hosts` uses direct Python processes and a host JVM. Docker-only configurations continue to use Docker on Linux. Use `"backend":"docker"` to require containers explicitly. A failed Docker probe never authorizes direct execution. A pool uses one backend. Use separate controller spools for the two execution environments.

Java filters the primary and fallback pools by Linux OS, architecture, native service, minimum core count, health and grants. The managed native service schedules CPU regressions. Each machine entry describes an execution profile on its physical host. The inventory reports `os`, `arch`, `service` and `device_type: cpu` before dispatch. A GPU-equipped native Linux workstation can also execute approved CUDA applications through the managed GPU reservation provider. Each GPU application reserves one compatible GPU UUID and uses one slot from the same CPU grant as native regression units. An x86-64 executable requires `x86_64`. An idle `riscv64` machine cannot substitute. The managed page shows machine and job architecture, with process IDs for direct workers and container IDs for Docker. A missing compatible architecture returns a conflict. A compatible machine that is busy or drained can leave the job queued.

| Plan platform | XML architecture | ELF machine |
| --- | --- | --- |
| `linux/amd64` | `x86_64` | 62 |
| `linux/arm64` | `aarch64` | 183 |
| `linux/riscv64` | `riscv64` | 243, direct Linux only |

The controller checks the pinned platform, target options and eligible machines. Each host probe compiles a small C object with `/usr/bin/gcc` and checks its ELF machine type. The worker checks the linked binary before running it. Managed execution requires native little-endian 64-bit targets. Cross-compilation, emulation and CPU instruction-set extension matching are outside this path. Use the separate compile-only provider for cross-builds. Local execution was verified on ARM64. The Java tests use simulated x86-64 and RISC-V inventory.

### Run directly on Linux

Use dedicated, unprivileged accounts on trusted Linux hosts. Tests run with the worker account's filesystem and network access. Use only reviewed source, hooks and compiler options. Prefer an SSH worker account separate from the controller and restrict access to its credentials and store. Local direct workers share the controller's account. File size, address space and time limits apply per process. Use site controls for stronger resource and network isolation.

Install the same OpenCTI version on each host. The controller needs Python 3, Git for a source checkout and a JDK with `javac` and `java` (tested with JDK 17). Workers need `/usr/bin/python3`, native GCC and binutils, Bash, tar, cmp and diff. Additional native compilers can be registered as execution profiles. Use a writable, executable `/tmp`. No shared workspace or Docker installation is required. Use preconfigured SSH aliases with verified host keys and batch access. Probe each authorized worker with its installed path.

```sh
/usr/bin/python3 -I -B -u cti/dtm_process.py probe
ssh -T -oBatchMode=yes -oStrictHostKeyChecking=yes builder-b \
  /usr/bin/python3 -I -B -u /opt/opencti/cti/dtm_process.py probe
```

The probe prints `host_id`, `platform`, `toolchain`, `compiler_arch`, worker version and load. Compare the output to the intended machine. A minimal Linux installation without a stable machine ID uses the boot ID, which requires requalification after reboot. Keep one toolchain fingerprint per architecture. All hosts of that architecture must match it.

From a source checkout, run `python3 -B validation/dtm-python-worker/direct.py` for a disposable local test with at least three visible cores. For two physical machines use a separate `targets.json` like the following, replacing all probe values. This acceptance exercises two machines of the same architecture and toolchain. The first is local and the second uses SSH. Use synchronized clocks.

```json
{
  "platform": "linux/amd64",
  "linux_toolchain": "<toolchain from the probe>",
  "linux_hosts": {
    "a": {"host_id": "<local host_id>"},
    "b": {"host_id": "<remote host_id>", "ssh": "builder-b", "script": "/opt/opencti/cti/dtm_process.py"}
  }
}
```

```sh
python3 -B validation/dtm-python-worker/direct.py --targets targets.json
```

The fixture requires two different host IDs and verifies concurrent units, evidence, cancellation, a deliberate comparison failure, a fresh run of the pinned plan and restart. It uses a temporary pool and results store. The acceptance command executes tests on the listed hosts.

For ongoing use, first pin a reviewed native regression packet whose `regression-suite.json` declares the selected worker platform and compiler path. For the default GCC profile use `/usr/bin/gcc` and its probe fingerprint.

```sh
python3 -B bin/TM.py --state-dir "$CTI_STATE" plan --archive "$PACKET" --linux-toolchain "$FINGERPRINT"
```

Create a new private pool root. Reuse the `site.xml` structure from the Docker example with host names `a` and `b` and their actual XML architectures. Start from the targets JSON above and add the following controller fields to `config.json`. Generate distinct tokens locally with `secrets.token_urlsafe(32)`. Use mode 0700 for the directory and 0600 for the file. Only list reviewed plan IDs. Restart the controller after changing the approval list.

```json
{
  "admin": {"actor": "operator", "token": "<random admin secret>"},
  "client": {"actor": "tester", "token": "<random client secret>"},
  "approved_plans": ["<plan_id from TM.py>"]
}
```

For a mixed pool replace `linux_toolchain` with `linux_toolchains`, for example `{"linux/amd64":"<x86 GCC fingerprint>","linux/riscv64":"<RISC-V GCC fingerprint>"}`. Each machine's XML architecture selects its default profile. Pin a separate plan per target and compiler. Start the same dashboard with `--dtm-pool-root`. Grant slots and enable hosts in **dTM pools**. Run with `TM.py --provider java-dtm` as above.

By default direct workers transfer the pinned packet and recipes over private standard streams. For temporary SSH outages use [detached collection](#collect-after-a-docker-connection-outage). Each unit starts in its own scratch directory. The controller checks assignment identity, phase records and returned file hashes. To reproduce a failure submit the same approved plan with a new run key. Direct runs retain inspection evidence. A portable Docker debugging session requires a pinned Docker image. If a worker exits abnormally with an abandoned scratch directory, verify the original process and descendants have stopped before the site operator cleans up. Unconfirmed stops retain the reservation.

### Inspect physical hardware and execution profiles

The administrator's **Physical hardware and execution profiles** panel lists the registered CPU profiles grouped by their host identity and shows the currently observed CPU core count, pool grants, GPU devices, CUDA target, VRAM, utilization and driver. SSH probes use the already configured worker connection and verify its pinned identity through the regular worker health checks. Discovery runs independently of CPU admission. Unavailable or stale GPU observations are labeled. GPU utilization is telemetry, and GPU reservations are managed by the applicable provider.

For a site that uses several execution profiles or wants recognizable physical host names, add a `physical_hosts` mapping to the private pool configuration. List each registered profile once. For a CUDA workstation, optionally provide the absolute `nvcc` executable path to query its version.

```json
{
  "physical_hosts": {
    "laptop": {"profiles": ["laptop-cpu"]},
    "gpu-workstation": {
      "profiles": ["gpu-workstation-cpu"],
      "nvcc": "/opt/cuda/bin/nvcc"
    }
  }
}
```

This metadata describes host capabilities. The hardware panel and its API data require administrator credentials. For GPU dispatch, configure a trusted direct Linux profile and enable GPU reservations as described below.

### Size grants from physical cores

In **dTM pools → Manage capacity**, select **Grant slots** for a new grant or **Change grant** to adjust an existing one. Enter a reason and apply. New grants default to **80% of available cores**, rounded down with a one-worker minimum. For example, 18 cores give 14 workers and 128 cores give 102. Existing smaller grants stay in place. Each slot runs one unit. Increasing capacity helps when multiple units are ready.

The probe groups Linux hardware threads by their core sibling sets and uses the cores available to the worker. The Classic XML `<cpus>` value does not cap managed worker grants. On a local Mac the controller also reads `hw.physicalcpu` and uses the smaller of the host and Docker VM counts. A remote VM can report only the topology exposed by its hypervisor. Check that count against the hardware before granting capacity. Missing or stale topology blocks new placements.

Profiles on one Linux host or Docker engine share the budget. The form subtracts other unexpired grants, including reserved capacity on a disabled profile. Revoke unused grants. For example, after granting four workers on an 18-core engine, another profile on that engine can use ten. A separate 18-core machine has its own fourteen. Set `capacity_percent` in the private `config.json` to override 80 with an integer from 1 through 100. Restart after a configuration change. The controller limits total grants to 1,024 workers. This is an admission limit. Size grants for the memory, temporary files and CPU demand of the actual tests. A lower limit stops new placements until running work drains.

The controller probes each host or engine about every ten seconds. The page reports core count, CPU idle percentage, available memory, free disk space and swap usage. Docker Desktop reports VM counters. The default `load` settings in `config.json` are `{"min_idle":0,"min_memory_mib":128,"min_disk_mib":64,"max_swap_used":100}`. Adjust them for the workload. Java favors idle machines and stops assignment when a probe fails, crosses a threshold or reaches 30 seconds old.

### Validate two physical machines

This procedure covers Docker. For direct workers use the [Linux procedure](#run-directly-on-linux). Use the source checkout on a trusted controller and two authorized Docker engines. One can be local. Use synchronized clocks for the overlap test. The managed controller, scheduler, plans and worker images must agree on `linux/arm64` (XML `aarch64`) or `linux/amd64` (XML `x86_64`). Local verification covered ARM64. The earlier local dashboard pilot still requires ARM64.

1. Use existing SSH aliases with verified host keys, strict host checking, batch authentication and permission to use Docker. Access to a Docker engine is privileged. Use dedicated, trusted accounts. Keep credentials with the operator. No browser-supplied connection strings or remote Docker TCP listener are required.
2. Rebuild the scheduler from this checkout because the managed protocol changed. Have the **same qualified GCC image ID** on the controller and both workers. The controller needs it for plan resolution and independent replay. Use a trusted registry or transfer a saved image with `docker image save` and `docker image load`. The worker needs Python 3, GCC, Bash, tar, cmp and diff. Use the full image IDs.
3. In this example the controller is machine `a`. Machine `b` runs a different Docker engine. Replace `builder-b` and `approved-gcc` with your SSH alias and image tag.

```sh
umask 077
PLATFORM=linux/arm64
docker build --platform "$PLATFORM" -f tools/dtm-provider.Dockerfile -t opencti:dtm-scheduler .
SCHEDULER_IMAGE=$(docker image inspect --format '{{.Id}}' opencti:dtm-scheduler)
QUALIFIED_GCC_IMAGE=$(docker image inspect --format '{{.Id}}' approved-gcc)
REMOTE_ID=$(docker --host ssh://builder-b info --format '{{.ID}}')
docker --host ssh://builder-b image inspect --format '{{.Id}}' "$QUALIFIED_GCC_IMAGE"
CHECK_DIR=$(mktemp -d)
cat > "$CHECK_DIR/targets.json" <<JSON
{
  "platform": "$PLATFORM",
  "local_hosts": ["a"],
  "ssh_hosts": {"b": {"ssh": "builder-b", "engine": "$REMOTE_ID"}}
}
JSON
python3 -B validation/dtm-python-worker/site.py --targets "$CHECK_DIR/targets.json" \
  --scheduler "$SCHEDULER_IMAGE" --worker "$QUALIFIED_GCC_IMAGE"
```

If the remote image store reports a different ID for the same imported image, set `"image": "sha256:..."` on that SSH host entry to its full remote ID. The controller checks both pinned IDs, the runtime configuration and the ordered uncompressed filesystem layer digests. The plan and replay retain the controller's original image identity. Each assignment records the remote image ID when it differs.

Preflight runs disposable load probes and checks engine identity, platform, image and health. It rejects a single engine reached by two names. For two remote workers use `"local_hosts":[]` and provide separate SSH entries for `a` and `b`. Once preflight succeeds, run the acceptance fixture on the authorized hosts.

```sh
python3 -B validation/dtm-python-worker/site.py --targets "$CHECK_DIR/targets.json" \
  --scheduler "$SCHEDULER_IMAGE" --worker "$QUALIFIED_GCC_IMAGE" \
  --execute --report "$CHECK_DIR/acceptance.json"
```

The fixture uses a temporary pool, store and replay workspace, one slot per machine and no worker-loss injection. Expect `distinct_engines` equal to 2, positive `overlap_ms`, one `SuccessExec` and one deliberate `DiffPgmOut`. It verifies evidence, queued and running cancellation, restart and replay with the original containers gone. Replay should compile and run successfully and return 1 at comparison. The report must be a new file. Verify separately that the engine IDs belong to different physical hosts.

For a persistent managed pool, add the three target fields to the private controller `config.json` before first startup. Match the map keys to your XML profiles, listing every machine exactly once. Store the SSH aliases and engine IDs only in this file. Reuse the same mapping on restart. Each SSH worker has a private temporary directory for numbered requests and responses. The controller can retrieve a dropped response again without repeating the case. Set `"resumable":true` to use this protocol for local workers too.

### Set user scheduling policy

In `config.json` the `admin` and `client` entries are required. Add named clients in `clients`, an array of `{"actor":"name","token":"<unique secret>"}` records. Use distinct random credentials. Initial priority and default pool come from the matching XML user, otherwise priority 2 and pool `Default`. Administrators can edit **Scheduling policies** on the pool page. Limit concurrent units across all of an owner's groups, set the default and maximum priority from 0 through 9999 and restrict allowed pools. An empty list allows every ordinary pool. Both primary and fallback must be allowed. Priorities starting at 9000 precede ordinary submissions. For ordinary work Java rotates owners and prefers higher-priority work within an owner. Use `--priority` and `--pool` with `TM.py` or omit either to use the account default.

### Managed API and recovery

Non-browser clients send a bearer credential. All paths below are relative to `/v1/dtm/`. Mutations use JSON. Every inventory or policy change includes the current integer `revision`, a unique `operation` string and a nonempty `reason`. For example, send `{"operation":"grant-a","revision":0,"reason":"nightly","machine":"builder-a","slots":1,"expires":0}` to `capacity-grants`. Repeating the identical request returns its recorded receipt. Reuse with different parameters or a stale revision returns 409. For an uncertain acknowledgement, retry the identical operation.

| Method and route | Purpose |
| --- | --- |
| GET `pools`, `pools/NAME`, `machines/HOST`, `capacity-grants/HOST`, `allocations` | Inspect inventory, grant and visible jobs. The client sees its own jobs. |
| POST `pools`, `pools/NAME/delete`, `pools/NAME/members`, `pools/NAME/members/remove` | Create with `pool`, delete an unused pool or change one `machine` membership. |
| POST `machines`, `machines/HOST/enable`, `machines/HOST/drain`, `machines/HOST/disable`, `machines/HOST/remove` | Register an approved `machine` or change admission. |
| POST `capacity-grants`, `capacity-grants/HOST/renew`, `capacity-grants/HOST/revoke` | Use Unix expiry seconds. Omit `slots` on creation to use the current core budget. Supply it on renewal. |
| GET `policies`, POST `policies/ACTOR` | Clients can read their own policy. Admins can set `priority`, `max_priority`, `default_pool`, `pools` and `slots` with the standard revision, operation and reason. |
| POST `jobs`, GET `jobs/KEY`, POST `jobs/KEY/cancel` | Submit with `plan`, `run_key` and optional `pool`, `priority` and CPU options `resume_unstarted` and `retry_lost`. Read an individual attempt with GET. Cancel with an empty JSON object. |
| POST `jobs/KEY/pause`, POST `jobs/KEY/resume` | Supply the current `ticket`, exact task `identity` and a positive `sequence`. The owner or administrator can pause a streaming CPU unit between cases. |
| GET `reservations`, POST `reservations`, POST `reservations/OP/release` | Inspect, request or release an exclusive machine. Owners see their own requests. Administrators see all requests. |
| POST `scheduler/handover` | An administrator supplies the current scheduler ID and a reason to replace the managed JVM. |
| POST `jobs/KEY/reconcile` | Admins can recheck interrupted jobs using an empty JSON object. |
| GET `jobs/KEY/campaign` | Use the original CPU run key to see combined status, totals and the latest assignment per unit. The owner and administrators can read it. |
| POST `jobs/KEY/retry` | The owner or admin supplies a fresh `run_key` to retry only confirmed lost units. Repeating that key returns the same retry. |

Drain or cancel before stopping the controller. Retain the private spool. A changed site XML blocks startup. On restart the controller checks recorded assignments, the original Docker engine, ownership and evidence. The Java queue is volatile. By default, confirmed unstarted work becomes eligible for explicit retry. An uncertain start blocks fresh admission until resolved. Use **Reconcile** after restoring connectivity. Keep the original spool and investigate conflicting evidence. Never infer success from a missing return or resubmit because an HTTP response was lost.

**Retry lost units** creates a linked job with fresh unit identities, up to three attempts including the original. Completed siblings and comparison failures keep their evidence. Use replay for a failed comparison.

### Pause a CPU unit between cases

Use `Pause after case` on a running CPU unit with at least two cases. The collector finishes the current case, checks its evidence and waits before sending the next case. A request during the last case ends with the unit. Until the page shows `Paused`, the assignment still consumes its machine slot. Use `Withdraw pause` to cancel a pending request.

In `Machine capacity`, `Inactive` includes paused workers and retained benchmark requests. The `paused` count includes workers waiting for readmission. A paused unit releases its machine slot while retaining its worker, memory, original assignment and owner concurrency charge. A different eligible unit can use the slot. At most one worker can pause per machine profile. A pause alone provides no exclusive access. To run a benchmark, request a performance reservation and wait for `active`. Release the reservation before resuming.

Choose `Resume unit` to request readmission on the same worker. The scheduler rechecks the current pool, user policy, grant, machine load, health and exclusive holds. The unit waits if the slot is busy. The worker receives the next case only after Java grants the slot. A planned scheduler handover preserves the pause.

Each unit has four minutes of total pause time, including the wait for readmission. This leaves time to finish the exchange before the mailbox worker's five-minute idle limit. Expiry or cancellation preserves completed cases and cancels the rest. Use short pauses and check the displayed expiry. Resolve pauses before stopping the controller. Streaming pauses do not survive a controller crash. GPU tasks, single-case units and offline batches with `offline_seconds` above zero cannot pause. Offline workers already have their remaining cases.

The managed CLI uses `OPENCTI_DTM_TOKEN` and the loopback port. For task 1 of run `nightly`, use the same sequence for a pause and its corresponding resume.

```sh
python3 -B dtm/bin/dtm.py pause nightly 1 --dtm-port "$PORT" --sequence 1
python3 -B dtm/bin/dtm.py resume nightly 1 --dtm-port "$PORT" --sequence 1
```

For the API, read `GET jobs/nightly` and send `{"ticket":"TICKET","identity":"GROUP:1:UNIT","sequence":1}` to `POST jobs/nightly/pause`. Read `tasks["1"].pause.state` until it becomes `paused`. Send the same body to `POST jobs/nightly/resume`. Repeat the same sequence after a lost response. Increment it only for a new pause. The run key, ticket and identity must belong to the same assignment.

### Retry a lost CPU worker

Use this only for repeat-safe work. The original program might have run before the worker disappeared. In the submission form, set `On confirmed worker loss` to `Retry repeat-safe units`. The API option is `"retry_lost":true`. The default is manual recovery. An equivalent submission uses the managed CLI.

```sh
python3 -B bin/TM.py --state-dir "$CTI_STATE" run --provider java-dtm \
  --plan "$PLAN_ID" --dtm-port "$PORT" --run-key worker-check --retry-lost
```

The controller waits for siblings to finish. Every unfinished unit must have a confirmed stopped worker on the original host and a matching interrupted dispatch. A disconnect alone is insufficient. A cancellation, returned case, partial output, conflicting allocation or uncertain start prevents automatic retry. The controller checks the current owner, pool, plan, compiler, architecture and priority policy before requesting fresh assignments. No unit gets more than three attempts including the original. GPU jobs use separate recovery.

The original run key follows automatic retries for cancellation. The `Campaign` line on the original job links to the latest attempt. The CLI with `--retry-lost` reads `GET jobs/worker-check/campaign`. The response lists `jobs` in order, maps `units` to their latest assignments and reports `completed_units` and `unit_count`. Only a complete campaign has `totals` in test, pass, fail order. A completed comparison failure counts once even when another unit needs a retry. Read each `jobs/KEY` for the original receipts and errors. If the CLI disconnects, repeat the same submission with the same run key and flags.

### Restore queued CPU units after restart

Under **Submit tests**, choose **Restore unstarted CPU units** for the individual job. The equivalent HTTP field is `"resume_unstarted":true`. For the managed CLI, add the flag at submission.

```sh
python3 -B bin/TM.py --state-dir "$CTI_STATE" run --provider java-dtm \
  --plan "$PLAN_ID" --dtm-port "$PORT" --run-key queue-check --resume-unstarted
```

After a restart the controller checks the original group manifest, task identity and staged store for every queued unit. A dispatch marker, mismatched assignment or missing evidence blocks restoration. Running units must first return verified results or qualify for the combined recovery described below. A withdrawn permission or a changed plan approval also requires review. Existing holds and current capacity, pool, compiler, architecture and priority limits still apply.

The controller returns the remaining units to Java under the same run key, ticket and task identities. Completed siblings keep their original receipts and count toward the final totals. Inspect `queue_restores` in the job response or on the pool page. While a detached assignment is unresolved, **Cancel queued recovery** withdraws the pending work. The controller still reconciles the detached assignment. GPU jobs retain their separate device recovery path.

### Recover queued units and a lost worker together

For repeat-safe CPU campaigns, enable both recovery choices at submission. The defaults remain manual. The HTTP fields are `"resume_unstarted":true` and `"retry_lost":true`.

```sh
python3 -B bin/TM.py --state-dir "$CTI_STATE" run --provider java-dtm \
  --plan "$PLAN_ID" --dtm-port "$PORT" --run-key restart-check \
  --resume-unstarted --retry-lost
```

If a controller stops with a running unit and a queued sibling, recovery first checks the original worker and its records. A surviving worker returns its original evidence. For a confirmed loss with no verdict or partial output, Java restores the unstarted sibling under its original identity. After that work finishes, the controller checks the lost assignment again and requests a fresh attempt for that unit alone. The original campaign reports the combined totals.

An unreachable worker, a conflicting allocation or an incomplete transfer requires reconciliation. A unit with even one saved verdict is ineligible for automatic retry. The three-attempt limit and current policy still apply. A loss alongside queued work requires both options for automatic recovery.

### Assign hosts to one scheduler

Use one scheduler per physical host. When Classic and managed dTM coexist, point Classic `DTM_HOST_AUTHORITY_FILE` and managed `config.json` field `host_authority_file` at absolute paths to the same operator-controlled ASCII inventory. Both settings are optional. Rebuild Classic with these changes before enabling the check. For example, use `"host_authority_file":"/etc/opencti/dtm-hosts"` with this file.

```text
# One physical host per line
classic legacy-a legacy-a.example
managed builder-a builder-a.example gcc-a clang-a
managed builder-b bench-b
```

The first name after the scheduler identifies the host. Include every XML profile, performance profile and SSH host alias on its host's line. Omit the username in `account@host`. Names are case insensitive and trailing dots are ignored. Unlisted profiles, duplicate names and profiles assigned to the other scheduler are rejected. The Classic check also covers signed dynamic registrations. Administrators see each managed profile's host under **Machine capacity**. Managed reservations cover all aliases on a line in addition to detected hardware groups.

The `classic` and `managed` rows make static assignments. Use them when the schedulers run on different computers. Missing aliases, differing files or a controller without this check can still allow conflicting assignments. Drain the affected hosts, release reservations and stop both controllers before editing the inventory. Reconcile the managed inventory when changing site XML.

### Transfer a shared host between running schedulers

For controllers running under one trusted account on the same computer, a `shared` row lets the schedulers take turns using a physical worker. The queues remain separate. The entire host belongs to one scheduler at a time, including compiler aliases, performance profiles and GPU claims.

1. Rebuild Classic and the managed scheduler from the same checkout. Docker sites need the updated protocol 6 image with the `DRAINED` command. Direct Linux compiles these sources at startup.
2. Use the same absolute, local inventory file for both controllers. Include every alias on one row, for example `shared builder-a builder-a.example classic-a perf-a gcc-a clang-a`. Keep Classic and managed XML inventories separate.
3. Before starting either scheduler, create the private sibling directory with `mkdir -m 700 "${DTM_HOST_AUTHORITY_FILE}.claims"` as the scheduler account. Use durable local storage with atomic exclusive file creation. Keep the directory and its parent under operator control. Never give test workers access to the directory. Avoid replicated files, network shares and separate copies. Use a fresh private managed spool for the initial switch to sharing. Preserve the previous spool and results. Subsequent starts must reuse the original shared spool and path.
4. In **Machine capacity**, check the owner for each shared host. **Enable** a managed profile and grant slots to request the host. An existing Classic unit or performance lock takes precedence until it finishes. A waiting grant offers zero slots. The controller retries automatically. Classic can continue scheduling on other hosts.
5. To return the host, finish or cancel paused work and release benchmark reservations. **Drain** every managed profile on that row. Disabling profiles or revoking or expiring the last enabled grant also starts a drain. Wait for **Free**, **Classic** or **Classic benchmark**. Java checks for pending starts and inactive assignments. The controller checks worker cleanup, uncertainties and reservations. An enabled permanent grant keeps the host even between jobs.

Claims survive controller exit. Restart managed dTM with its original spool to reconcile its own claim. Release Classic benchmark locks before a Classic server handover. An unconfirmed Classic return, an interrupted Classic server or a transferred Classic benchmark can leave a marker requiring operator review. There is no timeout takeover. If a claim remains unexplained, stop both schedulers, verify all workers and reservations on every alias have ended, and reconcile the journals and evidence before archiving a stale marker. Never clear a claim based on age alone.

### Reserve a host for a benchmark

Declare a `Performance` pool in the initial XML, for example `<pool><name>Performance</name><host>builder-a</host></pool>`. The importer keeps it separate from ordinary job placement. On an existing inventory, set `"performance_hosts": ["builder-a"]` in the private controller configuration at restart to override that list. Keep the host enabled with an ordinary pool membership and a valid grant. Group all profiles of the same physical machine as described under [hardware inventory](#inspect-physical-hardware-and-execution-profiles).

In **Performance reservations**, choose **External benchmark**, a host, wait limit, duration and reason. Leave priority blank to use your policy default. The API accepts the following JSON at `POST reservations`.

```json
{"operation":"bench-42","machine":"builder-a","wait_seconds":300,"duration_seconds":600,"reason":"Measure compile time"}
```

Each interval must be 1–86400 seconds. Repeating the request returns its current state. The account must have access to the machine through its pool policy. The highest-ranked waiting request blocks new placements across the host's profiles while prior claims drain. A GPU claim already queued for its CPU slot can finish first. Start the external benchmark only when the request is **active**. All managed jobs, including the owner's, wait on that host. The lease ends at the earlier of the requested duration or the grant expiry. Stop the benchmark by then. The scheduler controls its own admissions only and cannot terminate an external benchmark.

The owner or an administrator can choose **Release** or send `{}` to `POST reservations/bench-42/release` while waiting or active. Requests survive controller restarts. Use one scheduler for each host. A standalone Classic socket server has its own queue. Never assign the same host to both schedulers.

Requests accept an optional integer `priority` up to the account ceiling. Higher values go first. Ties retain arrival order and an active lease always runs to release or expiry. Lowering the ceiling caps pending requests. To allow another machine include `"alternatives":["builder-b"]`. The controller prefers an available candidate and holds one physical host at a time. A waiting request can move when a host becomes free. Use the returned `machine` after activation.

### Request exclusive use for a running task

Choose your running CPU or GPU assignment under **Reservation for**, then select the **Performance host**. The API accepts a `task` object containing the exact `run_key`, `ticket` and task `identity` from `GET jobs/RUN_KEY`. Set `machine` to one authorized performance profile with the job's architecture. Omit priority and alternatives. The request inherits the current job priority up to the account ceiling.

| Target | What has to be true before activation |
| --- | --- |
| Assigned physical host, including another profile on it | Java confirms the identified task occupies the only active slot. Other running assignments on the physical host and competing GPU claims have drained. For GPU jobs the task must still own its original device UUID and CPU slot. |
| A different physical host | Java verifies that the original assignment is running and the held target is idle. The request waits in priority order alongside external requests. All target profiles and GPU claims must drain. |

An upgrade on the assigned host takes precedence over external waiters because the requesting task itself prevents the host from draining. Only one such upgrade can wait per physical host. Each task can have one pending or active reservation. The controller rejects circular waits between hosts.

Wait for **active** before taking measurements. A reservation controls managed admission. The task stays on its original machine and keeps its device claim. A running task continues executing. A paused CPU unit waits for readmission. Any separate benchmark and its toolchain are the caller's responsibility. A host reservation cannot allocate a second GPU. By default, completion, cancellation, release or expiry ends the lease. During restart, an unresolved running assignment keeps its existing hold until reconciliation or expiry.

### Keep a benchmark reservation after CPU return

Choose a running CPU assignment in `Reservation for`. Set `After verified CPU return` to `Keep until release or expiry`. An authenticated task reservation can include `"keep_after_return":true`. Only the task owner can request it while the task runs. GPU and external requests cannot opt in.

The worker continues normally. After the controller confirms worker cleanup and verifies the returned evidence, the CPU task can finish and its reservation can remain waiting or active. The completed test keeps its verdict, including any comparison failure. An inactive task does not occupy a worker or a user slot. The machine table counts it under `Inactive` on its original profile. The performance host and its aliases remain subject to the normal queue and exclusive hold. Reserving the source itself keeps that host unavailable to other work. A separate source host can take new work.

Check `inactive_since` on the reservation and wait for `active` before running the separate benchmark. Neither handover nor restart extends the wait deadline or lease. The task result and the reservation have separate lifetimes. Release the reservation by its operation ID when finished. Cancelling the original job also withdraws a retained request without changing published test results. A cancelled task, failed dispatch or rejected transfer cannot establish an inactive reservation. During uncertain recovery the existing fence stays in place until reconciliation or expiry.

### Enable reservation notices

To opt in, set `"reservation_mail":{"tester":"tester@example.org"}` in the private pool configuration for the desired accounts. The API exposes whether your account is enabled. Only the controller configuration supplies addresses. Activation, release, expiry, timeout and cancellation generate private messages in `reservation-mail/` under the pool spool. An outbox write failure is retried by the controller.

A site operator can schedule this command under the pool account to submit messages to the local mail transport. It delivers real mail when configured.

```sh
python3 -B -m cti.dtm_mail --pool "$POOL_ROOT" --sendmail /usr/sbin/sendmail
```

The command marks accepted files with `.sent`. Failures leave `.eml` files for retry. A crash between mail acceptance and renaming can repeat a message with the same Message-ID. Check current lease status before using a host.

### Use the Classic lock commands with a managed pool

The Python clients default to the Classic Java socket. For **external** benchmark requests on a managed pool, set `OPENCTI_DTM_TOKEN` to the pool credential and pass the loopback port to both commands. Use a unique operation ID for each benchmark.

```sh
python3 -B dtm/bin/getlock.py builder-a -locktime 10 -waittime 5 \
  -info "Compiler benchmark" --operation build-42 --dtm-port "$PORT"
# Run the benchmark only after the command prints the acquired hostname.
python3 -B dtm/bin/releaselock.py builder-a --operation build-42 --dtm-port "$PORT"
```

The CLI uses minutes. Each interval is capped at 1440 minutes, including a zero or omitted wait. The HTTP API uses seconds. You can set `OPENCTI_DTM_PORT` instead of passing the port. Use `-priority` within your account ceiling for an external request. A comma-separated list or host file lets the controller choose among eligible machines. Retry the same operation after a lost reply. The `-reserve` option returns JSON immediately. Check for active status on the pool page. Release by operation ID to withdraw a waiting request.

For a task reservation, run the client on the controller with `OPENCTI_DTM_RUN_KEY`, `DTM_GROUP_ID` and `DTM_TASK_ID` for the current assignment. Specify the desired host and omit `-priority`. With a list, the client prefers the current profile if eligible, then the first compatible listed host. Use one explicit target for a cross-host request. For a managed CPU task add `--keep-after-return` to `getlock.py` to retain the benchmark request. Reuse the same `--operation` and task environment to query the original request or release it after CPU completion. The client resolves the exact task using the authenticated pool snapshot. Keep the pool credential on the controller. Isolated workers do not receive it.

### Run application and script units

Use an image containing the required native toolchain and GNU Make for applications. In the captured unit configuration, `UNIT_DRIVER=application.py` selects the Python adapter for Makefile compile and validate targets. `UNIT_DRIVER=script-driver.py` selects the script adapter. Include an executable collection hook under `dependencies/` and a local invoker such as `./invoke` under the unit's `Src/` directory. The collection hook lists one case per line. Keep helpers and expected outputs inside the packet. These driver names select Python recipes. No legacy interpreter is required.

```sh
python3 -B bin/TM.py --state-dir "$CTI_STATE" plan --archive wrappers.tar \
  --image "$QUALIFIED_GCC_IMAGE" --wrapper-platform linux/arm64
```

Use the matching platform, `linux/arm64` or `linux/amd64`. Submit the printed plan ID through **Submit tests** or the managed CLI. Keep wrapper units separate from regression packets. For **direct Linux** use the measured compiler fingerprint in place of the image. Configure the indicated compiler through `CC` for applications and install GNU Make on the worker. Use a single compiler profile per plan. The default is `/usr/bin/gcc`.

```sh
python3 -B bin/TM.py --state-dir "$CTI_STATE" plan --archive wrappers.tar \
  --linux-toolchain "$TOOLCHAIN" --wrapper-platform linux/amd64
```

For the default direct script workflow set literal `TESTS` in `tmconfig`, for example `TESTS="alpha.txt beta.txt"`. The submitter pins that list without running any packet code. An optional captured `SCRIPT_TEST_COLLECTION_HOOK` runs as a setup check on the approved worker for each script case. Its names must agree with the pinned list. A difference prevents invocation. Application setup and run hooks must also be captured Python helpers. Review the entire packet, including scripts and Makefile commands, then add its plan ID to `approved_plans` before starting the controller. Direct workers have the account's privileges.

To discover cases without `TESTS`, first review the exact archive including every executable and record its SHA-256 separately. Use the following opt-in command only on a trusted, non-root Linux submitter.

```sh
python3 -B bin/TM.py --state-dir "$CTI_STATE" plan --archive wrappers.tar \
  --linux-toolchain "$TOOLCHAIN" --wrapper-platform linux/amd64 \
  --reviewed-collector-sha256 "$REVIEWED_ARCHIVE_SHA256"
```

**This runs packet code with your account permissions during planning.** The digest binds your review to those archive bytes. It does not sandbox the collector. Use a disposable account for trusted hooks. This path rejects links and command-line option overrides. The executable receives the captured `Src` directory as both working directory and argument, a temporary home and a limited environment. It can emit up to 256 unique names in 8192 bytes within eight seconds or the shorter unit timeout. The plan pins the names for verification on the worker. Review and approve the new plan ID separately.

### Replace the running scheduler

An administrator can open **Scheduler handover**, enter a reason and select **Replace scheduler**. For the API, read the `scheduler` value from `GET pools` and send `{"scheduler":"CURRENT_ID","reason":"Maintenance"}` to `POST scheduler/handover`. Retry the identical request after a lost response. A successful handover reports the new scheduler ID and the number of groups restored.

The controller pauses admission, restores inventory, host holds, pending groups and live assignments in the replacement JVM, then resumes scheduling. Existing worker processes and evidence transfers continue. A failed restoration returns control to the old JVM. Finish cancellations and reconcile uncertain starts first. This operation requires a running controller and a responsive old JVM. For a controller crash use the restart procedure above.

### Collect after a Docker connection outage

This option covers Docker and direct Linux workers, locally or over SSH. Deploy matching controller and worker files before probing. The direct worker version includes `dtm_process.py`, `dtm_probe.py`, `dtm_endpoint.py` and `phase_worker.py`. A stale installation fails the version check.

Set `"offline_seconds": 300` in the private controller configuration. Zero keeps the normal transport. A positive value up to 3600 enables a detached worker. Input and every case recipe travel in one atomic request. The worker finishes independently after staging. It retains numbered responses in private scratch space until acknowledgement or timeout. A direct SSH site must allow the detached process to survive the end of the bootstrap session.

Reconnect within the window. The full request is limited to 16 MiB. Leave enough temporary space for the packet, work files and evidence. The direct response budget uses the plan's temporary filesystem limit. Cancellation can only reach the worker after connectivity returns. Use the original store, private spool and host configuration if the controller needs to restart.

On restart, a surviving detached assignment can return evidence even when its collector also died. The replacement collector reads the existing batch by digest, checks the original allocation and case receipts, then imports the verified result. It never sends another unit payload. Admission stays paused while a start is uncertain. Check **Reconcile** if the original host is unavailable. Keep the spool for investigation if evidence conflicts. For manual recovery after confirmed worker loss, use **Retry lost units** with a fresh key. Loss of both worker evidence and the controller journal cannot be repaired from a task ID.

### Configure mixed CPU and GPU scheduling

On a direct Linux SSH worker, add GPU staging to the private pool configuration. The machine name must match an existing native Linux execution profile already mapped under `physical_hosts`. Its `nvcc` setting identifies the installed CUDA compiler. Create the staging directory beforehand under the worker account with mode 700.

```json
{
  "physical_hosts": {
    "gpu-workstation": {
      "profiles": ["gpu-workstation"],
      "nvcc": "/home/shin/.local/opt/cuda-13.0.48/bin/nvcc"
    }
  },
  "gpu_hosts": {
    "gpu-workstation": {"staging": "/home/shin/opencti-gpu-jobs"}
  },
  "approved_gpu_plans": []
}
```

Register each application after preparing its host-generated CUDA sources and reference data. The executable `run-cti-test.sh` must produce `compare.results`, which is empty on success. The application uses `NVCC`, `CUDA_VISIBLE_DEVICES` and `CTI_GPU_ARCH` on the workstation. The plan pins the complete input directory, worker version, test label, Linux platform, CUDA target, minimum GPU memory, optional exact model and queue-plus-execution deadline.

```sh
python3 -m cti.dtm_gpu --pool-root "$POOL" \
    --source "$HOME/gpu_test/CUDA/ada/Src" --test "Ada GEMM" \
    --target sm_89 --memory-mib 1024 --timeout 120 \
    --artifact gemm-output.f32 --artifact kernel.sass
```

Add the printed plan ID to `approved_gpu_plans` and restart the controller. Only the administrator can register and approve application code. In **dTM pools**, choose a registered GPU application or enter a retained CPU plan ID. The application's hardware requirements determine the eligible workers. The ordinary Java dTM pool selection and priority apply to both job types.

Test Manager uses the same command for either plan type.

```sh
OPENCTI_DTM_TOKEN="$CLIENT_TOKEN" python3 bin/TM.py --state-dir "$STATE" \
    run --provider java-dtm --dtm-port "$PORT" --plan "$PLAN" \
    --pool Default --run-key ada-gemm-001
```

The managed API accepts the same JSON request for CPU and GPU plans at `POST /v1/dtm/jobs` with `plan`, `run_key`, and optional `pool` and `priority`. Use `GET /v1/dtm/jobs`, `GET /v1/dtm/jobs/RUN_KEY` and `POST /v1/dtm/jobs/RUN_KEY/cancel` with an empty JSON body for list, status and cancellation. Authenticate with the pool client credential. Results link to the dashboard, with the pinned inputs, physical UUID, comparison output and verified artifact manifest retained in the state store.

A GPU worker must have an enabled, fresh CPU grant, a matching CUDA target and sufficient GPU memory. If all eligible GPUs are claimed, the job waits in the durable dTM queue. Once a board is selected, Java admits the task to the CPU grant on that exact Linux worker. Both CPU and GPU jobs consume one CPU slot. The GPU board remains reserved through remote execution and collection. On the workstation a per-account UUID lock also coordinates standalone [workstation GPU runs](workstation-gpu.md). On controller restart, dTM reconnects to any journaled GPU attempt by its original reservation ID before admitting new work.

The hardware panel shows whether GPU scheduling is enabled, the discovered boards and the dTM reservation for each UUID. The board lock governs cooperating workloads under the configured Linux account. Programs outside that reservation service and other Linux accounts can still access the same devices. The managed GPU provider runs one GPU application per plan on a single board. The H20 Slurm provider remains available for H20 allocations.


### Select an installed native compiler

A physical Linux host can expose several named execution profiles. Each profile has a pinned compiler identity, and all profiles with the same verified physical host ID share the detected core capacity limit. A CUDA reservation also consumes a slot from its selected CPU profile.

Install a native Open64 distribution in a versioned installation directory under the worker account. The worker probe accepts the absolute compiler executable and installation root.

```sh
ssh "$HOST" /usr/bin/python3 -I -B -u "$WORKER_SCRIPT" probe
ssh "$HOST" /usr/bin/python3 -I -B -u "$WORKER_SCRIPT" probe "$OPEN64_ROOT/bin/opencc" "$OPEN64_ROOT"
```

The first probe retains the established native GCC fingerprint. The second compiles a native object at O2 and fingerprints the compiler installation, including driver, phases, libraries and headers, and the host GCC/binutils toolchain. Use the measured fingerprint from each probe. Re-probe and approve new plans after installing a compiler revision.

Register the two execution profiles in the private pool configuration. The same host ID and SSH alias identify the physical worker. Add both names to the site's XML inventory and appropriate named pools. The exact compiler path and toolchain fingerprint in each approved plan determine its eligible execution profiles.

```json
{
  "backend": "linux",
  "platform": "linux/amd64",
  "linux_toolchain": "<GCC probe fingerprint>",
  "linux_hosts": {
    "workstation-gcc": {
      "ssh": "gpu-workstation",
      "host_id": "<verified Linux host ID>",
      "script": "/home/shin/opencti-worker/dtm_process.py"
    },
    "workstation-open64": {
      "ssh": "gpu-workstation",
      "host_id": "<verified Linux host ID>",
      "script": "/home/shin/opencti-worker/dtm_process.py",
      "compiler": {
        "path": "/home/shin/.local/opt/open64/bin/opencc",
        "root": "/home/shin/.local/opt/open64",
        "toolchain": "<Open64 probe fingerprint>"
      }
    }
  },
  "physical_hosts": {
    "gpu-workstation": {
      "profiles": ["workstation-gcc", "workstation-open64"],
      "nvcc": "/home/shin/.local/opt/cuda-13.0.48/bin/nvcc"
    }
  },
  "gpu_hosts": {
    "workstation-open64": {"staging": "/home/shin/opencti-gpu-jobs"}
  },
  "approved_plans": [],
  "approved_gpu_plans": []
}
```

To use Open64 for a C regression suite, set the `regression-suite.json` worker compiler to the same installed absolute path and the platform to the matching Linux architecture. Preserve the selected test sources, options and expected comparisons. Pin the packet through Test Manager with that compiler's measured fingerprint.

```sh
python3 bin/TM.py --state-dir "$STATE" plan \
  --archive "$OPEN64_PACKET" --linux-toolchain "$OPEN64_FINGERPRINT"
```

Approve the returned plan ID in the pool configuration and restart the controller. Choose the approved Open64 or GCC regression plan in **dTM pools**, or submit its ID using the ordinary `TM.py run --provider java-dtm` command. The UI displays the exact compiler path and toolchain identity for the execution profiles and the selected CPU plan. A plan targeting an unregistered compiler or incompatible pool is rejected before Java assignment. GPU application plans continue to select compatible CUDA devices and use the configured `nvcc` executable.


### Configure a local OpenPy to workstation CUDA pipeline

For a cross-compilation test, the local controller runs a pinned Linux/amd64 OpenPy compiler image to generate and retain CUDA. dTM reserves a compatible workstation GPU after generation completes. The workstation uses its registered NVCC compiler to build the executable and run the comparison. Optional Nsight Systems profiling reruns the verified application within the same GPU reservation and retains the trace report and kernel summary.

The private pool configuration supplies the administrator's trusted source and compiler-image choices. Add an absolute `nsys` executable to the physical host entry to enable profiling. Example additions for Ada GEMM:

```json
{
  "gpu_frontends": {
    "openpy-ada": {
      "image": "sha256:<local Linux amd64 image ID>",
      "revision": "<Open64 source SHA>"
    }
  },
  "gpu_pipeline_sources": {
    "ada-gemm": {
      "unit": "/home/operator/gpu_test/CUDA/ada",
      "test": "Ada GEMM from Python",
      "target": "sm_89",
      "device": "rtx_5000_ada",
      "memory_mib": 1024,
      "frontend_timeout_seconds": 180,
      "timeout_seconds": 150,
      "frontend_inputs": ["pilot_gemm.py"],
      "generated_cuda": "selected.cu",
      "profile_entry": "gemm",
      "artifacts": ["gemm-output.f32", "kernel.sass", "cubins.txt", "run.sha256"],
      "evidence": ["selected.cu", "selected.B", "selected.T", "openpy.log", "whirl2c.log",
                   "openpy.phase.t", "decision-journal.txt", "compiler.sha256"]
    }
  }
}
```

In this example the `unit` directory is on the controller, so use the controller's actual absolute path. Its `Src/` directory supplies input Python, CUDA templates, the driver and executable comparison launcher. Its `compiler/compile.sh` generates CUDA under `/stage` in the pinned frontend image, receiving the CUDA target and device label as arguments. The pinned `compiler/bind-launch.py` updates the driver binding and input manifest using the retained phase trace. The controller captures the source and both scripts at registration. It executes them in the selected Docker image with networking disabled, a private writable output directory and a read-only recipe mount. The frontend container and its deadline are scoped to the dTM attempt.

On **dTM pools**, an administrator can select the GPU application source, immutable OpenPy image, and correctness-only or Nsight Systems profiling. **Register GPU pipeline** pins the selected combination, adds it to the persistent approved plan registry, and selects its plan ID for submission. A client can then submit the approved plan from the same GPU application selector or through `TM.py run --provider java-dtm`. The admin hardware panel shows the configured NVCC and discovered Nsight Systems version. The ordinary job list shows the frontend image/revision, generation state, generated CUDA digest, and GPU allocation.

The managed GPU queue applies the hardware requirements only after the frontend receipt and freshly generated CUDA packet have been verified. A failed, cancelled or timed-out frontend has no GPU reservation. Local generation can be recovered from its retained receipt after controller restart, and the original remote reservation is used once the GPU stage has started. The dashboard retains the pinned frontend inputs, OpenPy and Whirl2C logs, generated CUDA, comparison evidence, and when enabled `profile.nsys-rep` and `profile.csv`. GCC and Open64 native CPU profiles use their existing plan selection and CPU grants.

## Inspect or prune retained results

Run the commands from the OpenCTI checkout or an installed native package. Set \`CTI_STATE\` to the results directory used by your dashboard.

\`\`\`sh
python3 dtm/bin/dtm.py history --state-dir "$CTI_STATE" --limit 20
python3 dtm/bin/dtm.py history --state-dir "$CTI_STATE" --run-id "$RUN_ID"
python3 dtm/bin/dtm.py history --state-dir "$CTI_STATE" --ticket "$SUBMISSION_ID"
\`\`\`

History reads the local results store even when the scheduler is stopped. A run or ticket lookup includes stored per-test verdicts and evidence status. History also reports queued submissions from the saved ticket. Use the dashboard or \`dtm.py results --port PORT SUBMISSION_ID\` for the provider's current collection response.

To review cleanup candidates, use the date cutoff or an age in days. Age defaults to 30 days. A cutoff refers to the local calendar day and only runs earlier than that day are eligible.

\`\`\`sh
python3 dtm/bin/cleanup_by_day.py --state-dir "$CTI_STATE" --days 30
python3 dtm/bin/cleanup_by_day.py --state-dir "$CTI_STATE" --before YYYY-MM-DD --apply PREVIEW_ID
\`\`\`

Use the cutoff and preview ID returned by the first command. Add \`--keep FILE\` to both calls to hold specific 64-character run IDs. The keep file accepts whitespace-separated IDs and \`#\` comments. Cleanup is scoped to completed Java dTM runs. The store's retention rules protect active runs, approved baselines, registered debugging sessions, referenced evidence, and artifacts shared with retained runs. If new results arrive after preview, generate a fresh preview. Retrying a successful apply with the same preview ID reconciles the same cleanup.

The cleanup command uses the same verified results-store transaction as the dashboard. It updates the journal, the SQLite projection, and the artifact store together. [Disposable database checks](../../validation/python-operator-tools/README.md)

## Exercise a Python worker for a single Java assignment

The worker accepts one unit selected by the Java scheduler. The scheduler manages machines and slots. The Python worker owns the unit's execution, cancellation and evidence. The dashboard target above continues to use local Docker. This operator exercise uses the existing `UnitTask.java` arguments and a separate directory so it leaves dashboard results intact.

Start in the checkout or extracted native package with `CTI_STATE` pointing at an initialized store and `QUALIFIED_GCC_IMAGE` set to a qualified local Linux ARM64 image ID. Use a private directory on a local filesystem. The example uses group 11 for an offline dispatch.

```sh
work=$(mktemp -d)/campaign
python3 -B bin/TM.py --state-dir "$CTI_STATE" plan \
  --archive cti_regression/lno-inputs.tar --image "$QUALIFIED_GCC_IMAGE"
```

Copy the full `plan_id` from the response into `PLAN_ID`. The next command stages the selected units and pins their original packet, options, compiler image and baseline. It never sends a request to the scheduler.

```sh
python3 -B bin/TM.py --state-dir "$CTI_STATE" stage-dtm \
  --plan "$PLAN_ID" --group 11 --work-dir "$work"
cat "$work/TMUnits"
python3 -B dtm/bin/dtm_runUTM.py -id=11:1:Regression/lno -w="$work"
cat "$work/TMmsgs/result.1"
cat "$work/units/1/receipt.json"
```

The final Python command simulates the launch normally made by Java. Use only the group, task number and unit listed in the saved manifest. In a scheduled deployment use the actual Java group and submit units in numeric `TMUnits` order. The existing Java command launcher requires dTM installation and work paths without spaces.

| Observation | Meaning |
| --- | --- |
| `PID` followed by `%%RTN%% 0` | The worker delivered its results. A comparison can still have failed. Check each verdict in `TMmsgs/result.N`. |
| `%%RTN%% 3` | The assignment could not be verified or dispatched. Check `runUTM.out.N`, the saved enumeration and the launch error before retrying. |
| `%%RTN%% 5` | The worker observed cancellation. For an actual scheduled run request cancellation through dTM so Java also records the kill. |
| `units/N/state` | Private native store with the pinned inputs, baseline, attempt IDs and available replay evidence. Keep it with the receipt. |

Delivering the same completed native assignment again restores missing result files from its journal and rejects conflicting files. A new attempt needs a fresh directory. This exercise leaves the staged result in its private store. Use the managed deployment above for group submission, capacity control and automatic local collection.

### Use an installed site driver

For a trusted Classic site using `TMEnv`, set `DTM_WORKER_DRIVER=python` in the saved environment. Set `CTI_HOME`, `CTI_GROUPS` and `TEST_WORK_DIR` to the installed tree, group tree and exact scheduled directory. Select an installed Python `UNIT_DRIVER` under `Scripts/drivers`. Use literal unit settings, installed hooks under `Scripts/utils` and a fresh unit directory. The driver takes `-unit NAME` and publishes results to `CTI_MSGS_FILE`. A failing pre-hook skips execution. A post-hook warning preserves the verdict. The worker reports the retained scratch path if collection fails.

This mode is for administrator-controlled deployments. Keep untrusted job content out of `TMEnv`. Use staged native plans for the bundled regressions. A full Classic tree with its Python driver installed still honors old unmarked site jobs. The native package always requires a Python driver. Neither path retries a failed Python invocation in a compatibility mode.
