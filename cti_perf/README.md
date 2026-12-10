# Performance campaign migration boundary

The historical [performance schedule](perf.sched) selects both
[speed](perf.speed.opt) and [rate](perf.rate.opt) daily. Both select
**Perf/ex1** and use the stock application driver. Speed specifies one copy
and rate specifies eight. The configuration also includes a site machine
list, processor and NUMA binding commands, an Open64 compiler environment,
and the [real-hardware run hook](../Scripts/real_hardware_scripts/cti_gen_real_hardware_run_log.sh).

The run hook reserves a machine through dTM, stages separate work for each
copy, starts the bound commands, applies a time limit, captures time output,
compares each copy against the reference output, and releases the
reservation. The native [scheduler](../cti/schedule.py) schedules pinned
plans. The existing [Slurm adapter](../tools/cti_reservation/slurm.py)
requests an exclusive eight-GPU node for the H20 workflow. These interfaces
leave CPU placement, benchmark copy binding, and measurement policy with
the performance site.

## Local correctness control

I built the checked-in **ex1.cc** with Apple Clang through **c++ -O2** in
a temporary directory and ran it once against each of the checked-in
**test**, **train**, and **ref** inputs. Each output matched its master
byte-for-byte. This checks the sample computation and output oracle.
Performance parity requires the configured worker, compiler, scheduler,
and measurement policy.

## Evidence needed for a native performance route

1. Identify the campaign owner and pin the actual worker profile, compiler
   and flags, executable and dataset digests, and reference output.
2. Capture one legacy speed run and one legacy rate run. Record effective
   bindings per copy and CPU/NUMA placement, reservation and cleanup
   receipts, time limit and timing source, exit codes, and raw outputs.
3. Register an approved CPU performance launcher that reproduces the
   allocation, bindings, and comparison contract. Compare speed and rate
   separately under the site’s measurement policy and retain the original
   logs and replay prerequisites.
4. Rehearse rollback to the previous scheduler and packet before retiring
   either campaign binding.

The current pilot leaves **perf.sched** and both **.opt** files in place
pending that qualification.
