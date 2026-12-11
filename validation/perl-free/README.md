# Perl retirement plan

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

## Install and run the native release

Download **setup-opencti** from the [pinned native prerelease](https://github.com/open64-compiler/opencti/releases/tag/native-v0.1.0-rc.1)
and run **python3 setup-opencti --start**. The installer downloads the
versioned archive and verifies the published SHA-256 before installation.
Alternatively, pass **--archive PATH --sha256 DIGEST** for an offline install,
or extract the release and run its bundled **tools/setup-opencti**. Use
**--state-dir** to reuse an existing private results store.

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
