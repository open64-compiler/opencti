# Physical Linux and SSH recovery qualification

The production controller and scheduler were qualified at OpenCTI master `cb00480a02740a130f617db97fff9879f1b986da`, following [PR 120](https://github.com/open64-compiler/opencti/pull/120), [PR 121](https://github.com/open64-compiler/opencti/pull/121) and [PR 122](https://github.com/open64-compiler/opencti/pull/122). The qualification used the previously verified laptop Linux VM and physical workstation, with distinct Docker engines and a pinned native Linux worker on the workstation. The current version of the worker scripts was installed in a private directory. The scheduler was rebuilt from this revision.

| Computer | Architecture | Physical cores / logical CPUs | GPU devices |
| --- | --- | ---: | ---: |
| Laptop, OrbStack Linux VM | x86_64 | 6 / 12 | 0 |
| Native Linux workstation | x86_64 | 44 / 88 | 4 RTX 5000 Ada |

## Physical acceptance and recovery

| Test | Result |
| --- | --- |
| Managed two-machine acceptance using independent Docker engines | Pass, 8.081 seconds of real concurrent execution; one success and one deliberate comparison mismatch; cancellation, private replay, grant expiry, receipt verification and restart passed |
| Native detached worker over real SSH | Two original script cases passed, nine reconnects after the initial acknowledgement was lost, worker finished independently, duplicate collection unchanged and worker released |
| Docker detached worker on the physical SSH engine | Two original script cases passed, six reconnects after the initial acknowledgement was lost, worker finished independently, duplicate collection unchanged and container released |
| Native SSH controller-loss recovery | Two original cases recovered from the same detached worker after loss of its controller, JVM and collector; another restart imported no additional records; worker released |
| Integrated two-machine pool during remote exchange interruption | Local unit and both remote cases passed, local completion while the remote exchange was unavailable, original remote allocation recovered, grants and containers released |

The initial physical run of the integrated test observed 23.707 seconds from the discarded staging acknowledgement until the remote completion observation. The independent laptop unit completed 15.189 seconds into that interval. These tests use genuine SSH to the workstation and a private fault proxy targeting only the disposable assignment. The proxy discards one accepted acknowledgement and denies that worker's subsequent exchanges until it has finished on the physical machine. The production collector reconnects and verifies the original evidence. The controller-loss test stops its own private controller session after the first case has passed and the second case is running. The remote native worker retains its results for recovery by a replacement controller.

The parameterized fixture rerun independently reproduced nine native SSH reconnects and six Docker SSH reconnects. The integrated rerun observed a 24.508-second remote exchange outage; the laptop completed 15.372 seconds into that interval and both remote cases passed. The physical SSH controller-loss test and the local direct Linux and Docker controller-loss tests each recovered their original two results across restart. The [machine-readable result record](physical-ssh-result.json) contains the original site results and the rerun of the parameterized fixtures, including actual reconnect counts, case outcomes, timings and evidence digests.

## Additional current-revision acceptance

- The protocol-4 Java admission fixture, 13 Python policy tests and three reservation tests passed.
- The P2 acceptance on local AMD64 Docker covered scheduler handover, performance hold/expiry, lock clients, owned running-task upgrades, priority/FIFO, detached collection, cancellation and recovery across restart.
- The latest unprivileged native Linux acceptance covered reviewed discovery, digest and environment isolation, direct application setup, script cases, the deliberate collector-list mismatch, unsupported-target rejection, cancellation and restart.
- The official local Docker continuity fixture verified that the worker survived controller, JVM and collector loss and that a second controller restart imported no duplicate result.

## Reproduce on a trusted site

Preflight a local Docker engine and the independently provisioned SSH engine as described in the [physical-machine guide](../../doc/guide/dtm-native-provider.md#validate-two-physical-machines). Deploy the same version of the native worker scripts and obtain its [measured probe](../../doc/guide/dtm-native-provider.md#run-directly-on-linux). Use an approved immutable scheduler image and worker image, the two-engine targets JSON and a new private directory. The tests use bounded worker-outage windows and private controller state.

```sh
python3 -B validation/dtm-python-worker/site.py \
  --targets "$TARGETS" --scheduler "$SCHEDULER_IMAGE" \
  --worker "$QUALIFIED_GCC_IMAGE" --execute --report "$PHYSICAL_REPORT"
python3 -B validation/dtm-python-worker/physical_ssh.py \
  --directory "$RECOVERY_DIR" --targets "$TARGETS" \
  --scheduler "$SCHEDULER_IMAGE" --worker "$QUALIFIED_GCC_IMAGE" \
  --linux-probe "$LINUX_PROBE" --linux-script "$LINUX_SCRIPT"
python3 -B validation/dtm-python-worker/continuity.py \
  --ssh-target "$NATIVE_TARGET" --report "$CONTINUITY_REPORT"
```

The native targets JSON uses a single host `a` and the worker's measured Linux platform, host ID and toolchain fingerprint. The [fixture guide](README.md#physical-ssh-recovery) has the configuration format. Local controller recovery remains available through the existing `continuity.py --docker` and native direct modes.
