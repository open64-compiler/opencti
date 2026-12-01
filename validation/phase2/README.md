# P2-01 local Docker execution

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
| `POST /v1/run-plans` | `{"case":"FT03"}` returns the resolved image, input and baseline digests, resource limits, and plan ID. Planning uses the fixture and configuration on disk. |
| `POST /v1/run-plans/{id}/submissions` | `{"submission_key":"example-1"}` returns a job with run and attempt IDs. Repeat the same plan and key to retrieve the original job. |
| `GET /v1/jobs/{id}` | Reads the recorded state, result tag, and any error. The run and attempt IDs also resolve through the existing dashboard API. |

The controller checks Docker, the image identity and architecture, and the worker prerequisites before recording a job. It runs one active regression case per store on a worker with one CPU, 512 MiB of memory, a 128-process limit, and a 30-second execution deadline. It mounts only the staged fixture and private work directory, gives the worker a read-only container filesystem, and disables container networking. An incomplete run has no pass/fail totals. Clean controller shutdown stops its active job. A previously active job is reported as disconnected after an abrupt controller exit. Durable dispatch reconciliation and the public cancellation endpoint are P2-03 work. General dependency snapshots and retry-safe artifact collection are later milestones.
