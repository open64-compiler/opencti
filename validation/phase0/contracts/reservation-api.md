# OpenCTI GPU Reservation Subsystem Design

This document defines the design and v1 API for OpenCTI's independent GPU reservation subsystem. Slurm owns queueing, whole-node allocation, and job cleanup. The subsystem owns reservation identity, submission reconciliation, and status. Manual users and Test Manager call the same operations. Test Manager owns test execution, verdicts, and evidence.

## Internal design

### Components and deployment

| Component | Responsibility |
| --- | --- |
| Client | A Python CLI reads a structured request or manual arguments, selects a configured SSH destination, and invokes the remote gateway. It returns the same reservation snapshot to either caller. |
| SSH gateway | A fixed remote command receives the request on stdin. It binds the request to the authenticated OS user, loads the server-side profile, validates the request and workspace, and talks to the local reservation worker. |
| Reservation worker | A supervised process on the Slurm submit host continues after SSH disconnect and restarts after reboot. It owns the journal, dispatches pending intents, and periodically reconciles active jobs and cancellation requests. |
| Slurm adapter | Runs scheduler commands using the authenticated user's Slurm identity. It submits jobs with the configured allocation policy, queries live state and accounting, and requests cancellation. |
| Batch launcher | Starts the staged executable under the job owner on the allocated node, with the requested working directory and argument vector. It directs stdout and stderr to per-attempt files. |

Use a dedicated submit host or service endpoint. The initial deployment uses a worker and private state directory per authorized OS user on the submit host, shared by that user's manual and Test Manager sessions. The worker remains active without a login session. Server-side profile configuration is administrator-owned and sets the authoritative cluster, account, partition, optional node, staging root, and wall-time limit. Slurm and host policy enforce queue limits and exclusive access across users. The compute node runs the batch launcher and benchmark.

### Durable state and dispatch

Use a SQLite journal on a persistent local filesystem on the submit host. The reservation table is keyed by principal, profile, and reservation ID. It holds the submitted and validated job descriptors, dispatch state, correlation token, scheduler identity, cancellation flag, last observation, and log paths. An append-only transition table records intent, dispatch, accepted job ID, state changes, cancellation, and recovery actions. Update the reservation and its transition in the same transaction. The initial implementation retains terminal records so delayed retries still resolve to the original reservation.

1. **Accept.** The gateway validates the profile, wall time, authorized canonical workspace, and staged executable. It stores an immutable snapshot of the accepted launch descriptor and the applicable profile settings. The worker commits `submitting` and a stable correlation token before acknowledging the reservation.
2. **Claim.** The worker atomically claims one undispatched intent, checks whether cancellation already won, then commits the dispatch claim before calling Slurm. Concurrent requests for the same reservation read the existing record. Keep scheduler calls outside database transactions and serialize dispatch for each reservation.
3. **Submit.** The adapter builds the request from the server-side profile. It requests one node, exclusive allocation, all eight GPUs, all allocatable memory, and the accepted wall time. It uses a scheduler-visible correlation token that can be queried in both live job records and retained accounting for the configured cluster. Persist the returned cluster and job ID before publishing a queued or running observation.
4. **Reconcile.** On restart or a lost scheduler reply, the worker checks the cluster, owner, and exact correlation token. One matching job is adopted. Multiple matches or inconclusive evidence leave the record unresolved for operator review. The worker retries observation and a dispatch with uncertain outcome stays claimed. A missing local sbatch executable is a definite failure before submission. Record that case as `failed` and close the reservation without an allocation. An expired worker claim or empty live queue is insufficient proof.

### Queueing, cancellation, and release

The local journal records requests awaiting dispatch or recovery. Slurm schedules accepted jobs and decides their priority. While another job holds the only eligible node, a submitted job reports `queued` with its pending reason when available. The wall-time limit starts when the allocation begins.

The worker polls active jobs even when no client is connected. It uses live scheduler state for queued, running, and finishing jobs, and accounting to reconcile jobs that have left the live queue. If the scheduler cannot be reached, return the last observed snapshot as stale. Preserve the raw scheduler state and reason in addition to the normalized API state.

