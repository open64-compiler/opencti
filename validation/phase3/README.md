# Phase 3 native regression catalog

## P3-01 resolve and pin a plan

Use a private state store and the same pinned local `linux/amd64` Open64 image qualified in [Phase 2](../phase2/README.md). The resolver takes an uncompressed packet with `groups/` and `run.opt`. It also accepts `extra.opt` for the legacy `-xf` layer. Keep the exact case of paths in the packet.

The catalog expands `SELECTIONS` through `CHILDREN` or accepts a direct unit selection. It applies `TESTS` and fully qualified `SKIP_SELECTIONS`. Source suffixes are matched with the effective `EXT_TO_FE` and `LANG_TYPE`. Both `Src/*.list` and `tmconfig.list` can define a single test with multiple source files. Components of a listed test do not get extra test IDs. The plan records each component, auxiliary file and stdin input by logical path, mode and digest.

Set `SELECTIONS` and the compiler paths for your packet in `run.opt`:

```sh
export SELECTIONS=Regression/Adoption
export CC=/opt/open64/bin/opencc CXX=/opt/open64/bin/openCC
export LANG_TYPE="C CXX"
```

The historical check passes **--stock-defaults** so that the pinned worker reads the stock defaults in an isolated container. Ordinary checkout and packaged resolution use native options. Literal option assignments then follow Test Manager's order from `--early` (`-px`) through `run.opt`, `extra.opt` and `--set` (`-x`). Group settings, unit settings, `tmconfig.env` patterns, per-test `tmconfig`, and scoped environment overrides produce the effective options for each test. Each value carries its source file and line, command-line position, or stock evaluation stage.

The literal adapter accepts `export NAME=value` lines, quoted values and full-line comments. Use `--trusted-legacy-options` for a trusted packet whose `.opt` files need shell evaluation. That mode uses stock Test Manager option loading with a private, read-only input mount and no network. Preprocessed `tmconfig`, advanced option modifiers, and unsupported drivers report a named reason. Route those cases through Test Manager while the native subset is being qualified.

```sh
p301=$(mktemp -d)
state="$p301/state"
python3 -B -c 'from cti.store import Store; import sys; Store.create(sys.argv[1])' "$state"
image=$(docker image inspect opencti-revision-pilot:open64-amd64 --format '{{.Id}}')
python3 -B -m cti.native_catalog --state-dir "$state" resolve \
  --archive /absolute/path/to/inputs.tar --image "$image" --set OPT_LEVEL=0
```

Use the returned plan ID to inspect the plan or prepare an attempt. `prepare` records a planned run with unavailable totals. An identical run key retries the same transaction. A new key with `--rerun-of` records a distinct run and attempt for each test while preserving its original plan and effective options. `show` and `prepare` use pinned store objects and work after the original packet moves or Docker shuts down.

```sh
python3 -B -m cti.native_catalog --state-dir "$state" show PLAN_ID
python3 -B -m cti.native_catalog --state-dir "$state" prepare PLAN_ID --run-key first
python3 -B -m cti.native_catalog --state-dir "$state" prepare PLAN_ID --run-key second --rerun-of first
```

## Acceptance

```sh
python3 -B validation/phase3/check_p3_01.py --image "$image" --output "$p301/check"
```

The check compares each test ID, source list and effective option value with stock Test Manager modules on the same retained SA02 fixture and isolated overlays. It covers group and direct selection, an unenrolled direct unit, a root group, skips, C and C++ extensions, both multi-source list formats, per-test and scoped overrides, and the explicit trusted option reader. It then moves the packet, prepares a rerun with Docker disconnected, and verifies the original and rerun records after checkpoint and journal recovery.

## Native execution and replay

Use the same private store for the plan and its run. The native controller
records a separate durable attempt for each test and preserves actual phase
commands, status, timeouts, signals, and output alongside the test verdict.

```sh
python3 -B -m cti.native_harness --state-dir "$state" run first
python3 -B -m cti.native_harness --state-dir "$state" cancel first
python3 -B -m cti.serve --state-dir "$state" --port 8765
```

