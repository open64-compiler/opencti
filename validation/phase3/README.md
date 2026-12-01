# Phase 3 native regression catalog

## P3-01 resolve and pin a plan

Use a private state store and the same pinned local `linux/amd64` Open64 image qualified in [Phase 2](../phase2/README.md). The resolver takes an uncompressed packet with `groups/` and `run.opt`. It also accepts `extra.opt` for the legacy `-xf` layer. Keep the exact case of paths in the packet.

The catalog expands `SELECTIONS` through `CHILDREN` or accepts a direct unit selection. It applies `TESTS` and fully qualified `SKIP_SELECTIONS`. Source suffixes are matched with the effective `EXT_TO_FE` and `LANG_TYPE`. Both `Src/*.list` and `tmconfig.list` can define a single test with multiple source files. Components of a listed test do not get extra test IDs. The plan records each component, auxiliary file and stdin input by logical path, mode and digest.

Set `SELECTIONS` and the compiler paths for your packet in `run.opt`:

```sh
export SELECTIONS=Regression/Adoption
export CC=/opt/open64/bin/opencc CXX=/opt/open64/bin/openCC
export LANG_TYPE="C CXX"
```

The pinned worker reads the stock defaults in an isolated container. Literal option assignments then follow Test Manager's order from `--early` (`-px`) through `run.opt`, `extra.opt` and `--set` (`-x`). Group settings, unit settings, `tmconfig.env` patterns, per-test `tmconfig`, and scoped environment overrides produce the effective options for each test. Each value carries its source file and line, command-line position, or stock evaluation stage.

The literal adapter accepts `export NAME=value` lines, quoted values and full-line comments. Use `--trusted-legacy-options` for a trusted packet whose `.opt` files need shell evaluation. That mode uses stock Test Manager option loading with a private, read-only input mount and no network. Preprocessed `tmconfig`, advanced option modifiers, and unsupported drivers report a named reason. Route those cases through Test Manager while the native subset is being qualified.

```sh
p301=$(mktemp -d)
state="$p301/state"
python3 -B -c 'from cti.store import Store; import sys; Store.create(sys.argv[1])' "$state"
image=$(docker image inspect opencti-revision-pilot:open64-amd64 --format '{{.Id}}')
python3 -B -m cti.native_catalog --state-dir "$state" resolve \
  --archive /absolute/path/to/inputs.tar --image "$image" --set OPT_LEVEL=0
```

Use the returned plan ID to inspect the plan or prepare an attempt. `prepare` records a planned run with unavailable totals. An identical run key retries the same transaction. A new key with `--rerun-of` records a distinct run and attempt for each test while preserving its original plan and effective options. `show` and `prepare` use pinned store objects and work after the original packet moves or Docker shuts down.

```sh
python3 -B -m cti.native_catalog --state-dir "$state" show PLAN_ID
python3 -B -m cti.native_catalog --state-dir "$state" prepare PLAN_ID --run-key first
python3 -B -m cti.native_catalog --state-dir "$state" prepare PLAN_ID --run-key second --rerun-of first
```

## Acceptance

```sh
python3 -B validation/phase3/check_p3_01.py --image "$image" --output "$p301/check"
```

The check compares each test ID, source list and effective option value with stock Test Manager modules on the same retained SA02 fixture and isolated overlays. It covers group and direct selection, an unenrolled direct unit, a root group, skips, C and C++ extensions, both multi-source list formats, per-test and scoped overrides, and the explicit trusted option reader. It then moves the packet, prepares a rerun with Docker disconnected, and verifies the original and rerun records after checkpoint and journal recovery.
