# Physical Linux and mixed-architecture qualification

The production controller and scheduler were qualified at OpenCTI master `4252b990e1b2a1497624659a44e46f8c30f31f52`, following [PR 118](https://github.com/open64-compiler/opencti/pull/118) and [PR 119](https://github.com/open64-compiler/opencti/pull/119). See the [machine-readable qualification](physical-mixed-result.json) for identities, artifact digests, and individual regression verdicts.

## Two physical computers

| Linux worker | Native architecture | Physical cores / logical CPUs | GPU devices |
| --- | --- | ---: | ---: |
| Laptop (OrbStack Linux VM) | x86_64 / linux/amd64 | 6 / 12 | 0 |
| GPU workstation (native Ubuntu Linux) | x86_64 / linux/amd64 | 44 / 88 | 4 RTX 5000 Ada, sm_89 |

The two computers use separate verified Docker engines. Their real C regression units executed concurrently, returned verified artifacts, and released reservations. One comparison failure was deliberately introduced by the fixture and was replayed independently after its original workers were removed. Cancellation stopped the active unit and prevented the queued unit from starting. The tests also verified policy restrictions, fallback, duplicate collection, corrupt receipt and archive rejection, grant expiry, and recovery across controller restart.

The first physical run encountered an acceptance-fixture timing problem at the short grant renewal deadline. Remote health probing consumed the two-second window before the renewal request arrived. The fixture uses a 15-second deadline for a two-machine deployment and continues to assert grant expiry and worker cleanup. It passed the complete rerun with 10.149 seconds of measured overlap. A further run of `site.py --execute` from the submission branch passed with 8.129 seconds of overlap. The two units exchanged host assignments across those successful runs.

## Mixed architecture scheduling

Both available physical computers are x86-64. Live ARM64 and RISC-V execution remains a qualification for a native worker of each architecture. The Java admission fixture exercises the production scheduler with a synthetic heterogeneous inventory. The native Linux controller also tests unsupported targets against its actual measured inventory.

| Tested scenario | Result |
| --- | --- |
| x86-64, ARM64, and RISC-V assignments in the synthetic inventory | Each target selects a matching worker |
| x86-64 worker occupied; idle ARM64 and RISC-V workers available | x86-64 request remains queued |
| Matching x86-64 worker becomes free | Queued request dispatches via its compatible fallback |
| Approved ARM64 plan in the real native x86-64 pool | HTTP 409 before dispatch |
| Approved RISC-V plan in the real native x86-64 pool | HTTP 409 before dispatch |
| ELF architecture, target-option and compiler-profile checks | Pass |

The production Java scheduler tests, native direct-worker acceptance, and 11 Python policy checks passed. Three hardware inventory checks passed as well. The actual hardware evidence describes the two AMD64 computers, while the three-architecture assignment and queue tests use synthetic worker identities.

## Native Open64 regression confirmation

The physical workstation ran the original 87 Open64 cases with the corrected compiler introduced by [Open64 PR 312](https://github.com/open64-compiler/open64/pull/312). The installation was staged privately from Open64 revision `2fc99993a93a0b70ce2a390986549408f1246ec7` with fix commit `2dbc149109f1fe7606e508159a12a9f8e1d7ddea`. The rebuilt WOPT and LNO module digests matched the earlier Linux/amd64 Docker qualification. The native worker verified each compiler tree, toolchain fingerprint and actual ELF architecture. Both native compiler profiles shared the physical workstation's CPU capacity.

| Regression group | Original passed | Corrected native passed | Failed |
| --- | ---: | ---: | ---: |
| SYNC | 81 | 81 | 0 |
| Frontend | 2 | 2 | 0 |
| LNO | 0 | 3 | 0 |
| WOPT | 0 | 1 | 0 |
| **Open64 total** | **83** | **87** | **0** |
| GCC LNO controls | 2 | 2 | 0 |

All original case identifiers, test sources, compiler options and comparison masters were retained. The three LNO cases (`bug15841.c`, `bug16160.c`, `bug15855_case1.c`) and WOPT `bug707.c` succeeded at their original optimization levels. All 87 Open64 and two GCC attempts were collected from the native worker and reconciled with the dashboard. The Open64 execution profile received all Open64 units, and the GCC profile received both GCC controls. No new regressions occurred. This completes the native workstation confirmation that was pending following the compiler PR's laptop Docker qualification.

The updated direct Linux acceptance passed on the laptop's x86-64 Linux VM using the installed native release, with 2.174 seconds of overlapping execution, wrong-target rejection, cancellation, independent failure re-execution, and restart. PR 119's updated P2 fixture passed locally on AMD64 with scheduler handover, performance reservation ownership and expiry, detached application and script collection, verified reconnection, cancellation, and job recovery after restart.

## Reproduce the qualification

Run these from the OpenCTI checkout with the approved immutable worker and scheduler images. The physical fixture uses a private results store and a targets file containing the verified engine IDs and trusted SSH worker aliases as described in the [physical machine guide](../../doc/guide/dtm-native-provider.md#validate-two-physical-machines).

```sh
python3 -B validation/dtm-python-worker/site.py \
  --targets "$TARGETS" --scheduler "$SCHEDULER_IMAGE" \
  --worker "$GCC_WORKER_IMAGE" --execute --report "$REPORT"
docker run --rm --pull=never --network none --read-only --cap-drop=ALL \
  --tmpfs /tmp:exec,nosuid,nodev,size=192m -v "$PWD:/src:ro" \
  --entrypoint /usr/bin/python3 "$SCHEDULER_IMAGE" \
  -B /src/validation/dtm-python-worker/admission.py
python3 -B validation/dtm-python-worker/p2.py \
  "$SCHEDULER_IMAGE" "$GCC_MAKE_IMAGE" --platform linux/amd64
```

For a trusted native Linux host, generate the direct worker probes for GCC and the installed Open64 compiler, then register the measured fingerprints and approved plans according to the [native compiler selection guide](../../doc/guide/dtm-native-provider.md#select-an-installed-native-compiler). The seven original regression packets are available through the pinned stock regression suite builders described in [native compiler selection validation](../dtm-compiler-selection/README.md). Use each packet's original test configuration and change the compiler registration and CC path to the qualified installation before pinning it with `TM.py plan --linux-toolchain`. Submit the pinned plans through `TM.py run --provider java-dtm`, and reconcile individual outcomes using the retained dashboard evidence.
