# Restore multi-server dTM while retiring Perl

The [current feature comparison](#recovery-progress) covers master through PR #126 and the local protocol 6 checks for pausing CPU units between cases. The design sections describe the original [OpenCTI baseline](https://github.com/open64-compiler/opencti/tree/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3).

## Decision

Keep the Java scheduler. Restore its ability to assign independent test units in a campaign to different machines. Extend `bin/TM.py` to perform the distributed work of `bin/TM.pl`. Keep the `UnitTask.java` launch and completion interface, including the distinction between dispatch success and a failed test. Port the remaining Perl unit driver responsibilities to Python using the native harness where it already provides the right behavior.

The administrator grants **machine capacity** to dTM through a pool API. Java selects a worker for **each test unit** and accounts for its allocation. The dashboard requests a pool and shows assignments. A user never has to choose individual servers to distribute a run.

**Example.** A team grants two slots on `builder-a` and one on `builder-b` to the same pool. One campaign selects four independent units. With both machines healthy, Java can launch three units at once and queue the fourth. If a unit contains 40 cases with shared setup, those cases stay together. For a suite that declares each case independent, the planner can later form smaller units. The dashboard still shows one submission with per-case results and a separate replay action for each captured failure.

## Keep a worker between the scheduler and the harness

A **machine** is a host managed by Java. Its capacity may serve several tasks. A **worker** accepts one assignment on that machine, restores its execution context, starts the driver, observes cancellation and publishes evidence. A **driver** runs the selected unit through the appropriate harness. The harness knows how to compile, run and compare its tests. A worker cannot choose its next machine or allocate a slot. Java retains that authority.

| Owner | Durable identity and responsibility |
| --- | --- |
| TM.py | Retain a parent plan, enumerate selected units and bind each Java task to one unit. Keep the original units and case membership available to reporting. |
| Java | Use the active machine grant, pool, constraints and load to select a host. Bind a group and task to the machine in `TaskAssignment`. Launch `UnitTask`, observe its worker PID, handle retry or cancellation, then release capacity. |
| Python worker | Accept the exact group, task and unit. Resolve the pinned child plan and worker-local run key. Validate membership before execution. Run or resume the assigned unit, publish a receipt and return the Java dispatch status. Keep prior logs and partial evidence. |
| Python unit driver | Delegate pinned native tests to their existing harness. For a trusted site deployment, apply declared unit settings and hooks, launch the installed driver with literal arguments, and collect scratch files and verdicts. |
| Collector | Verify each reported test against the saved enumeration and import it through the dashboard store. Track worker, transfer and publication acknowledgements separately. |

**Implemented in the worker branch.** The local dashboard provider now uses `cti.dtm_worker.Worker`. The new `TM.py stage-dtm` command writes independent unit stores and the saved enumeration. The unchanged Java entry point calls `dtm/bin/dtm_runUTM.py`. Staged jobs use the native worker and a durable per-unit receipt. A trusted site can select `Scripts/drivers/meta-driver.py` with `DTM_WORKER_DRIVER=python`. The native archive includes both routes and no Perl driver. Unconverted full-checkout campaigns retain their existing Classic behavior.

**Verified separately.** The production Java scheduler dispatched two real units through the Python site driver on two simulated hosts in one isolated container. It released both slots without retrying the intended comparison failure. A second test staged a pinned native unit, moved the submitter store offline, ran ARM64 Docker, replayed a saved comparison failure privately, and verified cancellation and duplicate delivery. These checks establish the worker boundary. The next milestone connects the two paths through the distributed submission client and pool API.

**Scope of that initial check.** The staging command prepares files only. The managed service now handles authenticated submission, health checks, placement and collection through the paths below.

## Reference implementation before this worker change

| Responsibility | Existing implementation | Recovery work |
| --- | --- | --- |
| Submission | [TM.pl](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/bin/TM.pl#L605-L740) sends one group and one `RUN` per unit, then handles `FINISH` and unit output. [TM.py](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/bin/TM.py#L19-L74) pins and executes local regression plans. | Add distributed mode to the Python client. Keep local defaults, option precedence, selection and exit status. |
| Configuration and administration | [dTM_conf.xml](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/dtm/conf/dTM_conf.xml#L28-L65) and [dTMConfig.java](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/dtm/src/dTMConfig.java#L310-L482) describe machines, services, pools, users, priorities and defaults. [dtm_admin.py](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/dtm/lib/dtm_admin.py#L78-L178) already speaks Classic pool commands. | Reuse the semantics behind an authenticated API. Today `dtm.py classic` requires the full checkout. Surface the supported management functions in the native package. |
| Scheduling | [TaskScheduler](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/dtm/src/TaskScheduler.java#L105-L254) implements priority, user fairness and fallback. [TaskGroup](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/dtm/src/TaskGroup.java#L95-L270) resolves primary and secondary pools. [TestMachine](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/dtm/src/TestMachine.java#L411-L448) tests OS, architecture, processor, frequency, CPUs and service. | Keep those decisions in Java. Add verified worker capabilities and explicit granted capacity to admission. |
| Dispatch | [TaskAssignment](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/dtm/src/TaskAssignment.java#L25-L43) binds the task to a machine. [UnitTask](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/dtm/src/UnitTask.java#L168-L333) launches, parses PID and return markers, retries process errors and reports completion. | Keep both classes. Make launch, cancellation and capacity release safe across retries and disconnects. |
| Workers | [dtm_runUTM.py](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/dtm/bin/dtm_runUTM.py#L31-L74) already restores `TMEnv`, sets group and task IDs, forwards signals and writes a per-unit log. It calls [meta-driver.pl](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/Scripts/drivers/meta-driver.pl#L24-L40), whose main logic lives in [metaDriver.pm](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/Scripts/drivers/lib/metaDriver.pm#L170-L441). | Retain the worker interface. Port the remaining dispatch, hook, workspace and result handling to Python. |
| Dashboard | [dtm_scheduler.py](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/cti/dtm_scheduler.py#L23-L46) generates a single loopback machine. [NativePilot.java](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/dtm/src/NativePilot.java#L26-L63) rejects multiple workers. [RequestManager](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/dtm/src/RequestManager.java#L83-L120) accepts only one fixed pilot unit per group in this mode. | Preserve this supported local deployment. Add an explicit pool deployment using the same Java sources and scheduler. Editing the site XML alone cannot enable multi-server execution. |

The original [bridge worker](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/cti/dtm_scheduler.py#L108-L125) writes an assignment receipt and waits. [DtmQueue](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/cti/dtm_provider.py#L93-L141) starts the actual execution on the Mac. [The launcher](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/cti/test_launcher.py#L444-L486) groups tests by plan, and [NativeHarness](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/cti/native_harness.py#L395-L436) runs that plan's cases in sequence under one run lock. Simply raising the slot limit would still execute on the Mac and leave one large plan serial.

## Recovery progress

The [P1 checks](../../validation/dtm-python-worker/p1-result.json) and [P2 checks](../../validation/dtm-python-worker/p2-result.json) established the local baseline. [PR #120's physical qualification](../../validation/dtm-python-worker/physical-mixed-qualification.md) records overlapping Docker units on two x86-64 computers, rejection of unsupported targets, and 87 passing Open64 cases on the native workstation. The three-architecture scheduler inventory was simulated. Both physical computers were x86-64.

| Feature | Classic dTM | Earlier Perl-free dashboard | Managed dTM after PR #127 and local recovery |
| --- | --- | --- | --- |
| Java scheduling | TaskScheduler and UnitTask | Same sources in local pilot mode | Retained. Java chooses a machine and reserves a slot for each nonempty unit. Cases in a unit stay together. |
| Multiple pools | Primary and fallback | Single loopback pool | Create, delete, share members, detach and refresh queued selection. CLI and API accept fallback. |
| Independent machines | Site transport | One local engine | Local macOS uses Docker. Trusted Linux workers run Python directly or through Docker. Both paths support SSH. PR #120 verified two physical x86-64 computers using separate Docker engines. |
| Registration and admission | Dynamic machine controls | Fixed worker | Register an approved XML profile, enable, drain, disable, remove globally or detach a membership. |
| Worker counts | Per-machine grants | 1–4 plan slots, default 2 | Grants default to 80% of detected cores per engine. Change counts in the admin page. Existing work drains on reduction. |
| Load and eligibility | CPU, disk, swap, task load | Local availability | Java checks fresh health, idle, grant, architecture and service. GCC probe output and linked ELF architecture are checked. Controller checks engine identity, image, cores, memory, disk and swap. |
| Users and priorities | Site priorities and fairness | Limited | Named accounts, pool restrictions, priority ceilings, owner rotation, urgent priority and per-user concurrency across groups. |
| Administration | Classic command protocol | No pool API | Signed Classic pool mutations and authenticated Python API plus React controls for capacity, policy and recovery. |
| CPU and GPU selection | Site-specific machine requirements | Single fixed image | PR #118 added physical host inventory, compiler profiles, shared CPU slots and per-device GPU claims. Hardware execution awaits site validation. |
| Execution | TM.pl and site drivers | Native Python harness | TM.py and Python workers run native regression. Docker and approved direct Linux workers also run Makefile applications and captured scripts. Direct Linux pins a literal list or discovers cases with an explicitly reviewed collector. Workers check the list again. |
| Transfer and replay | Shared directories and logs | Local native capture and replay | Private pipes or numbered Docker exchanges. Docker and direct Linux workers can finish a staged unit during a bounded outage. Verify assignments, recipes and digests before import. Replay comparison failures in a fresh container. |
| Cancellation and recovery | Kill, retry, reschedule and handover | Local cancellation and receipts | Queued and running cancellation, restart reconciliation, selective retry, planned JVM replacement and recovery of detached results after a controller crash. Opt-in restoration preserves unstarted CPU units. Uncertain starts block admission. |
| Retry and reporting | Java retries process errors | Per-run results | Manual by default. For repeat-safe CPU jobs, opt in to retry verified worker loss. Follow up to three linked attempts in one campaign with one contribution per unit. |
| Scheduler ownership | Site administrator assigns hosts | Local only | Keep static assignments or use [live transfers](../guide/dtm-native-provider.md#transfer-a-shared-host-between-running-schedulers) when both controllers share a trusted local claims directory. The page shows the current owner. A managed grant requests the host and draining the final profile yields it. |
| Inactive task accounting | Move a running task to the inactive list | Unavailable | Pause a streaming CPU unit between cases to free a machine slot. Retain its worker and user allocation until readmission. A separate option retains the benchmark reservation after verified worker return. |
| Performance reservations | Performance pool and locks | Unavailable | The UI, API and opt-in Classic Python commands share priorities, FIFO ties, timeouts and ownership. CPU and GPU tasks can request exclusive use on the current physical host or reserve an idle host of the same architecture. Optional email goes through a private outbox. |

### P2 acceptance and remaining gaps

The [reservation checks](../../validation/dtm-python-worker/README.md#managed-reservation-checks) and [local recovery fixtures](../../validation/dtm-python-worker/README.md#continuity-checks) extend the P2 checks. The [physical SSH qualification](../../validation/dtm-python-worker/physical-ssh-qualification.md) exercises the same recovery paths using the two available computers and the actual native SSH and Docker SSH transports.

| Earlier gap | Current implementation and evidence | Still outside the check |
| --- | --- | --- |
| Performance queues | The Classic Python clients, page and API use one managed queue. Tests covered policy ceilings, ties, candidate hosts, non-preemption, restart and profile aliases. | The Classic socket daemon retains its own queue. Shared hosts enforce mutual exclusion across the two queues. Priority and FIFO ordering apply within each queue. |
| Running task locks | The scheduler checks the live source task and target occupancy. Tests covered mismatched tickets, shared slots, incompatible targets, circular waits, competing device claims and release. | Cross-host placement used simulated Java inventory and GPU claims used test data. Physical Linux, CUDA and SSH verification of these changes remains with the operator. An authenticated controller client requests the lock. |
| Unstarted CPU work | CPU submissions can opt into restoration under the original job identity. A local controller crash test recovered the running unit before starting its queued sibling. Repeated restart preserved all four script cases. | Manual retry remains the default. Missing or conflicting staging evidence blocks restoration. With both choices enabled, the [combined recovery check](../../validation/dtm-python-worker/inactive-result.json) recovered four cases after losing the controller and a worker. Any saved verdict in a lost unit prevents automatic retry. |
| Interrupted CPU execution | The [local retry test](../../validation/dtm-python-worker/recovery-result.json) stopped a running Docker worker. A new assignment ran one unit. The other unit kept its original comparison failure. The CLI reported one pass and one failure, including after a repeat request. Restart preserved the combined result. Repeated loss stopped at three attempts. Cancelling the original key stopped a replacement worker. | Use only for repeat-safe jobs. Ambiguous starts, partial evidence, disconnected hosts and cancellations require reconciliation or review. Physical Linux and SSH remain operator checks. |
| Shared hosts | The [shared-host check](../../validation/dtm-python-worker/shared-result.json) held a Classic benchmark while a managed unit queued. A paused unit retained ownership during a drain. Classic then ran two units before the managed grant could regain the host. | Shared rows require the same durable local directory and account. Use static assignments for controllers on different computers. Unverified markers require operator reconciliation. |
| Inactive tasks | The managed API, React page and Classic Python clients support an optional retained CPU reservation. Tests verified worker cleanup, continued exclusion across aliases, scheduler handover, controller restart and release. | A retained reservation begins after verified CPU return. The external benchmark remains under operator control. |
| Pausing a live CPU unit | [Protocol 6 checks](../../validation/dtm-python-worker/pause-result.json) used two Docker containers on one slot. The second unit ran between cases of the first. The same worker resumed after JVM handover and slot readmission. A benchmark hold delayed resume. Cancellation kept the first verdict. | Pauses occur at case boundaries. There is no mid-command suspension, live GPU preemption or pause of an already staged offline batch. Verify physical Linux and SSH at the site. |
| Reservation mail | Tested private notices for configured accounts, a failed submission, retry and suppression of repeat delivery with a temporary local mail sink. | A site must enable recipients and arrange delivery. No live email was sent. |
| Direct application and script drivers | Verified Makefile setup, compile and validate, plus two script cases discovered from a reviewed archive in an isolated Linux container. Unreviewed discovery, an incorrect digest and mismatched case lists failed. | The collector runs as the submitter. Site hooks and compiler installations need individual review. |
| Interrupted SSH | Physical native Linux and Docker SSH workers both finished their two-case batches while fixture exchanges were unavailable. Reconnection verified original evidence and released each worker. In the physical two-engine pool, the independent laptop unit completed during the workstation outage. | Site SSH disconnect policies and remote retention limits vary. |
| Controller loss | Stopped the private controller session, JVM and collector after one recorded case and during a second. The local Docker fixture and physical native SSH worker finished independently. Restart collected the original two cases once and repeated restart imported nothing further. | Requires a retained controller spool and worker evidence. Absent or conflicting evidence cannot establish success. PR #123 qualified the earlier physical recovery paths. |
| Physical placement | Two x86-64 computers passed the PR #120 qualification. Java placed synthetic AMD64, ARM64 and RISC-V tasks. The real x86-64 pool rejected the two unsupported targets. | Simultaneous execution on different native architectures, live CUDA execution, and B02 remain operator checks. |

## Direct Linux workflow

Use [direct Linux setup](../guide/dtm-native-provider.md#run-directly-on-linux) to run the host JVM and approved Python workers without Docker. The controller matches the plan to machine architecture and a pinned native toolchain. One local or SSH process runs each unit in private scratch space. An optional detached process retains numbered replies while disconnected. The same collector checks returned evidence. Re-execution uses the approved plan with a fresh run key. The direct path was exercised in a local Linux fixture without a Docker client or socket, an OpenSSH loopback test, and the physical workstation over authenticated SSH, including worker completion during controller loss.

## Verified Docker workflow

```mermaid
flowchart TD
    UI["React dashboard or TM.py"] --> API["Authenticated Python API"]
    Ownership["Optional host list"] -->|managed profiles| API
    Ownership -->|Classic profiles| Classic["Classic Java server"]
    Classic -->|claim before dispatch or benchmark| Claims["Shared rows only · one durable claim per host"]
    API -->|request on enabled grant| Claims
    Claims -->|zero slots while another scheduler owns the host| Scheduler
    Scheduler -->|confirm drained before release| API
    Admin["Administrator"] -->|memberships, grants and user policies| API
    API -->|check source assignment and hold target profiles| Scheduler
    Journal["Private spool · assignments, reservations and receipts"] -->|reconcile first, restore opted-in queued units| API
    API -->|configured lease events| Mail["Private outbox → optional site mail transport"]
    Locks["getlock.py and releaselock.py"] -->|managed port| API
    API -->|one RUN per unit| Scheduler["Java TaskScheduler → TaskAssignment → UnitTask · Docker or host JVM"]
    Scheduler -->|machine and grant per unit| Host["Controller · dtm_runUTM.py"]
    Host -->|direct Linux or SSH| Native["Approved Linux process · private scratch"]
    Native -->|live or retained frames| Verify
    Host -->|local pipe or numbered requests| A["Docker engine A · isolated Python and GCC workers"]
    Host -->|Docker over SSH or staged unit| B["Docker engine B · isolated Python and GCC workers"]
    A -->|streams, trace and archives| Verify["Python verifier"]
    B -->|retained replies after reconnect| Verify
    API -.->|cancel active assignment| Host
    Verify -->|pause acknowledged between cases| Paused["Inactive CPU unit · original worker waits"]
    Paused -->|resume after fresh admission| Scheduler
    Verify -->|confirmed worker loss and no result| Retry["Opt-in CPU retry · at most two replacements"]
    Retry -->|new assignment for the lost unit| API
    Journal -->|latest assignment per original unit| Summary["Campaign totals → TM.py and React"]
    Verify -->|worker released and CPU return verified| Inactive["Optional inactive benchmark request"]
    Inactive -->|target hold until release or expiry| Scheduler
    Verify -->|verified receipt| Store["Results store → Run matrix"]
    Store -->|captured inputs, baseline and recipe| Replay["Fresh private Docker replay"]
```

The diagram shows both deployment paths. PR #120 used two independent engines for the physical Docker check. Managed Docker workers receive no host directory, credentials or Docker socket. Direct Linux tests run with the worker account’s permissions. The controller inspects the assigned container and verifies each unit before publication. A successful dispatch can contain a failed comparison.

The following sections preserve the original design and acceptance targets. Use the [operator guide](../guide/dtm-native-provider.md#administer-a-managed-local-pool) for current routes and deployment instructions.

## Machine pool and allocation API

**Prerequisites found in isolated administration tests.** Before exposing a management API, correct global host removal. `TestMachine.removeMachine` enumerates its memberships while `Pool.removeMachine` changes that collection. After removal from two pools one pool retained a host that the registry could no longer find. Add an atomic, pool-scoped detach operation that keeps all other memberships, scheduler candidates and capacity intact. Iterate a stable membership snapshot on full removal. Reconcile the machine registry, load monitoring, default and performance pools before reporting success. Reject duplicate additions, accept a single mutation per request and surface negative replies as errors. Test all of these against a rebuilt Java server, including disable, drain, pending tasks and scheduler restart. The Classic operating guide documents the interim site XML procedure.


Use one authority for placement. Python validates requests and stores versioned configuration, operation IDs and audit records. Java applies a configuration revision, acknowledges it and owns the live machine, queue and task state. The API reports both requested and applied revisions. A configuration change is pending until Java acknowledges it. Retry the same operation ID after a lost acknowledgement.

### Proposed public routes

All routes in this table are proposals under `/v1/dtm`. Apply authorization on all pool routes. Reuse the dashboard's authenticated write conventions and require a separate pool administrator credential for administrative changes. Restrict site automation to its assigned machines and maximum resource limits. Resolve all identities from the authenticated session.

| Request | Purpose and constraints |
| --- | --- |
| `GET /pools`, `GET /pools/{id}`, `GET /machines/{id}` | Report membership, services, compatibility, last health observation, available and reserved slots, queue depth and reason for exclusion. Redact connection details and credentials. |
| `POST /pools`, `POST /pools/{id}/update`, `POST /pools/{id}/delete` | Create or update a pool. Preserve user defaults and named fallback pools. Refuse to delete a non-empty pool or a referenced default. |
| `POST /users/{id}/policy`, `POST /launch-settings` | Assign authorized pools, default pool and priority range. Update Java launch count and wait interval with an audited administrator action. |
| `POST /machines`, `POST /pools/{id}/members`, `POST /pools/{id}/members/remove` | Register an approved worker profile disabled, add or remove a membership. One host can belong to several pools. Removing a membership leaves unrelated memberships intact. |
| `POST /capacity-grants`, `GET /capacity-grants/{id}`, `POST /capacity-grants/{id}/renew`, `POST /capacity-grants/{id}/revoke` | Delegate a bounded share of a machine to a named Java scheduler. Support permanent site capacity and expiring external allocations. Reduce or withdraw capacity by draining. |
| `POST /machines/{id}/enable`, `/drain`, `/disable`, `/remove` | Enable after a compatible probe. Drain blocks new placement and allows running tasks to finish. Record disable reasons. Remove a host only after it is disabled and idle, including inactive tasks and performance locks. |
| `GET /allocations`, `GET /allocations/{id}` | Inspect Java's per-task worker assignments. Restrict normal users to their own jobs. |
| `POST /reservations`, `POST /reservations/{id}/release` | Restore exclusive performance-machine requests through Java's existing performance queue. Track wait limit, lock duration and owner. |

Use an expected revision for changes and an idempotency key for every mutation. The same key and body return the same receipt. A changed body, stale revision or conflicting capacity claim returns a conflict with the current version. A normal submission cannot grant itself capacity or raise its priority beyond site policy.

**Example capacity grant**
An operator with rights to `builder-a` posts to `/v1/dtm/capacity-grants` for a site with an existing `regression` pool.

```json
{
  "request_id": "grant-regression-a-001",
  "expected_revision": 41,
  "scheduler_id": "site-dtm",
  "machine_id": "builder-a",
  "pool_ids": ["regression"],
  "slots": 2,
  "services": ["native"],
  "duration_seconds": 14400,
  "expiry_action": "drain"
}
```

The management API returns `grant_id`, applied revision, expiry, status and granted slots. A slot means one concurrent unit. Keep physical CPU count and minimum CPU requirements separate. Enforce any external hard stop by ensuring enough time is available for execution and evidence staging before dispatch. A hard stop must preserve partial evidence.

### Java allocation boundary

1. Keep the existing user and priority ordering, primary selection and fallback behavior. Preserve the Java absolute-priority threshold of 9000 and user fairness for relative priorities. Preserve the Classic `DTM_POOL` forms for named pools, optional machine subsets and secondary idle thresholds. Resolve the caller's allowed pools before constructing a task group. Reject out-of-pool hosts even when named directly.
2. Let `TaskGroup.taskAssignment` call a Java `tryReserve(machine, task, grantRevision)` method immediately before constructing `TaskAssignment`. Atomically check the current grant, health, capability match, drain state, free slots and exclusivity. Record a unique allocation ID, scheduler generation and attempt number. A failed reservation leaves the unit pending.
3. At the worker, validate the assignment against the current grant and a monotonically increasing generation. Bind execution to that identity and reject duplicate starts. Persist the worker's start receipt before acknowledging it. Renew active assignments while connected. If connectivity is lost, quarantine the allocation until the worker confirms completion or termination. An expired heartbeat alone cannot prove the previous copy stopped.
4. Use one capacity counter per physical machine across all memberships. For two slots granted to a machine in two pools, its maximum remains two. Account for an outstanding exclusive lock before admitting ordinary work. Release compute after termination and durable evidence staging. A matching release operation is idempotent. Retain evidence separately until verified receipt on the Mac.
5. Persist all state transitions needed for reconciliation. A restarted Java scheduler starts with placement disabled until its configuration, active worker receipts and pending units agree. Keep the existing Classic handover for Classic deployments. Treat unresolved launches as unknown and inspect by identity before resubmitting.

**Java details to fix while restoring the pool.** [TaskGroup](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/dtm/src/TaskGroup.java#L312-L350) sorts candidate machines but uses a separate positional threshold array. Store each threshold with its machine so sorting cannot change its meaning. Deduplicate overlapping pools. [TestMachine.compareTo](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/dtm/src/TestMachine.java#L564-L582) can return equality for two distinct hosts with equal load and frequency. Use immutable worker IDs for membership and fairness accounting. Keep the load comparator for ranking. Preserve static compatibility checks for explicit hosts. The existing machine-list branch in `checkPools` needs the same validation as the pool-list branch. Add cleanup on launch failure and `finally` accounting to `TaskAssignment` so an exception cannot leak a slot.

## Keep the Classic protocols

### Static configuration, live management and health

Start with `dTM_conf.xml` as the site-owned bootstrap. Preserve `machine` records for host, OS, architecture, implementation, frequency, CPUs, work directory and services, `pool` records for named memberships, and `user` records for default pool and priority. Existing permanent machines can receive their approved slot counts at startup. They do not need an external capacity service. An optional external allocator can later grant a time-limited share using the same accounting.

Use [RequestManager.java](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/dtm/src/RequestManager.java#L236-L316) and its [machine management commands](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/dtm/src/RequestManager.java#L491-L649) behind the private Python adapter. Reuse the command encoding and parser functions in [dtm_classic.py](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/dtm/lib/dtm_classic.py#L19-L121) and the Python Classic admin client. Only package their audited, Perl-free dependencies.

| Function | Java wire operations and handling |
| --- | --- |
| Inspect | `SYSPOOLSUSERS`, `DUMPMACHINELIST`, `DUMPPOOLSTATE`, `DUMPUSERSTATE`, `DYNAMACHSTATE`. Reconcile the observed inventory with the site file and the last acknowledged revision. |
| Change pool | `CREATEPOOL`, `DELETEPOOL`, `ADDMACHINE` with a descriptor, `sameas` or `frompool`. Reuse `Pool.addMachine` and `Pool.removeMachine`. Add a narrow remove-membership operation because `REMOVEMACHINE` attempts global removal of a disabled, idle machine and can leave stale memberships. Validate one change at a time and update pending groups when membership changes. |
| Operate | `ENABLE`, `DISABLE`, `SETLAUNCH`. Introduce draining as a flag checked before placement. Do not let automatic health recovery clear an administrator's disable. Persist live changes across restart and report conflicts with edited XML before activation. |
| Control jobs | `KILL`, `RESCHED`, `INACTIVE`. Validate the owner, stable submission, scheduler generation and exact task mapping. Preserve the whole-group cancellation path and per-task scope. |
| Reserve exclusive hardware | `GETLOCK`, `RELEASELOCK`, `PERFSTATUS`, `PERFKILL`. Keep [PerfScheduler](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/dtm/src/PerfScheduler.java#L82-L130), `PerfTask` and the reserved `Performance` pool. Reuse [getlock.py](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/dtm/bin/getlock.py#L44-L70) and `releaselock.py` semantics for a dTM task, rerun and interactive owner. Release a grant that arrives after cancellation. |

Keep the Java command socket private. Several Classic commands trust caller-supplied text and some accept no identity field. An authenticated Python service should derive the user, validate operations and talk to Java over a restricted local connection. Retain the supported loopback pilot's strict allowlist. For a pool deployment add a distinct opt-in mode with its own approved operations. Preserve Java's `TestMachineMonitor`, `PerfScheduler` and watchdog. [dTMServer](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/dtm/src/dTMServer.java#L105-L119) currently suppresses the first two in pilot mode.

Continue to accept the Classic load source on existing sites. For a Perl-free deployment feed the same Java machine state from a Python worker probe. Report CPU availability, disk, swap, runtime, image digest, compiler, required capabilities and available scratch. Preserve the distinction between reachable, compatible, busy, drained, stale and administratively disabled. The existing Mac-only checks in [test_launcher.py](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/cti/test_launcher.py#L190-L203) must evaluate registered worker profiles for pool jobs. A remote compiler image can be available on the worker even when absent from the Mac.

### TM.py and UnitTask.java

Extend the existing [execution provider](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/cti/execution_providers.py#L79-L88) methods `capabilities`, `check`, `submit`, `query`, `cancel` and `collect`. Both the CLI and **Submit tests** should call the same Python implementation for the `java-dtm` provider. Add a pool choice alongside the existing local dTM option. Reuse the public job routes under `/v1/execution-providers/java-dtm/jobs`. No user-facing operation should take a raw shell command, unregistered host or writable path.

The following proposed CLI uses an already pinned plan and an existing store.

```sh
python3 bin/TM.py --state-dir "$CTI_STATE" run \
  --plan "$PLAN_ID" --provider java-dtm --pool regression \
  --run-key nightly-001
```

1. Preserve `-px` and `-x` precedence, saved-plan immutability and current local behavior. Resolve the approved compiler profile and resource policy. Pin the exact selected cases, per-unit membership, recipe, input, dependency and baseline hashes before submission. Keep `TMUnits` and `TMmsgs/enumfile.<tid>` compatibility for Classic consumers. Empty, missing and cancelled units are distinct outcomes.
2. Partition one submission by compatible scheduling requirements. Within each group preserve the stable unit order. Send the Classic 13-field request in [TM.pl order](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/bin/TM.pl#L605-L645). Use safe internal identifiers for fields containing delimiters and resolve them against the saved manifest. Preserve the original display names separately.

```text
OPENGRP%user%priority%pool%os%arch%impl%freq%log%service%view%workdir%jobname%mincpus
← MSG ... / GRPOPEN
RUN%unit-A
← ACCEPT%gid:tid:unit-A
RUN%unit-B
← ACCEPT%gid:tid:unit-B
CLSGRP
← MSG ... / TASKOUT ... / FINISH%gid:tid:unit ...
```

3. Save the accepted ID map before `CLSGRP`. Java queues the group at close. Classic has no guaranteed `GRPQUEUED` acknowledgement. The pilot supports one. Negotiate that enhancement for the pool mode and retain compatibility with Classic. Store a stable submission key that Java can query after an uncertain close. Never resubmit the group merely because a socket was lost.
4. Keep `UnitTask.runningOn(TestMachine)` and the worker arguments `-id=gid:tid:unit -w=workdir`. Preserve `PID <pid>`, `%%RTN%% <status>`, `TMmsgs/dTMcmdline.<tid>`, `TMmsgs/dtm_cancel.<tid>` and `runUTM.out.<tid>`. Preserve per-attempt copies before any retry can reuse a name. Use a fixed Python launcher with an argument vector for typed host and task IDs. For a remote target invoke the configured site transport with an approved host alias and fixed worker entry point. For local Docker run the same worker contract locally. This small change to string-based [Exec.exec](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/dtm/src/Exec.java#L45-L55) preserves literal arguments and keeps arbitrary commands out of the API.
5. A zero `%%RTN%%` means the dispatch completed and the worker recorded its results. Compiler, runtime and comparison failures remain ordinary test verdicts. Preserve Classic's three-try limit for confirmed recoverable process errors. Keep each try separate. For ambiguous worker loss, reconcile first. The new worker must report a missing return as an infrastructure problem even if a wrapper process exited successfully.
6. Preserve cancel-before-start, cancel-while-running and finish-before-cancel races. Signal only the bound worker's process group or container. Verify the worker stopped, preserve partial output, and release the matching allocation once. Handle rescheduling as a new attempt linked to the original unit.

### Python unit driver and evidence

Complete parity testing for the Python replacement of the [Classic meta-driver](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/Scripts/drivers/lib/metaDriver.pm#L170-L441) behind `dtm_runUTM.py`. Keep the entry point and the role of the per-unit driver. Reuse native regression, application and external-script adapters only for contracts each one actually supports. Verify each separately. Preserve unit options, enumeration, private scratch versus real work directory, auxiliary build order, pre-hooks, driver invocation, post-hooks and copy-back. A failed pre-hook records `PreRunHookError` and skips the driver. The Classic post-run hook is advisory. Preserve completed case verdicts. Unsupported contracts stay visible with a specific reason and their existing Classic execution remains available outside the native package.

Start with the existing shared-path model on sites with compatible mounts. Each worker sees the same immutable input tree and an isolated writable directory for its assigned unit. For machines without shared storage, stage the same pinned objects under a private worker root, verify sizes and hashes, then reconstruct the expected paths there. The scheduler host owns the group metadata. Keep the Mac's credentials, private session catalog and results database off worker mounts.

| Step | Durable record and destination |
| --- | --- |
| Before launch | Store the parent submission, group, unit, expected test IDs, selected compiler/options, captured baseline, resource policy, packet and recipe digests. User-visible runs remain linked to their original plans. |
| On the worker | Write ordered per-case compile, run and compare events, return status, streams, diagnostics and attempt files. Include source, generated files, filters, saved environment, commands, baselines and required dependency identities. Capture cores only when authorized. Report capture limits or missing files explicitly. |
| During the run | Publish completed attempts incrementally to the scheduler's durable spool with a manifest, digest, event sequence and worker ID. A failed case should be inspectable while another unit is running. Keep partial output for timeout, cancellation and worker loss. |
| On the Mac | Resume collection by submission and attempt ID. Verify the packet, manifest, lengths, checksums, original unit membership and recipe using the native [observation and publication logic](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/cti/native_harness.py#L80-L163). Import through a local store transaction. A replayed receipt is harmless. Reject conflicting bytes for a published ID. Acknowledge only after durable publication. |
| After collection | Distinguish submission, execution, transfer and publication. Update [job_lifecycle](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/cti/execution_providers.py#L104-L135), which currently labels all dTM transfers local. Expose worker, task, pool, progress, links and completeness in Run matrix. Release staged objects only after receipt and retention checks. Keep protected baselines and prior evidence intact. |
| On failure | Use [opencti.attempt-evidence/v1](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/cti/attempt_evidence.py#L1-L38). Reopen a new private workspace using the captured input, baseline, environment and compatible image. If replay prerequisites are missing or the Mac cannot run that architecture, show the precise reason and retain inspection. A compatible approved worker may provide remote replay. |

Preserve the current run lock by using one child run for each independent unit and a single parent aggregator. Map each child to its Java group and task. Do not run multiple full-plan controllers under the same key. Keep one aggregate count per selected case, retain earlier attempts, and mark absent records missing or incomplete according to the saved enumeration. Compare with [Classic result handling](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/Scripts/drivers/lib/recordTestResult.pm#L293-L473).

## Delivery sequence and acceptance

Each change is independently reversible. Keep the current self-contained local dTM provider operational throughout.

| Batch | Primary changes | Evidence required before advancing |
| --- | --- | --- |
| 1. Record parity | Capture isolated Classic protocol transcripts and the Python local reference for two units, expected test order, hooks, cancellation, failure, partial results, load and lock handling. Use a separate Classic oracle only in validation. | A fixture can replay the request and reply sequence. Report differences in selected cases, arguments, tags, baselines, generated files and recovery behavior. |
| 2. Restore the pool | Introduce the opt-in Java pool configuration and Python API with static import, dynamic membership, health, administrative drain, grants and durable reconciliation. Keep the normal scheduler and private listener. | Two independent worker endpoints in separate isolated containers. Verify membership changes during queueing, simultaneous users, primary and fallback selection, equal-load hosts, incompatible named hosts, stale health, no double counting and restart persistence. |
| 3. Restore distributed TM | Add the Python group client and multi-unit API to `TM.py`. Use the existing Java `UnitTask` and a fixed Perl-free worker entry. Qualify the regression meta-driver and shared-path operation first. | One submission opens one compatible group, sends several `RUN` requests, uses both workers concurrently and preserves case membership. Verify overlapping execution with distinct worker process logs. Compare one failed and one passing unit with the reference. |
| 4. Collect and replay | Add staged transfer without shared mounts, incremental Run matrix updates, authenticated cancel, verified acknowledgement and remote staging retention. | Disconnect the Mac, finish on workers, reconnect and collect once. Inject a lost close acknowledgement, duplicate event, corrupt object, full disk, cancellation at grant and scheduler restart. Remove original worker directories and reproduce a comparison failure from the Mac's saved evidence. |
| 5. Recover the remaining contracts | Qualify application and external-script units separately. Restore exclusive hardware allocation, lock timeout and release, inactive-task accounting, administration and handover. Add optional case batching only for suites whose setup is independent. | Compare each harness with Classic. Prove an exclusive reservation cannot overlap an ordinary task on that resource. Exercise pending, granted, expired and cancelled locks, worker loss and scheduler handover with disposable CPU fixtures. |
| 6. Qualify the package | Package the Python admin client, worker and drivers plus the existing Java sources. Extend the release tests and operator guide. Use separate deployment profiles for local and pooled dTM. | Rerun the [87-case, seven-plan local reference](https://github.com/open64-compiler/opencti/blob/4b261a9d7c6dc802ca0439e56d6261cfee2e99b3/validation/dtm-provider/result.json) and the same manifest across two workers. Compare per-case verdicts and baseline hashes. Verify fresh install, dashboard submit, cancellation, independent replay, no Perl in controller, scheduler or worker, and rollback. |

**Original pool demonstration target.** Use two separate local worker containers, each with one slot, a real Java scheduler and two independent units. Keep one unit running while the other produces a deliberate comparison failure, then open that case in a fresh private session. Disable the busy machine, verify draining and queue another unit. Confirm both original results and the new assignment through the API. This demonstrates the protocol and placement on isolated endpoints. Claim physical multi-server qualification only after repeating on two independently provisioned, authorized hosts.

**Rollback.** Stop new admissions to the affected pool. Drain or explicitly cancel outstanding work, reconcile unknown starts and collect all available evidence. Save the applied configuration revision, allocations, spool and receipts. Switch the affected campaign back to its prior provider. Leave published attempts, pinned inputs, named baselines and original captures intact. Never reuse a prior attempt ID for a rollback submission.

**Scope.** This plan retains Java as the scheduler and uses Python for the client, management interface, worker, driver and collection. Live GPU and B02 verification remain separate. No new scheduler, universal harness or public raw dTM command interface is required.
