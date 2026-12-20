# Validate the Python dTM worker

Run from the repository root. The [worker guide](../../doc/guide/dtm-native-provider.md) describes the entry point. The [recovery plan](../../doc/audits/dtm-recovery-plan.md) compares Classic dTM, the earlier dashboard and the current managed Docker workflow.

## Classic and managed host transfers

The [shared-host results](shared-result.json) cover both directions of transfer on one local Docker engine. Build the updated scheduler and use the GCC/Make worker from the P2 fixture. Follow the [operator setup](../../doc/guide/dtm-native-provider.md#transfer-a-shared-host-between-running-schedulers) for deployments. Tests create their own site and claims directory.

    python3 -B validation/dtm-python-worker/claims.py
    python3 -B validation/dtm-python-worker/p2.py "$SCHEDULER_IMAGE" "$GCC_MAKE_IMAGE" --shared
    python3 -B validation/dtm-python-worker/pause.py "$SCHEDULER_IMAGE" "$GCC_MAKE_IMAGE" --shared
    python3 -B validation/dtm-python-worker/pause.py "$SCHEDULER_IMAGE" "$GCC_MAKE_IMAGE" --shared --mailbox

The P2 check verifies that the same claim survives two full controller restarts while preserving the retained reservation and queued work. The Classic fixture compiles Java in an isolated container. Only the temporary authority directory is mounted writable. Classic holds a performance reservation, then releases it while a managed unit waits. A second Classic request must stay queued across a paused managed assignment, a drain and JVM replacement. The managed grant must wait for two actual Classic Python workers to return before reclaiming their host. The Classic transport uses two local aliases. The managed test uses two independent worker containers. Supply the browser and package variables below to check the ownership display and installed controller.

## Live CPU pause checks

Build a protocol 6 scheduler from this checkout. Use local Docker images and the GCC/Make worker from the P2 fixture. The [pause record](pause-result.json) covers a private pipe and a streaming mailbox.

    python3 -B validation/dtm-python-worker/pause.py "$SCHEDULER_IMAGE" "$GCC_MAKE_IMAGE"
    python3 -B validation/dtm-python-worker/pause.py "$SCHEDULER_IMAGE" "$GCC_MAKE_IMAGE" --mailbox
    python3 -B validation/dtm-python-worker/pause_policy.py

Set `DTM_TEST_BROWSER` to a Chromium executable with the web dependencies installed to include the browser check. Set `DTM_TEST_RUNTIME` to an extracted native package to check installed commands. Pass `--report` with a fresh file path for JSON evidence. The fixture checks two distinct worker containers sharing one grant, verified case timestamps, scheduler handover, original worker identity, stale requests, authorization, exclusive holds and cancellation. The second unit must run entirely between cases of the first. For the operator procedure see [pause a CPU unit](../../doc/guide/dtm-native-provider.md#pause-a-cpu-unit-between-cases).

## Host ownership and worker loss

The [local recovery record](recovery-result.json) covers the shared host file, bounded CPU retries and the seven packaged campaigns. Use local Docker images and a fresh spool. The retry fixture checks the container name and generation label before stopping the disposable worker during its executable phase. It checks the new assignment, unchanged sibling, aggregate CLI exit status, access control, duplicate submission and restart. It also checks that three losses stop recovery and that cancellation through the original run key reaches a replacement worker. The deliberate comparison failure is separate from the packaged cases.

    python3 -B validation/dtm-python-worker/campaign.py
    DTM_TEST_RETRY=1 DTM_TEST_RESUMABLE=1 python3 -B validation/dtm-python-worker/managed.py "$SCHEDULER_IMAGE" "$QUALIFIED_GCC_IMAGE"

Repeat without `DTM_TEST_RESUMABLE` to exercise the ordinary pipe transport. The retry interruption is local only. Use the package variables under [managed pool acceptance](#managed-pool-acceptance) for the 87-case run. The isolated Classic `admin.py` fixture checks startup conflicts, duplicate aliases and signed additions. The `p2.py` fixture checks the admin-only mapping and the browser's default manual policy.

## Direct Linux and architecture checks

Use the [direct Linux procedure](../../doc/guide/dtm-native-provider.md#run-directly-on-linux) for unprivileged workers. Run `python3 -B validation/dtm-python-worker/direct.py` locally, or add `--targets targets.json` for two trusted Linux hosts. This executes real C units, verifies overlap and transferred evidence, cancels running work, repeats a failing comparison and checks restart. The fixture also submits approved plans for the two unsupported architectures and verifies rejection before dispatch. A standalone Linux controller needs a JDK. Docker is optional on Linux. The Java admission fixture exercises synthetic x86-64, ARM64 and RISC-V workers, including compatible placement, queueing while only incompatible workers are idle, and fallback.

See the [physical and mixed-architecture qualification](physical-mixed-qualification.md) and [individual regression results](physical-mixed-result.json) for the two-computer acceptance and the native Open64 rerun following PR 119.

## Continuity checks

The [local verification record](continuity-result.json) covers both transports, the crash tests, lock clients and seven packaged regression plans.

See the [current feature comparison](../../doc/audits/dtm-recovery-plan.md#p2-acceptance-and-remaining-gaps) and [operator guide](../../doc/guide/dtm-native-provider.md#use-the-classic-lock-commands-with-a-managed-pool). Use an unprivileged disposable Linux environment with a native JDK, Python 3, GNU Make, GCC and the direct worker prerequisites. The tests use private spools and synthetic inputs.

    python3 -B validation/dtm-python-worker/direct.py --wrappers --offline-seconds 45
    python3 -B validation/dtm-python-worker/continuity.py

The direct test runs a setup hook, Makefile application, external invoker and collection hook. A negative control returns a different list and must fail both cases during setup. The continuity test kills only its own newly created session after one case has passed and the second is running. It waits for detached completion, starts a controller with the original spool and verifies that another restart imports nothing further.

For a Linux ARM64 Docker worker on a local engine, run the following checks. The first also accepts `--platform linux/amd64` when using matching images. The second needs OpenSSH and the optional AsyncSSH package. Its temporary key-only listener accepts worker commands on loopback and forwards them to a disposable, network-disabled container. It discards the first response and refuses subsequent exchanges until the worker has finished.

    python3 -B validation/dtm-python-worker/continuity.py --docker "$SCHEDULER_IMAGE" "$GCC_MAKE_IMAGE"
    python3 -B validation/dtm-python-worker/direct_ssh.py "$GCC_MAKE_IMAGE"

Run the P2 fixture below to verify that the Classic getlock and releaselock clients can opt into managed reservations. It checks that a different credential cannot release the lock.

### Physical SSH recovery

The [physical SSH qualification](physical-ssh-qualification.md) and [result record](physical-ssh-result.json) cover two independent physical computers, genuine native and Docker SSH transports, interrupted collection and recovery after the controller exits abruptly.

Use the verified two-engine targets file from `site.py`, a measured native Linux probe from the SSH worker, and the absolute path to the installed current-version `dtm_process.py` on that worker. The acceptance uses a private output directory and a private command proxy. It discards one staging acknowledgement from the fixture's worker and denies subsequent exchanges until that worker finishes. The integrated check also executes a local unit during the remote outage.

```sh
python3 -B validation/dtm-python-worker/physical_ssh.py \
  --directory "$RECOVERY_DIR" --targets "$TARGETS" \
  --scheduler "$SCHEDULER_IMAGE" --worker "$QUALIFIED_GCC_IMAGE" \
  --linux-probe "$LINUX_PROBE" --linux-script "$LINUX_SCRIPT"
```

For controller-loss recovery through native SSH, supply a separate one-worker targets JSON to `continuity.py --ssh-target`, using the real probe's platform, toolchain fingerprint and host ID. The controller needs a JDK. This fixture stops its private controller session while the second case is running and asserts that the original worker survives, both results are collected, and no additional attempt is imported on another restart.

```json
{
  "platform": "linux/amd64",
  "linux_toolchain": "<measured fingerprint>",
  "linux_hosts": {
    "a": {"host_id": "<measured host ID>", "ssh": "trusted-worker", "script": "/opt/opencti/cti/dtm_process.py"}
  }
}
```

```sh
python3 -B validation/dtm-python-worker/continuity.py \
  --ssh-target "$NATIVE_TARGET" --report "$CONTINUITY_REPORT"
```

## Managed reservation checks

See the [task lock and queue recovery results](task-locks-result.json) for the local protocol 5 verification. The [earlier reservation and discovery record](reservations-result.json) covers protocol 4. Build the controller and Java scheduler from the same checkout for protocol version 6. Run the [offline tests](reservations.py) and [Java admission fixture](admission.py), followed by the P2 commands below.

    python3 -B validation/dtm-python-worker/reservations.py
    python3 -B validation/dtm-python-worker/policy.py
    python3 -B validation/dtm-python-worker/continuity.py --docker "$SCHEDULER_IMAGE" "$GCC_MAKE_IMAGE" --queued-sibling

The mixed restart fixture interrupts one two-case unit while a second unit waits for the same slot. It verifies the original worker's evidence, restores the waiting unit once, checks both transfers and verifies four distinct cases after a second restart. The queue option is local to the Docker fixture. No SSH connection is involved.

The [inactive CPU and combined recovery record](inactive-result.json) covers the next local checks. Add `--lose-worker` to the Docker command to stop the matching disposable worker after its controller is gone, during the first case before any verdict. The restored sibling keeps its original identity, the lost unit gets a new worker, and a second restart must preserve both transfers. Add `--after-verdict` to interrupt the second case after the first verdict has been recorded. The partial journal must survive without any automatic retry, queue restoration or import. Use the local Docker fixture only.

    python3 -B validation/dtm-python-worker/continuity.py --docker "$SCHEDULER_IMAGE" "$GCC_MAKE_IMAGE" --queued-sibling --lose-worker

The P2 fixture also keeps a CPU reservation across verified return, scheduler handover and controller restart. It checks that the container is gone, the source inactive count is one, the aliased target stays blocked and the original client can release the lease. The browser submits an owned CPU job and checks the default release policy, opt-in retention, inactive status and release.

The Java fixture uses simulated host inventories to check cross-host holds, including a busy destination, a stale task ticket and an incompatible architecture. Offline tests check circular waits across profiles and GPU upgrades using synthetic claims. The physical recovery record above covers PR #122. The protocol 5 changes still need site validation.

The offline tests cover alternative hosts, reduced priority ceilings, cancellation, uncertain assignments and busy aliases. They submit notices only to a temporary capture script and verify retry after a failed submission. The Java test checks that a matching ticket and task cannot claim a shared machine until the other slot drains. P2 exercises the Classic Python clients, an authenticated running task upgrade, automatic release, stale and foreign identities, priority ordering, FIFO ties and restart. The optional browser check sets the reservation priority and selects automatic queue restoration. P2 also verifies default manual retry and opt-in restoration under a retained hold.

The single-host direct wrapper fixture also tests reviewed discovery with a synthetic, trusted collector. It rejects absent or incorrect approval, checks that the collector receives no inherited test secret and verifies the returned cases on the worker. Passing real SSH targets keeps the literal case list.

### Site checks for protocol 6

For a streaming CPU unit, use a disposable pool with one slot, `offline_seconds` set to zero and at least two cases. Request a pause during the first case. Check that the slot becomes available after its return and run another short unit there. Request resume while the other unit is active. Check the first unit keeps its original worker and only continues after readmission. Keep this separate from the offline SSH recovery check below.

Use an isolated test pool with a rebuilt scheduler, two authorized hosts of the same architecture and a long-running test unit. Select its assignment and the other performance host. Verify the reservation waits for existing work to finish, blocks new target assignments and releases when the source task ends. Repeat with the source profile as the target to verify exclusivity on the original host.

On a GPU test host verify that the requesting task retains its board UUID and waits for another board's claim to drain. For SSH recovery, enable detached collection and submit two units with one slot and `--resume-unstarted`. After a controlled restart check both original identities, one attempt per case and no new records on a second restart. Use only disposable test spools for interruption tests.

## P2 acceptance

See the [local P2 results](p2-result.json) for the scheduler and worker image IDs, browser checks, cancellation, replay and regression totals. Build the scheduler from this checkout using the managed pool procedure below. Use a local Linux ARM64 or AMD64 worker image with Python 3, GCC, GNU Make, Bash, tar, cmp, diff and timeout. Supply full immutable Docker image IDs. The [P2 fixture](p2.py) creates its own inventory, credentials, worker containers and store. The two profiles intentionally share one physical engine. No SSH target is needed. The platform defaults to ARM64; use the corresponding option on AMD64.

    python3 -B validation/dtm-python-worker/p2.py "$SCHEDULER_IMAGE" "$GCC_MAKE_IMAGE"
    python3 -B validation/dtm-python-worker/p2.py "$AMD64_SCHEDULER_IMAGE" "$AMD64_GCC_MAKE_IMAGE" --platform linux/amd64

Set DTM_TEST_BROWSER to a local Chromium executable with the locked web dependencies installed for browser coverage. The test uses a temporary profile and checks reservation, release, scheduler replacement, policy edits, mobile layout and sign-out.

The offline policy tests in [policy.py](policy.py) also exercise a prior GPU claim and a new GPU request sharing a benchmark host with a CPU profile. They use mock hardware.

The fixture queues two regression units with one available slot. It holds both profiles for an exclusive request, restores the running and pending work in another JVM, and checks timeout, ownership, withdrawal, expiry and release. Expected totals are one pass and one deliberate output mismatch. A second plan runs a GNU Make application and two script comparisons. The fixture discards the staging response and prevents further exchanges until it observes both case returns and the completion marker in the detached worker. Repeating collection must leave the journal unchanged. The final checks cancel two active workers after handover and restart the controller with an active lease. Run the separate seven-plan package check below for the regression baseline.

## P1 checks and physical handoff

Use the [two-machine procedure](../../doc/guide/dtm-native-provider.md#validate-two-physical-machines) to preflight your provisioned hosts. Run `site.py` without `--execute` first. It requires distinct pinned engines. The optional acceptance run uses its own temporary results store and does not inject faults. Confirm the engines reside on separate machines. See the [local P1 record](p1-result.json) for the scope of local verification.

Run these commands from the checkout with the two full image IDs. Browser checks require `npm ci` in `web` and a Chromium executable. The six-unit check needs at least eight available cores. It keeps the Classic XML count at one, exercises the detected core budget, verifies extra containers start on demand and reduces grants during execution. The SSH fixture uses OpenSSH and a temporary key-only loopback server with `asyncssh==2.24.2` installed in an isolated test environment. Its only permitted remote command is Docker's stdio bridge. Fault injection interrupts one evidence reply and stops one inspected, fixture-owned container. Run it only on your local test engine.

```sh
python3 -B validation/dtm-python-worker/policy.py
python3 -B validation/dtm-python-worker/transport.py "$QUALIFIED_GCC_IMAGE"
DTM_TEST_SCALE=1 DTM_TEST_BROWSER="$CHROME" python3 -B validation/dtm-python-worker/managed.py \
  "$SCHEDULER_IMAGE" "$QUALIFIED_GCC_IMAGE"
DTM_TEST_FAULTS=1 DTM_TEST_BROWSER="$CHROME" python3 -B validation/dtm-python-worker/loopback.py \
  "$SCHEDULER_IMAGE" "$QUALIFIED_GCC_IMAGE"
```

## Local contract checks

```sh
python3 -B validation/dtm-python-worker/classic.py -v
python3 -B validation/dtm-python-worker/dispatch.py -v
PYTHONPATH=. python3 -B validation/dtm-provider/test_receipts.py
python3 -B validation/python-operator-tools/check.py DtmClassicTests.test_ut_worker_protocol_matches_perl
```

The first two tests use temporary stores and site copies. They exercise 12 site-driver contracts and five dispatch cases, including a group with 11 units, a missing result, a changed assignment, failed scratch transfer, duplicate delivery, literal arguments, cancellation and private replay. The last command runs the historical comparison oracle in isolation. It requires the source checkout and Perl only on the validation host.

## Java assignment

Build the [scheduler image](../../doc/guide/dtm-native-provider.md) first. The following test builds the production Java classes again from the mounted source with a small loopback client. It uses the production request handler, scheduler and unit launcher. Two host aliases use local process transport inside a single container. The failed comparison is intentional. Both units must finish, both slots must be released, and no retry is allowed.

```sh
docker run --rm --pull=never --network none --read-only --cap-drop=ALL \
  --tmpfs /tmp:exec,nosuid,nodev,size=192m -v "$PWD:/src:ro" \
  --entrypoint /usr/bin/python3 opencti:dtm-scheduler \
  -B /src/validation/dtm-python-worker/java.py
```

## Pinned regression and replay

Use a [freshly extracted native package](../perl-free/README.md) and the immutable image ID of an approved local Linux ARM64 GCC worker. This test copies the LNO packet, changes one baseline in the copy and stages a new group. It removes access to the submitter's store, checks the Java markers, verifies both results, then replays the comparison failure privately with the original packet and baseline. A separate copied run cancels during execution after the first pass. Repeating each dispatch must leave the journal, receipt and result unchanged.

```sh
python3 -B validation/dtm-python-worker/native.py \
  --package "$NATIVE_PACKAGE" --worker "$QUALIFIED_GCC_IMAGE"
```

Rerun the [dashboard acceptance test](../dtm-provider/README.md) separately to check all 87 cases on the existing local provider. The [compact results](result.json) distinguish the single-container Java assignment, pinned native execution, dashboard submissions and Perl-free installation. They cover local CPU execution only.

## Managed pool acceptance

The [earlier managed record](managed-result.json) used two machine aliases and is retained for comparison. Use the [independent container record](container-result.json) for the current distribution, transfer, cancellation and replay results.

Build the current scheduler with `tools/dtm-provider.Dockerfile`. Use the full local Docker image IDs. For the optional browser test install the locked dependencies under web and set `DTM_TEST_BROWSER` to a Chromium executable. Set `DTM_TEST_RUNTIME` to an extracted package directory to run its Python code. Set `DTM_TEST_PACKAGE` to the extracted opencti directory to include the seven packaged campaigns.

```sh
docker run --rm --pull=never --network none --read-only --cap-drop=ALL \
  --tmpfs /tmp:exec,nosuid,nodev,size=192m -v "$PWD:/src:ro" \
  --entrypoint /usr/bin/python3 "$SCHEDULER_IMAGE" \
  -B /src/validation/dtm-python-worker/admin.py
python3 -B validation/dtm-python-worker/managed.py "$SCHEDULER_IMAGE" "$QUALIFIED_GCC_IMAGE"
```

Repeat the isolated Docker command with `admission.py` in place of `admin.py` to test stale health, simultaneous owners, shared slots, fallback, expiry and a missing worker return. The Classic fixture checks signed mutations, partial failure, incompatible explicit hosts, duplicates, global removal and detach. The [managed fixture](managed.py) uses a temporary dashboard, an isolated Java scheduler container and two independent single-use Docker worker containers. It records the prepared IDs before submitting one group through TM.py. It checks the assigned IDs, distinct Docker process IDs, read-only roots, disabled networking, absence of shared mounts and overlapping worker timestamps. Each unit compiles and runs a real C program. One baseline is deliberately wrong.

The fixture drains both machines, cancels queued work, changes membership while a group waits and cancels the next active executable during its run phase. It checks that worker containers have exited, moves the original job directory offline and reproduces the failure from the collected store in a fresh private session. It also checks duplicate import, corrupt receipts and archives, grant expiry, authorization and restart persistence. Only disposable files and sessions are used.

To repeat the [recorded package check](container-result.json), set both `DTM_TEST_RUNTIME` and `DTM_TEST_PACKAGE` to the same freshly extracted opencti directory. Set `DTM_TEST_BROWSER` as above and `DTM_TEST_REPORT` to a new JSON path outside the checkout. The seven unmodified plans must produce 87 distinct SuccessExec results across both machines. The separate intentional failure and cancellation fixtures are excluded from that total.
