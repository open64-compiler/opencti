# Phase 1 local service bootstrap

This P1-01 increment starts the native service and validates its HTTP and fixture boundaries. It uses the Phase 0 evidence at `c6e06a8` and the plan merged in PR #18. The measured alpha and beta reader export is the initial local CPU reference. Formal Phase 0 signoff and named role assignments remain decisions for the maintainers. The bootstrap does not import production data, enable mutating routes, or change legacy routing.

## Run the service

Run the following from the checkout with Python 3.9 or later. The service has no third-party runtime dependencies and needs no Docker, Perl, or organization services.

~~~sh
python3 -B -m cti.serve --port 8765
~~~

In a second terminal:

~~~sh
curl -fsS http://127.0.0.1:8765/v1/health
curl -fsS http://127.0.0.1:8765/v1/version
~~~

The listener binds to `127.0.0.1`. Use `--port 0` to choose a free port. For a saved port, pass `--config /absolute/path/service.json` with a JSON object such as `{"port": 8765}`. Keep that file outside the checkout. Stop the service with Ctrl-C or SIGTERM. Startup and shutdown create no database or job state.

## HTTP contracts and authorization

Responses use a `version: "v1"` field with either `data` or an `error` object containing a stable `code` and a human-readable `message`. The two public routes support GET and HEAD. Only an explicitly registered POST can call a mutation. Browser authorization requires distinct bearer and intent credentials and the exact configured origin. A supplied browser fetch-site header must indicate same-origin. Native clients require a separate bearer credential and may omit Origin only when no browser fetch metadata is present. The server rejects foreign Host values and omits request targets and credentials from request logs.

The acceptance harness uses a test-only mutation on a real loopback listener to verify that unauthorized requests, wrong origins, wrong intent, navigation and prefetch do not invoke a write handler. The bootstrap exposes health and version. Serving retained state also enables read-only routes, with a separately configured and tested Terminal launch route. Artifact access and user-facing session actions have their own later acceptance gates.

## Fixture and persistence boundaries

Use the ten Phase 0 v1 schemas as the initial review baseline. The pinned Phase 0 validator checks the existing structural and cross-field invariants without network resolution. Carry the original contract IDs and records forward in imports. Set migration rules before enabling product writes. The separate `cti-session/v1` format remains the session adapter's contract.

The fixture loader reads the checked-in legacy reader's JSON export after verifying its recorded digest. It does not run legacy code or alter retained inputs. The P1-02 persistence design treats a verified metadata checkpoint and its ordered, committed journal tail as authoritative. SQLite is a query projection. Acknowledge a metadata mutation after the journal and idempotent SQLite projection are durable. Preserve referenced artifact objects and validate the full committed tail before recovery claims. These requirements guide storage work in P1-02.

## Run the P1-01 checks

Use an isolated environment for the existing pinned Phase 0 validation dependencies. With that environment active, run:

~~~sh
python3 -m pip install -r validation/phase0/contracts/requirements.txt
./validation/phase1/check.sh
~~~

The checks validate the ten example records, run the Phase 0 contract suite, and exercise the fixture loader, loopback service and HTTP policy. They need a local ephemeral TCP port.

## P1-02 durable result store

`cti.store.Store` is the local writer interface for the next importer milestone. Create a store in a fresh, private directory on a local filesystem. `commit(transaction_id, records, objects)` accepts a batch with a caller-stable transaction ID and optional content bytes keyed by SHA-256. A successful call returns the committed sequence. Retry the identical batch with the same transaction ID after an interrupted reply. A different batch using that ID is rejected.

~~~python
from pathlib import Path
from cti.store import Store

store = Store.create(Path("/absolute/local/state"))
store.commit("import-alpha", [{
    "kind": "campaign",
    "key": ["alpha"],
    "version": 1,
    "data": {"name": "Alpha"},
}])
~~~

Record keys are ordered component arrays. Versions increase consecutively for a key. Earlier versions and raw record fields remain available for reconciliation.

