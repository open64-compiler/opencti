# Managed dTM CPU and GPU acceptance

This qualification covers the native Linux workstation GPU reservation provider, shared CPU admission, manual and Test Manager submission, and the machine pool administration page. The [configuration guide](../../doc/guide/dtm-native-provider.md#configure-mixed-cpu-and-gpu-scheduling) describes operator-approved plans and the private pool configuration.

## Live validation record

The physical validation was completed on 2026-12-18. CPU distribution was qualified during development of `ed4d477`, hardware administration during `a45f18d`, and the final GPU worker, recovery, deadline, cancellation, and GEMM results on the runtime committed as `dfb6136`.

The controller and result store ran on a laptop. The SSH workstation ran Ubuntu 24.04, Linux x86-64, with 44 physical cores, 88 logical CPUs, and four NVIDIA RTX 5000 Ada GPUs. Each GPU reported compute capability 8.9, 32,760 MiB of VRAM, driver 580.196.07, and CUDA toolkit 13.0.48. The 80% physical-core policy allowed up to 35 CPU slots. The mixed-workload pilot granted two slots.

| Scenario | Observed result |
| --- | --- |
| Native CPU distribution across two physical Docker engines | Two distinct engines and overlapping units for 10.118 seconds. One expected pass and one deliberately mismatched comparison. Cancellation, collection, and replay passed. |
| Direct Linux CPU scheduling | Two concurrent units overlapped for 1.707 seconds. One pass and one intentional difference. Architecture mismatch and unapproved request fields were rejected. |
| Mixed CPU and CUDA scheduling | One CPU unit and one GPU application passed with approximately 13.56 seconds of overlapping physical execution. The shared two-slot grant was observed. |
| Distinct GPU allocation | Two CUDA applications passed on different physical GPU UUIDs. The second waited while both CPU slots were occupied. Both GPU claims were subsequently released. |
| Incompatible hardware requirement | An application requiring `sm_999` remained queued without a GPU claim and was cancelled. |
| Controller restart | A journaled GPU allocation was recovered using its original reservation identity and produced a verified pass. |
| Deadline | A two-second deadline terminated a deliberately slow GPU application with `RemoteDeadline`. The job was incomplete and the claim and slot were released. |
| Running cancellation | Cancellation of a started GPU application produced `RemoteCancelled`, with its claim and slot released. |
| Existing Ada GEMM | Test Manager submitted the operator's pinned Ada CUDA application. NVCC compiled `sm_89` cubins. All 16,384 FP32 results matched the CPU reference. The dashboard recorded 1 test, 1 pass, 0 failures. |
| Machine pool admin UI | Headless Chromium confirmed four GPU devices, hardware requirements in the plan selector, live reservation visibility during a browser submission, release of claims, and desktop/mobile layouts. The final GEMM results link rendered with no page errors. |
| Workstation cleanup | A final NVIDIA compute-process query returned no active compute processes. All four GPUs reported zero utilization. |

The initial mixed-workload test used the first workstation worker version. The final recovery, deadline, cancellation, and GEMM sequence was repeated after strengthening the lifetime of the GPU lock to cover child-process cleanup. The validation retained result manifests, input and worker digests, GPU binding and comparison evidence in the local OpenCTI store. The GEMM run used previously generated Ada CUDA source.

The workstation provider reserves one GPU per application using a per-account UUID lock. Independent processes and other accounts may access the same physical GPU. H20 Slurm allocations retain their existing provider.

## Reproduce on provisioned hardware

Use a private results directory, a trusted direct Linux worker probe and installed worker entry point, a private SSH staging directory, and an installed CUDA compiler. A native Java scheduler or the provisioned scheduler adapter is required on the controller.

```sh
python3 -B validation/dtm-gpu/live.py \\
  --directory "$RESULTS" --probe "$PROBE" --host "$SSH_HOST" \\
  --script "$WORKER_SCRIPT" --nvcc "$NVCC" --staging "$STAGING" \\
  --target sm_89
python3 -B validation/dtm-gpu/recovery.py \\
  --directory "$RESULTS" --ada-source "$ADA_SRC"
```

The first command produces `acceptance.json` in the private results directory. The second produces `recovery.json` and exercises controller restart, deadline, cancellation, and the optional approved Ada application. Supply a fresh directory for each initial run or a distinct `--suffix` for a repeated recovery qualification. Add `--serve` to keep the last dashboard available. The raw receipts contain site-specific identities and configuration details and are retained in the local qualification store.

## Local contract checks

```sh
PYTHONPATH=. python3 -B validation/dtm-gpu/test_scheduler.py
python3 -B validation/dtm-python-worker/hardware.py
python3 -B validation/dtm-python-worker/policy.py
PYTHONPATH=. python3 -B validation/dtm-provider/test_receipts.py
python3 -B -m unittest discover -s validation/phase5 -p 'test_*.py'
python3 -B doc/tools/build_docs.py --check
```

These cover pinned input identity, hardware matching, recovery of reserved UUIDs, CPU capacity policy, administration inventory, receipt handling, and existing H20 transport and workstation packet compatibility. Local checks passed, as did the TypeScript administration UI build.

## OpenPy → NVCC → Nsight Systems qualification

The compiler-selection follow-up extends the managed GPU provider with an approved local frontend pipeline. On 2026-12-18 the actual administrator page registered the Ada GEMM Python application with OpenPy source revision `b518f2000be8d7437222712ad9b66439c544c55c`, image `sha256:db3d146d57364f7c2aa70c4676c4eff24967f2022c9b230c6916009eb4985faa`, and Nsight Systems profiling.

- The selected frontend image executed OpenPy and AI optimization on the laptop, then Whirl2C emitted fresh CUDA. The controller retained the source, compiler logs, before/after WHIRL and trace, and the generated CUDA. The remote input packet contained the identical generated source.
- On the workstation, the scheduler reserved an RTX 5000 Ada device and its shared CPU slot. NVCC 13.0.48 compiled the sm_89 executable. Both the correctness execution and Nsight Systems profiled execution matched all 16,384 FP32 reference outputs.
- Nsight Systems 2025.3.2.367 returned a 112,404-byte native report and a CUDA kernel summary containing `ai_matmul_tile_f32`. The single recorded kernel invocation in the report took 25,568 ns.
- The 71-case Open64 SYNC campaign passed concurrently. Seven CPU case intervals overlapped the GPU allocation/execution interval, with approximately 0.749 seconds of measured overlap.
- After controller restart, the administrator-registered pipeline and its original completed result were recovered. A repeat using the final registration format also passed. A separate local frontend cancellation produced a cancelled result before any GPU allocation. The final Docker container query and NVIDIA compute-process query showed no remaining workloads.
- Chromium verified source selection, frontend image selection, optional profiling, pipeline registration, submission, CPU compiler selection, GPU release and the retained GEMM results link.

See the [cross-compilation configuration](../../doc/guide/dtm-native-provider.md#configure-a-local-openpy-to-workstation-cuda-pipeline). The opt-in [pipeline acceptance fixture](pipeline.py) uses the provisioned mixed-compiler pool, retained regression archive, Ada application source, immutable frontend image and configured Nsight Systems path. It can wait for the administrator page to register and submit the real job using `--browser`. Use `PYTHONPATH=. python3 -B validation/dtm-gpu/test_frontend.py` for pinned recipe, retained generated packet, missing image and cancellation checks without Docker or a physical GPU.
