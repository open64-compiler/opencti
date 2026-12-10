# Phase 5 H20 execution and recovery

The Phase 5 backend uses the existing SSH reservation gateway and Slurm worker.
It pins a test packet and launcher in the local OpenCTI store before requesting an
allocation. The deployed profile owns scheduling and wall-time limits. The
initial target is one node with eight NVIDIA H20 GPUs and CUDA compute
capability 9.0. The job checks those capabilities inside its allocation and
retains the toolkit version, GPU UUIDs, driver version, and Slurm job identity.
The dashboard shows the last successful contact, scheduler observation,
allocation, verdict, and collection status separately.

## Run a test

Use the checkout containing Phase 5, an SSH destination with the deployed
`cti-gpu` gateway, and an approved reservation profile and staging root. Use a
fresh private local state path or an existing native OpenCTI store. The
launcher must be executable. It runs with its declared files in a fresh
workspace and with `NVCC` set to the configured path. Write an empty
`compare.results` only after validation succeeds. Write a nonempty comparison
marker for a numerical mismatch, and exit nonzero for a failure. Declare any
additional output required for collection using `--artifact`.

```sh
state=/absolute/local/path/to/opencti-state
python3 -B -m cti.remote_gpu --state-dir "$state" prepare gemm-first \
  --host opencti-h20 --profile h20-pilot --staging /absolute/remote/staging/root \
  --source /absolute/local/path/to/complete-test --entry run-cti-test.sh \
  --input Makefile.CTI --input gemm_driver.cu --input selected.cu \
  --baseline-input gemm_driver.cu
python3 -B -m cti.remote_gpu --state-dir "$state" submit gemm-first
python3 -B -m cti.remote_gpu --state-dir "$state" wait gemm-first
python3 -B -m cti.serve --state-dir "$state" --port 8765
```

Include every file your launcher uses. Repeat `--input` and `--arg` for
additional files and arguments. Files and artifacts use relative names within
the test workspace. Input and result sizes are bounded. To hand off a Phase 4
test, export the retained CUDA artifact from its attempt, include it with the
GPU test driver, and pin the exact bytes in the new packet.

Use the loopback URL printed by the dashboard server. Select **Remote OpenCTI
H20**, then the run and attempt. The attempt exposes stdout, stderr, GPU
inventory, Slurm snapshot, source packet digest, and any declared output files.
`wait` returns 0 for a verified pass, 1 for a verified failure, and 2 for an
incomplete or interrupted result.

## Recover, cancel, and replay

```sh
python3 -B -m cti.remote_gpu --state-dir "$state" status gemm-first
python3 -B -m cti.remote_gpu --state-dir "$state" poll gemm-first
python3 -B -m cti.remote_gpu --state-dir "$state" cancel gemm-first
```

`status` uses only local evidence. After a disconnect, `poll` or `wait`
reconciles the saved reservation and resumes missing transfers. An unknown
connection retains the last confirmed Slurm state. If the gateway loses its
journal entry after a submission was attempted, the controller leaves the state
unknown for operator reconciliation and keeps the original reservation ID.

The store verifies each artifact against the remote manifest and commits the
verified collection before acknowledging it on H20. A lost acknowledgement can
be retried. Remote artifacts remain until an explicit `cleanup` command, which
requires acknowledgement. Reportable test results remain available in the
local dashboard after remote cleanup.

```sh
python3 -B -m cti.remote_gpu --state-dir "$state" cleanup gemm-first
python3 -B -m cti.remote_gpu --state-dir "$state" replay gemm-first gemm-replay
python3 -B -m cti.remote_gpu --state-dir "$state" submit gemm-replay
python3 -B -m cti.remote_gpu --state-dir "$state" wait gemm-replay
```

Replay pins the original launcher and input packet under a new reservation ID.
Declare every test input and mark the files containing the comparison reference
using `--baseline-input`. The GEMM example captures its reference in the driver.
OpenCTI verifies the original baseline and every declared input by digest and
executable flag when preparing a replay and again before a new submission. Older
runs without a captured baseline declaration remain available for inspection.
Start a new original attempt with the declaration to qualify it for replay.
On the worker, the replay checks the target capabilities again and records the
runtime it actually uses. Run it against a compatible H20 profile in an approved window. The
original verdict and artifacts remain available separately.

## Qualification

Use `check_reservations.py` for the live queue, reconnect, cancellation,
timeout, and node recovery checks. Run it again with `--worker-restart-only`
to kill and replace a temporary worker using its own journal. Use
`check_gemm.py` to verify numerical correctness, a deliberate mismatch, and
archive-only replay after the failed job's remote workspace is removed and the
source directory is moved. Each command accepts `--host`, `--profile`,
`--staging`, and a fresh `--output`. The reservation check also needs
`--node`; the GEMM check needs `--gemm-source`. Run both during a window
approved for whole-node reservation.

```sh
python3 -B -m unittest discover -s validation/phase5 -p 'test_*.py'
```

The local fault controls inject a lost submission reply, a corrupt transfer,
and a lost acknowledgement. The live scope covers one scheduler profile and
one physical eight-H20 node. Physical Mac sleep and cross-account GPU access
policy require separate site qualification.

### Single-node H20 pilot result

The December 1, 2026 local pilot qualified the `h20-pilot` Slurm profile on
one eight-GPU H20 node. The recorded checks were:

| Check | Observed result |
| --- | --- |
| Reservation lifecycle | Job 30 held eight GPUs and was cancelled. Job 31 queued for resources, kept the same ID after reconnect, and completed after release. Job 32 reached its wall limit, and job 33 then completed. |
| GEMM and archive replay | Job 34 passed 16,384 FP32 comparisons. The deliberate oracle mismatch in job 35 produced `DiffPgmOut`. Job 36 reproduced it from the restored local archive after remote cleanup. |
| Worker recovery | A replacement worker recovered the running job 38 from the same journal. Cancellation released the allocation. |
| Phase 4 handoff | Job 40 compiled and ran the exact retained Phase 4 CUDA source and returned `SuccessExec`. |

The restored archive exposed the Slurm state and retained failure artifacts in
the laptop dashboard after remote cleanup. Physical Mac sleep and GPU use
outside Slurm were outside this pilot's qualification scope.
