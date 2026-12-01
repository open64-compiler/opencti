# Live H20 reservation pilot

Use a scheduled pilot window on one eight-GPU H20 node. The workload inventories the GPUs and optionally holds the allocation while the operator submits a second job. It does not run a benchmark or change GPU settings. Capture scheduler allocation evidence as well as the device inventory. `nvidia-smi` visibility alone does not prove that Slurm reserved or isolated the node.

To run a CUDA correctness workload after deployment, follow the [H20 GEMM quickstart](../../doc/guide/h20-gemm-quickstart.md).

## Details to request from the administrator

| Area | Required site details |
| --- | --- |
| SSH endpoint | Submit host FQDN or approved SSH alias, SSH port, login username, and any required VPN or bastion. Supply the approved submit host fingerprint and the bastion fingerprint if applicable. Confirm that the pilot account can use noninteractive key-based or certificate-based SSH, and how to enroll the public key or obtain the certificate. |
| Gateway and worker | Confirm who will install the Python 3.8+ OpenCTI client and adjacent package on the submit host so `cti-gpu gateway` is on the noninteractive SSH path. Give the supervisor or user unit name, and confirm that the worker runs as the same Slurm user, uses the same configuration and private persistent state directory as the gateway, and survives logout. |
| Slurm routing | Exact `ClusterName`, partition, H20 `NodeName`, and required Slurm account. Give the profile name to use. Provide the Slurm version, any configured QoS or reservation requirement, and the valid wall-time range and submit limits. Identify any overtime allowance and the configured cancellation grace period if they affect the pilot. If account is optional, confirm that the submit user's default account works. |
| Node and accounting | Confirm that the target node has eight H20 GPUs available as `--gres=gpu:8`, and that the user can request `--nodes=1 --exclusive --mem=0` with a wall-time limit. Verify that `sbatch`, `squeue`, `sacct`, and `scancel` work for that user and cluster, and that accounting retains job name, owner, cluster, state, and exit code. Confirm the node has Python 3.8+ and `nvidia-smi`. |
| Staging and results | Absolute staging root mounted under the same path on both the submit host and H20 node, plus the approved way to create attempt directories, upload an executable, and download logs. Confirm the pilot account has read/write/traverse permissions and the filesystem allows execution. Identify quota and retention limits if they affect the pilot. |
| Pilot window and isolation | Approved window and permission to hold the node for several minutes, queue a second request, cancel a running job, and run one bounded timeout. If the site wants to certify isolation, identify a second ordinary account and an administrator who can verify cgroups, scheduler-only access, and cleanup. |

The first implementation accepts an optional account and node in a server-side profile. Tell us before the pilot if this site requires an explicit QoS, job reservation flag, or a GPU resource request other than `gpu:8`. The administrator can confirm whether the account and partition defaults satisfy those requirements or whether the adapter must be extended.

## Set up and verify access

Use the [deployment guide](../../tools/cti_reservation/README.md) to install the gateway and persistent worker and configure `/etc/opencti/gpu-reservations.json`. Keep the pilot workspace and the worker's SQLite state directory on their respective approved storage. From this checkout, set `HOST` to the approved SSH alias, `PROFILE` to the profile name, and `STAGING` to the exact absolute staging root. Configure the SSH host key with the supplied fingerprint. Use a new run directory each time.

~~~sh
CLI=./tools/cti-gpu
"$CLI" --host "$HOST" list --profile "$PROFILE"
~~~

The list operation is read-only. It verifies that the SSH gateway and journal respond. Confirm separately that the worker is active and that the administrator installed the named profile. Stage [the pilot executable](inspect-gpus.py) as `inspect-gpus.py` in three new attempt directories, `$STAGING/pilot-a`, `$STAGING/pilot-b`, and `$STAGING/pilot-c`. Mark all three copies executable using the site's approved upload or provisioning method. If these paths already exist, choose unique names and adjust the examples. The examples assume the site allows a five-minute and a two-minute limit.

