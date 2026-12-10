# Cutover checks for the first five audit priorities

The local fixture uses a private temporary store and locally pinned Linux Docker images. The native controller runs with the network disabled inside its test containers. The H20 transfer fixture supplies local worker files. Live scheduler, remote SSH, and deployed Terminal verification use the designated verification computer.

## Local checks

```sh
python3 -B -m unittest discover -s validation/package_a -p 'test_*.py'
python3 -B -m unittest discover -s validation/cutover -p 'test_*.py'
python3 -B -m unittest discover -s validation/phase5 -p 'test_*.py'
python3 -B -m unittest validation.riscv_submission.test_submission validation.riscv_submission.test_worker
docker build -t opencti:cutover-local validation/cutover
python3 -B -m validation.cutover.check_local
```

The dashboard test removes one baseline object while leaving the journal intact. It checks cold startup, a subsequent journal head, diagnostic visibility, healthy secondary browsing, write protection and restoration. The Docker check submits a real compile-only C build, verifies the ELF architecture, then exercises a Make application that crosses the old phase and file limits. It recreates a case-sensitive pair, executable and link from the retained bundle. The transfer test interrupts a large object after two saved ranges and resumes it with the same digest.

## Approve a compile-only build profile

Prepare a Docker image that contains the approved RISC-V GCC cross compiler and its sysroot, then identify it by full image ID. Save a private JSON profile like this example for an ARM64 Docker worker:

```json
{
  "name": "riscv64-build",
  "platform": "linux/arm64",
  "compiler": "/usr/bin/riscv64-linux-gnu-gcc",
  "sysroot": "/usr/riscv64-linux-gnu",
  "march": "rv64gc",
  "abi": "lp64d"
}
```

Resolve a C regression packet with the same logical case IDs used by the runtime suite using `cti.native_catalog resolve` and `--compile-profile /path/to/profile.json`. Start the dashboard on that store. When the selected runtime provider has no matching runnable choice, **Use compile only** selects the approved build profile for that case. Review the selection and click **Submit compile-only run**. The controller checks the image, target compiler, sysroot and flags at resolution and dispatch, and requires declared object outputs. Results group the run separately from runtime verification through its pinned profile and compile-only scope. Full runtime profiles remain available according to their own readiness checks.

## Materialize case-distinct inputs from Git

The native resolve command accepts `--git-input-root`, `--git-revision` and repeated `--git-input` paths under `cti_groups`. Pass every regular target needed by a selected link. The command reads the reviewed blob and mode at the full Git revision, including paths that a case-insensitive checkout cannot safely materialize together. For a regression work directory, list the symlink's regular target in the recipe's source or auxiliary files. Application recipes stage the declared source tree.

Supported links are relative links to a declared, regular target in the same packet namespace. Hard links, chains, escaping or missing targets and children underneath a link are rejected. Work archives preserve eligible relative links for private Linux replay. Existing Git adoption writes retain their case-insensitive checkout safeguards.

## Approve application limits and collect large artifacts

For a qualifying application image, pass `--resource-profile /path/to/profile.json` during native resolution. For example:

```json
{
  "platform": "linux/arm64",
  "cpus": 1,
  "memory_mib": 768,
  "pids": 128,
  "timeout_seconds": 90,
  "tmpfs_mib": 96,
  "file_mib": 16,
  "capture_mib": 12,
  "phase_timeout_seconds": 45
}
```

The effective limits are part of the pinned plan. For the application profile the worker checks for GNU Make, Python, Bash and tar. Set the suite's existing time limit as required. The phase maximum must be shorter than the worker deadline. The optional capture budget is separate from the per-process file limit and defaults to 8 MiB. Session bundles have their own 16 MiB budget. Use artifact download for larger retained results.

The H20 collector keeps its small-file path and uses verified 256 KiB ranges for larger artifacts. With the updated staging worker it supports at most 16 MiB per returned object and 32 MiB total per manifest. Only an object assembled with the expected length and digest is published. A partial range stays in the private transfer cache for the same reservation and digest. Artifact preview and download verify the object using bounded reads and stream the requested range.

## Live cutover on the verification computer

Use an approved test window, a compatible H20 profile, a verified SSH alias, and a configured Docker/Terminal dashboard. Record the OpenCTI revision, provider profile, case ID, submission ID, reservation/job ID where applicable, attempt ID, and retained artifact hashes. Use a private store and stage test inputs separately from production evidence.

1. Submit an approved long-running H20 fixture. Record the held reservation, close and reopen the dashboard/controller, and inspect the same ticket. Cancel it and confirm release and collection of available logs. Submission replay with the same request ID should still name one reservation.
2. Submit an approved H20 comparison failure with a declared baseline. Wait for verified capture, clean up that reservation's scratch directory, and use **Replay** from Results. Confirm a fresh reservation with identical packet and baseline hashes, an independent attempt, and the same failure signature. [H20 replay procedure](../../doc/guide/h20-gemm-quickstart.md#replay-a-failed-h20-attempt-from-results)
3. Submit an enrolled RISC-V SSH case. Disconnect after the worker accepts it, then reopen the controller and collect under the original ID. Verify the returned source digest and final receipt. [RISC-V workflow](../../doc/guide/riscv-regression.md)
4. From a captured native failure, open its debugging session in Terminal. Verify the saved directory and environment, compare the source and master digests, and run the saved phase scripts. Open another session to check isolation. [Debugging sessions](../../doc/guide/debugging-sessions.md)

Record live verification as pending for any unavailable worker or binding. The local fixtures exercise recovery and preservation without making claims about live cluster or site-level deployment behavior.
