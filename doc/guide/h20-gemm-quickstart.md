# Run GEMM and review results on H20

This walkthrough sets up OpenCTI on your laptop, runs GEMM through the site's H20 reservation gateway, and shows where to review results.

## Set up OpenCTI in one command

Use Git with sparse-checkout support and Python 3.9 or later with SQLite. Run this in your laptop terminal to download the framework and start the dashboard with simulated submissions and example results.

```sh
(opencti_setup=$(mktemp) && trap 'rm -f "$opencti_setup"' EXIT &&
  curl -fsSL https://raw.githubusercontent.com/open64-compiler/opencti/master/tools/setup-opencti -o "$opencti_setup" &&
  python3 "$opencti_setup" --demo --start)
```

Open the printed **Submit tests demo** link. Check **AI Optimization** to select sample GEMM, MLA, and strict softmax tests. Click **Submit demo run**, then choose **View run in Run matrix** to follow the submission. Demo results are simulated and stored under **Example results**. Stop the dashboard with Ctrl-C. [Demo walkthrough](installation.md#practice-submitting-tests)

The default macOS install is under `~/Library/Application Support/OpenCTI/laptop`. Use the generated `start-dashboard` launcher to open it again. Omit `--demo` for your regular dashboard, or pass `--checkout` and `--state-dir` to reuse existing OpenCTI files and results. [Setup options](installation.md#one-command-laptop-setup)

Run the H20 commands below from the checkout printed by setup. With the default macOS install, open a second terminal and run:

```sh
opencti="$HOME/Library/Application Support/OpenCTI/laptop"
cd "$opencti/checkout"
state="$opencti/state"
```

## Try adding a test on your laptop

Run `./tools/add-test-demo` from the checkout. It previews and enrolls a small C test in a disposable Git suite, then verifies discovery. Add `--preview-only` to review the changes before applying. This demo uses Git and Python on your laptop. [Add_test walkthrough](adding-tests.md#try-the-add-test-demo-on-your-laptop)

## Submit a registered CUDA test from the dashboard

Use **Submit tests** to choose an H20 machine, its CUDA toolkit and registered cases such as GEMM. The result link opens the Run matrix. The last section of this guide shows how to use your own compiler and tests.

## Before submitting live H20 jobs

Live H20 jobs use the site's configured worker. Confirm the following with your site operator.

- Your SSH login and the verified host key fingerprint for the Slurm submit host.
- The Slurm node and partition, an NVIDIA H20 node with the driver installed, and the path to its CUDA toolkit.
- The deployed OpenCTI reservation gateway and worker, your reservation profile, a writable staging path visible to the submit host and compute node, and an approved test window.

The site operator can follow the deployment and profile checks. [Gateway setup guide](../../tools/cti_reservation/README.md)

## 1. Set up SSH from your laptop

Create a dedicated key with a passphrase. If the key file already exists, reuse it or choose a new filename.

```sh
mkdir -p ~/.ssh
chmod 700 ~/.ssh
ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519_opencti_h20 -C "opencti-h20"
ssh-add ~/.ssh/id_ed25519_opencti_h20
```

Add this entry to `~/.ssh/config`, replacing the host, port, and login with the values the site gave you:

```sshconfig
Host opencti-h20
    HostName submit.example.org
    Port 22
    User YOUR_LOGIN
    IdentityFile ~/.ssh/id_ed25519_opencti_h20
    IdentitiesOnly yes
```

If the site manages SSH keys, give the operator only the `id_ed25519_opencti_h20.pub` file. If the site permits self-enrollment, use your server password once to install the public key. Verify the host key fingerprint with the operator when you first connect.

```sh
ssh opencti-h20 '
  set -e
  umask 077
  mkdir -p "$HOME/.ssh"
  chmod 700 "$HOME/.ssh"
  touch "$HOME/.ssh/authorized_keys"
  chmod 600 "$HOME/.ssh/authorized_keys"
  IFS= read -r key
  if ! grep -qxF -- "$key" "$HOME/.ssh/authorized_keys"; then
    printf "\n%s\n" "$key" >> "$HOME/.ssh/authorized_keys"
  fi
' < ~/.ssh/id_ed25519_opencti_h20.pub

ssh -o BatchMode=yes opencti-h20 'hostname; id -un; command -v cti-gpu'
```

The last command should print the submit host, your login, and the gateway executable path without prompting. Keep the private key on your laptop.

## Run GEMM from Python after an Open64 build

Use the GEMM fixture from the test maintainer. Keep the fixed test list at `~/gpu_test/opencti-tests.txt` with `CUDA/h20/gemm` on its own line. The Python case needs these files.

```text
gpu_test/
├── opencti-tests.txt
└── CUDA/h20/
    ├── tmconfig
    └── Src/
        ├── compile_gemm_openpy_docker.sh
        ├── pilot_gemm.py
        ├── gemm-openpy/
        │   ├── model.json
        │   └── profile.json
        ├── gemm_driver.cu
        ├── Makefile.CTI
        ├── run-cti-test.sh
        └── tests/gemm/case.mk
```

OpenCTI runs the fixture's compile recipe on the laptop in a Linux AMD64 Docker container. The recipe invokes `openpy` on `pilot_gemm.py` and `whirl2c` to emit fresh CUDA. It uses the selected Open64 build, its native Python bridge, PyTorch, and the pinned model and profile inputs. Set the recipe's `OPEN64_SOURCE_DIR`, `OPEN64_LINUX_BUILD_DIR`, `OPEN64_NATIVE_BUILD_DIR`, `OPEN64_PYTORCH_DIR`, and `OPEN64_DOCKER_IMAGE` to match that build when they differ from the fixture defaults. OpenCTI stages the emitted CUDA with the H20 test driver. H20 compiles and links them with `nvcc`, then checks all 16,384 FP32 results against the CPU reference.

Use the actual Git ID of your successful Open64 build and the site's H20 values. Reuse the same `state` directory for the campaign so its approved reference and history stay available. The Python-to-CUDA workflow uses the compiler recipe's Docker image and build inputs.

```sh
state="$HOME/Library/Application Support/OpenCTI/laptop/state"
groups="$HOME/gpu_test"
open64_source="${OPEN64_SOURCE_DIR:-$HOME/open64}"
revision=$(git -C "$open64_source" rev-parse HEAD)
h20_host=opencti-h20
h20_profile=h20-pilot
h20_node=h20-01
h20_staging=/absolute/remote/staging/root

python3 -B -m cti.post_build --state-dir "$state" --campaign "Open64 GEMM source-to-H20" run \
  --revision "$revision" --groups "$groups" --tests "$groups/opencti-tests.txt" \
  --h20-host "$h20_host" --h20-profile "$h20_profile" \
  --h20-node "$h20_node" --h20-staging "$h20_staging"
```

Invoke this command after each successful compiler build. You can also append `--build` followed by the build executable and its arguments so OpenCTI runs the build first. Use `--h20-nvcc /absolute/path/to/nvcc` if the site uses a different CUDA installation. Repeating an interrupted run with the same inputs reuses its saved H20 reservation and the exact CUDA bytes already emitted on the laptop.

If needed, start the dashboard in another terminal with the launcher from setup. It opens the results store selected during installation. Set `--dashboard-port` on the post-build command if you use a different dashboard port.

```sh
"$HOME/Library/Application Support/OpenCTI/laptop/start-dashboard"
```

The post-build command prints `View test results` with the exact run URL and saves it as `dashboard_url` in the JSON report. Reload after a new run. In **Run matrix**, choose **By run time** for individual builds or **By date** for the latest run per group each date. A purple passed count marks a regression. Click it to see that run's failures. **All tests** compares individual tests across comparable runs. Select the GEMM attempt for laptop compilation, emitted CUDA, H20 compilation and numerical verification logs.

For attempts with a verified local replay bundle, start the dashboard with `--enable-replay`. Use **Open debugging session** from the attempt when the pinned Docker image is available. H20 post-build attempts retain logs and artifacts for inspection. [Results and replay guide](../../validation/phase6/README.md#dashboard)

The first completed run reports `awaiting_baseline`. After reviewing the expected results, approve that exact revision for future comparisons within the source-to-H20 campaign.

```sh
python3 -B -m cti.post_build --state-dir "$state" --campaign "Open64 GEMM source-to-H20" \
  approve --revision "$revision"
```

Future runs report pass and fail totals, newly failing cases, changed failures, and fixes. Exit status 0 covers a completed comparison with no new or changed failures or reuse of the approved reference. Exit status 1 identifies a new or changed failure. Exit status 2 includes a completed first run awaiting baseline approval or a blocked comparison. For an existing CUDA artifact, use the separate staged-CUDA campaign and `--gemm-kernel`. [Fixed-suite and baseline details](../../validation/phase1/README.md#run-a-fixed-list-after-each-open64-build)

### Run GEMM and strict softmax as one campaign

Register strict softmax under `CUDA/h20/Src/tests/softmax_strict/` with its own
`case.mk`, driver, and numerical reference. Keep `pilot_softmax.py` and
`compile_softmax_openpy_docker.sh` in `CUDA/h20/Src/`. Use these fixed list
entries for the two correctness cases:

```text
CUDA/h20/gemm
CUDA/h20/softmax_strict
```

Use `--campaign "ai optimization"` on the post-build command above. Set
`OPEN64_LINUX_BUILD_DIR` to one Linux AMD64 build that supports both cases. If
`OPEN64_SOFTMAX_LINUX_BUILD_DIR` is set, point it at the same build. OpenCTI
generates each kernel from Python on the laptop and records a separate H20
compile and numerical verdict for each case. Select **ai optimization** in
the dashboard's **Campaign** menu or open the exact run link printed by the
command. Review the first result before approving it as the campaign baseline.

## 2. Stage a CUDA GEMM unit manually

Get the CUDA/H20 fixture from the test maintainer. The validated demo uses `gemm_driver.cu` for the host-side driver and CPU reference, and `selected.cu` for the generated GPU kernel. Keep both CUDA files and the launcher in the test unit:

```text
gpu_test/
└── CUDA/h20/
    ├── tmconfig
    └── Src/
        ├── gemm_driver.cu
        ├── run_h20_gemm.sh
        └── selected.cu
```

For Test Manager discovery, set `CTI_GROUPS` to the local `gpu_test` root and use `SELECTIONS=CUDA/h20`. This walkthrough submits the executable directly through the reservation CLI. The demo stages the timed `Makefile.CTI` from this checkout. It builds both sources and creates an empty `compare.results` after the numerical check passes.

Run these commands from your OpenCTI checkout. Substitute the profile and paths supplied by your site. These commands assume a staging path without spaces and a pre-existing staging root.

```sh
CLI=./tools/cti-gpu
PROFILE=h20-pilot
CTI_GROUPS=/absolute/local/path/to/gpu_test
STAGING=/absolute/remote/staging/root
SRC="$CTI_GROUPS/CUDA/h20/Src"

"$CLI" --host opencti-h20 list --profile "$PROFILE"
ssh opencti-h20 'test -x /usr/local/cuda/bin/nvcc && command -v make'

ID=$(python3 -c 'import uuid; print(uuid.uuid4())')
WORK="$STAGING/gemm-$ID"
ssh opencti-h20 "umask 077; mkdir -- '$WORK'"
scp "$SRC"/gemm_driver.cu "$SRC"/selected.cu "$SRC"/run_h20_gemm.sh \
  validation/h20-pilot/Makefile.CTI "opencti-h20:$WORK/"
ssh opencti-h20 "umask 077; cat > '$WORK/launch.sh' && chmod u+x '$WORK/launch.sh' '$WORK/run_h20_gemm.sh'" <<'LAUNCH'
#!/bin/sh
export NVCC=/usr/local/cuda/bin/nvcc
exec ./run_h20_gemm.sh
LAUNCH
printf 'Reservation ID %s\n' "$ID"
```

Update the toolkit path in both commands if the site uses a different installation. The demo targets `sm_90`.

## 3. Submit and verify

During the approved window, submit the staged launcher. The pilot profile reserves the whole eight-GPU node, and this demo uses one GPU.

```sh
"$CLI" --host opencti-h20 submit --profile "$PROFILE" \
  --reservation-id "$ID" --work-dir "$WORK" --time-minutes 5 -- "$WORK/launch.sh"

"$CLI" --host opencti-h20 get --profile "$PROFILE" "$ID"
```

Save the ID and repeat `get` until the state is `completed`, allocation is `released`, and the Slurm exit code is `0`. If SSH drops after submission, query that same ID. If you retry submission, reuse the same ID and identical job arguments.

Download the stdout and stderr paths returned by `get`, along with the success marker. Replace the example job ID below with `slurm.job_id` from the response.

```sh
JOB_ID=12345
RESULTS="./gemm-results-$ID"
mkdir -p "$RESULTS"
scp "opencti-h20:$WORK/slurm-$JOB_ID.out" "$RESULTS/stdout.log"
scp "opencti-h20:$WORK/slurm-$JOB_ID.err" "$RESULTS/stderr.log"
scp "opencti-h20:$WORK/compare.results" "$RESULTS/compare.results"
grep -F 'PASS: 16384 FP32 results match the CPU reference' "$RESULTS/stdout.log"
test -f "$RESULTS/compare.results" && test ! -s "$RESULTS/compare.results"
grep -E '^(compile|execution)_wall_seconds=' "$RESULTS/stdout.log"
```

The compile time measures the `nvcc` invocation. The execution time covers the full GEMM program, including CUDA setup and CPU validation. One H20 validation run recorded 2.032 seconds for compilation and 3.253 seconds for execution.

## Run tests and review results in your browser

If the submit host is also the compute node, you can stage, submit, and collect results in one command. Run it during the approved window instead of the manual staging and submission steps above.

```sh
./validation/h20-pilot/run-cti-test.sh --host opencti-h20 --profile h20-pilot \
  --groups /absolute/local/path/to/gpu_test --node h20-01 \
  --staging /absolute/remote/staging/root --unit CUDA/h20 --open
```

To run more tests, repeat `--unit` with another path relative to your test root. Each additional unit needs a `tmconfig` beside `Src/`, and a `Src/run-cti-test.sh` launcher. The launcher runs from the staged directory and should exit nonzero on failure and create an empty `compare.results` on success. Keep build artifacts out of `Src/`. Units run sequentially and each gets its own whole-node reservation.

Add `--case gemm` to run just that case within the unit.

Use `--nvcc /absolute/path/to/nvcc` to override the default CUDA toolkit path. If the command is interrupted before release, use the printed resume command to finish collecting the same attempt.

The staged runner saves a standalone H20 results page with verdicts, Slurm states, timings and log links. Use the post-build workflow above to publish results to the native Run matrix. Reopen the standalone page from the saved results:

```sh
./validation/h20-pilot/run-cti-test.sh --report-only --open
```

The page and logs are under `~/opencti-h20-results`. Use `--results DIR` for a different local directory.

## View and refresh H20 usage

On a site where the SSH submit host is also the H20 compute node, refresh the usage snapshot and open the results page:

```sh
./validation/h20-pilot/run-cti-test.sh --report-only --usage \
  --host opencti-h20 --partition h20 --open
```

Replace `h20` with the Slurm partition for your site if it differs. Select **H20 usage** on the page to see running and queued jobs with their submitters, seven-day submission counts by user and state, and current GPU compute processes. The counts reflect the Slurm records visible to your account. The GPU table uses process cgroups to indicate Slurm association. A process with no Slurm job cgroup may be using a GPU outside Slurm.

The page shows when the snapshot was collected. Rerun the command to refresh it. The command reads scheduler and GPU data without submitting jobs. Use `--report-only --open` to reopen the saved snapshot without SSH.

## Start with your own compiler and tests

Pick one CPU test and one GPU test you already know should pass. Have the compiler build, input files, usual commands, and expected results ready.

1. Install OpenCTI on the machine that will host the dashboard. Use the same OpenCTI results store for CPU and GPU submissions.
2. Register the CPU test with the Docker image that contains your compiler. The test packet gives OpenCTI the compiler path, test inputs, and expected output.
3. Register the GPU test with the site's H20 launch configuration. The browser selects the H20 machine and CUDA toolkit. If your compiler emits CUDA, the GPU test uses that output or runs your compiler as part of its registered script.
4. Open Submit tests. Select your CPU target, compiler, and test, then click Submit run. Repeat for the H20 target.
5. Click View run in Run matrix to track each submission. Open Results to inspect the tests and logs. After both smoke tests pass, register the rest of your tests and use Save as group for repeat runs.

### Install OpenCTI

Run this once on the machine that will host the dashboard. It downloads OpenCTI and creates the results store in `~/opencti-live`.

<!-- copy-command -->
```sh
(opencti_setup=$(mktemp) && trap 'rm -f "$opencti_setup"' EXIT &&
  curl -fsSL https://raw.githubusercontent.com/open64-compiler/opencti/master/tools/setup-opencti -o "$opencti_setup" &&
  python3 "$opencti_setup" --install-dir "$HOME/opencti-live")
```

Register the CPU test in `~/opencti-live/state` and save the H20 launch configuration as `~/opencti-live/h20.json`. [CPU and H20 registration examples](web-dashboard-quickstart.md)

### Start the dashboard

Once both tests are registered, paste this into Terminal. Keep Terminal open and visit `http://127.0.0.1:8765/launch` in your browser.

<!-- copy-command -->
```sh
opencti="$HOME/opencti-live"
(cd "$opencti/checkout" &&
  python3 -B -m cti.serve --state-dir "$opencti/state" --port 8765 \
    --enable-launcher --enable-replay --h20-launch-config "$opencti/h20.json")
```

## Replay a failed H20 attempt from Results

Open a failed H20 attempt in **Results** and choose **Replay** under **H20 replay**. OpenCTI queues a fresh Slurm reservation against the original approved target. Follow **View submission** to track the new attempt in the Run matrix. The original attempt and its evidence stay available.

If **Replay** is disabled, the checklist shows which baseline or required input files are unavailable, whether the worker launcher is missing, or whether live H20 submission is unavailable for this store or profile. Open a secondary results store as the dashboard's primary store to submit from it. If the capture predates baseline declarations and has no saved declaration, register the baseline and capture a new original attempt. Restore damaged artifacts from a verified copy of the same store before retrying.

The dashboard accepts only a replay request ID. It uses the stored launcher, packet, and original configured route. Live submission requires an enabled H20 launch configuration on the primary store.

## Verify cancellation and failure replay

Run the offline acceptance checks from the checkout on your MacBook:

```sh
python3 -B -m unittest -v validation.phase5.test_slurm_acceptance
```

The checks exercise the OpenCTI provider, reservation journal, Slurm adapter, staging worker, and result store. Requests and transfers stay local. The fixture supplies Slurm command and CUDA tool responses while the worker starts real local processes. The suite verifies cancellation before dispatch, a cancellation request against a running job, collection of its available output after terminal accounting, and a subsequent passing submission. It also verifies separate case results for a multi-test selection and two independent replays of a comparison failure after the original staging directory and source are removed. An edit in the first replay leaves the second replay and the original evidence intact.

The checks use the same per-test attempt and digest-backed artifact manifest as the [dTM pilot](dtm-native-pilot.md). The Slurm manifest includes the reservation, available logs, and workload artifacts. The plan associated with that attempt pins the staged input packet and worker launcher by digest. Include every file the launcher requires under `inputs`. Mark the original comparison reference files with `baseline_inputs`, or use `--baseline-input` when preparing a case with the CLI. If the reference is embedded in a captured source or script, declare that file as a baseline input. OpenCTI checks every declared file's bytes and executable flag against the captured inventory and verifies both stored object digests when preparing a replay and before contacting Slurm to submit it. A cancelled attempt can have verified logs and partial output without a result or comparison file.

From the GPU-connected computer, use the same OpenCTI result store that received the H20 submission, or a copy containing its verified attempt and pinned objects. Use an approved H20 profile, a test that remains active long enough to cancel, and a separate approved case that produces a repeatable comparison failure. Use **Submit tests** or the [Slurm provider](execution-providers.md#lifecycle-operations) to submit. Use separate tickets when you want to cancel one case independently. Read each child's `run_key` from the `jobs` array at `/v1/test-launch/submissions/<ticket>`.

```sh
python3 -B -m cti.remote_gpu --state-dir "$state" cancel "$cancel_key"
python3 -B -m cti.remote_gpu --state-dir "$state" poll "$cancel_key"
```

Poll until the reservation is cancelled, its allocation is released, and collection has retained the available evidence. If the case completed before cancellation took effect, use another deliberate long-running attempt. On the same approved H20 profile, collect the separate failure, then prepare and submit a fresh reservation from its retained inputs. An older attempt with no captured baseline declaration remains available for inspection. To qualify a replay, run a new original attempt with the baseline declared. Restore missing or corrupt objects from a verified copy of the same store before retrying. Use a new replay key each time.

```sh
python3 -B -m cti.remote_gpu --state-dir "$state" wait "$failure_key"
python3 -B -m cti.remote_gpu --state-dir "$state" replay "$failure_key" "$replay_key"
python3 -B -m cti.remote_gpu --state-dir "$state" submit "$replay_key"
python3 -B -m cti.remote_gpu --state-dir "$state" wait "$replay_key"
```

For the deliberate mismatch, a collected result of `failed` with `DiffPgmOut` makes `wait` exit 1. Compare the verdict and retained comparison artifacts for the original and replay in **Results**. The offline check covers the controller and evidence behavior. Live Slurm allocation, GPU execution, and hardware replay remain for the GPU-connected computer.