Cancellation is first committed as intent. The worker suppresses dispatch when cancellation wins before the claim. If dispatch already began, it finds the original job and issues a cancellation for that ID. Slurm's confirmed outcome determines whether the job was cancelled, completed, or timed out. The deadline is the protection against a hung whole job. Test Manager may enforce shorter test-level timeouts and preserve partial evidence. Release is recorded separately and requires confirmation that the allocation ended or that no allocation existed. If Slurm drains an unhealthy node, remaining reservations stay queued until Slurm has an eligible node.

### Security, operations, and acceptance

The gateway derives ownership from the authenticated identity on every operation and restricts queries and cancellation to that owner. It resolves the staged workspace and executable under the approved root on the submit side and verifies containment and access again in the launcher. Construct scheduler command arguments from the site profile and pass the workload arguments as a vector. Keep authentication material outside requests, logs, and audit entries. The reservation worker records remote log locations. Artifact collection and benchmark verdicts remain with the execution backend and Test Manager.

Before enabling production use, verify these cases on the target site.

- Submit two jobs against the same eight-GPU node. Verify that the second stays queued, that ordinary users cannot start competing CPU or GPU work outside the allocation, and that the second job can start after cleanup.
- Interrupt the SSH reply and restart the worker around submission. Verify that reconnecting or retrying with the same reservation ID recovers one original Slurm job. Test an ambiguous lookup and verify that it remains unresolved.
- Cancel before dispatch, while queued, and while running. Race cancellation against normal completion. Run a deliberately hung job through its wall-time limit and verify process cleanup and the next allocation.
- Verify that another user cannot read or cancel the reservation, logs are associated with the correct attempt, and scheduler outcomes remain distinct from test verdicts and collection status.

## Test Manager and manual API

The machine interface is a local process, `cti-gpu request`. It reads one UTF-8 JSON request from stdin through EOF and writes one UTF-8 JSON response to stdout. Close stdin after writing the request. Diagnostics use stderr. Exit status zero means a complete response was returned, including a response with `ok: false`. A process failure, missing response, or invalid response is a transport error and leaves the outcome unknown. Callers can impose their own process deadline and reconcile by reservation ID afterward. A manual CLI uses the same subsystem operations under the caller's identity and can render their results for a terminal.

| Operation | Required arguments in addition to `schema`, `operation`, and `profile` | Result |
| --- | --- | --- |
| `submit` | `reservation_id`, `job` | Current reservation snapshot. Returns once the request is durably accepted and may report `submitting` or `queued` while the node is busy. |
| `get` | `reservation_id` | Current reservation snapshot, including the last known scheduler state and observation freshness. |
| `list` | None | Caller-owned reservations for this profile that are still active or whose allocation release is unconfirmed. A previously released reservation remains accessible by ID during site retention. |
| `cancel` | `reservation_id` | Snapshot after recording the cancellation request. Repeating cancellation is safe. A cancellation against an already terminal reservation returns its actual outcome. |

Request and response schemas define the field types and error codes. Unsupported versions and unknown fields are rejected. Error messages are for people. Code should branch on the error code or the snapshot state. [Request schema](reservation-request-v1.schema.json) · [Response schema](reservation-response-v1.schema.json)

### Profiles and job payload

The deployment defines named profiles mapping to an SSH endpoint, Slurm cluster, account, partition, optional specific node, allowed staging root, and maximum runtime. The first profile requests one exclusive node with eight GPUs and all allocatable host memory. The administrator enforces scheduler-only compute access and verifies that the partition honors whole-node isolation. The subsystem rejects times outside the profile limit before submission.

`job` includes an absolute remote `work_dir`, an argument vector beginning with an absolute executable path, and a positive `time_minutes`. Its workspace and executable must already be staged on the compute host and accessible to the submitting principal. Resolve the workspace and entry point against the authorized staging root on the remote side and prevent path escapes. Pass the vector to the launcher as arguments and run the workload under the authorized user. Authentication and Slurm resource flags come from the site profile and the caller's authenticated identity. The API has no fields for credentials or arbitrary scheduler options.

### Identity, retries, and cancellation

