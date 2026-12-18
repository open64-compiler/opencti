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

Managed pools support a local scheduler and one or more Docker engines. The controller keeps up to two idle workers per granted machine ready and starts additional containers on demand. Java chooses the machine for each unit. The controller checks the worker identity and runs all cases from that unit in a single-use container.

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

Build the scheduler image above from updated sources. Prepare a fresh directory outside the checkout and the results store. The following example defines two local profiles, initially disabled with no grants. The managed importer reads explicit machine profiles, pool memberships and protected user defaults. It ignores Classic commands and paths.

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

### Size grants from physical cores

In **dTM pools → Manage capacity**, select **Grant slots** for a new grant or **Change grant** to adjust an existing one. Enter a reason and apply. New grants default to **80% of available cores**, rounded down with a one-worker minimum. For example, 18 cores give 14 workers and 128 cores give 102. Existing smaller grants stay in place. Each slot runs one unit. Increasing capacity helps when multiple units are ready.

The probe groups Linux hardware threads by their core sibling sets and uses the cores available to the worker. The Classic XML `<cpus>` value does not cap managed worker grants. On a local Mac the controller also reads `hw.physicalcpu` and uses the smaller of the host and Docker VM counts. A remote VM can report only the topology exposed by its hypervisor. Check that count against the hardware before granting capacity. Missing or stale topology blocks new placements.

Profiles on one Docker engine share the budget. The form subtracts other unexpired grants, including reserved capacity on a disabled profile. Revoke unused grants. For example, after granting four workers on an 18-core engine, another profile on that engine can use ten. A separate 18-core machine has its own fourteen. Set `capacity_percent` in the private `config.json` to override 80 with an integer from 1 through 100. Restart after a configuration change. The controller limits total grants to 1,024 workers. This is an admission limit. Size grants for the memory, temporary files and CPU demand of the actual tests. A lower limit stops new placements until running work drains.

The controller probes each engine about every ten seconds. The page reports core count, CPU idle percentage, available memory, free disk space and swap usage. Docker Desktop reports VM counters. The default `load` settings in `config.json` are `{"min_idle":0,"min_memory_mib":128,"min_disk_mib":64,"max_swap_used":100}`. Adjust them for the workload. Java favors idle machines and stops assignment when a probe fails, crosses a threshold or reaches 30 seconds old.

### Validate two physical machines

Use the source checkout on a trusted controller and two authorized Docker engines. One can be local. Use synchronized clocks for the overlap test. The managed controller, scheduler, plans and worker images must agree on `linux/arm64` (XML `aarch64`) or `linux/amd64` (XML `x86_64`). Local verification covered ARM64. The earlier local dashboard pilot still requires ARM64.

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

Non-browser clients send a bearer credential. All paths below are relative to `/v1/dtm/`. Mutations use JSON. Every administrative change includes the current integer `revision`, a unique `operation` string and a nonempty `reason`. For example, send `{"operation":"grant-a","revision":0,"reason":"nightly","machine":"builder-a","slots":1,"expires":0}` to `capacity-grants`. Repeating the identical request returns its recorded receipt. Reuse with different parameters or a stale revision returns 409. For an uncertain acknowledgement, retry the identical operation.

| Method and route | Purpose |
| --- | --- |
| GET `pools`, `pools/NAME`, `machines/HOST`, `capacity-grants/HOST`, `allocations` | Inspect inventory, grant and visible jobs. The client sees its own jobs. |
| POST `pools`, `pools/NAME/delete`, `pools/NAME/members`, `pools/NAME/members/remove` | Create with `pool`, delete an unused pool or change one `machine` membership. |
| POST `machines`, `machines/HOST/enable`, `machines/HOST/drain`, `machines/HOST/disable`, `machines/HOST/remove` | Register an approved `machine` or change admission. |
| POST `capacity-grants`, `capacity-grants/HOST/renew`, `capacity-grants/HOST/revoke` | Use Unix expiry seconds. Omit `slots` on creation to use the current core budget. Supply it on renewal. |
| GET `policies`, POST `policies/ACTOR` | Clients can read their own policy. Admins can set `priority`, `max_priority`, `default_pool`, `pools` and `slots` with the standard revision, operation and reason. |
| POST `jobs`, GET `jobs/KEY`, POST `jobs/KEY/cancel` | Submit with `plan`, `run_key` and optional `pool` and `priority`. Inspect or cancel with an empty JSON object. |
| POST `jobs/KEY/reconcile` | Admins can recheck interrupted jobs using an empty JSON object. |
| POST `jobs/KEY/retry` | The owner or admin supplies a fresh `run_key` to retry only confirmed lost units. Repeating that key returns the same retry. |

Drain or cancel before stopping the controller. Retain the private spool. A changed site XML blocks startup. On restart the controller checks recorded assignments, the original Docker engine, ownership and evidence. The Java queue is volatile. Unstarted work becomes eligible for explicit retry. An uncertain start blocks fresh admission until resolved. Use **Reconcile** after restoring connectivity. Keep the original spool and investigate conflicting evidence. Never infer success from a missing return or resubmit because an HTTP response was lost.

**Retry lost units** creates a linked job with fresh unit identities, up to three attempts including the original. Completed siblings and comparison failures keep their evidence. Use replay for a failed comparison. Active scheduler handover and offline collection after loss of worker storage remain outside this deployment.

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

For a trusted Classic site using `TMEnv`, set `DTM_WORKER_DRIVER=python` in the saved environment. Set `CTI_HOME`, `CTI_GROUPS` and `TEST_WORK_DIR` to the installed tree, group tree and exact scheduled directory. Select an installed non-Perl `UNIT_DRIVER` under `Scripts/drivers`. Use literal unit settings, installed hooks under `Scripts/utils` and a fresh unit directory. The driver takes `-unit NAME` and publishes results to `CTI_MSGS_FILE`. A failing pre-hook skips execution. A post-hook warning preserves the verdict. The worker reports the retained scratch path if collection fails.

This mode is for administrator-controlled deployments. Keep untrusted job content out of `TMEnv`. Use staged native plans for the bundled regressions. A full Classic tree with its Perl driver installed still honors old unmarked site jobs. The native package always requires a non-Perl driver. Neither path converts a failed Python invocation into a Perl retry.
