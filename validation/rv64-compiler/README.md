# Qualify the Open64 RV64 scalar worker

The seven cases in [profiles.json](profiles.json) passed GCC 13.3.0 at `-O0` and
failed the frozen Open64 screen. That worker invoked the frontend separately
with a limited ISA list and rejected case options. This qualification uses a
new image and the preset **Compile only · open64-o0-qualified**. It keeps the
same source and dependency packets and leaves the previous verdicts available.

| Cases | Target | Required options and checks |
| --- | --- | --- |
| `pr114639-1.c` | rv64gc/lp64d | `-std=gnu89` |
| `pr114639-2.c` | rv64imac/lp64 | `-std=gnu89` |
| `predef-6.c` | rv64gc/lp64d | `-fpic` and backend PIC |
| `cmo-zicbom-1.c` | rv64gc_zicbom/lp64 | Three each of `cbo.clean`, `cbo.flush`, `cbo.inval` |
| `cmo-zicbop-1.c` | rv64gc_zicbop/lp64 | One `prefetch.i`, four `prefetch.r`, four `prefetch.w` |
| `cmo-zicboz-1.c` | rv64gc_zicboz/lp64 | Three `cbo.zero` |
| `zbkb64.c` | rv64gc_zbkb/lp64 | `-ffreestanding` and one each of `pack`, `packh`, `packw` |

## Worker contract

The [image overlay](../../tools/open64-rvcc.Dockerfile) installs only
[open64-rvcc](../../tools/open64-rvcc). It expects this worker's
`/opt/open64-rv` layout, host libraries, target headers and Clang 19.
It invokes the normal `opencc -clang` driver for a single source with an
explicit ISA, ABI and optimization. Open64 receives the sysroot via
`-isysroot` because this revision passes the equals sign of `--sysroot=…`
through to the frontend. Explicit include paths reach the frontend.
The target header directory is added as a system include when compatible
with the selected ABI.

With `-c`, the wrapper saves assembly and assembles it with Clang's integrated
assembler using the same ISA, ABI and sysroot. It validates ELF64 RISC-V and
the float ABI before publishing the object. With `-S`, it saves the driver
output directly and leaves the object intact. OpenCTI retains the driver
trace, WHIRL, source, command recipe, assembly and object for each attempt.
Unrecognized flags fail explicitly. The target probe compiles a small object.
The driver's separate `--version` query can warn about an absent companion
GCC in this image. The compilation path uses Open64 and the integrated assembler.

## Repeat with retained inputs

Use a local ARM64 Docker engine and a trusted offline copy of the PR #316
campaign. The campaign directory must have the original `image.id`,
`scheduler.info`, `campaign/inventory.json`, `campaign/results/` and
`qualified/results.json` with the original driver probes under
`qualified/<source filename>/probe.o`. Both the original worker and the
[Java dTM scheduler](../../doc/guide/dtm-native-provider.md) must already
be loaded. The example assumes the original worker has a local tag.
Set `FROZEN` to the absolute campaign directory and `BASE_IMAGE` to that tag.
Run these commands in Bash from this checkout, using a private directory
outside the campaign. Only the overlay files enter the build context.

```bash
set -euo pipefail
umask 077
v=validation/rv64-compiler
python3 -B -m unittest discover -s "$v"
q=$(mktemp -d "$PWD/.rv64-qualification.XXXXXXXX")
printf 'Qualification directory %s\n' "$q"
mkdir "$q/build" "$q/spool"
cp tools/open64-rvcc tools/open64-rvcc.Dockerfile "$q/build/"
test "$(docker image inspect --format '{{.Id}}' "$BASE_IMAGE")" = "$(cat "$FROZEN/image.id")"
docker build --network none --platform linux/arm64 \
  -f "$q/build/open64-rvcc.Dockerfile" --build-arg BASE_IMAGE="$BASE_IMAGE" \
  --iidfile "$q/image.id" "$q/build"
image=$(cat "$q/image.id")
docker image inspect "$image" --format '{{.Id}} {{.Architecture}} {{index .Config.Labels "org.opencontainers.image.revision"}}' > "$q/image.info"
docker run --rm --network none --platform linux/arm64 --cap-drop ALL \
  --security-opt no-new-privileges --read-only --entrypoint /bin/bash "$image" -ec '
  sha256sum -c /opt/open64-rv/producer-compiler.sha256 > /dev/null
  sha256sum /usr/local/bin/open64-rvcc /opt/open64-rv/bin/opencc /opt/open64-rv/bin/mapclang /opt/open64-rv/phase/be /usr/bin/clang-19
' > "$q/binaries.sha256"
python3 -B "$v/prepare.py" --previous "$FROZEN/campaign" \
  --state-dir "$q/results" --image "$image" > "$q/plans.json"
(
  sched=$(cut -d' ' -f1 "$FROZEN/scheduler.info")
  id=$(docker run --rm -d --platform linux/arm64 --network none --cap-drop ALL \
    --security-opt no-new-privileges --mount "type=bind,src=$q/spool,dst=/bridge" \
    "$sched" --slots 2)
  trap 'docker stop "$id" > "$q/scheduler.stopped"' EXIT
  for i in {1..40}; do
    if [ -s "$q/spool/scheduler.json" ]; then break; fi
    sleep 1
  done
  python3 -B "$v/run.py" --state-dir "$q/results" --spool "$q/spool" \
    --plans "$q/plans.json" | tee "$q/run.log"
)
python3 -B "$v/verify.py" --run "$q" --frozen "$FROZEN" \
  --export "$q/evidence" > "$q/verified.json"
```

Preparation reads a completed campaign's SQLite snapshot in immutable mode.
Every test gets one plan, including cases sharing an input archive. The native
Submit tests launcher submits all seven in a single request to two Java dTM
slots. No live dashboard configuration is changed. Keep the qualified image
and private store for future inspection. To repeat verification without
writing another export, omit `--export`.

The verifier checks the journal and every referenced object, dTM receipts,
source and packet hashes, driver traces, instruction counts and object ABI.
It compares executable `.text` bytes with the independent direct-driver
probes. Debug paths can differ between private workspaces. The compact
[result](result.json) excludes private workspace files. This is compile-only
qualification for seven scalar profiles. It makes no claim about target
execution, other GCC directives or vector support.
