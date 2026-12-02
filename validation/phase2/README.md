# Phase 2 local Docker execution

The first Phase 2 slice runs the retained FT03 output-mismatch control through stock Test Manager and Open64. It uses a private store and a pinned native Linux AMD64 image with an installed Open64 toolchain and configured Test Manager. The case prints `actual` against the retained `expected` master, so a completed comparison should report `DiffPgmOut`.

## Reproduce the live check

Use a local Unix-socket Docker context and an image containing `/opt/cti/bin/TM.pl`, Perl, Bash, ksh, and `/opt/open64/bin/opencc`. The [Phase 1 worker recipe](../phase1/README.md#run-a-fixed-list-after-each-open64-build) describes the Test Manager setup. The image must include the toolchain for this control.

```sh
p201=$(mktemp -d)
image=$(docker image inspect opencti-revision-pilot:open64-amd64 --format '{{.Id}}')
python3 -B validation/phase2/check_p2_01.py --image "$image" --output "$p201/check"
python3 -B -m cti.serve --state-dir "$p201/check/control/state" --port 0
```

Substitute the tag or full image ID of your worker. Open the printed loopback URL and select **Phase 2 local Docker**. The check records the run, original baseline, attempt, authorization denials, repeated submission, and missing prerequisites in `receipt.json`. It tests Docker unavailability with a disposable endpoint and uses two temporary images to test incompatible architecture and an absent worker interpreter.

Run the HTTP and schema tests with the pinned validation dependencies from [Phase 0](../phase0/contracts/requirements.txt):

```sh
python3 -B -m unittest discover -s validation/phase2 -v
```

## Opt in to local submissions

Start `cti.serve` with `--state-dir` and `--docker-config`. The smoke check creates a suitable private configuration under `check/control/docker.json`. For a fresh private store, use the Phase 1 importer and a private configuration file outside the checkout with a full `image_id` and a randomly generated `client_token` such as `secrets.token_urlsafe(32)`. Keep the file owner-readable only. Omit `--docker-config` for read-only browsing.

The service binds to `127.0.0.1`. Supply `Content-Type: application/json` on POST requests. Use the configured bearer token from a native client. Browser POSTs use the exact loopback origin, a separate browser bearer token, and `X-CTI-Intent`. [JSON contract](contracts/local-docker-execution-v1.schema.json)

| Method and route | Payload or result |
| --- | --- |
| `POST /v1/run-plans` | `{"case":"FT03"}` returns the resolved image, input and baseline digests, resource limits, and plan ID. Planning captures and retains the source packet before any Docker work. |
| `POST /v1/run-plans/{id}/submissions` | `{"submission_key":"example-1"}` returns a job with run and attempt IDs. Repeat the same plan and key to retrieve the original job. Reusing the key for another plan returns a conflict. |
| `GET /v1/run-plans/{id}/snapshot` | Returns the retained input paths, modes, digests, image ID, and mount graph. |
| `GET /v1/jobs/{id}` | Reads the job state, observed execution outcome, collection state, verified result tag, and any error. The run and attempt IDs also resolve through the existing dashboard API. |
| `POST /v1/jobs/{id}/cancel` | Records a cancellation request. Send an empty body with the usual authorization and, for browsers, origin and intent. Poll the job to observe the confirmed outcome. |

The controller checks Docker, the image identity and architecture, and the worker prerequisites before recording a job. It runs one active regression case per store on a worker with one CPU, 512 MiB of memory, a 128-process limit, and a 30-second execution deadline. It mounts only the staged fixture and private work directory, gives the worker a read-only container filesystem, and disables container networking. An incomplete run has no pass/fail totals. Restart the controller with the same private store and local Docker engine to reconnect to its active job. The worker keeps running independently of the controller within the execution deadline.

## P2-02 immutable regression inputs

A plan retains its normalized input packet in the store journal and object backup. Submission uses that packet and the originally pinned image ID, including after a controller restart and source relocation. An unavailable image blocks submission. The dashboard exposes the snapshot manifest and its mount graph and labels the retained artifacts as inspection-only.

With the stock FT03 configuration, post `{"case":"FT03"}` as before. To use another regression in the same workflow, add both of these fields to the private Docker configuration:

- `inputs_archive` points to a local, uncompressed tar file. Include `groups/Regression/<unit>/Src/<case>`, its `Masters/<stem>.out`, normal group settings, and `run.opt`. The optional `dependencies/` and `initial-work/` trees are available under `OPENCTI_DEPENDENCIES` and `OPENCTI_INITIAL_WORK` in the worker. Include a `source.patch` to retain the dirty Git diff alongside the already-materialized source bytes.
- `approved_masters` maps each exact test path to the SHA-256 of its approved output master. A changed master requires the owner's updated approval before planning. The next plan gets a new baseline identity, and the existing attempt continues to refer to its captured master.

Post `{"test":"Regression/<unit>/<case>"}` to plan one allowlisted case. Archive paths are relative and case-sensitive. Input packets accept up to 256 regular files and directories and 2 MiB of expanded file contents. The worker unpacks each packet on its Linux filesystem and returns a result archive. The Mac never extracts the case paths. When Test Manager reports an output comparison, the controller checks that it used the captured master before publishing a comparable verdict. The compiler, stock framework, runtime, and stock comparator come from the pinned worker image.

Use the live check to exercise a moved and replaced source archive, case-distinct C and C++ cases, a dirty header and initial build state, overlapping runs from two independent restored stores, and a newly approved master:

```sh
p202=$(mktemp -d)
image=$(docker image inspect opencti-revision-pilot:open64-amd64 --format '{{.Id}}')
python3 -B validation/phase2/check_p2_02.py --image "$image" --output "$p202/check"
```

The check covers the local regression path. General application build and replay sessions have their own acceptance cases.


## P2-03 durable dispatch and cancellation

A submission is journaled as `pending` before a test worker can exist. The controller verifies Docker's engine identity and binds the job to the exact container ID and ownership labels before launch. On restart, it checks those identities and resumes polling. A bound worker that disappears produces an incomplete run with a `worker_lost` error. An unreachable engine reports a disconnected job. The controller does not resubmit either case against a different worker.

The recorded deadline and the worker's internal timeout bound its execution. A stock Test Manager phase timeout retains the `LongExec` verdict in a completed run. A worker deadline produces `timed_out` with unavailable totals. A cancellation request remains `cancel_requested` until the controller confirms that the worker stopped or never started. A completed comparison can win a race with cancellation. Test Manager uses the private Linux work directory so the worker can retain available partial stdout and stderr in its spool under `state/docker-work/`.

Reproduce the restart and cancellation controls with a native worker image:

```sh
p203=$(mktemp -d)
image=$(docker image inspect opencti-revision-pilot:open64-amd64 --format '{{.Id}}')
python3 -B validation/phase2/check_p2_03.py --image "$image" --output "$p203/check"
```

The check exercises FT12, FT14 and FT16 lifecycle controls on native local Docker. It kills and restarts the controller around creation and launch, checks original job and container IDs in the Docker event stream, and exercises authorization denials, cancellation before launch, cancellation during a child process, worker loss, and both timeouts. Each control uses its own private store. The check verifies the original container and volume inventory at the end.

## P2-04 verified artifact collection and retention

After Test Manager exits, the local worker seals the bounded result tar with SHA-256. The controller records the observed exit and enters `collecting`. Collection checks the seal, archive structure, Test Manager summary and required artifacts. An exit code of zero with missing or invalid evidence produces an incomplete run with unavailable totals. Accepted timeouts and confirmed cancellations can acknowledge the collected diagnostics while leaving the test verdict unavailable.

The controller installs the attempt, manifest, retention pins and collection acknowledgement in one journal transaction. Storage write failures leave the job pending, keep the spool and retry collection when writes resume. Once the exit is recorded, collection can resume from the same spool while Docker is unavailable. Cleanup waits for the committed acknowledgement and verified store objects, then removes only that job's spool and owned stopped container. Rejected transfers remain available for inspection in their original spool. Retention pins preserve the input packet with its dependencies, the approved master, the original phase scripts, and the verified result archive. This milestone does not garbage-collect store objects.

For rollback, stop the Docker-enabled controller before switching versions and retain its state directory and any outstanding spools. Bring its committed checkpoint, full journal tail and all referenced objects back together before restarting cleanup. Completed earlier jobs remain browseable. An older in-flight worker that returns an unsealed archive is retained as incomplete.

```sh
p204=$(mktemp -d)
image=$(docker image inspect opencti-revision-pilot:open64-amd64 --format '{{.Id}}')
python3 -B validation/phase2/check_p2_04.py --image "$image" --output "$p204/check"
```

The native check injects a storage failure after one object installs, then resumes with the engine disconnected. It verifies one Test Manager launch, one installed attempt, retained diagnostics, restored acknowledgements and pins, and cleanup only after verification. It also rejects corrupt or truncated transfers, missing evidence, invalid checkpoint tails and missing or altered objects in restored backups.

## P2-05 portable debugging sessions

From a verified local Docker attempt, preview the original source and select **Download replay bundle** or, with local Docker enabled, **Open debugging session**. The second action prepares private volumes and displays a Terminal attach command. The attempt still shows the original verdict. **Download inspected bundle** remains available for inspecting evidence. The replay bundle includes the captured environment, recipes, source, initial work, and dependency and baseline mounts. Provision the displayed immutable runtime image on native `linux/amd64` before opening a session. The runtime image is retained separately from the ZIP.

`GET /v1/attempts/{id}/session-bundle` downloads the original bundle. The existing authorized `POST /v1/attempts/{id}/session` takes an empty body and returns the private session ID, readiness, and attach command for eligible Docker evidence. Existing Terminal bindings continue to use their original response. The dashboard shows a replay bundle when its inputs can be verified and reports runtime readiness after creation. [Session response contract](contracts/portable-session-v1.schema.json)

```sh
tools/cti-session open --bundle /path/to/opencti-session.zip --no-attach --json
tools/cti-session exec SESSION -- cat probe.c
tools/cti-session phase SESSION compile
tools/cti-session phase SESSION run
tools/cti-session phase SESSION compare
tools/cti-session export SESSION --output /path/to/edited-session.zip
tools/cti-session remove SESSION
```

Run each phase independently. The compile phase includes the captured link recipe when present. The compare recipe returns its stock exit status and reads the original read-only master. Downloads use `cti-session/v1`, and edits export with `opencti.session-derivative/v1`. Replacement of a missing session container reuses its private volumes. A missing volume blocks reconnect so the session cannot silently overwrite edits.

Run the browser and standalone controls with `python3 -B validation/phase2/check_p2_05.py --image "$image" --output "$p205/check"`, where `p205=$(mktemp -d)`. Use the same Playwright and Chrome setup as the [Phase 1 acceptance runner](../phase1/README.md).

## P2-06 destructive recovery and G2 review

```sh
p206=$(mktemp -d)
image=$(docker image inspect opencti-revision-pilot:open64-amd64 --format '{{.Id}}')
python3 -B validation/phase2/acceptance.py --image "$image" --output "$p206/gate"
```

Use a native Linux AMD64 Docker engine and the pinned Open64 runtime. The runner starts with a fresh private store and creates a disposable copy of the image for the deletion and relocation control. It verifies the prior dispatch, collection and authorization checks, then captures and opens a failure in the dashboard. It restarts the dashboard to rebuild its in-memory catalog with the same SQLite database. It separately deletes the validation SQLite database and rebuilds a fresh store from the checkpoint, complete journal tail and retained objects. The result bundle is replayed from the restored store after the original container, private session volumes and original input locations are gone. The runner temporarily unloads its disposable runtime and verifies its immutable ID after reloading from the relocated archive.

The runner recovers and independently audits the retained FT01–FT08 and FT17 archives, including the shared-harness dependencies and original result tags. These historical originals retain their ARM64 runtime requirements and are inspection-only in the AMD64 gate. The executable gate covers the named local Open64 regression scope, including interruption, prerequisites and case-distinct inputs. Its `summary.json` records the checks and evidence for G2 review. G2 requires a recorded maintainer and peer scope decision under the [implementation plan](../../doc/guide/phase1-3-implementation-plan.md#acceptance-records-releases-and-operational-limits). Remote SSH, Mac sleep and physical GPU leases are outside this scope.

### G2 signoff

**G2 closed for the laptop-only release.** On December 1, 2026, Shin (`shinmingliu`) approved `3bf2473` as the local release and operations owner. The approved scope covers loopback access, native `linux/amd64` Docker execution with Open64, verified artifact collection, and private debugging replay. The gate restored 198 records and reproduced the original output mismatch from the restored bundle and relocated runtime. [G2 release decision](evidence/g2-release-decision.json)

Shin cited the change brought by AI-assisted coding as the reason to prioritize OpenCTI adoption. Comparing compiler changes against approved baselines and preserving failures for replay gives individual contributors a way to verify changes as development speeds up.
