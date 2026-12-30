# OpenCTI

OpenCTI runs compiler regression and application tests, stores their results, and keeps the evidence needed to reproduce failures.

Read the [18 December 2026 release notes](doc/release-notes/2026-12-18.md) for Git test sources, dashboard submission and managed dTM workers, or [download the PDF](doc/release-notes/2026-12-18.pdf).

## Quickstart

Start with the [one-command laptop setup](doc/guide/installation.md#one-command-laptop-setup) to download OpenCTI, try **Submit tests**, and open the Run matrix with example results. The [remote GPU quickstart](doc/guide/h20-gemm-quickstart.md) covers SSH, site prerequisites, and how to submit a GEMM test and review its results.

**[Git tutorial](doc/guide/git-test-tutorial.md)** · [Download the PDF](output/pdf/git-test-tutorial.pdf)

Use **Add tests → From Git** to enroll a [GCC regression](doc/guide/git-test-tutorial.md#1-add-a-gcc-regression), a [GSL application](doc/guide/git-test-tutorial.md#2-add-an-application) or a benchmark with [Perf/ex1](doc/guide/git-test-tutorial.md#rehearse-the-benchmark-workflow) or [SPEC CPU2017](doc/guide/git-test-tutorial.md#enroll-a-spec-cpu2017-benchmark). Follow the source from a Git commit into a fresh test directory, submit a run and [replay a failure](doc/guide/git-test-tutorial.md#practice-a-failed-update).

Use [Java dTM in Submit tests](doc/guide/dtm-native-provider.md) to schedule qualified native regressions on local ARM64 Docker.

For retained Open64 RISC-V GCC results and SSH-only verification, use the [RISC-V dashboard guide](doc/guide/riscv-regression.md). Tests remain visible in Submit tests even when the worker is unavailable.

Already have a compiler and test suite? [Test your own compiler](doc/guide/web-dashboard-quickstart.md#test-your-own-compiler) with one case on a qualified worker. Check its verdict in the Run matrix before enrolling the rest of the suite.

| Demo | Script | What it does |
| --- | --- | --- |
| Laptop dashboard | [`tools/setup-opencti`](tools/setup-opencti) | With `--demo --start`, opens **Submit tests** and the Run matrix. Practice with simulated runs using Git and Python on your laptop. |
| Add_test | [`tools/add-test-demo`](tools/add-test-demo) | Previews and enrolls a sample C test in a disposable Git suite. Uses Git and Python on your laptop. |
| Remote GPU run | [`validation/h20-pilot/run-cti-test.sh`](validation/h20-pilot/run-cti-test.sh) | Stages and submits a test through the configured Slurm reservation gateway, then saves its report. |

Run the laptop setup from this checkout.

```sh
./tools/setup-opencti --checkout "$PWD" --demo --start
```

Open the printed **Submit tests demo** link to check sample tests, save a named group, and submit a simulated run. [Demo walkthrough](doc/guide/installation.md#practice-submitting-tests)

Run the Add_test demo in another terminal from the checkout.

```sh
./tools/add-test-demo
```

[Full Add_test walkthrough](doc/guide/adding-tests.md#try-the-add-test-demo-on-your-laptop)

## Compiler-testing skill for AI coding tools

Use the [compiler-testing standard](doc/guide/compiler-testing-standard.md) to onboard a compiler and acquired suites, preserve per-test results and compare compatible baselines. The [portable skill](skills/opencti-compiler-testing/SKILL.md) includes focused workflow references. Download the [PDF](output/pdf/compiler-testing-standard.pdf) or [skill ZIP](output/skills/opencti-compiler-testing.zip). These are instructional contracts; live adapters and workers require deployment-specific qualification.

## Add_test skill for AI coding tools

Add the [`opencti-add-test` skill folder](skills/opencti-add-test/) to your tool's skills directory if it supports `SKILL.md` skills. For a tool that accepts reusable instructions, give it [`SKILL.md`](skills/opencti-add-test/SKILL.md) and point it at your OpenCTI checkout. The skill explains how to review Git enrollment, preserve expected outputs, and verify discovery before execution.

## Documentation

Browse the [OpenCTI guide](doc/guide/index.md) or open the [HTML index](doc/guide/index.html) in a browser. The historical guides reconstruct the original framework from commit `8c3d603`.

- [Architecture and modernization baseline](doc/guide/architecture.md)
- [Installation and platform requirements](doc/guide/installation.md)
- [Local runs and failure triage](doc/guide/running-tests.md)
- [Options and hierarchical customization](doc/guide/configuration.md)
- [Add tests from Git with GCC, GSL and SPEC CPU2017](doc/guide/git-test-tutorial.md) ([PDF](output/pdf/git-test-tutorial.pdf)) · [Run the CI examples locally](validation/git-tutorial/README.md)
- [Adding regression and application tests](doc/guide/adding-tests.md)
- [Distributed testing and schedules](doc/guide/distributed.md)
- [Development and maintenance](doc/guide/development.md)
- [Generated options and result catalogs](doc/guide/reference.md)

## Classic Deployment

OpenCTI uses Python for its Test Manager and drivers. Older packet names such as
`regression.pl` select the installed Python driver. Use the
[Perl-free qualification checks](validation/perl-retirement/README.md) for
the release, Classic commands, dTM worker and scheduler. Historical source
comparisons are preserved in a separate, checksummed Git archive.

The Classic OpenCTI setup includes Python and shell drivers, optional Java dTM, and an optional CGI/PHP web interface. Review the [installation guide](doc/guide/installation.md) before running `python3 configure.py` on your deployment host. Configuration edits files in place and checks Java even for sites that plan to run tests locally. Compilers are supplied separately.

Use [Start tests](doc/guide/scheduling.md#start-tests-from-a-schedule) to review a Classic schedule, select options and views, and request a site dry run, validation or launch. **Submit tests** still opens the native catalog. [Add tests](doc/guide/adding-tests.md#add-tests-from-git) can enroll a case, suite, application or performance benchmark at a specific Git commit. You can also upload a new regression for review.

The native package needs no Classic web service. [Connect site pages to React](doc/guide/scheduling.md#connect-classic-pages-to-registered-react-views) to browse registered summaries, files and saved failures. [Move an entire report to React](doc/guide/scheduling.md#move-a-classic-report-to-react) to refresh a weekday, edit known failures and import annotations without CGI. The [cutover inventory](doc/audits/classic-web-cutover.md) identifies the remaining Classic consumers. Keep the [Terminal catalog](doc/guide/debugging-sessions.md#enable-the-existing-cti-dashboard) private.

The [Classic shell audit closeout](doc/audits/classic-shell-audit.md#closeout-after-pr-97) lists retirement candidates and the hooks and launchers to verify in each deployment.

GitHub CI checks the Git tutorial PDF, the compiler-testing PDF and skill ZIP, and the generated HTML across the guide. The HTML check also verifies local links and section anchors. Run the same checks from the repository root in a documentation Python environment.

```sh
python3 -m pip install -r doc/tools/compiler-testing-requirements.txt
python3 -B doc/tools/build_git_test_tutorial.py --check
python3 -B doc/tools/build_compiler_testing_standard.py --check
python3 -B doc/tools/build_docs.py --check
```

To refresh stale files, run the affected builders without `--check`. After editing `doc/guide/git-test-tutorial.md`, rebuild its PDF first, then run `python3 -B doc/tools/build_docs.py` to regenerate the HTML. Only the PDF builders need ReportLab.

The HTML builder refreshes the reference catalog from `conf/*.conf` and renders the Markdown guides and existing documentation entry points. You can read the HTML locally without a running CTI server.

On case-insensitive filesystems, some OpenMP C/C++ test filenames collide.
Use a case-sensitive filesystem for a complete test checkout. The Git object
database retains the original files, even when the working tree cannot.

Open a captured failure in a private Docker debugging session:

    ./tools/cti-session open --capture validation/phase0/legacy/evidence/ft09-001

The session CLI loads the saved test environment and opens a shell in the
captured test directory and protects the original evidence. The [debugging sessions guide](doc/guide/debugging-sessions.md) covers image prerequisites, supported captures, reconnecting, private workspaces, and the portable session format.

To open a new macOS Terminal window from a registered dashboard failure, use
tools/cti-dashboard to install the local URL handler, register captures, and
generate a local capture page or export dashboard bindings. The same guide
documents opt-in legacy dashboard setup and original-run identity checks.
Dashboard URLs, deployed paths and catalog settings are configured by each
organization for its proprietary server or on-premises cloud; see the
installation and debugging-session guides for the server and Mac settings.

## GPU reservations with Slurm

The reservation worker runs on an SSH-accessible Slurm submit host. Manual
commands and Test Manager's JSON requests use the same API and per-user
SQLite journal. Slurm queues accepted reservations and enforces exclusive
node allocation and wall time. The included pilot targets NVIDIA H20 with CUDA.
Other GPU and toolchain profiles require qualification.

- [Deployment and commands](tools/cti_reservation/README.md)
- [Reservation API and Test Manager](validation/phase0/contracts/reservation-api.md)
