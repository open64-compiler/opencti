# How OpenCTI manages dTM machine pools

**18 December 2026 · Investigation of [OpenCTI 6328def](https://github.com/open64-compiler/opencti/tree/6328def5258795ab5a571c671ffa899a00cc75c8) and the separate Python worker draft**

For sites running Classic and managed dTM together, see [transfer a shared host](../guide/dtm-native-provider.md#transfer-a-shared-host-between-running-schedulers). A managed grant can take over an idle host and release it after a drain. The administration page shows ownership across aliases.

This audit records the original behavior before the repairs. See [current recovery progress](dtm-recovery-plan.md#recovery-progress) for the updated Classic commands and managed Docker deployment.

The full checkout still has the Java pool manager and a Python administration client. The packaged dashboard currently schedules on **one loopback machine with one to four slots**. It has no operator interface for managing a fleet. The Python worker draft preserves the boundary between placement and execution. It does not enable fleet administration.

**Do not use `-rmmachine` to detach a member of a shared pool.** The command targets the whole machine. In an isolated test it removed the wrong membership, left a stale entry in the requested pool and still reported success.

## Who controls the machines

| Component | What it owns |
| --- | --- |
| Site administrator | The persistent [dTM XML file](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/conf/dTM_conf.xml#L28-L125) declares the server, administrator, services, machines, named pools, user priorities and default pools. A machine describes OS, architecture, implementation, MHz, CPUs, scratch directory and services. A pool names one or more hosts. The same host may be in several pools. |
| Java configuration and inventory | [dTMConfig](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/src/dTMConfig.java#L363-L481) builds the machine registry, resolves pool references and checks user defaults. A host mentioned only in a pool can be created with incomplete attributes. Declare explicit machine attributes and check actual capabilities before admitting work. [Pool](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/src/Pool.java#L25-L74) holds members. [TestMachine](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/src/TestMachine.java#L378-L409) tracks memberships, active and inactive work and performance ownership. |
| Java scheduling | [TaskGroup](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/src/TaskGroup.java#L91-L270) resolves the requested or user-default pool, optional fallback and host selections when a group opens. Normal pool selection checks OS, architecture, implementation, minimum frequency, CPU count and service. The explicit-host path checks membership but skips the same capability check. Existing groups cache candidates, so adding a host does not ensure existing queued groups will see it. |
| Java admission and dispatch | [TaskScheduler](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/src/TaskScheduler.java#L105-L254) accounts for priority and fairness. [TestMachineMonitor](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/src/TestMachineMonitor.java#L54-L92) samples load. [TestMachine.acceptingTasks](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/src/TestMachine.java#L517-L535) gates ordinary placements on availability, active and total tasks, disk, swap and idle CPU. [TaskAssignment](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/src/TaskAssignment.java#L25-L41) binds a unit to the chosen machine. [UnitTask](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/src/UnitTask.java#L176-L193) launches the worker with `-id=group:task:unit` and `-w=workdir`. A host can run multiple workers. |
| Python worker | Receives the assigned unit, runs its driver, reports verdicts and returns evidence. It neither manages pool membership nor makes scheduling decisions. The new draft adds a Perl-free site driver and native per-unit staging. It leaves Java in charge of placement. |
| Performance reservations | The specially named `Performance` pool uses [PerfScheduler](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/src/PerfScheduler.java#L82-L130) and exclusive locks. Check reservations before changing this capacity. Keep dedicated timing machines separate from ordinary compilation pools. |

The server loads XML before restoring machine state from its predecessor or log files. [State restoration](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/src/dTMServer.java#L282-L302) looks up hosts already in the registry. Live additions and removals do **not** rewrite XML. A dynamically created pool can disappear after restart. A removed host can reappear from the configured inventory.

## Current administrator interface

Use a configured **full checkout**. The [Python command parser](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/lib/dtm_admin.py#L23-L38) accepts one operation per invocation. Supply the actual site XML with `--config` or let the client read `DTM_CONF` through [dtm_classic.py](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/lib/dtm_classic.py#L54-L83). The following examples describe site administration. The investigation changed only disposable fixtures.

```sh
client="$CTI_HOME/dtm/bin/dtm.py"
config="$CTI_HOME/dtm/conf/dTM_conf.xml"
python3 "$client" classic --config "$config" -verify
python3 "$client" classic --config "$config" -pool_status Default,Builders
python3 "$client" classic --config "$config" -machine_status worker-a
python3 "$client" classic --config "$config" -dynamic
```

Query only pools that exist. Pool status prints `pool:host:arch:cpus:status:available`. It omits the running-task list from the full Java reply. An unavailable worker can still have running work. Inspect active and inactive jobs, and use `-perfstatus` for performance reservations. [Client output handling](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/lib/dtm_admin.py#L126-L163) and [Java machine fields](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/src/TestMachine.java#L606-L655) distinguish host status from scheduling availability.

### Add a pool or machine

The following examples show independent choices. Run one host operation at a time. Check the reply **and read back pool state** after every change.

| Arguments after `python3 "$client" classic --config "$config"` | Behavior |
| --- | --- |
| `-createpool Builders` | Create an empty live pool. Use an ordinary site name. Preserve `Default` and `Performance`. |
| `-addmachine worker-c -pool Builders` | Register a new machine using the client's XML description and defaults. The target defaults to `Default` when omitted. |
| `-addmachine worker-c:Linux:aarch64:ARMv8:2100:4:/tmp/cti:native -pool Builders` | Supply a descriptor directly. Match the site's measured labels. Include at least one service because the Java parser reads field eight. |
| `-addmachine worker-c -sameas worker-a -pool Builders` | Create a distinct host with worker-a's declared characteristics. Verify actual readiness independently. |
| `-addmachine worker-a -frompool Default -pool Builders` | Add another membership for the same machine. It remains in Default. An already enabled machine stays enabled. First check that the destination does not already contain it. |
| `-enable worker-c` | Admit a newly registered machine after checking the installed worker, scratch, access, compiler and prerequisites. New machine objects initially start disabled. |
| `-disable worker-c -info maintenance` | Stop ordinary placements on this machine across pools. Allow active work to finish. |
| `-rmmachine worker-c` | Request global removal of a disabled, idle machine. Restrict current use to a machine known to have exactly one membership. Verify its disappearance. |
| `-deletepool Builders` | Remove an empty live pool. First check user defaults and campaign references. The Java handler checks emptiness alone. |

See the [Python descriptor builder](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/lib/dtm_admin.py#L58-L75), [Java registration handler](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/src/RequestManager.java#L491-L606), [global removal checks](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/src/RequestManager.java#L607-L649) and [pool creation and deletion](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/src/RequestManager.java#L775-L792).

### Change just one membership safely

For a machine shared between two pools, preserve a copy of the configured XML and current live memberships. Reconcile live-only changes before restarting. Disable the host, finish or deliberately relocate outstanding work, and check for reservations. Remove only the relevant `<host>` reference from the chosen `<pool>` in the site XML. Keep the machine record and its other memberships. The XML requires a nonempty pool, so replace a last member or retire the pool together with dependent user and campaign references. Verify the configuration and apply it during a controlled site handover. Recheck both pools and host availability before re-enabling. The current command protocol lacks a single-membership removal operation.

### Permissions

[Startup](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/lib/dtm_classic.py#L139-L155) checks the configured host and administrator. For host add and removal the client derives the Unix username and Java compares the supplied name with the XML administrator. `-user` supplies a disable attribution. It does not confer machine-management authority. The [enable and disable handlers](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/src/RequestManager.java#L236-L270), pool creation, deletion and launch tuning do not apply the same administrator check. The Classic socket trusts fields supplied by callers. Keep it private to authorized operators. A new service must authenticate callers and enforce administrator rights on every mutation.

## What I verified in isolation

I rebuilt the production Java sources and used the real Python client and Java `RequestManager` in three disposable Docker sessions. Each used a loopback socket with external networking disabled, a read-only source mount, temporary XML and simulated hosts. I exercised command handling and in-memory membership. No site scheduler, live worker, GPU or B02 resource participated.

| Test | Observed behavior |
| --- | --- |
| Create Builders, clone a host, enable it and try to remove it | Java refused removal while enabled. After disable, a single-membership host could be removed. An explicit eight-field descriptor also worked. |
| Add two hosts in one command, then separately test removing two hosts | Java acted on the first host only in each test. The [client](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/lib/dtm_admin.py#L155-L159) sends several fields. The server reads one descriptor or one hostname. |
| Repeat the same `-frompool` addition | Builders contained the same worker twice. [Pool.addMachine](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/src/Pool.java#L63-L74) appends without checking the destination. |
| Remove a host shared by Default and Builders | The administrator requested `-rmmachine worker-a -pool Builders`. The client discarded the pool argument. Java reported success, removed worker-a from Default, retained it in Builders, then returned “Unknown machine” on enable. Builders could no longer be deleted as empty. |
| Run with an account different from the configured administrator | Host add and removal were denied. Pool creation, deletion, enable and disable still succeeded. |
| Inspect process status after denied or failed changes | Several mutations exited 0 despite a refusal or `FAIL` in the reply. CLI status alone is insufficient for automation. |

The multi-pool failure is reproducible from the implementation. [TestMachine.removeMachine](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/src/TestMachine.java#L706-L715) deletes the registry entry and enumerates the machine's pool vector. Each [Pool.removeMachine](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/src/Pool.java#L70-L74) calls [outOfPool](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/src/TestMachine.java#L390-L399), which modifies that same vector. The next membership can be skipped. The ordinary-host tracking list also loses the machine on the first detach. A membership-specific fix must preserve tracking until the last ordinary membership is gone.

## What modernization preserved and where it is documented

| Surface | Current coverage |
| --- | --- |
| Full source checkout | The Python administration client and Java scheduler remain available. The older [PHP monitor](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/www/cgi-bin/dTMState.php#L1198-L1243) queries pools and machines. [Classic web controls](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/www/cgi-bin/dtmcmd.cgi#L92-L144) include enable and disable. I found no web command for adding or detaching a member. |
| Native release | The [release builder](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/validation/perl-free/build_release.py#L22-L35) includes `dtm.py`, the XML template and [Java source](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/validation/perl-free/build_release.py#L59-L65), omitting `dtm_admin.py`. In the extracted worker draft package I ran `dtm.py classic --help`. It [exited 1](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/bin/dtm.py#L43-L51) with “Classic pool administration requires a full OpenCTI checkout.” |
| Native dashboard | [The scheduler generates its own XML](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/cti/dtm_scheduler.py#L23-L47) with a single host at `127.0.0.1` and `Default`. [NativePilot](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/src/NativePilot.java#L26-L65) accepts one to four slots, forbids a performance pool and permits only group opening, cancellation and pool-state queries at the top level. [Only one registered unit](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/src/RequestManager.java#L88-L120) is accepted per group. Editing the distributed site XML or raising the slot count cannot enable remote pools in this mode. |
| Existing guides | [Distributed testing](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/doc/guide/distributed.md#L5-L62) covers XML, verification, startup, status, enabling, disabling and submission. [Architecture](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/doc/guide/architecture.md#L326-L338) mentions the distinction between live and persistent configuration. Neither describes membership commands, removal hazards or readback. The distributed guide says startup waits indefinitely, while the current [Python wait function](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/dtm/lib/dtm_classic.py#L131-L136) has a 60-second default. |
| Dashboard documentation | [Native provider guide](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/doc/guide/dtm-native-provider.md#L1-L48) documents the local target and job API. [Pilot guide](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/doc/guide/dtm-native-pilot.md#L62-L64) explicitly excludes production pool administration. The native release needs a prominent statement that the local target cannot attach a second server. |
| Historical decision | [Audit LG26](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/doc/guide/legacy-modernization-audit.md#L452-L460) identified the native gap. The [migration recommendation](https://github.com/open64-compiler/opencti/blob/6328def5258795ab5a571c671ffa899a00cc75c8/doc/guide/legacy-migration-priorities.md#L98) kept management authority in the scheduler or host-management service and called for dashboard access through a provider. The Java implementation survives. The operator-facing integration remains outstanding. |

## Operator guidance in the worker draft

The accompanying worker draft adds a worked membership example, the limits of the packaged provider and the shared-host removal warning to the [distributed guide](../guide/distributed.md#administer-classic-machine-pools). It also corrects the startup timeout. The [worker exercise](../guide/dtm-native-provider.md#exercise-a-python-worker-for-a-single-java-assignment) demonstrates the dispatch and evidence contracts. These documentation changes leave the Java membership implementation unchanged.

## Recommended recovery sequence

These are proposed changes. The [dTM recovery plan](dtm-recovery-plan.md) describes the intended API and acceptance tests.

1. **Correct membership operations in Java.** Separate detach from global removal. Make repeated add safe, remove from a stable copy of the membership list, protect active reservations and referenced pools, and reconcile candidate lists for queued groups. Require explicit success or failure for each named host.
2. **Restore a managed pool deployment.** Keep the current loopback deployment. Add an authenticated Python controller and React operator page for inventory, health, pool membership, maintenance and explicit capacity grants. An administrator grants capacity. The Java scheduler chooses the machine and the Python worker runs the assigned unit. Keep the raw socket private.
3. **Make changes durable and visible.** Reconcile desired membership with the site configuration after restart. Persist change revisions, reasons and operator identity. Show the owning scheduler, granted slots, active work, blocked reasons and last health sample. Prevent a shared host from donating the same slots twice.
4. **Qualify and document the operator workflow.** Add a worked example to the distributed guide and link it from the native guide. Test two pools sharing a worker, single-pool detach, global removal, partial failure, duplicate requests, permission denial, restart, drain and loss of a worker. Verify placement through Java and failure replay before permitting use on actual servers.