| Record | Key |
| --- | --- |
| Campaign | Campaign ID |
| Run | Campaign ID, run ID |
| Test | Campaign ID, test ID |
| Attempt | Campaign ID, run ID, test ID, attempt ID |
| Phase, event, session | Attempt key followed by phase ID, event idempotency key, or session ID |
| Manifest and collection | Attempt key |
| Baseline, annotation, pin | Baseline version ID, annotation ID, or pin ID, respectively |

Put parents before children in a batch. Attempts may refer to a previously installed immutable `baseline_id`. Events are immutable, and new event IDs have strictly increasing `sequence` values within an attempt. Annotation revisions are independent of verdict records.

A record can declare object digests in `objects`. A manifest holds `entries` with `path`, `required`, and `sha256` fields. Use a null digest for a missing object. Logical names are case-sensitive and are indexed without extracting them to the host filesystem. Required omissions block a `verified` manifest. A collection can be `acknowledged` only against the exact verified `manifest_version`. Pins reference the digest they retain.

The store installs and verifies object bytes before publishing a new `head.json`. The head marks the committed journal tail. The SQLite transaction commits after the journal, before returning success. The writer lock prevents competing commits to the same state root. An interrupted pre-commit write can leave unreferenced bytes or files beyond the committed head. These have no projected state. Existing objects and record versions are retained throughout this milestone.

### Checkpoint, backup, and recovery

- `store.checkpoint()` writes a self-contained copy of the committed metadata prefix and updates its reference in the head. It retains the per-transaction and per-record ordering.
- `store.export(fresh_path)` verifies and copies the head, checkpoint if present, complete committed tail, and referenced objects. SQLite is derived and excluded from the backup.
- `Store(fresh_path).recover()` verifies the recorded head, checkpoint, transaction chain, and objects before rebuilding SQLite. The same procedure rebuilds an in-place projection after SQLite loss. Newer authoritative formats fail closed. A projection schema change can rebuild from a still-supported authoritative format.
- For rollback, quiesce the writer and preserve a verified export of the latest sequence. Use a compatible reader to restore the checkpoint, complete tail and objects. Keep the newer material available if the older reader cannot interpret it.

This slice verifies the full retained history and object digests when opening state for a store operation. It is intended for the bounded Phase 1 evidence set. Bulk transfers, cleanup and later query endpoints are separate milestones. The existing phase-check command includes P1-02 tests for four process-kill boundaries and the RCV-01 and RCV-02 recovery cases.

## P1-03 through P1-06 local results dashboard

From the checkout, import the retained Phase 0 data into a new or previously initialized private state directory. Repeating the same import uses the same three transactions.

~~~sh
phase1_run=$(mktemp -d)
python3 -B -m cti.ingest --state-dir "$phase1_run/state"
python3 -B -m cti.serve --state-dir "$phase1_run/state" --port 8765
~~~

Open `http://127.0.0.1:8765/`. The dashboard runs without Node, Docker or Perl. The import uses the normalized alpha/beta export and the retained FT11 and FT01–03/FT18–19 evidence. It verifies source digests and preserves recorded totals and raw tags separately. The unfinished result retains its negative raw count and has no reconciled total. Keep the service state separate from original logs and fixtures. Reload the page after an import or post-build run to see newly committed results.

Run `npm ci --prefix web` and `npm run --prefix web build` if editing the TypeScript. The compiled JavaScript is checked in. Request routes for campaigns, runs, attempts and phases return bounded lists with `offset`, `limit` (1–100), `next_offset`, and deterministic default or label order. `campaign` and `run` accept opaque IDs. `include` and `exclude` match one exact normalized status or category. `/v1/reference-comparison` adds the two latest completed reference totals per campaign, bypassing incomplete runs.

The artifact endpoint accepts only digests declared by the imported manifest or the original log record. It supplies safe text or an attachment and supports a single byte range. The browser caps inline previews at 64 KiB. An inspected bundle includes a manifest and verified regular entries, with missing files, mount details, and excluded runtime requirements recorded. Objects and bundle content are bounded to 8 MiB apiece. Native archive creation, bulk collection, and production-scale authorization are later milestones.

