# Native harness contracts

[Documentation home](index.md)

Keep the harness that defines the test separate from the worker that executes
it. OpenCTI preserves the existing regression, application, script and DSL
adapters. Their phase sequences and success criteria differ. The common
boundary is the retained recipe and the evidence it produces.

## What each adapter owns

| Adapter | Inputs and phase contract | How OpenCTI interprets the result |
| --- | --- | --- |
| Compiler regression | A resolved case, sources, auxiliary files, options, and any pinned output master. The adapter selects compile, link, run and compare according to the case. Early retained plans without a driver still select regression. | The configured exit policy and comparator determine the verdict. Native diff exit 1 means output mismatch. A required missing master reports an incomplete comparison. |
| Application | Application source and its make wrapper. The adapter invokes compile and validate, or the registered run hook, with the existing make values. | Validation must return zero and create a fresh empty `compare.results`. An absent or nonempty marker fails validation. A marker left by compile cannot satisfy validate. |
| External script | The registered case, invoker, auxiliary files, and optional master. Enumeration and invocation use the suite's script contract. | The invoker's raw return code and streams are retained. The configured exit policy and optional output comparison determine the verdict. |
| Open64 DSL | The versioned DSL manifest declares ordered phases, allowed tools, outputs, and any required oracle. Target capability determines which phases are available. | Declared diagnostics, output requirements and oracle checks determine the verdict. A matching expected diagnostic can pass with a nonzero compiler exit. |

See [adding tests](adding-tests.md) for suite layouts and [worker readiness](worker-readiness.md)
for differences between a qualified harness and an available worker.
The RISC-V GCC screen retains its site-owned regression recipe. H20 uses a registered launcher and comparison contract. Their SSH and Slurm providers handle connection, allocation, and collection. For a new harness, register its preparation, commands, and comparison policy before qualifying compatible workers.

## What the shared worker owns

- The plan pins the input archive and worker image. The adapter constructs the
  ordered argument vectors, effective environment, time limits and comparator
  policy. Native plan validation and dispatch use the same adapter lookup.
- Docker and the Java dTM pilot accept phase returns through the same verifier. It checks the dispatched recipe digest, command sequence and evidence archive. Each controller owns its job identity and cancellation handling. The dTM pilot uses the native regression recipe without involving Docker-specific dispatch logic.
- The worker materializes inputs in the attempt's workspace and records step
  status, streams and observations. The controller checks the recipe and archive
  digests and the observed phase order before acknowledging a captured return.
- The dashboard shows the recorded verdict. For an attempt with replay
  prerequisites satisfied, the session opens private copies of the captured
  inputs, commands and environment. A manual phase command is useful for
  debugging. The saved verdict also includes the harness's output and
  expected-failure rules.

Missing outputs, unsupported drivers and unavailable dependencies must be
reported explicitly. Reuse the existing [evidence preservation rules](immutable-evidence.md)
for each adapter. An unqualified dependency closure leaves the evidence
available for inspection.

## Qualifying a new adapter or moving an existing suite

For each suite, choose representative passing and failing cases before changing
its harness or routing. Compare phase ordering, effective options, raw exit and
signal behavior, expected rejections, and the actual comparison oracle.
Check missing dependencies and partial results as separate cases.
Then open a captured failure in a fresh session and confirm the source,
commands and original baseline are usable. Verify both the dashboard and
standalone inspection workflows. Keep the existing route for suites whose
replacement has not passed those checks.

Use the contract fixtures for the current adapters:

```sh
python3 -B -m unittest discover -s validation/harness-contracts -p 'test_*.py'
```

The fixtures simulate compiler and invoker responses while exercising actual
local recipe generation, staging, verdict interpretation and artifact
collection. They cover a regression mismatch and missing master, an
application's stale marker, a scripted failure with raw exit status, and a
DSL expected diagnostic. Live compiler, wrapper and debugger qualification
still uses the appropriate worker and suite acceptance fixtures.
