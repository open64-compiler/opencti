# OpenCTI Native 0.1.0 RC3

[Install the package](#install-and-run-the-native-release) · [Build an RV64 worker](#build-a-compile-only-open64-rv64-worker) · [Verify the release](#release-gate-for-rc3)

RC3 ships the Open64 RV64 compile-only wrapper and its Dockerfile alongside
the Perl-free dashboard, launcher and replay tools. The compiler image and
private test inputs stay with the operator.

## Perl retirement plan

The release target is a laptop OpenCTI package that installs and runs with
Perl absent. Supported workflows cover Git-owned suites, local Open64 CPU
and DSL execution, the test launcher, post-build comparisons, H20 submission
through Slurm, and dashboard inspection and standalone replay.

1. Route the CPU post-build command through native plans. Keep the fixed
   test list, compiler identity, approved baseline, dashboard links, and
   pass/fail totals. Preserve the original evidence for old revisions.
2. Verify the supported suite adapters without the stock option reader
   and Perl helpers. Use native options and comparators. Surface unsupported
   suite options as actionable configuration errors.
3. Build a release archive that excludes the Perl framework, compatibility
   runners and legacy sample captures. Retain the original source and
   migration fixtures in Git history. Keep existing result stores readable.
4. Test the packaged entry points and worker in a clean environment with
   no Perl interpreter or stock Test Manager. Check post-build baseline
   comparison, launcher submission, result browsing and offline replay.
   Compare the release archive sizes using the same compression settings.

Keep live SVN and legacy distributed pool workflows in their documented
historical scope. Retain the earlier revision as the rollback point for a
campaign whose native migration still needs qualification.

## Native web boundary

The release builder includes the shared read-only artifact reader and excludes the Classic CGI adapter and PHP deployment. The installation check requests each historical and current Classic endpoint on the local server and expects HTTP 404. See the [cutover decisions](https://github.com/open64-compiler/opencti/blob/master/doc/audits/classic-web-cutover.md) for the remaining compatibility sites.

## Install and run the native release

The RC3 installer targets `native-v0.1.0-rc.3`. Until that tag has published
assets, use the staged files below to try RC3. The [published RC2 release](https://github.com/open64-compiler/opencti/releases/tag/native-v0.1.0-rc.2)
remains available for installation and rollback.

For an offline trial, put `setup-opencti`, `opencti-native.tar.gz` and
`opencti-native.tar.gz.sha256` from the same trusted RC3 build in a fresh
directory. From that directory, run the following commands. The installer
verifies the archive against the supplied SHA-256 before extraction.

```sh
read -r digest archive < opencti-native.tar.gz.sha256 &&
  test "$archive" = opencti-native.tar.gz &&
  python3 setup-opencti --archive "$archive" --sha256 "$digest" \
    --install-dir "$PWD/rc3-check" --port 0 --start
```

Stop the trial with Ctrl-C. This installation has its own launcher and
results store. To return to your existing installation, run its original
`start-dashboard`. To reinstall RC2, run its own installer in a separate
installation directory. Keep the older store intact while testing RC3.

After publication, download `setup-opencti` from the RC3 release and run
`python3 setup-opencti --start`. The installer downloads the pinned archive
and checksum. Use `--state-dir` to select an existing private results store.

Run `./tools/setup-opencti --demo --start` to try **Submit tests** with sample plans and
simulated results. Check **AI Optimization**, select **Submit demo run**, then
open the **Run matrix**. The demo uses a separate store and runs with Python
and SQLite on the laptop.

The regular packaged dashboard enables **Submit tests** and replay. Resolve an approved
input packet with `python3 -B -m cti.native_catalog ... resolve` for each
compiler image you want to offer in the launcher. The release uses literal
native options by default. The launcher also shows registered tests in the
bundled Git catalog and accepted local result stores. Enable browser H20
submission with an approved machine configuration, or use `tools/cti-gpu`
from the terminal. The web setup guide is in `validation/test-launch/README.md`.

The native worker recipe takes a locally cached Linux/amd64 Open64 image
with Python, GNU build utilities and the compiler already installed. The
final worker copies the cleaned filesystem into its own layer.

```sh
docker build --network none --pull=false --platform linux/amd64 \
  --build-arg OPEN64_IMAGE=opencti-revision-pilot:open64-amd64 \
  -t opencti-perl-free:amd64 -f tools/native-worker.Dockerfile tools
```

For local OpenPy DSL plans, choose the validated DSL image and set
`--build-arg COMPILER=/build/osprey/targdir/driver/openpy` in the same build command.
Use the resulting image ID when resolving the DSL manifest.

On a source checkout, build the distribution with
`python3 -B validation/perl-free/build_release.py --output /absolute/path/opencti-native.tar.gz`.
The standalone release retains the Git-derived test inventory. Keep your
test sources and qualified input packets in your Git-owned suite checkout.
The packaged local GCC campaigns include the full tracked SYNC unit and the
qualified FE, WOPT and LNO slices. Their pinned Git packets work with the
native daily schedule entry points. [Campaign guide](https://github.com/open64-compiler/opencti/tree/master/cti_regression)

## Build a compile-only Open64 RV64 worker

RC3 includes `tools/open64-rvcc` and `tools/open64-rvcc.Dockerfile`. Supply
your own test inputs and a locally cached Linux ARM64 worker with the
compatible Open64 driver, phases and target headers under `/opt/open64-rv`,
Python 3 and `/usr/bin/clang-19`. The overlay adds only the wrapper.
It does not install the compiler or change the base image.

Change to the **Checkout** directory printed by setup. Set `BASE_IMAGE`
to the local worker tag and `BASE_IMAGE_ID` to its previously approved
`sha256:…` image ID. Build a separate image and probe the compiler.

```sh
(
  set -eu
  test "$(docker image inspect --format '{{.Id}}' "$BASE_IMAGE")" = "$BASE_IMAGE_ID"
  image=$(docker build --quiet --pull=false --network none --platform linux/arm64 \
    --build-arg BASE_IMAGE="$BASE_IMAGE" -f tools/open64-rvcc.Dockerfile tools)
  docker run --rm --pull=never --network none --platform linux/arm64 \
    --entrypoint /usr/local/bin/open64-rvcc "$image" \
    -Q --help=target -march=rv64gc -mabi=lp64d --sysroot=/opt/open64-rv/target-include
  printf 'Worker image ID %s\n' "$image"
)
```

The probe compiles a small object without running target code. Retain the
image ID for the compile-only plan. The [RV64 qualification guide](https://github.com/open64-compiler/opencti/blob/master/validation/rv64-compiler/README.md)
covers the seven scalar profiles, retained input packets and assembly checks.

## Release gate for RC3

The host first runs the [source check](../perl-retirement/source_gate.py)
and its boundary tests against tracked files, including Makefile templates.
Their diagnostics go to the job log so the release JSON remains machine-readable.

GitHub Actions runs the gate on an ARM64 runner and uploads an artifact named
`opencti-native-<commit>` after it passes. The gate checks the archive and every
bundled campaign packet for Perl files and Classic CGI entry points. It verifies
the contents and permissions of both RV64 files in the archive and the clean
installation, then queries the installed wrapper for its target. It tests the
default installer's pinned download paths against a loopback mirror of the staged
assets. A separate clean install verifies checksum rejection, submits a case
through the dashboard, collects a deliberate comparison failure, and replays it
in fresh Docker after the dashboard stops. Both controller and worker are
scanned for Perl executables, modules and libraries. [Release workflow](https://github.com/open64-compiler/opencti/actions/workflows/native-release.yml)

To reproduce the gate locally, use a Linux ARM64 Docker engine and a qualified
GCC image cleaned by `tools/native-worker.Dockerfile`. For example, use
`opencti:b06-regression` as the cached base. Set `RELEASE_DIR` to a new absolute
directory accessible to Docker and run these commands from the checkout.

```sh
mkdir "$RELEASE_DIR"
docker build --pull=false --network none --platform linux/arm64 \
  --build-arg OPEN64_IMAGE=opencti:b06-regression --build-arg COMPILER=/usr/bin/gcc \
  -t opencti:rc-gcc-perl-free -f tools/native-worker.Dockerfile tools
docker pull --platform linux/arm64 docker@sha256:625d9431a9f54c5a2bc90f24f0e1c3d55b1349fd857dd85035f98c2c9acbdd4d
python3 -B validation/perl-free/build_release.py \
  --output "$RELEASE_DIR/opencti-native.tar.gz" --checksum
cp tools/setup-opencti "$RELEASE_DIR/setup-opencti"
python3 -B validation/perl-free/release_gate.py \
  --assets "$RELEASE_DIR" --worker opencti:rc-gcc-perl-free > "$RELEASE_DIR/release-gate.json"
```

The controller uses the local Docker socket to run sibling workers in disposable
workspaces. Controller and worker networking are disabled during the check.
Use the successful artifact from the exact merged commit to publish
`opencti-native.tar.gz`, `opencti-native.tar.gz.sha256`, and `setup-opencti` under
`native-v0.1.0-rc.3`. After publication, verify the real GitHub download with the
default installer. RC2 remains available for rollback. B02 live verification runs
on the separate verification computer.

## Reproduce release acceptance

Build the regression control from the same CPU image used for acceptance.
This control uses the Open64 5.0 versioned driver to change a test result
without changing the suite or its approved baseline.

```sh
docker build --network none --pull=false --platform linux/amd64 \
  -t opencti-perl-free:regression-control validation/perl-free/control
python3 -B validation/perl-free/acceptance.py \
  --archive /absolute/path/opencti-native.tar.gz \
  --image "$cpu_image_id" --candidate-image "$control_image_id" \
  --output /absolute/new/acceptance
```

Use immutable local image IDs from `docker image inspect`. Add `--dsl-image`
and `--dsl-packet` with the native OpenPy worker and the retained Phase 4
`relocated-inputs.tar` to check the five DSL verdicts. The H20 CLI help
runs locally during acceptance. Live H20 jobs use the server profile.