## A and B. Queue, reconnect, cancel, and release

Generate and save an A reservation ID locally before submitting. The first job holds an allocation for up to three minutes after inventory, leaving time to inspect the queue.

~~~sh
A_ID=$(python3 -c 'import uuid; print(uuid.uuid4())')
"$CLI" --host "$HOST" submit --profile "$PROFILE" --reservation-id "$A_ID" \
  --work-dir "$STAGING/pilot-a" --time-minutes 5 -- \
  "$STAGING/pilot-a/inspect-gpus.py" --hold-seconds 180

"$CLI" --host "$HOST" get --profile "$PROFILE" "$A_ID"
~~~

Once A is running, submit B with the JSON entry point Test Manager will use. This command writes the path and UUID as JSON even if the path contains spaces.

~~~sh
B_ID=$(python3 -c 'import uuid; print(uuid.uuid4())')
python3 - "$PROFILE" "$B_ID" "$STAGING/pilot-b" > pilot-b-request.json <<'PY'
import json
import sys

profile, reservation, work = sys.argv[1:]
print(json.dumps({
    "schema": "opencti.reservation-request/v1",
    "operation": "submit",
    "profile": profile,
    "reservation_id": reservation,
    "job": {"work_dir": work, "argv": [work + "/inspect-gpus.py"], "time_minutes": 5},
}))
PY
"$CLI" --host "$HOST" request < pilot-b-request.json
"$CLI" --host "$HOST" list --profile "$PROFILE"
~~~

Record A as `running` and B as `queued` on the same target node, with B's pending reason and job ID. Confirm the reason reflects the unavailable node, since an account job limit alone would also cause waiting. Reconnect and repeat the identical B request. Verify the reservation and Slurm job ID are unchanged. Capture the scheduler's allocated resources for A with `scontrol show job <A Slurm job ID>` on the submit host. Confirm one node, eight GPUs, CPU and memory allocation, and exclusivity under the actual site configuration.

Request cancellation of A and poll both IDs. Save a snapshot with `cancel_requested` if still running or finishing, then record A as `cancelled` with `allocation: "released"`. Confirm B starts after A stops and B ends as `completed` with its allocation released.

~~~sh
"$CLI" --host "$HOST" cancel --profile "$PROFILE" "$A_ID"
"$CLI" --host "$HOST" get --profile "$PROFILE" "$A_ID"
"$CLI" --host "$HOST" get --profile "$PROFILE" "$B_ID"
~~~

## C. Wall-time recovery

Use an intentionally waiting job whose hold exceeds its two-minute limit. Confirm the limit is within site policy before submitting. The process remains responsive and emits a periodic log marker so it can be safely stopped by Slurm.

~~~sh
C_ID=$(python3 -c 'import uuid; print(uuid.uuid4())')
"$CLI" --host "$HOST" submit --profile "$PROFILE" --reservation-id "$C_ID" \
  --work-dir "$STAGING/pilot-c" --time-minutes 2 -- \
  "$STAGING/pilot-c/inspect-gpus.py" --hold-seconds 180

"$CLI" --host "$HOST" get --profile "$PROFILE" "$C_ID"
~~~

Record the terminal `timed_out` state, allocation release, and any partial logs. Confirm the job's allocation and steps ended in Slurm. Submit a fresh zero-hold inventory job in a new attempt directory on the same node and verify that it completes. If the node is drained, record the reason and wait for administrator confirmation before continuing.

## Evidence for sign-off

Keep reservation snapshots, Slurm job IDs and accounting records, `scontrol` allocation output, and each job's stdout and stderr from the paths returned by `get`. B should report eight distinct H20 UUIDs and a completion marker. A and C should retain their inventory and any output written before termination. The administrator separately verifies whole-node containment and ordinary-user launch policy. Successful completion of this pilot qualifies reservation behavior on this host. Full remote Test Manager artifact collection and GPU debug replay are separate acceptance work.