### Review progress across campaigns

Open **All tests** in the dashboard header. Search by test or campaign, filter by results store or change, and open either result for its logs and artifacts. **Regression** means the latest completed result failed after a comparable pass. **Fixed** means it passed after a comparable failure. A different failure tag appears as **Changed failure**. First results, incomplete runs, and incompatible histories have their own labels. The comparison stays within the same campaign and store. The run page still shows the approved reference when one exists.

To include additional retained results, pass one `--overview-source` per store when starting the dashboard. Supply the directory that contains the store's `head.json`.

~~~sh
python3 -B -m cti.serve --port 8765 \
  --state-dir /absolute/path/to/cpu-state --state-label 'Compiler tests' \
  --overview-source 'H20 tests=/absolute/path/to/h20-state'
~~~

Open `http://127.0.0.1:8765/all-tests`. Reload after your next Test Manager run writes to a configured store. Include the authoritative copy of each store. Older logs appear once their results are recorded in a configured OpenCTI store.

### Run a fixed list after each Open64 build

Use one case per line in the fixed list. A CPU entry is an exact regression-unit path such as `Regression/fe/example.c`. The laptop's `~/gpu_test/opencti-tests.txt` starts with `CUDA/h20/gemm`. Keep the list, case settings and approved output masters together under the test root. The command snapshots them and checks that candidate and reference use the same suite. Use a new `--campaign` when changing that suite.

For GEMM, keep `pilot_gemm.py`, `compile_gemm_openpy_docker.sh`, and `gemm-openpy/` in `CUDA/h20/Src`. OpenCTI runs that recipe on the laptop. It uses the configured Linux AMD64 Open64 build to compile the Python input with `openpy` and emit fresh CUDA with `whirl2c`. The H20 runner stages the generated kernel with the GPU driver and builds the executable with `nvcc`. The Make wrapper runs GEMM and checks its output against the CPU reference. Configure the SSH gateway, H20 node, staging root, and CUDA toolkit as described in the [GEMM quickstart](../../doc/guide/h20-gemm-quickstart.md).

Set `revision` to the full Git ID of the compiler you just built. The laptop recipe accepts `OPEN64_SOURCE_DIR`, `OPEN64_LINUX_BUILD_DIR`, `OPEN64_NATIVE_BUILD_DIR`, `OPEN64_PYTORCH_DIR`, and `OPEN64_DOCKER_IMAGE` for your toolchain and dependencies. Source-mode GEMM runs default to **Open64 GEMM source-to-H20** so the reference covers the same phases. From the OpenCTI checkout:

~~~sh
state="$HOME/Library/Application Support/OpenCTI/phase1/state"
python3 -B -m cti.post_build --state-dir "$state" --campaign "Open64 GEMM source-to-H20" run \
  --revision "$revision" --groups "$HOME/gpu_test" --tests "$HOME/gpu_test/opencti-tests.txt" \
  --h20-host "$h20_host" --h20-node "$h20_node" --h20-staging "$h20_staging"
~~~

Put this invocation after the compiler build succeeds. Alternatively, append `--build` followed by the build executable and its arguments as the last options. OpenCTI runs that build first and starts the case only after a zero exit status. A retry of an interrupted H20 run reuses the exact CUDA bytes and saved reservation request. The dashboard lists outcomes for laptop compilation, H20 compilation, and H20 execution and verification. It also retains the Python input, compile logs, emitted CUDA, and H20 evidence.

Use `--gemm-kernel /absolute/path/to/selected.cu` for a staged-CUDA run. This checks the H20 stages using an existing file. Use the original staged-CUDA campaign for comparisons against that reference.

After publishing results, the command prints a clickable link to that run in the terminal and includes it as `dashboard_url` in the JSON report. Use `--dashboard-port` if the dashboard for this store runs on a port other than 8765.

The first complete run stores totals and per-case results and reports `awaiting_baseline`. Review it, then record the reference explicitly:

