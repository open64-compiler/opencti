# Preserve evidence when rerunning, promoting a baseline, or debugging

[Documentation home](index.md)

An OpenCTI attempt records what was actually run and compared. Its retained
inputs, captured outputs, baseline and verdict remain tied to that attempt.
A new experiment can use different inputs or produce a different result.
Keep that experiment under its own identity.

## Read the evidence contract

The **Preservation and replay** section in Results shows the harness when recorded, source inputs, commands, environment, original comparison baseline, dependencies, and replay capability. The artifact list contains the bytes captured for the attempt. The same information is available in the \`evidence\` field at \`GET /v1/attempts/{id}/preservation\` under \`opencti.attempt-evidence/v1\`. A reference with location \`packet\` names data inside a pinned packet. Its digest identifies the packet.

A private debugging session restores the captured layout and saved environment into a new workspace. A provider replay submits the pinned inputs to a fresh allocation and retains a separate result. Inspection-only attempts can have verified logs and source without the dependency closure or environment required for replay. The contract marks unrecorded roles explicitly, including on older attempts. H20 records declared CUDA settings and collected GPU evidence. An SSH inspection capture can retain a source and recipe identity with the worker environment listed as unrecorded.

## Rerun with the original inputs

For a native run, keep the original plan ID. Prepare a new run key with
`--rerun-of` and execute the new key. Using the same submission key is a retry
of the original submission. It is not a new attempt.

```sh
python3 -B -m cti.native_catalog --state-dir /absolute/results prepare \
  ORIGINAL_PLAN_ID --run-key retry-001 --rerun-of ORIGINAL_RUN_KEY
python3 -B -m cti.native_harness --state-dir /absolute/results run retry-001
```

The native harness works from the retained plan and input packet. Each new
attempt has its own work location. An H20 replay similarly pins the original
packet under a new run key. A new RISC-V submission preserves the original
attempt ID in its results, including when preflight stops before compilation.
A change to the approved recipe belongs to a new attempt.

## Promote a baseline for future runs

For saved Classic comparison failures linked to verified native evidence, use the [React promotion review](scheduling.md#promote-a-saved-output-baseline-in-react) to stage one case or [several cases from the same run](scheduling.md#promote-several-baselines-from-a-saved-classic-run). Select that generation explicitly when resolving a fresh plan with the reviewed sources and original masters. For filtered output, include the recorded executable filters and preserve their order. For a diagnostic baseline, retain the reviewed [compile](scheduling.md#promote-a-compiler-diagnostic-baseline) or [link](scheduling.md#promote-a-linker-diagnostic-baseline) phase, baseline path and expected rejection exit. The review stages the exact archived bytes used by the native comparison.

1. Review the proposed expected output or oracle in the test repository,
   using the site's normal Git review process.
2. Commit the new baseline there. Build a new input packet from that revision
   and resolve a new plan. Use that plan for new runs that should compare
   against the promoted baseline.
3. Inspect the old attempt's original baseline from its detail page or replay
   bundle. The original plan still refers to the old bytes. If the purpose
   is to compare under the new baseline, submit the new plan as a fresh run.

The results store keeps a separate baseline identity for different bytes.
A promotion cannot move an existing attempt's baseline pointer, including
the native baseline and DSL oracle references. A run against a different
baseline is a different comparison. The old failure remains visible.

## Debug from a private copy

Open the attempt's Terminal session from the dashboard or open its retained
bundle with the [session CLI](debugging-sessions.md). Each fresh session
restores independent writable source and work volumes as declared by the
capture. Replay baselines and dependencies declared read-only remain read-only
in Docker. Native attempts retain the resolved executable prerequisites from the recipe. The saved compile group can replay setup, auxiliary builds, profile generation, compilation and linking in recorded order. Restored source entries retain saved executable permissions. Attach to the same session ID to continue editing, or open another
from the original capture to get a clean copy. An exported edited workspace is
a separate derivative.

OpenCTI checks the container's actual mounts on creation and reconnect.
The only host bind is the private launcher directory, mounted read-only.
A writable baseline, a volume backed by an external host directory, or an
unexpected mount prevents attachment. Files in the original capture and
results store are never used as writable session mounts.

## Recovery and retention

The store accepts new observations and permits a partial collection to fill
missing files. Once a file's digest is published, collection cannot swap or
remove those bytes from that attempt. A verified manifest and its acknowledgement
are fixed. Live worker observations and separate triage annotations can still
change. The write checks apply to new transactions on existing stores.
Recovery replays the previously committed journal.

The explicit retention command is the path for deleting eligible evidence.
It preserves original attempts in the same store while a protected rerun or
active submission depends on them. Imported archives in a secondary store
have their own retention lifecycle. Back up the appropriate stores before
pruning. These checks protect the OpenCTI write and session paths. Protect
the underlying store and Docker daemon with the normal account permissions.

## Verification

Run the isolated acceptance checks from the checkout:

```sh
python3 -B -m unittest discover -s validation/evidence-integrity -p 'test_*.py'
```

The checks resolve native plans with old and promoted masters, compare the
retained packets, try to replace captured evidence, complete a partial
manifest, and simulate Docker mount validation. A filesystem fixture also
materializes two independent debugging workspaces from one archive and edits
one copy. The fixtures do not launch a live Docker session or invoke a compiler.