- The caller generates a UUIDv4 `reservation_id` before submit and stores it with the attempt. Identity is scoped to the authenticated principal and profile. Repeating `submit` with the same ID and equivalent validated job fields returns the original reservation. Reusing the ID with different job fields returns `id_conflict`. An intentional rerun uses a new ID.
- Record submission intent durably before invoking Slurm. Concurrent submit calls for the same ID share that record. Keep a stable, exact correlation token in Slurm with a queryable identity. If submission loses its reply, return or recover the original record in `submitting`. Reconcile against authoritative scheduler records before attempting a new submission. If absence cannot be established, keep the submission unresolved for operator recovery. An SSH disconnect, an empty queue lookup, or a caller timeout alone cannot settle the outcome.
- Persist `cancel_requested` before acting on it. Suppress dispatch if cancellation wins before submission begins. If submission is already in flight, reconcile the original ID and cancel the associated Slurm job once known. Publish `cancelled` only after confirmed cancellation, or after establishing that submission was suppressed and no job was created. If completion or timeout wins the race, report that actual outcome.

### Reservation snapshots

`state` is `submitting`, `queued`, `running`, `finishing`, `completed`, `failed`, `timed_out`, or `cancelled`. `finishing` covers scheduler cleanup. `allocation` is tracked separately as `unconfirmed`, `held`, or `released`. Mark it released only when Slurm confirms it no longer owns the allocation or the subsystem confirms no allocation was made. Slurm decides when the node can accept another job.

`observation` is `current` when the worker has a successful scheduler observation no more than 60 seconds old for an active reservation or has confirmed a terminal outcome, `stale` for a previously observed state when a refresh could not complete or the last sample is older than 60 seconds, and `none` before any observation. Keep the last successful observation time in `last_observed_at`. Preserve the raw Slurm state and pending reason where known, and keep scheduler exit code and termination signal distinct. `logs` contains remote stdout and stderr locations when resolved, with no implication that the files exist or have already been collected.

Slurm wall time starts with the allocation. A scheduler wall-time expiry produces `timed_out`. A failed test inside a finished runner remains a Test Manager verdict. A disconnected controller can later retrieve the same job and its last known state.

## Test Manager use model

### 1. Stage and submit one run attempt

The Test Manager controller stages the resolved plan, inputs, Python runner, and launcher in a per-attempt workspace on the GPU site. It gives the launcher execute permission, generates and saves a reservation ID with the attempt, then sends the following JSON to `cti-gpu request` on stdin.

```json
{
  "schema": "opencti.reservation-request/v1",
  "operation": "submit",
  "profile": "gpu-bench",
  "reservation_id": "b8257613-45ba-475a-8e3e-332f750c400f",
  "job": {
    "work_dir": "/shared/opencti/attempts/run-001",
    "argv": ["/shared/opencti/attempts/run-001/run.py"],
    "time_minutes": 30
  }
}
```

If the node is busy, the reservation remains queued, with the Slurm pending reason when available. If the submit reply is lost, the controller can issue `get` with the saved ID or repeat the identical `submit` request to recover the original reservation. [Submit request](examples/reservation-request.json) · [Queued response](examples/reservation-response.json)

### 2. Run Test Manager inside the allocation

Once Slurm grants the node, the staged `run.py` starts the native Python phase runner in the allocated workspace. `tm_runner.py` and its command-line options are illustrative names for the planned runner interface.

```python
#!/usr/bin/env python3
import os
from pathlib import Path
import sys

workspace = Path.cwd()
os.execv(sys.executable, [
    sys.executable,
    str(workspace / "tm_runner.py"),
    "--plan", str(workspace / "resolved-run-plan.json"),
    "--output-dir", str(workspace / "results"),
])
```

### 3. Track, cancel, and collect

- Poll `get` with the saved reservation ID. Use the last observed state and its freshness to distinguish a disconnected controller from a scheduler-confirmed outcome.
- Send `cancel` with the same ID when the user requests cancellation. Continue polling for termination and allocation release.
- When the job ends, collect the result manifest, logs, and available failure evidence through the execution backend. Correlate them by reservation ID and retain the Slurm cluster and job ID for operations. Preserve scheduler outcome, test verdicts, and collection status separately. For example, if three tests finish and the fourth hangs until Slurm's deadline, record the scheduler outcome as `timed_out` and retain the three completed verdicts and any partial evidence from the interrupted test.

The current CLI implements the JSON interface and durable journal. The native Python Test Manager can call it after staging inputs and will collect results through the execution backend. [Current CLI](../../../tools/cti-gpu) · [Remote GPU modernization](../../../doc/guide/modernization-plan.md#remote-gpu-execution-and-return-of-results)