~~~sh
python3 -B -m cti.post_build --state-dir "$state" --campaign "Open64 GEMM source-to-H20" approve --revision "$revision"
python3 -B -m cti.serve --state-dir "$state" --port 8765
~~~

In the selected campaign, open a build to see the pass/fail totals, the exact approved reference used for that build, and the new, changed and fixed failures. A new regression is a previously passing case that now fails. A changed failure is a case that fails with a different result tag. Both cause exit status 1. A complete comparison with neither exits 0. An initial run awaiting approval, missing or incomplete data, or a mismatched suite exits 2. Approval affects subsequent comparisons and preserves previously recorded runs and masters.

For CPU cases, add `--image` with a local Linux AMD64 image containing configured Test Manager and Open64. If the compiler build exports an install directory, use `--compiler-prefix` to mount it at `/opt/open64` read-only. To build the reusable Test Manager image from this checkout:

~~~sh
worker_context=$(mktemp -d)
git archive HEAD bin Scripts conf lib dtm | gzip > "$worker_context/framework.tar.gz"
cp validation/phase0/legacy/configure_deployment.py "$worker_context/"
docker build --platform linux/amd64 -f tools/open64-worker.Dockerfile \
  -t opencti-open64-worker:amd64 "$worker_context"
~~~

The image uses Ubuntu 20.04 by default. Set `--build-arg BASE_IMAGE=...` to match the compiler's Linux runtime if needed. Pass a trusted `--options` file for suite-specific flags and runtime controls. Select regression cases from the supplied `--groups` tree. Each unit runs with stock Test Manager in a private Docker workspace. Preserve the `regression-runs/` directory beside the state store for full run logs and staged inputs.

### Local Terminal binding

Unconfigured session and organization actions show as unavailable. To enable the existing macOS Terminal integration, register a local capture or capsule using `tools/cti-dashboard`. Keep the registry and its session data outside the checkout. Pass `--session-bindings /absolute/path/bindings.json` on the same command line as `--state-dir`:

~~~json
{
  "registry": "/absolute/path/to/dashboard-registry",
  "bindings": {
    "<64-character API attempt ID>": "<64-character dashboard registration ID>"
  }
}
~~~

Use the canonical `127.0.0.1` URL printed by the server for a browser session action. Only an explicit POST can call the existing registry launcher. The service checks the registered attempt, exact working directory and work archive digest before handoff. The registry checks its pinned capsule and archive again. An unavailable runtime still needs its declared prerequisites to replay. Remove `--session-bindings` to withdraw local launch access and continue using retained evidence and the standalone session CLI.

### Reproduce acceptance and review scope

Install the Phase 0 Python validation dependencies using the command above and the pinned browser test dependencies with `npm ci --prefix web`. Supply an installed Chrome or Chromium path in `CTI_CHROME_PATH` if Playwright has no managed Chromium. On macOS the runner discovers Google Chrome in its standard Applications path. Set `CTI_PLAYWRIGHT_MODULE` only if using a separately installed Playwright module.

~~~sh
python3 -B validation/phase1/acceptance.py --output /absolute/new/phase1-acceptance
~~~

The command runs the checks, imports into a fresh root, restores a checkpoint without reimport, verifies projection schema recovery, and exercises the browser. It saves screenshots, browser observations, the inspected download, exact source hashes, and performance samples for the separately generated 10,000-attempt fixture. FT18 Terminal calls use the real registry with a recording adapter at the AppleScript boundary. This run does not open an actual Terminal or reproduce the Docker session. Prior Phase 0 standalone replay evidence stays available, and the runner revalidates its capsule after the Phase 1 service stops.

[Coverage record](coverage.json) lists the tested DA01–DA06, FT11, FT18, discrepancy and API/recovery subsets, plus the separately run Open64 AMD64 qualification.

### FT18 native Linux AMD64 with Open64

The November 30, 2026 local qualification used Open64 5.0 built from `2fc99993a93a0b70ce2a390986549408f1246ec7` and Phase 1 revision `2225076`. It ran the existing FT03 control through the saved C compile, link, run and compare recipes on a native `linux/amd64` Docker engine. The x86-64 executable printed `actual`, the original fixture baseline contained `expected`, and the comparison reported `DiffPgmOut`. Compile, link and run exited 0. Compare exited 1.

