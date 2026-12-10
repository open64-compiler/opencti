# Cutover B07–B10 validation

Run from the repository root with the [B06 Docker image](../regression-suite/README.md), the [isolated legacy Docker image](../../doc/guide/phase0-legacy-capture.md), and the [dTM pilot image](../../doc/guide/dtm-native-pilot.md).

~~~sh
PYTHONPATH=. python3 -B validation/cutover-followup/check.py
docker run --rm --network none --read-only --tmpfs /tmp:rw,exec,nosuid \
  --mount "type=bind,source=$(pwd -P),target=/src,readonly" \
  opencti:dtm-native-pilot --two-slots
~~~

Pass **--browser** to also drive the temporary Results dashboard in Chromium. Install the web dependencies and set **OPENCTI_BROWSER** to a local Chrome or Chromium executable when needed.

The checks use a disposable result store and spool. The option oracle executes only the checked-in migration fixture's trusted dynamic option in the isolated stock reader. The core check uses the fixture's injected SIGSEGV. Do not add runtime artifacts, core files, or session state to the repository.

| Priority | Qualified slice |
| --- | --- |
| B07 | One selected runtime case converts a dynamic data-model option to a literal. The fixture replaces a shell substitution in **DATA_MODE** with the literal **-DQUALIFIED=1**. The stock and native resolvers agree on case identity, source selection and primary compiler argv. The local Results rerun previews the recipe, accepts approved overrides, rejects stale previews, and links new results to the original attempt and run. |
| B08 | Runtime and diagnostic baseline proposals use retained evidence and an expected old digest. Concurrent proposals from the original attempt and its derived rerun cannot both win. The new plan changes the observed verdict, and original replay still resolves the old master. |
| B09 | The isolated Java dTM lane runs two registered C cases concurrently on one two-slot worker. A fresh Python client reconnects under the same ticket, cancellation targets one active case, and the other case finishes with independently collected evidence. The site remains responsible for daemon recovery, worker health, and fair placement for general batch workloads. |
| B10 | The opt-in compiler crash path records the signal, pinned image and compiler-launcher fingerprint, with a bounded ELF core or an explicit reason. The catalog exposes versioned failure signatures and matching future rules. Bulk rule edits use a reviewed set of revisions and leave raw results and exact-attempt notes intact. |

Results are in [result.json](result.json) and [dtm-two-slots.json](dtm-two-slots.json). B02 live H20, SSH and deployed Terminal checks remain on the verification computer.
