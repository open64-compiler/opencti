# Compare experimental compilers against named baselines

[Documentation home](index.md) · [Dashboard quickstart](web-dashboard-quickstart.md)

OpenCTI can compare one Local Docker or Java dTM submission against `release_baseline`, `latest_stable`, or both. The selected aliases resolve to retained, approved results before the experimental compiler runs. Moving an alias affects future submissions. The original submission keeps its exact reference, and failure replay uses the original captured test and oracle.

## Register and approve references

Use a private JSON file for the baseline maintainer and a separate private JSON file for the higher-privilege baseline retention administrator. Each file contains an `actor` identifier and a `token` generated for that role. Keep the files outside the checkout with mode `0600`. The retention administrator and maintainer tokens must differ from one another and from ordinary API credentials. For shared deployments, grant filesystem write access to the results store only to the service account and authorized storage operators.

Start the dashboard with its ordinary options and add these arguments. The two roles can be configured independently.

```sh
--baseline-maintainer-credentials "$MAINTAINER_GRANT" \
--baseline-admin-credentials "$RETENTION_ADMIN_GRANT"
```

Register the version using `compilerName_YYYY_MM_DD_HH_MM` in UTC, the compiler's pinned Docker image ID, and the full source revision. Submit the reference tests and record their completed run IDs from Run matrix. Approve the alias from those runs. One approval can include multiple run IDs, for example if a submission split into separate plans.

```sh
python3 -B -m cti.compiler_baseline_cli --port "$CTI_PORT" --credentials "$MAINTAINER_GRANT" \
  register open64_2026_12_16_18_30 "$RELEASE_IMAGE_ID" "$RELEASE_GIT_REVISION"
python3 -B -m cti.compiler_baseline_cli --port "$CTI_PORT" --credentials "$MAINTAINER_GRANT" \
  approve release_baseline open64_2026_12_16_18_30 "$RELEASE_RUN_ID"

python3 -B -m cti.compiler_baseline_cli --port "$CTI_PORT" --credentials "$MAINTAINER_GRANT" \
  register open64_2026_12_16_22_00 "$STABLE_IMAGE_ID" "$STABLE_GIT_REVISION"
python3 -B -m cti.compiler_baseline_cli --port "$CTI_PORT" --credentials "$MAINTAINER_GRANT" \
  approve latest_stable open64_2026_12_16_22_00 "$STABLE_RUN_ID"
```

The image ID must have the full `sha256:` prefix and digest. Use runs from the dashboard's primary store. A version cannot be reused for a different image or source revision. The approval checks that the stored results and their frozen plans identify the registered compiler image. Each alias is maintained independently for its covered suite and comparison profiles.

## Compare a submission

In **Submit tests**, choose the experimental compiler, target, preset, and tests. Under **Compare against**, select one or both aliases and use **Check baseline coverage** to see the versions and comparable case count. You can submit with partial coverage. A compile-only reference and a runtime reference have different coverage. The comparison also checks the pinned suite inputs, target profile, and effective test options. A different compiler image can still be comparable.

Open **Baseline comparisons** from the run's **Results** page or **Run matrix**. The report shows regressions, recoveries, and changed failures per reference, and it links to the exact candidate and reference attempts. Cases with missing or incompatible reference evidence or unfinished execution are shown separately from regressions. If a maintainer moves an alias between preview and submission, the submitted run displays the actual snapshot it captured.

## Retire and prune a protected snapshot

Ordinary retention keeps approved compiler baseline runs and their evidence, even after an alias advances. A baseline retention administrator can retire and prune a superseded snapshot. Reassign its active aliases first. A retained submission, replay, or debugging session that depends on the snapshot or its exclusive runs blocks pruning. Evidence still shared by other retained runs or snapshots survives.

```sh
python3 -B -m cti.compiler_baseline_cli --port "$CTI_PORT" list

python3 -B -m cti.compiler_baseline_cli --port "$CTI_PORT" --credentials "$RETENTION_ADMIN_GRANT" \
  retire "$SNAPSHOT_ID" --reason "Superseded release reference"
python3 -B -m cti.compiler_baseline_cli --port "$CTI_PORT" --credentials "$RETENTION_ADMIN_GRANT" \
  prune-preview "$SNAPSHOT_ID" --reason "Superseded release reference"
python3 -B -m cti.compiler_baseline_cli --port "$CTI_PORT" --credentials "$RETENTION_ADMIN_GRANT" \
  prune-apply "$SNAPSHOT_ID" --reason "Superseded release reference" --preview-id "$PREVIEW_ID"
```

Use the same snapshot, administrator, and reason for preview and apply. If the store changes, create a new preview. The store records the administrator, reason, compiler version, snapshot, and prune receipt.

The [isolated validation](../../validation/named-baselines/README.md) exercises both aliases against one experimental compiler run and verifies the protected prune rules.
