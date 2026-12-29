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

## Register a Python-only C regression suite

B06 qualifies one C regression suite on native Linux Docker. The operator puts
a reviewed **regression-suite.json** at the root of the input packet and resolves
the packet with **cti.native_catalog resolve --native-only --archive … --image …**.
Use the worker's full Docker image ID. Keep ordinary suite discovery and
selection in **run.opt** and **tmconfig**. The selected cases must all belong to
the one declared unit. The registered worker supplies Python, a shell, tar,
diff, cmp and the named C compiler. Dashboard submissions use that pinned
compiler and the suite's preset options.

```json
{
  "schema": "opencti.regression-suite/v1",
  "unit": "Regression/DeclaredC",
  "worker": {"platform": "linux/arm64", "compiler": "/usr/bin/gcc"},
  "cases": {
    "run.c": {
      "pre_compile": {"script": "generate", "outputs": ["generated.h"]},
      "auxiliary": ["helper.c"],
      "post_run": {"script": "note-result", "outputs": ["post-run.txt"]},
      "output_filters": ["strip-prefix", "normalize-value"]
    },
    "diagnostic.c": {"diagnostic": {"baseline": "diagnostic.err", "exit_code": 1}}
  }
}
```

- Put hook scripts, filters, and auxiliary C sources in the unit's **Src**
  directory. Helpers are executable regular files with a supported shebang
  (**/bin/sh**, **/bin/bash**, or **/usr/bin/python3**). Hooks run in the case
  directory and must create the declared nonempty files. Pre-compile hooks
  declare generated headers. The auxiliary build follows the pre-compile
  hook and its objects are linked into the test. The post-run hook executes
  before output comparison.
- Each filter receives the filename from the previous stage and writes the
  next stage to standard output. The raw output, intermediate files and diff
  are retained. Native diff compares the last stage against the pinned master.
- Put a diagnostic baseline in the unit's **Masters** directory. A diagnostic
  case has one primary compile. The expected nonzero exit and exact stderr
  bytes must both match. A successful compile, a different diagnostic and a
  compiler crash have distinct result tags. Pin the compiler version and locale
  so the exact stderr expectation is reproducible.
- Missing declared inputs block resolution. Archive each helper's inputs and
  choose an image that supplies its interpreter and tools. Suite helpers
  execute as trusted suite code inside the isolated Docker worker.

The saved replay scripts preserve the preparation and auxiliary build in the
compile sequence and the post-run hook in the run sequence. The original
output or diagnostic baseline is mounted read-only. The [B06 fixture and result](../../validation/regression-suite/README.md)
show the test cases and reproduction commands.

### Review a baseline proposal

Use the local store containing a verified native output or diagnostic
mismatch. The proposal reports the observed artifact and candidate digest,
the original master and digest, and the attempt and plan IDs. Inspect the raw
or filtered output or the diagnostic in Results before approving. For an
ordered filter chain, the candidate is the final filtered output. A diagnostic
proposal requires the existing expected compiler exit.

```sh
python3 -m cti.baseline_review --state-dir STATE propose ATTEMPT --author AUTHOR
python3 -m cti.baseline_review --state-dir STATE approve PROPOSAL \
  --expected-old OLD_DIGEST --reviewer REVIEWER
python3 -m cti.native_catalog --state-dir STATE prepare APPROVED_PLAN_ID
```

Run the returned run key with the native harness. Approval checks the reviewed
old digest and source-plan revision before publishing a new pinned plan. A
competing approval requires review from the new plan. The original Results
entry and replay still use the original master. In a registered regression
suite, a non-diagnostic case can explicitly set **allow_overrides** to **true**
to enable the dashboard's bounded compiler options.

### Capture compiler crashes

For an approved isolated regression worker, set **core_mib** to **1** or
**2** in the suite's worker declaration. The worker checks whether Linux is
configured to write the core locally before enabling the bounded limit for
compiler phases. Results show the signal, compiler executable fingerprint
and pinned image, plus an artifact name or the reason the core is unavailable.
The core may be incomplete if the kernel's write reaches the bound. Precise
symbolization requires debug symbols for the matching executable and libraries.
Treat cores as private artifacts because they may include process memory.

### Profile-guided C regression

Register **"pgo": "gcc-v1"** as the case's only extension. Use a pinned
GCC image, one C source named for the case stem, and a checked executable run
with a runtime master. The existing run arguments are used for both training
and final verification. The suite fixes its compiler options. The
qualification uses GCC 13.3 on Linux ARM64. Select another compiler or expand
the profile contract only after repeating the checks for that configuration.

The worker instruments and links, trains to produce a case-local **.gcda**,
saves the instrumented binary and object, rebuilds with that profile, then runs
and compares the optimized program. The use compile treats missing or
incompatible profiles as errors. The retained results include the training
output, generated profile, both executables, scripts and original master.
Results use the **profile-guided** comparison scope.

Open a private session to run the saved **compile.sh** and **link.sh** using
the captured profile. Running the session's full compile sequence first
recreates that profile in the private workspace. The original evidence remains
available for other sessions.

### Declare a specialist oracle's tools

Keep the specialist command and expected output with the suite owner. A
registered case can declare **tools** as a list of canonical absolute paths
inside its pinned worker image. Resolution and dispatch check those
executables, and the session lists them as replay prerequisites. The hook
supplies the command, arguments and normalization. The case retains its raw
tool output and compares a stable report against its frozen master.

The [qualification fixture](../../validation/cutover-b11-b13/README.md) uses
GNU readelf to inspect an actual GCC-built executable and checks one named
DWARF subprogram. It retains the raw debug dump, the normalized observation and
the exact expected result. Use the same boundary to qualify an active vendor,
simulator, ABI or metric tool when its owner supplies an approved fixture and
worker. Licensed inputs, notification delivery and production archive
conversion stay with the corresponding site owners.
