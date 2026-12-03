# Run tests from the OpenCTI dashboard

Enable **Run tests** on the loopback dashboard with a writable primary store.

```sh
python3 -B -m cti.serve --state-dir "$state" --enable-launcher --enable-replay
```

Open `http://127.0.0.1:8765/launch`. The catalog combines checked-in test
candidates with test identities from the primary and configured results
stores. Use search, group selection, and the compatibility filter to find
tests. Entries marked **No launch plan** need a qualified plan before they
can be selected. Script or application units whose tests depend on a
collector appear as unit entries until a retained plan enumerates them.

The compiler list comes from retained native OpenCTI CPU or DSL plans. Each
entry identifies a full Docker image ID. Multiple images can use the same
Open64 release version. Use a distinct display label for each build.

```sh
python3 -B -m cti.native_catalog --state-dir "$state" resolve \
  --archive "$packet" --image "$image" --native-only
python3 -B -m cti.serve --state-dir "$state" --enable-launcher \
  --compiler-label "$image=Open64 5.0 development build"
```

For a DSL manifest, omit `--native-only`. Use
`--overview-source 'LABEL=/absolute/path/to/store'` to include other
retained plans and results. The first configured store with a matching
test and image supplies the original plan when the same pairing appears
across multiple stores. The launcher retains the selected plan options
and input bytes in the primary store before queueing. A selection spanning
different plans produces separate runs with a dashboard link for each.
After a single run finishes, the page opens its dashboard automatically.

The H20 results can appear in the inventory when their store is configured.
Submit live H20 jobs through the [H20 workflow](../../doc/guide/h20-gemm-quickstart.md).
The launcher submits only retained native CPU and DSL plans.

## Browser verification

Run `browser.cjs BASE_URL IMAGE_ID TEST_ID OUTPUT_DIRECTORY` against a
disposable enabled launcher with two compiler entries and one real test
expected to pass. Set `CTI_PLAYWRIGHT_MODULE` and `CTI_CHROME_PATH` when using
local installations outside the repository defaults. The check verifies the
HTTP intent policy, one real browser submission, dashboard handoff, and
idempotent retry.