Open the local service URL printed by the server. From an attempt with verified
replay evidence, download its session bundle. Use `tools/cti-session open --bundle`
to inspect or replay it with the same locally installed image after the service
shuts down.

The supported scope is local Linux/amd64 Open64 C/C++ regressions, legacy
application make wrappers, and script suites with bounded collectors.
Applications require GNU Make at `/usr/bin/gmake` for stock parity, including
existing run generators. The optional validation image adds that pathname to
the same pinned compiler image without changing the compiler or its flags.

```sh
docker build --platform linux/amd64 --network none --pull=false \
  --build-arg OPEN64_IMAGE=opencti-revision-pilot:open64-amd64 \
  -t opencti-native-phase3:open64-amd64 validation/phase3/runtime
application_image=$(docker image inspect opencti-native-phase3:open64-amd64 --format '{{.Id}}')
python3 -B validation/phase3/acceptance.py --image "$image" \
  --application-image "$application_image" --output "$p301/g3"
```

The integrated runner compares actual stock and native executions, runs
timeout and cancellation controls, withdraws and recovers staged enrollments,
and replays a native failure after reversing a disposable routing change.
The negative-runtime zero exit and the stale application success marker are
recorded discrepancies with intentionally corrected verdicts.

## Reviewed Git enrollment

Start the service with `--adoption-config /absolute/path/to/adoption.json`.
Use a mode-0600 configuration with absolute `checkout`, `state`, and `drafts`
paths, and a random `client_token` of at least 32 characters. State and drafts
are outside the active Git checkout. When Docker endpoints are also enabled,
both configurations use the same local client token.

1. Register a private draft file in the configured drafts directory. Its JSON
   contains `backend: "git"`, `family` (`regression`, `application`, or `script`),
   the `unit` (for example `Regression/MyUnit`), the full `base_revision`, and
   a `changes` array. Each change contains `role`, `path`, `before_sha256`
   (or null for a new file), `mode` (420 or 493 in JSON), and `content_base64`.
   Roles are `source`, `master`, `settings`, and `parent_enrollment`.
2. Send an authenticated `POST /v1/adoption-plans` with
   `{"draft":"DRAFT_NAME"}`. Review the exact diff and preconditions in the
   returned plan. Apply with `POST /v1/adoption-plans/PLAN_ID/apply`.
3. Resolve a plan from an explicitly selected ready generation by passing
   `--adoption-config PATH --generation PLAN_ID` to `cti.native_catalog resolve`.
   The input packet must match the reviewed before-images. Withdraw the
   generation with `POST /v1/adoption-plans/PLAN_ID/rollback`.

Git enrollment is staged separately from Git publication and baseline
promotion. Live SVN and migration remain conditional on a separately
qualified integration. The Git-owned group path rejects the legacy Add_test
SVN writer.

## Campaign routing

The private routing configuration for `cti.campaign_routes` uses mode 0600 and
contains the qualified units. Start with the legacy default and opt in to
native execution per run.

```json
{
  "schema": "opencti.local-cpu-campaign/v1",
  "campaign": "local-open64-cpu",
  "units": ["Regression/Normal"],
  "default": "legacy",
  "release": null
}
```

```sh
python3 -B -m cti.campaign_routes --config "$routes" run \
  --state-dir "$state" --archive "$packet" --image "$image" --run-key review --route native
```

Changing the default to native requires a named owner approval and the
qualification receipt for the exact plan, units, and runtime. Restore the
stock route with `cti.campaign_routes --config "$routes" set-default legacy`.
The retained native attempt history and session bundles remain available.

## Local qualification

The [G3 qualification record](evidence/g3-qualification.json) identifies the
verified implementation, pinned images, campaign, and acceptance receipts.
Shin (`shinmingliu`) closed G3 on December 1, 2026 for `Regression/Normal`
in the laptop-only `local-open64-cpu` campaign. His approval covers the pinned
plan and Open64 runtime. The routing exercise used a disposable configuration.
[View the G3 release decision](evidence/g3-release-decision.json).
