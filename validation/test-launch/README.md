# Submit tests from OpenCTI

The one-command laptop demo includes **Submit tests** with the **Demo laptop** target, a saved **AI Optimization** group, and simulated baseline and candidate results. Start there to practice submitting tests and opening the Run matrix. [Demo walkthrough](../../doc/guide/installation.md#practice-submitting-tests)

Enable live **Submit tests** on the laptop's loopback dashboard. Use the same writable state directory for submissions and the Run matrix. Existing result stores can be added with `--overview-source 'LABEL=/absolute/path/to/store'`.

```sh
python3 -B -m cti.serve --state-dir "$state" --enable-launcher --enable-replay
```

Open the printed address followed by `/launch`. Choose a **Target machine** and **Compiler version**, then tick the boxes beside test names or group names. Small groups show their individual tests by default. Use **Show tests** to expand larger groups. **Filter tests** is optional. A submission runs on one selected machine. Run the same tests again with a different machine to compare platforms. The available compiler builds and tests follow the selected target. Use **View run in Run matrix** to see queued, running, and completed jobs as they update. Completed results appear in the regular group history. A purple pass count opens regressions from comparable runs. The **Results** link opens the attempts and their retained evidence.

Use **Filter by name** to find a case by filename, test ID, or group.
**Availability** defaults to **All tests**. Select **No runnable worker** to
find cases without an eligible worker configuration. Their checkboxes stay
disabled and the reason appears under the test name.

## Save a named test group

Check tests from one or more catalog groups, choose **Save as group**, enter a name, and select **Save group**. The new group appears under **Saved test groups** and is available when you reopen the page. Check its name to select all its tests. The page shows how many members are runnable for the chosen machine and compiler. Saving records the selection in the dashboard's state directory.

## Linux compilers and options

The **Local Linux worker** runs Docker on the machine hosting the laptop dashboard. Pin one or more approved OpenCTI test packets to immutable compiler image IDs. See the [native packet guide](../phase3/README.md) and [DSL manifest guide](../phase4/README.md).

```sh
python3 -B -m cti.native_catalog --state-dir "$state" resolve \
  --archive "$packet" --image "$image" --native-only
python3 -B -m cti.serve --state-dir "$state" --enable-launcher --enable-replay \
  --compiler-label "$image=Open64 development build" \
  --launch-preset "Release options=$plan_id"
```

Use the plan ID from the resolver. Omit `--native-only` for a DSL manifest or qualified application plan. Repeat `--compiler-label` for additional compiler builds. Repeat `--launch-preset` to add named configurations. A preset can cover several groups by using the same name for several retained plans. A retained plan can come from the writable store or an additional results store.

Use **Optimization** and **Extra compiler flags** for overrides supported by the selected native regression, application, or CUDA recipe. Native application wrappers receive the flags through their existing make contract. The local flag field accepts debug and common optimization toggles such as `-g` and `-fno-inline`. DSL and script recipes use their pinned commands. Resolve additional plans and give them different preset names to select those options in the browser.

## Java dTM on local ARM64 Docker

Follow the [Java dTM provider guide](../../doc/guide/dtm-native-provider.md) to start the isolated scheduler and enable the target. Register the same approved ARM64 regression packets as for Local Docker. The Run matrix links the dTM submission to its native result, cancellation, and replay actions.

## H20 target machines

Use the deployed SSH gateway with an approved Slurm profile and shared staging path. Give each machine its own name and a profile whose Slurm `node` setting pins the intended worker. The allocation checks the Slurm node name, eight NVIDIA H20 GPUs, and their CUDA capability before running the workload. Separate profiles can use one shared submit host.

Write a private JSON file outside the checkout and set its permissions to `0600`. This example enrolls an existing CUDA GEMM launcher and uses a versioned toolkit path. Replace the SSH alias or `ssh://user@host:port`, Slurm node, profile, staging path, local source path, and toolkit path with approved site values.

```json
{
  "schema": "opencti.h20-launch/v1",
  "default_machine": "h20-lab",
  "machines": {
    "h20-lab": {
      "label": "H20 lab",
      "host": "opencti-h20",
      "node": "h20-01",
      "profile": "h20-pilot",
      "staging": "/home/runner/opencti-pilot",
      "minutes": 5,
      "toolchains": {
        "cuda-13": {
          "label": "CUDA Toolkit 13.0",
          "nvcc": "/usr/local/cuda-13.0/bin/nvcc"
        }
      }
    }
  },
  "tests": {
    "CUDA/h20/gemm": {
      "source": "/absolute/path/to/gpu_test/CUDA/h20/Src",
      "entry": "run-cti-test.sh",
      "inputs": ["run-cti-test.sh", "Makefile.CTI", "gemm_driver.cu", "selected.cu", "tests/gemm/case.mk"],
      "baseline_inputs": ["gemm_driver.cu"],
      "argv": ["gemm"],
      "targets": {"h20-lab": ["cuda-13"]}
    }
  }
}
```

Test IDs identify stable suite, unit, and case names. Existing `CUDA/` and `H20/`
IDs continue to work. A new recipe can use its own suite name. The `targets`
binding, validated against configured machines and toolchains, makes that recipe
eligible for the selected worker.

Set the optional `default_machine` to show a registered H20 machine's tests as soon as the page opens. Register additional machines under `machines` and list the allowed toolchain IDs for each under a test's `targets`. Each entry receives the pinned `NVCC` path and the selected optimization and flags through `NVCC_APPEND_FLAGS`. Supported CUDA flags include `-lineinfo`, `-G`, and `--use_fast_math`. Set `"allow_overrides": false` on a test that requires its original flags. Declare any additional output files in the optional `artifacts` list. An executable launcher must create an empty `compare.results` after validation succeeds. See [the H20 worker contract](../phase5/README.md) for failure markers and replay.

```sh
chmod 600 "$h20_config"
python3 -B -m cti.serve --state-dir "$state" --enable-launcher --enable-replay \
  --h20-launch-config "$h20_config"
```

Each selected H20 case receives its own reservation. OpenCTI tracks the saved Slurm job and retains its evidence in the same local Run matrix. Resume the dashboard against the same store to continue monitoring pending submissions. Stop accepting new H20 submissions by omitting the H20 configuration on the next server start. Previously accepted jobs keep the route and inputs saved when they were submitted.

The browser H20 path runs the registered CUDA launcher. The [Open64-to-CUDA quickstart](../../doc/guide/h20-gemm-quickstart.md) also covers producing CUDA from OpenPy sources before staging.

## Verification

```sh
python3 -B -m unittest discover -s validation/test-launch -p 'test_*.py'
```

For the unavailable-case browser check, start a live-capable dashboard with a
read-only copy of the retained RISC-V results registered as an overview
source, with no RISC-V SSH configuration and at least one qualified local
plan. Run `node validation/test-launch/availability.cjs BASE_URL`.
The check only browses Submit tests and All tests through the loopback
dashboard. After registering the example through the
[local compile-only guide](../../doc/guide/riscv-regression.md#compile-a-retained-case-locally),
run `node validation/test-launch/compile-only.cjs BASE_URL` to submit it in
an isolated store and verify the RISC-V ELF object, assembly checks and
compile-only result without an SSH worker.

The integration check exercises two simulated H20 machines, authorization, route and flag pinning, idempotent retries, Slurm progress, and result collection. To verify a real Linux run, start a disposable launcher as above and run `node validation/test-launch/browser.cjs BASE_URL IMAGE_ID TEST_ID OUTPUT_DIRECTORY` with a passable native regression test. Set `CTI_PLAYWRIGHT_MODULE` and `CTI_CHROME_PATH` if using a separate Playwright installation and browser.

## Provider and profile ownership

The dashboard uses catalog machine descriptors to display labels, platform,
status, flag guidance, and optional prerequisite or submission actions. The
server composes provider catalogs and keeps authenticated routes in place.
H20 retains its existing web queue and remote Slurm contract. The SSH RISC-V
provider retains its separate durable job journal. A provider's catalog cannot
grant execution on a results-only service.

The bundled H20 profile owns the qualified GPU model, compute capability, and
device count. The worker checks that profile in the allocation and captures
observed GPU and CUDA details. Private configuration still owns the host, node,
reservation profile, staging directory, and selected toolchain. The Docker
provider owns the local engine and image platform checks. The existing Open64
worker profiles own the compiler preflight command, version format, and tool
requirements. A compiler label comes from registration or falls back to the
pinned image digest. The DSL harness owns the mapping from qualified targets to
allowed test phases.

Existing target IDs, profile IDs, command-line flags, operation URLs, and
pinned run artifacts keep their meaning. Adding another qualified profile
requires a provider and harness combination that can enforce its declared
capabilities.
