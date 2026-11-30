# H20 Slurm reservation deployment

Install the `cti-gpu` executable and its adjacent `cti_reservation` Python package on the SSH submit host, with the executable on the noninteractive SSH path. For example, place both under `/usr/local/bin`. The submit host and compute node need Python 3.8 or later. The submit host needs `sbatch`, `squeue`, `sacct`, and `scancel`. Configure and verify Slurm accounting for the named cluster, including the job name and owner fields the worker uses to recover a lost submission reply.

Create an administrator-owned `/etc/opencti/gpu-reservations.json`. Replace the example names and path with the site's actual values. Install the worker under each authorized Slurm user's identity.

~~~json
{
  "profiles": {
    "gpu-bench": {
      "cluster": "site-gpu",
      "partition": "gpu-bench",
      "account": "opencti",
      "node": "h20-01",
      "staging_root": "/shared/opencti/attempts",
      "max_time_minutes": 60
    }
  }
}
~~~

`account` and `node` are optional. Set `node` if the partition contains multiple eligible nodes and reservations must target a specific server. The staging root must resolve on the submit and compute hosts. Stage each executable in its own attempt directory and use a fresh directory for each run. The profile requests one exclusive node with eight GPUs and all allocatable memory. Confirm that this resource request fits the actual partition and that Slurm and host policy enforce scheduler-only access before collecting performance results.

Run `cti-gpu worker` under a supervisor that restarts it on failure and starts it after reboot without an interactive login. A systemd user unit can use the following configuration. Enable lingering for that account according to site policy.

~~~ini
[Unit]
Description=OpenCTI GPU reservation worker

[Service]
ExecStart=/usr/local/bin/cti-gpu worker
Restart=on-failure

[Install]
WantedBy=default.target
~~~

Both the gateway and worker use `$XDG_STATE_HOME/opencti/gpu` by default when set, or `~/.local/state/opencti/gpu` otherwise. Use the same state directory and config in both processes, and put the journal on persistent local storage. `--config` and `--state-dir` override these paths for local deployment. The SQLite journal and its transition records remain available after an SSH disconnect or worker restart.

## Manual use

Configure the SSH alias and host key first. The client invokes `cti-gpu gateway` remotely over SSH without a terminal. Use the same SSH identity for manual actions and automated requests.

~~~sh
./tools/cti-gpu --host h20 submit --profile gpu-bench \
  --work-dir /shared/opencti/attempts/run-001 --time-minutes 10 \
  -- /shared/opencti/attempts/run-001/run.py

./tools/cti-gpu --host h20 list --profile gpu-bench
./tools/cti-gpu --host h20 get --profile gpu-bench RESERVATION_ID
./tools/cti-gpu --host h20 cancel --profile gpu-bench RESERVATION_ID
~~~

Save the reservation ID printed by submit. Use `--reservation-id` with the identical workload when retrying after a lost connection. A newly generated ID represents a new job. `get` also works for terminal jobs. `list` shows reservations whose allocation release remains outstanding. Cancellation updates the journal first. Use `get` to verify the eventual outcome and allocation release.

## Test Manager

Write one v1 request to stdin and read one JSON response from stdout. Save the reservation ID before submission and use it for later operations. [API and launcher example](../../validation/phase0/contracts/reservation-api.md)

~~~sh
./tools/cti-gpu --host h20 request < reservation-request.json
~~~

Submission acknowledges durable intent. The worker dispatches separately, so the first snapshot may say `submitting`. If Slurm never confirms whether a claimed submission ran and accounting has no conclusive match, the worker retains that state and continues looking for the exact job identity. Have a Slurm administrator check the scheduler records and worker logs before making a fresh submission. Inspect `logs.stdout` and `logs.stderr` in the snapshot for the expected remote files. The Test Manager execution backend collects those files and any structured test evidence.

Before production use, test two simultaneous exclusive submissions, SSH disconnect and retry, cancellation, wall-time expiry, and release on the actual H20 host. Review the site policy for process cleanup and direct compute access.

The [live H20 pilot](../../validation/h20-pilot/README.md) supplies the administrator checklist, test workload, and acceptance steps.
