# Python-only dTM native regression pilot

[Documentation home](index.md) · [Execution providers](execution-providers.md) · [Distributed testing](distributed.md)

The pilot runs one native C regression suite through the Java dTM scheduler on an isolated Linux worker. Java owns queue placement and cancellation. A Python client sends the dTM group requests, and a Python worker uses OpenCTI's native regression recipe to compile, link, run, compare, and capture the test. The three variants use the same source and baseline. `pass` matches the baseline, `mismatch` produces a comparison failure, and `cancel` gives you time to stop a running native process.

## Try it in Docker

From the checkout, build the validation image and run the end-to-end check. It uses a read-only checkout, a temporary spool and result store, and a container network with loopback only. The image installs the JDK, Python, GCC and C headers and removes the legacy interpreter.

```sh
docker build -t opencti:dtm-native-pilot -f validation/dtm-native-pilot/Dockerfile tools
docker run --rm --network none --read-only \
  --tmpfs /tmp:rw,exec,nosuid \
  --mount "type=bind,source=$(pwd -P),target=/src,readonly" \
  opencti:dtm-native-pilot
```

The build removes Perl from a temporary stage, then audits the final filesystem and package database. The check builds and starts the actual Java scheduler. It verifies a comparison mismatch, cancellation before launch, cancellation while the C executable is running, and reuse of the freed slot. It collects the mismatch, stops Java, removes the original spool, and runs two independent replays from the stored evidence. A source edit in the first replay leaves the second replay and the stored objects intact. The check prints a compact summary and removes its scratch data. [Recorded Linux ARM64 result](../../validation/dtm-native-pilot/result.json).

## Run individual commands

Use a dedicated Linux account and a private, canonical spool path owned by that account. Compile the Java sources in `dtm/src` into a scratch classes directory. Start `dTMServer -config=/absolute/pilot.xml -native-pilot-root=/absolute/spool` with those classes on the Java classpath. The [validation driver](../../validation/dtm-native-pilot/check.py) shows the complete XML configuration and Java command. Keep the scheduler, client and worker in the same isolated Linux environment.

The configuration uses host `127.0.0.1` and one worker with one to four configured CPU slots in the `Default` pool, Linux and the worker's machine architecture (for example `aarch64`), and the `native` service. Set `dtmhome` to the checkout's `dtm` directory and use the fixed launcher in `dtm/bin`. Disable the Performance pool and reserve a separate port for this scheduler. The pilot uses the local worker launcher directly and skips the legacy load monitor, performance scheduler and classic maintenance jobs. Use an isolated loopback namespace. The legacy wire protocol relies on that isolation for access control.

Set `spool` and `port` to your scheduler configuration. Choose a new ticket for each attempt. Run these commands from the checkout on the worker:

```sh
ticket=$(python3 -c 'import uuid; print(uuid.uuid4().hex)')
python3 -m cti.dtm_pilot --root "$spool" --port "$port" submit "$ticket" mismatch
python3 -m cti.dtm_pilot --root "$spool" status "$ticket"
```

When the mismatch reaches `failed` with `DiffPgmOut`, collect it and replay it in a fresh directory. `--store` can name a new directory or an existing OpenCTI evidence store on the local filesystem.

```sh
python3 -m cti.dtm_pilot --root "$spool" collect "$ticket" --store /tmp/pilot-store
python3 -m cti.dtm_pilot replay "$ticket" --store /tmp/pilot-store --output /tmp/pilot-replay
```

Replay runs the saved compile, link, run, and comparison scripts in the new directory with the saved environment. It checks the case, recipe, scripts, platform, compiler, and comparator before launching them. Expect comparison exit status 1 and a CLI result of `reproduced` for the known mismatch. The replay directory contains the source, executable, baseline, actual output, and diff. From that directory you can source `probe.env`, rerun a phase directly, or start a debugger.

For a cancellation exercise, submit a fresh ticket with the `cancel` variant, wait for `running`, and call:

```sh
python3 -m cti.dtm_pilot --root "$spool" --port "$port" cancel "$ticket"
python3 -m cti.dtm_pilot --root "$spool" status "$ticket"
```

Java acknowledges the cancellation request. A running attempt reaches `cancelled` after the Python worker stops the process group and commits its available output. You can collect that partial capture. A queued cancellation reports `CancelledBeforeLaunch` and has no worker artifacts to collect. If an attempt finishes before cancellation takes effect, its recorded verdict remains authoritative.

## View and cancel pilot attempts in React

Run the dashboard under the same dedicated Linux account and in the same isolated loopback environment as Java. Use an existing local results store, or collect the first attempt with the command above to create one. Pass the same canonical spool and Java port used by the client.

```sh
python3 -m cti.serve --state-dir /tmp/pilot-store --port 0 \
  --dtm-pilot-spool "$spool" --dtm-pilot-port "$port"
```

Open the printed dashboard URL, select **Run matrix**, then **dTM pilot**. The page reads saved tickets and refreshes every two seconds. To stop a queued or running attempt, select **Cancel** on its row and confirm. Reopening the page shows the same ticket and any recorded verdict. The browser sends the ticket and cancellation intent. The service resolves the group, task and workspace from the private spool. Continue to use the [Python CLI](#run-individual-commands) to submit, collect, and replay.

Use the dashboard only within the isolated pilot environment. The pilot view has no production pool administration. To exercise it against real Java with two slots, add `--dashboard --two-slots` after the image name in the validation command above. [Compact pilot dashboard evidence](../../validation/dtm-native-pilot/dashboard-result.json)

To check browser interactions separately, install the web dependencies, run `npm --prefix web run build:dtm-pilot`, and run the [browser fixture](../../validation/dtm-native-pilot/browser.cjs) with Node. Set `CTI_CHROME_PATH` to a Chromium executable. The browser fixture serves controlled job responses and checks confirmation, intent headers, live refresh, and reload. [Browser evidence](../../validation/dtm-native-pilot/dashboard-browser.json)

## Receipts and lifecycle

- The client records the scheduler's group and task identity before telling Java to queue it. A repeat submission of the same ticket returns the existing attempt. If the connection drops before the queue acknowledgement, `submission_uncertain` preserves the identity for inspection and prevents automatic resubmission.
- The worker acknowledges transport independently of the test verdict. For example, a correctly captured `DiffPgmOut` reaches Java as a successful delivery. A Java transport retry can acknowledge a completed capture but cannot rewrite an existing worker workspace.
- Collection verifies the archive and recipe digests and creates an immutable result-store transaction. A second collection of the same attempt returns that transaction. Replay uses stored objects and a new writable directory.
- The pilot uses the Linux system compiler and one fixed regression case. It exercises single-slot scheduling, same-worker cancellation, collection, and replay. Remote dTM workers, Java scheduler restart recovery, a provider adapter, and dashboard submission are outside this pilot's scope. A lost worker may leave an attempt without a terminal observation. The replay check compares platform and executable fingerprints within the validation image, with no promise of dependency closure across arbitrary Linux images.

## Qualify concurrent CPU slots

Pass **--two-slots** after the Docker validation image name. The validation
driver admits one additional registered case, **peer.c**, checks that both
execute concurrently, cancels only the named active ticket, and collects the
peer result after reconnecting from a fresh Python client. The site owns
worker enrollment, health, daemon recovery and shared-machine fairness. Use
the site batch scheduler for general CPU workloads that need its resource
and scheduling policies.

See the [two-slot evidence](../../validation/cutover-followup/dtm-two-slots.json).