In Chrome, the Phase 1 dashboard showed the source, actual and expected output, diff, phase recipes, and preservation and mount details. The browser downloaded a bundle with the recipes, session specification, input archive and standalone launcher. After the dashboard socket refused connections, the launcher from the extracted download verified and loaded the retained image and reproduced the original phase statuses and transcript byte for byte. The baseline was read-only, the private work directory was writable, and the original source, baseline and committed dashboard evidence kept their recorded identities.

- [Qualification receipt](evidence/ft18-open64-amd64-001/summary.json) and [browser observations](evidence/ft18-open64-amd64-001/dashboard.json)
- [Dashboard capture](evidence/ft18-open64-amd64-001/dashboard-failure.png) and [downloaded replay bundle](evidence/ft18-open64-amd64-001/ft18-open64-inspected-bundle.zip)
- [Capture transcript](evidence/ft18-open64-amd64-001/capture.txt), [standalone replay transcript](evidence/ft18-open64-amd64-001/standalone-replay.txt) and [evidence checksums](evidence/ft18-open64-amd64-001/SHA256SUMS.json)

The download declares a separate companion `runtime-image.tar` of 1,746,094,080 bytes and SHA-256 `7fb1a9e00820b605c70f7abbbb6abccbee8f64603c4ef69429806cfde9b1d128`. Its pinned image is `sha256:7ee7560260115b806bf52b66a07851a700317a4e726db0a49412ed3ce025db46`. On a native Linux AMD64 Docker engine, use the retained bundle and matching archive. Run from the checkout with `image_archive` pointing to the companion file:

~~~sh
image_archive=/absolute/path/to/runtime-image.tar
bundle=validation/phase1/evidence/ft18-open64-amd64-001/ft18-open64-inspected-bundle.zip
replay_dir=$(mktemp -d)
python3 -m zipfile -e "$bundle" "$replay_dir"
launcher="$replay_dir/files/tools/cti-session"
python3 -B "$launcher" --state-dir "$replay_dir/sessions" open \
  --spec "$replay_dir/files/session.json" \
  --image-archive "$image_archive" --no-attach --json > "$replay_dir/open.json"
session_id=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["session_id"])' "$replay_dir/open.json")
python3 -B "$launcher" --state-dir "$replay_dir/sessions" exec "$session_id" -- /bin/bash ./reproduce.sh
python3 -B "$launcher" --state-dir "$replay_dir/sessions" remove "$session_id"
~~~

### G1 signoff

