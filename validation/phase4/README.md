# Native Open64 DSL qualification

Phase 4 uses the same plan, attempt, artifact, and replay contracts as the
native CPU harness. A DSL packet includes a versioned manifest with explicit
tool arguments, source files, target, phase outputs, and any expected
diagnostics or numerical oracle files. The regular dashboard displays the
result tag, target, phase outcomes, and retained artifacts.

The qualified local worker is Linux/amd64. It runs Open64 DSL frontend and
lowering, structural IR checks, code generation, and host numerical
verification. A CUDA target can generate and inspect CUDA locally. GPU
execution and GPU replay require the Phase 5 remote worker qualification.

## Run a DSL packet

Use an uncompressed tar with `dsl.json` at its root. A case named `example`
in unit `Open64` has its work inputs under
`groups/DSL/Open64/Src/example/`. Put read-only dependencies and reference data
under `dependencies/`. A command argument written as
`@dependency:reference/result.json` resolves to the same read-only file
during execution and replay. A phase's declared outputs must be fresh,
nonempty regular files.

```json
{
  "schema": "opencti.open64-dsl/v1",
  "unit": "Open64",
  "cases": [
    {
      "name": "example",
      "target": "linux/amd64",
      "inputs": ["model.py"],
      "phases": [
        {
          "name": "frontend",
          "commands": [["torch2whirl", "model.py", "--backend", "native", "--output", "model.B"]],
          "outputs": ["model.B"]
        },
        {
          "name": "inspect-ir",
          "commands": [["ir_b2a", "-st", "-src", "model.B", "model.ir.txt"]],
          "outputs": ["model.ir.txt"]
        }
      ]
    }
  ]
}
```

The supported phase order is `frontend`, `lower`, `inspect-ir`, `codegen`,
`compile`, `run`, and `compare`. A runtime correctness check requires a compare
phase and an `oracle` array naming retained dependency files. Comparison exit
status 0 means match, 1 means mismatch, and other nonzero statuses mean
comparison failure. A final compiler phase can require a literal
`diagnostic.stderr_contains` and an optional `diagnostic.exit_code`.
Compiler diagnostics and observed process termination remain separate fields.

Resolve the packet against a full local image ID. Use the returned plan ID
to prepare a run, then dispatch it by its run key.

```sh
python3 -B -m cti.native_catalog --state-dir "$state" resolve --archive "$packet" --image "$image"
python3 -B -m cti.native_catalog --state-dir "$state" prepare "$plan" --run-key first-dsl
python3 -B -m cti.native_harness --state-dir "$state" run first-dsl
python3 -B -m cti.serve --state-dir "$state" --port 8765
```

Open the numerical mismatch in the dashboard and choose **Download replay
bundle**. After shutting down the dashboard, open the archive with the pinned
Docker image available locally:

```sh
tools/cti-session --state-dir "$sessions" open --bundle "$bundle" --no-attach --json
tools/cti-session --state-dir "$sessions" phase SESSION_ID compare
```

The comparison returns exit status 1 for the retained mismatch. The bundle
supplies the saved sources, intermediate IR, phase recipes, and read-only
reference inputs.

## Build and qualify the worker

`build_runtime.py` packages existing Linux Open64 compiler and frontend build
products, the frontend Python source package, and a local CPU PyTorch tree.
The base image supplies GCC and the matching Python ABI. The build runs
with networking disabled and records the base ID, staged file hashes, and
resulting image ID. The tool accepts a separate `--lowerer` when that artifact
comes from another recorded local build.

```sh
python3 -B validation/phase4/build_runtime.py \
  --base "$cached_base" --build "$open64_build" --native-build "$native_build" \
  --source "$open64_source" --pytorch "$cpu_pytorch" \
  --tag opencti-phase4:local --receipt "$output/runtime.json"
python3 -B validation/phase4/acceptance.py --image "$image" \
  --gemm-source "$HOME/gpu_test/CUDA/h20/Src" --output "$output/acceptance"
```

The acceptance runner uses headless Chromium through Playwright. Set
`CTI_PLAYWRIGHT_MODULE` and `CTI_CHROME_PATH` for a local Chromium installation
when they differ from the repository defaults. It generates fresh MLA WHIRL
from the retained Python source, lowers and inspects it, compiles emitted C,
and checks seven CPU inputs against the retained FP64 references. It also
checks an expected compiler rejection, a mismatched diagnostic, a controlled
numerical mismatch, and OpenPy GEMM CUDA emission. The retained FT19 record is
imported for inspection with its original diagnostic and observed process
signal recorded separately.

The browser inspects the failed comparison and downloads its bundle. The runner
shuts down the dashboard, relocates the original packet and store, reopens the
downloaded bundle with the pinned image, and independently replays all seven
numerical phases. It verifies the expected mismatch, the read-only oracle, and
the unchanged original result history.
