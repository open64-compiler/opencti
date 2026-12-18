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

Use this opt-in deployment for per-unit Java placement on one local Linux ARM64 Docker engine. Each enabled, granted slot gets a running Python worker in its own container. A separate Docker container runs the Java scheduler. The controller checks the hostname and inspects the container ID before dispatch. Each worker runs one unit, including all of its cases, then exits. The controller provisions a replacement while the grant is active. Resource limits that differ from the prepared worker's limits require a fresh container before launch.

```text
React pool page or TM.py → authenticated Python API on the Mac
                                ↕ inventory, grants, groups and cancellation
                      Docker scheduler running Java
                   TaskScheduler → TaskAssignment → UnitTask
                                ↓ machine per unit
                   Python controller and dtm_runUTM.py
                        ↙ packet and recipes ↘
             Docker worker A              Docker worker B
              Python + GCC                 Python + GCC
            compile, run, compare        compile, run, compare
                        ↘ phase evidence ↙
               Python verifier → local results store → Run matrix
                                      ↓ captured failure
                           Fresh private Docker replay
```

The scheduler and workers have networking disabled. Each worker has a read-only root and private temporary storage. The controller sends a pinned input packet and case recipes over private pipes. Workers return progress, streams, traces and archives through those pipes. They have no bind mounts, store access, pool credentials or Docker socket. The local engine is shared. Physical host load balancing, SSH, performance locks and remote GPUs remain outside this mode. The existing local provider and Classic server retain their own configurations.

Build the scheduler image above from updated sources. Prepare a fresh directory outside the checkout and the results store. The following example defines two one-slot workers, initially disabled with no grants. The managed importer reads explicit machine profiles, pool memberships and protected user defaults. It ignores Classic commands and paths.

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

Retain the pool directory across restarts. Use a private local filesystem, mode 0700 for the directory and 0600 for the credential file. Bind it to one store and worker image. Run one controller per spool. The scheduler container has networking disabled and communicates over private standard streams. Each controller probes its local Docker runtime and pinned image every ten seconds. Java blocks new placements when the probe is unavailable or older than thirty seconds.

1. Follow **Run matrix → dTM pools** at the printed loopback address. Use the separate administrator token from the private file. Keep credentials out of URLs and command arguments. Browser writes also require the dashboard origin and intent.
2. Choose **Grant slots** for each host, enter one slot and a reason, then **Enable** each machine. A blank expiry gives permanent capacity. Check that the applied revision matches the requested revision and each machine shows a distinct Docker ID. Add a pool and select **Add member** to share a host. The same grant covers all memberships. An extra registration requires an approved, previously removed XML profile.
3. Sign out and use the client token. Under **Submit tests** enter a retained regression plan ID, a pool and a stable run key. One compatible group contains one Java task per nonempty unit. A v1 regression-suite packet covers one unit. For several units, use `opencti.regression-suite/v2` with a common worker, omit the top-level unit and key each case by its full ID such as `Regression/First/check.c`. The selection and source tree must match. See the [two-unit fixture](../../validation/dtm-python-worker/managed.py).
4. Follow per-unit assignments, Docker IDs, tags and result links. The recorded ID stays with each task after its worker exits. **Evidence verified** means the controller checked the transfer manifest and published the child run. Check the verdict separately. The controller records the scheduler and grant generations, task mapping, dispatch log and per-unit receipt. It checks the returned file sizes and SHA-256 hashes in `units/N/transfer.json`, the child journal, objects, pinned plan, recipes and test identities before committing the child run to the dashboard store. Each child can be collected once. The parent job tracks totals. A failed comparison is a completed dispatch.
5. Use **Drain** to stop placements while preserving active work. Expiry, grant reduction and revocation also leave running work intact. Detach changes one membership and refreshes queued selection. For global removal, disable, wait for active work to finish and revoke the grant. Keep Default and all configured user defaults.

For CLI submission, provide the client token through `OPENCTI_DTM_TOKEN` and use the same state directory as the dashboard. A fallback can be specified as `Primary/Secondary`. The CLI returns 0 for success, 1 for completed test failures and 2 for incomplete work or a submission error.

```sh
python3 -B bin/TM.py --state-dir "$CTI_STATE" run --plan "$PLAN_ID" \
  --provider java-dtm --pool Default --dtm-port "$PORT" --run-key nightly-001
```

### Managed API and recovery

Non-browser clients send a bearer credential. All paths below are relative to `/v1/dtm/`. Mutations use JSON. Every administrative change includes the current integer `revision`, a unique `operation` string and a nonempty `reason`. For example, send `{"operation":"grant-a","revision":0,"reason":"nightly","machine":"builder-a","slots":1,"expires":0}` to `capacity-grants`. Repeating the identical request returns its recorded receipt. Reuse with different parameters or a stale revision returns 409. For an uncertain acknowledgement, retry the identical operation.

| Method and route | Purpose |
| --- | --- |
| GET `pools`, `pools/NAME`, `machines/HOST`, `capacity-grants/HOST`, `allocations` | Inspect inventory, grant and visible jobs. The client sees its own jobs. |
| POST `pools`, `pools/NAME/delete`, `pools/NAME/members`, `pools/NAME/members/remove` | Create with `pool`, delete an unused pool or change one `machine` membership. |
| POST `machines`, `machines/HOST/enable`, `machines/HOST/drain`, `machines/HOST/disable`, `machines/HOST/remove` | Register an approved `machine` or change admission. |
| POST `capacity-grants`, `capacity-grants/HOST/renew`, `capacity-grants/HOST/revoke` | Address one grant by host. Use integer slots and Unix expiry seconds on create or renew. |
| POST `jobs`, GET `jobs/KEY`, POST `jobs/KEY/cancel` | Submit with `plan`, `pool`, `run_key`, inspect or cancel with an empty JSON object. |

Drain or cancel before stopping the controller. Reopening an unchanged spool restores the approved inventory and completed jobs. A changed site XML blocks startup until reconciled. The Java queue is volatile. An interrupted group is marked unknown and blocks fresh admission to prevent duplicate execution. Preserve the spool, inspect the saved allocations and Docker containers, and reconcile outstanding work before starting a new spool. Never resubmit a job solely because its HTTP connection was lost. A lost worker, missing return marker or conflicting evidence cannot establish a passing result. Automated remote transfer, active handover and recovery of unknown allocations are outside this local deployment.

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