**Technical acceptance and laptop handoff passed. G1 release approval is pending.** Shin owns the service, storage, backups, and retained replay runtime on his current Mac laptop. G1 covers a manually started, loopback-only dashboard for the measured alpha/beta CPU history and retained failures, verified bundle download, and standalone replay of the qualified Open64 capture with its pinned `linux/amd64` runtime. Legacy routes remain the default. Shared service and storage, organization actions, remote GPU jobs, and automatic Terminal launch are outside this release scope. See the [implementation plan's release gates](../../doc/guide/phase1-3-implementation-plan.md#acceptance-records-releases-and-operational-limits).

#### Laptop setup and recovery

The private installation is under `~/Library/Application Support/OpenCTI/phase1/`. Its checkout is pinned to the tested PR #24 revision `bb6a991706d43767040c0c8a02dd35e6af067dcf`.
The source for this laptop is the existing `output/ft18-open64-amd64.IAPvV2/` run in the original OpenCTI checkout. It contains both the captured dashboard store and the runtime archive.

| Path under the Phase 1 data directory | Contents |
| --- | --- |
| `checkout/` | Pinned local service and evidence tools |
| `state/` | Live store with the metadata checkpoint, committed journal, artifact objects, and disposable SQLite projection |
| `exports/` | Verified store exports in separate directories |
| `runtimes/ft18-open64-amd64/runtime-image.tar` | Pinned Open64 runtime required for replay |
| `evidence/` | Private full acceptance receipts and standalone replay transcript |

1. Create the private data directory and its export and runtime subdirectories. Use `Store.export()` from the retained FT18 `acceptance/dashboard-state` to seed the fresh `state/` directory. Then run `python3 -B -m cti.ingest --state-dir "$state"` with `state` pointing to that directory. This combines the qualified AMD64 capture with the checked-in reference history. Keep the original capture as evidence.
2. Copy the retained `runtime-image.tar` into the runtime directory and check its size and SHA-256 against the [FT18 receipt](evidence/ft18-open64-amd64-001/summary.json). Start the service with `python3 -B -m cti.serve --state-dir "$state" --port 0` and open the printed loopback URL. Confirm alpha/beta history and the AMD64 failure are available. This command leaves the dashboard's Terminal action disabled. Stop with Ctrl-C when finished.
3. After setup and after changes to the store, use [checkpoint and export](#checkpoint-backup-and-recovery) to save a fresh verified copy. Restore a copy of the first export into a fresh directory, rebuild SQLite with `Store.recover()`, and open it in the dashboard without reimporting. Check that the run history and FT18 bundle match. Include the verified export and pinned runtime in the laptop's backup so they can be recovered after disk loss.

On December 1, 2026, the first store export restored five campaigns and 18 runs at sequence 4 without reimporting. The restored dashboard downloaded the same AMD64 bundle verified during the original capture. After stopping the qualification dashboard, standalone replay from the installed runtime matched the original transcript byte for byte. The pinned runtime and the first verified export are retained on the laptop. [Laptop handoff receipt](evidence/g1-laptop-handoff.json)

#### G00 decisions for the candidate

- Use the approved Phase 0 reference at `c6e06a8` and its measured alpha/beta CPU scope. Keep the legacy campaign defaults and the reviewed Git workflow. [Phase 0 approval](../../doc/guide/phase0-readiness.md#current-decision)
- Use the ten proposed Phase 0 v1 records as the contract review baseline. The tested service uses the local `/v1` API, v1 metadata checkpoint and journal, SQLite projection schema 1, and the separate `cti-session/v1` replay format.
- Shin (`shinmingliu`) owns local operations, service, storage, and backups. Record the remaining role assignments and the project maintainer and peer review dispositions with the release decision. A contributor can cover multiple implementation roles if the record identifies them.

#### Remaining release decisions

1. Copy the first verified export and pinned runtime to an off-device backup destination and verify the copy. This Mac has no Time Machine destination configured. The local restore passed.
2. Record the maintainer and designated peer's approval of `bb6a991` for this laptop-only scope. The exact candidate passed 24 contract tests, 25 Phase 1 tests, documentation validation, browser acceptance, and checkpoint recovery. Its private acceptance receipt is under `evidence/acceptance-bb6a991/summary.json`. [PR #24](https://github.com/open64-compiler/opencti/pull/24)

### Historical FT18 ARM64 pinned-runtime check

Run the check on the original ARM64 host or a native Linux ARM64 Docker worker. Without `--output` it inspects the engine and validates any supplied archive without loading the image. With `--output` it opens a fresh isolated session, replays the four saved phases, verifies the original output and read-only baseline, and removes only its private session.

~~~sh
python3 -B validation/phase1/replay_ft18.py \
  --image-archive /absolute/path/to/retained/runtime-image.tar \
  --output /absolute/new/ft18-g1-replay
~~~

If the worker already has the exact pinned image cached, omit `--image-archive`. The matching archive was retained with Phase 0 `runs/run-002` on the capture host. It is 586,248,192 bytes with SHA-256 `8b69adc550862c611dd9f4b58a2126e6f82e94dc7a2c7781dfae3163418bf8a5`. The image is `sha256:a119c5e4a42dedbb5cdce10d448efce31b4054018bde56a4e476bc2c529fa62c`. This command replays the historical ARM64 capture. Use the separate AMD64 bundle above for the qualified Open64 capture.
