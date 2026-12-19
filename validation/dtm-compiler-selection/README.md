# Native compiler selection validation

On the physical Ubuntu 24.04 x86-64 GPU workstation, two CPU profiles used the same 44-core host identity and shared the 35-slot capacity ceiling. The Open64 profile used two granted slots, and the GCC profile used one. The GPU application reserved a physical Ada GPU and a slot from the Open64 profile.

The Native Open64 installation was staged privately from the previously qualified Linux/amd64 image `sha256:7ee7560260115b806bf52b66a07851a700317a4e726db0a49412ed3ce025db46`, source revision `2fc99993a93a0b70ce2a390986549408f1246ec7`. The worker verified the installed tree, compiler driver, host toolchain and native target. GCC 13.3.0 retained its existing fingerprint.

| Qualification | Result |
| --- | --- |
| Open64 stock regression list | 83 passes, 4 failures, 87 collected |
| GCC LNO controls | 2 passes |
| NVCC Ada GEMM | 1 pass, all 16,384 FP32 outputs matched |
| Physical overlap | Six Open64 regression case intervals intersected the GPU reservation/execution interval, totaling 0.680 seconds |
| Mismatched compiler fingerprint and GCC-only pool | Rejected before Java assignment |

Open64 passed all 81 SYNC cases and the two frontend cases. The WOPT case `bug707.c` reported a compiler assertion in Global Optimization / Verify Live-Range. The three LNO cases (`bug15841.c`, `bug16160.c`, `bug15855_case1.c`) requested O3 and failed because the installed distribution lacks `lno.so`. The WOPT assertion was reproduced independently from the retained source with the same installed Open64 compiler at O2. The comparison inputs and options were retained. The source and compilation logs remain in the local dashboard evidence.

Run the focused tests with `PYTHONPATH=. python3 -B validation/dtm-compiler-selection/test_profiles.py`. The opt-in [live fixture](live.py) accepts two measured compiler probe records, the installed Open64 root, a trusted SSH worker, CUDA toolkit and a private staging directory. It can reuse the seven stock regression packets from the mixed CPU/GPU qualification or capture them directly from the pinned Git revision.

## Native confirmation after the compiler fixes

After [Open64 PR 312](https://github.com/open64-compiler/open64/pull/312) corrected the LNO build goal and WOPT's SSA legality check, the physical workstation ran the same 87 Open64 regression cases through the native Linux dTM provider at OpenCTI revision `4252b990e1b2a1497624659a44e46f8c30f31f52`. All 87 passed, as did the two GCC LNO controls. The original regression inputs, compiler options and comparison masters were retained. The original LNO and WOPT failures now pass at their original optimization levels. See the [qualification](../dtm-python-worker/physical-mixed-qualification.md) and [individual results](../dtm-python-worker/physical-mixed-result.json) for compiler provenance, physical inventory and placement evidence.
