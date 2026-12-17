# Run native regressions through Java dTM

The **Java dTM · Local ARM64 Docker** target schedules qualified native regression plans from **Submit tests**. The Java scheduler handles one to four concurrent plan jobs. Each job runs its selected cases through the same Python harness, pinned Linux ARM64 compiler image, resource policy, and result store as **Local Linux worker**. A selection spanning several plans becomes several dTM jobs. Cases within a plan job run in sequence. Submit up to 40 cases at a time.

## Start the scheduler

Use a Linux ARM64 Docker engine, including Docker Desktop on Apple silicon. Build the scheduler image from an OpenCTI source checkout or an installed native package containing this provider.

```sh
docker build --platform linux/arm64 -f tools/dtm-provider.Dockerfile -t opencti:dtm-scheduler .
umask 077
mkdir -p "$HOME/.opencti-dtm"
docker run --rm --name opencti-dtm --platform linux/arm64 --network none --read-only \
  --user "$(id -u):$(id -g)" --cap-drop ALL --security-opt no-new-privileges \
  --tmpfs /tmp:rw,nosuid,nodev \
  --mount "type=bind,source=$HOME/.opencti-dtm,target=/bridge" \
  opencti:dtm-scheduler --slots 4
```

Keep the scheduler running in its terminal. The spool is private to the operator and belongs to one configured dashboard. Use a canonical path outside the checkout and results directory. Only the spool is mounted into the scheduler. Java listens on loopback inside the container. The Python dashboard on the MacBook runs the actual compiler containers through its local Docker engine. The scheduler and regression worker images are separate.

## Register plans and enable Submit tests

Use a qualified Linux ARM64 compiler image ID. The [bundled campaign guide](../../cti_regression/README.md) lists the shipped packets. Register approved packets in your existing results store. Existing registrations for the same inputs and image can be reused.

```sh
python3 -B -m cti.native_catalog --state-dir "$CTI_STATE" resolve \
  --archive cti_regression/lno-inputs.tar --image "$QUALIFIED_GCC_IMAGE" --native-only
```

Start the dashboard with its current settings and add the dTM spool option. For the installed laptop launcher, append the option when you start it.

```sh
"$HOME/Library/Application Support/OpenCTI/laptop/start-dashboard" \
  --dtm-provider-root "$HOME/.opencti-dtm"
```

In **Submit tests**, select **Java dTM · Local ARM64 Docker**, choose a compiler and preset, and select the cases. **Check worker prerequisites** checks the scheduler and the pinned local image. The catalog reports why the target is unavailable when the scheduler is stopped. Test names and existing results remain visible.

## Follow a run, cancel, and reopen a failure

After submitting, open **View run in Run matrix**. The submission records each child run and its Java task ID. **Cancel submission** requests cancellation for its queued and running child jobs. A queued cancellation releases the queue entry without starting a compiler container. A running cancellation ends the current worker process and retains available phase output. A run that already completed keeps its verdict.

Open **Results** to inspect case artifacts. Use **Open debugging session** on a replayable failure. The new Docker workspace uses the captured source, scripts, environment, baseline, and pinned compiler image. Replay uses the local debugging session and remains available after the scheduler stops.

The [execution-provider API](execution-providers.md) exposes capabilities, checks, submission, status, cancellation, and results under `/v1/execution-providers/java-dtm`. Submissions are durable in the laptop results store. Reconnecting the dashboard to the same spool resumes observation. If the Java process is replaced before it confirms a job, that ticket is marked **Connection unknown**. Review its saved state before submitting another run. Java’s in-memory queue cannot be recovered from the spool. Keep the spool for diagnosis and keep retained results in their existing store.

The [fixed-fixture dTM pilot](dtm-native-pilot.md) remains available for testing the Java scheduler in isolation. This provider is for qualified local ARM64 regressions. Site dTM pools, SSH workers, Slurm allocations, and B02 follow their own deployment and verification procedures.


## Inspect or prune retained results

Run the commands from the OpenCTI checkout or an installed native package. Set \`CTI_STATE\` to the results directory used by your dashboard.

\`\`\`sh
python3 dtm/bin/dtm.py history --state-dir "$CTI_STATE" --limit 20
python3 dtm/bin/dtm.py history --state-dir "$CTI_STATE" --run-id "$RUN_ID"
python3 dtm/bin/dtm.py history --state-dir "$CTI_STATE" --ticket "$SUBMISSION_ID"
\`\`\`

History reads the local results store even when the scheduler is stopped. A run or ticket lookup includes stored per-test verdicts and evidence status. History also reports queued submissions from the saved ticket. Use the dashboard or \`dtm.py results --port PORT SUBMISSION_ID\` for the provider's current collection response.

To review cleanup candidates, use the date cutoff or an age in days. Age defaults to 30 days. A cutoff refers to the local calendar day and only runs earlier than that day are eligible.

\`\`\`sh
python3 dtm/bin/cleanup_by_day.py --state-dir "$CTI_STATE" --days 30
python3 dtm/bin/cleanup_by_day.py --state-dir "$CTI_STATE" --before YYYY-MM-DD --apply PREVIEW_ID
\`\`\`

Use the cutoff and preview ID returned by the first command. Add \`--keep FILE\` to both calls to hold specific 64-character run IDs. The keep file accepts whitespace-separated IDs and \`#\` comments. Cleanup is scoped to completed Java dTM runs. The store's retention rules protect active runs, approved baselines, registered debugging sessions, referenced evidence, and artifacts shared with retained runs. If new results arrive after preview, generate a fresh preview. Retrying a successful apply with the same preview ID reconciles the same cleanup.

The cleanup command uses the same verified results-store transaction as the dashboard. It updates the journal, the SQLite projection, and the artifact store together. [Disposable database checks](../../validation/python-operator-tools/README.md)
