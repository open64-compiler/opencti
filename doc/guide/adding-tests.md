# Adding regression and application tests

[Documentation home](index.md)

To enroll an existing case, suite or benchmark, [add tests from Git](#add-tests-from-git). To add one regression from your computer, [open Add tests in the dashboard](#review-git-enrollment-in-the-dashboard). If you used the Classic form, [compare the two workflows](#classic-and-react-add-tests).

For a hands-on tutorial, follow [a GCC regression, a GSL application and a SPEC CPU2017 wrapper from Git to the dashboard](git-test-tutorial.md). The examples show which files each attempt receives and how to verify them.

## Try the add-test demo on your laptop

With Git and Python 3.9 or later, run this from your OpenCTI checkout.

```sh
./tools/add-test-demo
```

The demo creates a disposable Git suite and previews the source, expected output, unit settings, and parent `CHILDREN` change for `Regression/Hello/hello.c`. It applies the review to an isolated generation and checks that selecting `Regression` discovers both the existing test and the newly enrolled one. The command prints the staged `CTI_GROUPS` path so you can inspect the files. Enrollment and discovery run on the laptop.

Run `./tools/add-test-demo --preview-only` to inspect the diff first. Then run the command it prints to apply the same reviewed plan. Repeating that command reuses the generation. The fixture uses the native Git enrollment API described in the [reviewed enrollment guide](../../validation/phase3/README.md#reviewed-git-enrollment).

## Layout and enrollment

```text
cti_groups/
  Regression/
    tmconfig                 # CHILDREN and regression.pl selection
    myunit/
      tmconfig
      tmconfig.env           # optional pattern-specific settings
      tmconfig.list          # optional multi-source definitions
      Src/
        sample.c
        sample.tmconfig      # optional per-test settings
      Masters/
        sample.out
  Applications/
    tmconfig                 # CHILDREN and application.pl selection
    myapp/
      tmconfig
      Src/
        Makefile.CTI
        ...
```

A `Src/` subdirectory identifies a unit. Add new units to the parent group's `CHILDREN` list for group-wide runs. A direct unit selection works without parent enrollment. Preserve filename case, especially C `.c` versus C++ `.C`.

## Regression tests

The [regression driver](../../Scripts/drivers/lib/regressionDriver.pm) discovers individual sources by the configured extension/language mapping. Put a single-source test in `Src/`. Add its runtime master under the configured `MASTER_FILE_PATH`; `Regression/tmconfig` sets that path to `../Masters`, relative to `Src`.

A minimal test that produces no output can use an empty master:

```c
int main(void) { return 0; }
```

For `sample.c`, place an empty `Masters/sample.out`. CTI's regression output padding is enabled by default; set `RUN_TESTS_PAD_OUTPUT=false` in `Src/sample.tmconfig` when the master should contain only raw program output. Verify the captured output before accepting the master.

For a compile-only test, add `RUN_TESTS=false` to its `.tmconfig`; also set `LINK_TESTS=false` if no link step is intended. A negative compile test uses `CT_NEG=true`. To compare diagnostics, enable `CT_DIFF=true` and provide the appropriate `.err` master, or use `ERROR_MASTER_EMPTY=true` if an empty diagnostic master is intended.

For negative runtime tests, configure `RUN_TESTS_NEG=true` and runtime exit checking, then verify a deliberately unexpected zero exit as well as the expected rejection. The [FT11 capture](phase0-ft11-results.md) finds that the legacy outer script can overwrite `ExecBadPass` with `SuccessExec` when the run phase exits zero. A final pass alone is insufficient to validate this oracle.

For multi-source tests, create `Src/<name>.list` listing source files, or a unit-level `tmconfig.list` with records such as:

```text
joined: first.c second.c
```

For Classic `Src/*.list` files, separate filenames with spaces and start comments with `#` in the first column. Tabs within a field do not introduce another filename. The driver prefers the [Python list reader](../../Scripts/drivers/lib/read_list_file.py) and retains the Perl fallback on older installations. [collectTests.pm](../../Scripts/drivers/lib/collectTests.pm) prevents listed components from also running as independent tests. [Isolated verification](../../validation/classic-multisource-list/README.md)

Master names start with the test base name and the configured suffix (`out` or `err` by default). `RUNTIME_OUTPUT_QUALIFIERS` and `ERROR_OUTPUT_QUALIFIERS` insert nonempty option values in the order listed. Fortran skips the `COMPILER_VERSION` qualifier. The Classic comparison script generator uses the first matching file along `MASTER_FILE_PATH`, with relative paths resolved from the unit's `Src` directory. It prefers the [Python lookup](../../Scripts/drivers/lib/locate_master.py) and retains the Perl fallback for older installations and Classic diagnostics. [Isolated verification](../../validation/classic-master-lookup/README.md)

Use `SELECTIONS` for the unit and `TESTS` for a specific test filename. Run locally with `CLEAN=false`, inspect compile/link/run commands, and confirm that the intended failure or output comparison is exercised before adding it to broad selections.

## Classic script-suite selection

For a Classic unit using `script-driver.pl`, the configured collection hook supplies the initial case list. `TESTS` selects literal case names. `SKIP_SELECTIONS` then excludes exact `unit/case` names. Both settings take whitespace-separated names. Filtering retains the driver's collected order for enumeration and execution. The driver prefers the [Python selector](../../Scripts/drivers/lib/refine_test_list.py) and retains the Perl fallback for older deployments. [Isolated parity check](../../validation/classic-script-selection/README.md)

## Application wrapper contract

The [application driver](../../Scripts/drivers/lib/applicationDriver.pm) operates on one application unit, populates a work directory, customizes options, and generates scripts calling GNU make. Set the wrapper filename in the application's `tmconfig`:

```text
MAKEWRAPPER=Makefile.CTI
```

The implementation adds `-f` only when `MAKEWRAPPER` is set. Otherwise GNU make uses its normal makefile discovery. There is no hardcoded `M.hp.TAHOE` default in this driver.

The normal compile stage invokes the make target `compile`; the normal execution stage invokes `validate`. A successful validation must return zero and leave `compare.results` present and empty. A missing file produces an execution failure; a nonempty file produces an output-difference failure. Separate `run`, `compare`, and `clean` targets are useful wrapper conventions; they are not each independently invoked by the normal two-stage driver path.

The driver passes `CC`, `CXX`, `FC`, `AR`, `EXTRA_FLAGS`, language-specific `EXTRA_CFLAGS`/`EXTRA_CXXFLAGS`/`EXTRA_FFLAGS`, `EXTRA_LIBS`, `SIMULATOR`, and `GMAKEROOT` when defined. `EXTRA_FLAGS` includes data-mode and optimization settings. Wrappers must actually forward those flags to the upstream build; assigning `CC` alone does not prove the compiler used the intended options.

A simple wrapper around a configure/make project can follow this pattern. Recipe indentation must be tabs:

```make
export CC
export CFLAGS = $(EXTRA_FLAGS) $(EXTRA_CFLAGS)

compile:
	./configure
	$(MAKE) -f Makefile

validate:
	rm -f compare.results
	$(MAKE) -f Makefile check
	: > compare.results

clean:
	$(MAKE) -f Makefile clean
```

Only create the empty marker after validation succeeds. Remove stale markers first. A failed upstream check must propagate failure rather than being hidden by an unconditional successful command. For a real bundled example, see [GSL's wrapper](../../cti_groups/Applications/gsl-1.14/Src/Makefile.CTI).

`APPLICATION_SETUP_HOOKS` customizes work-directory preparation. `APPLICATION_RUN_HOOK` supplies a script generator for specialized runs; it receives the unit name and output-script filename. Performance templates use this mechanism. Use [the declared hooks](reference.md) and driver code to establish argument and exit-code contracts.

## Import and dependencies

Import a clean source tree, not a previously built directory. Retain upstream notices and record any portability patches. Ensure configuration respects the selected compilers and flags, and arrange for tests to run without interactive input. Avoid fixed scratch filenames that collide across concurrent jobs. Set `TIME_LIMIT` to a justified value for larger builds.

The bundled application units are `Applications/gsl-1.14` and `Applications/hmmer-2.3.2`; `Perf/ex1` is a performance example. Dependencies come from each unit's wrapper and upstream source, not from a package dependency installer. Application runs also require the hardcoded Linux GNU make path described in [installation](installation.md).

## Add tests from Git

Use **Add tests → From Git** to register existing sources. OpenCTI keeps a private snapshot of the selected revision. The operation works without a worker. To create a new regression or propose file changes, use the [upload and draft forms](#review-git-enrollment-in-the-dashboard).

1. Select a registered repository. Choose a branch or tag from **Branch, tag or commit**, or paste the full commit ID. Choose **Browse revision** and check the displayed commit. **Fetch origin** appears only on repositories that allow an explicit refresh. It updates remote tracking branches. Select `refs/remotes/origin/main` to use a newly fetched main branch. `HEAD` still represents the local checkout.
2. Open a directory, select a file or type a tracked path. Leave **External destination** blank for existing CTI trees and native DSL packets. Use the examples below for external sources.
3. Choose **Discover tests**. Check the revision, paths, file count and size. All matches start selected. To enroll a subset, use **Clear selection**, filter by name and choose **Select matching**. Filtering alone does not change the selection.
4. Choose **Enroll selected tests**. Save the source review ID. **Registered sources** lists those IDs after a restart. The same IDs appear in **All tests** and **Submit tests**. Without a matching worker plan, the test stays visible with an explanation.
5. Have the operator [register a plan](#register-a-git-source-plan). Review the compiler, execution target and baseline in **Submit tests** before submitting. Reopen the catalog after changing a selection's source revision. An older plan with the same test name cannot stand in for the new one.

| Git source path | External destination | Result |
| --- | --- | --- |
| `cti_groups/Regression` | Leave blank | Existing regression units and source lists |
| `cti_groups/Regression/Hello/Src/hello.c` | Leave blank | One case with the unit settings, companion files and masters |
| `cti_groups/Applications` | Leave blank | Application units using their existing build wrappers |
| `cti_groups/Perf/ex1` | Leave blank | A benchmark with shared utilities and dataset files |
| `cti_groups/ScriptSuites` | Leave blank | Script units. A qualified worker runs the collector when resolving a plan |
| Directory with `dsl.json` and its packet inputs | Leave blank | Open64 DSL cases from the manifest |
| `gcc/testsuite/gcc.target/riscv` | `Regression/RISCV` | Files in one external source directory mapped to a regression unit |
| Directory containing a site benchmark wrapper | `Perf/CPU2017/505.mcf_r` | One benchmark using the application driver |

For example, a site can keep its CPU2017 wrapper and validation settings in private Git and supply licensed inputs and tools separately on an approved worker. Use the [application wrapper contract](#application-wrapper-contract). The external directory becomes the unit's `Src` tree. OpenCTI recognizes `Makefile.CTI` or `Makefile.perf`. Use an existing CTI tree if you need custom hooks or inherited group settings. Enrollment does not generate a SPEC runner, qualify a performance measurement, translate DejaGNU directives or execute code from the repository.

### Register repositories

First [configure Git enrollment](#configure-git-enrollment). The primary checkout appears as `default`. Give each extra repository a stable name and a dedicated, trusted local Git checkout. Run the following operator command once for each additional checkout, then restart the dashboard.

```sh
python3 -B -m cti.repositories --adoption-config /private/cti/adoption.json \
  --register benchmarks --checkout /srv/cti/benchmarks --allow-fetch
```

Omit `--allow-fetch` for read-only local access. The command updates the private configuration's `repositories` map. For example, `"repositories": {"benchmarks": {"checkout": "/srv/cti/benchmarks", "fetch": true}}`. For private repositories use a preconfigured noninteractive Git identity on the operator's host. Keep credentials out of URLs. Only allow fetch on checkouts with a trusted `origin` and Git configuration. The browser cannot submit a remote URL or a checkout location. Remove an extra registration from this map and restart to stop browsing it. Keep its name reserved for the same upstream. Each test belongs to one repository. Enrolling again from that repository advances the active selection and preserves earlier run evidence.

The authenticated API uses POST requests under `/v1/repositories/`. The operations are `list`, `refs`, `fetch`, `browse`, `preview` and `enroll`. Preview saves Git objects under private enrollment state. Enrollment changes the catalog without modifying a checkout or publishing to a remote. Only committed files are read. The reviewed snapshot preserves path spelling, executable bits and tracked dependencies. Shared CTI directory links are expanded from the same commit and the original link targets recorded. Missing dependencies, escaping links, ambiguous source aliases and unresolved submodules require correction before enrollment.

### Register a Git source plan

Supply a worker input archive containing the normal `run.opt` and any required qualification manifest or dependencies. Omit `groups/` because the reviewed Git snapshot supplies it. Select only enrolled tests in the options. For example, set `export SELECTIONS=Perf/Sum` for a benchmark unit. Use a pinned Docker image qualified for that application. For a complete DSL packet supply an empty tar as the worker archive and omit regression options.

```sh
python3 -B -m cti.native_catalog --state-dir "$state" resolve \
  --archive "$worker_inputs" --image "$image" \
  --adoption-config /private/cti/adoption.json --source-review "$review" \
  --source-unit Perf/Sum
```

Use `--source-unit` to prepare one unit within a suite. Use `--source-case Regression/RISCV/example.c` for a standalone regression in a large flat directory. This keeps headers and other supporting files but excludes sibling source files. Use complete units for multi-source tests. Adjust `SELECTIONS` and `TESTS` to match. The enrollment limit is 25,000 files and 128 MiB per snapshot. The native execution packet retains its separate limit of 256 entries and 2 MiB of expanded inputs. Large application trees such as the bundled GSL and HMMER units can be enrolled. They require a smaller qualified packet or a separately provisioned application harness to run.

The native plan records the registered repository, requested ref, commit, source path, reviewed file digest and review ID. Each execution keeps the plan and actual input packet. Debugging and reruns use that evidence even after the Git branch moves. Preserve the enrollment directory for new plan resolutions. Existing saved attempts are independent of it.

### Publish reviewed file changes

For an upload, prepared draft or baseline promotion in the primary Git checkout, stage the review and preview publication locally.

```sh
python3 -B -m cti.git_publish --adoption-config /private/cti/adoption.json --generation "$review"
```

Verify the origin, base revision, files, modes and hashes. To publish, repeat the command with `--approve "$approval"` using the returned approval digest. The reviewed base must be a current branch tip at the single configured origin. The publisher creates only a new `opencti/review-<generation>` branch. Open a pull request for that branch under the site's normal review policy. A competing publication, changed origin or changed source stops the operation. Previously committed sources enrolled through **From Git** need no publication.


## Review Git enrollment in the dashboard

Choose **Add tests** on the dashboard or in **Submit tests**. For a Git suite, the form accepts files directly from your computer. If you see the Classic site or setup guidance, check the [dashboard configuration](#configure-git-enrollment).

1. **Choose a unit.** Select an existing unit or type a new path such as `Regression/Hello`. A new unit needs a parent group with one literal `CHILDREN` list. Check the proposed addition to that list in the preview.
2. **Choose source files.** For a first test, save `int main(void) { return 0; }` as `hello.c` and select it. For a larger case, select all sources, headers and data together. **Primary source** determines the test name. Multiple sources generate a `.list`. To control the name and order, include one `.list` naming each program source exactly once.
3. **Choose a test mode.** For this example, keep **Compile and run** and leave **Output masters** empty. Under **Test settings**, you can upload literal `tmconfig` settings or choose **Add option**, select `OPT_LEVEL`, and enter `0`.
4. **Preview changes.** Check the test name, Git revision, diffs, file modes and binary digests. **Stage reviewed changes** creates a separate checkout. Save the review URL or **Review ID**. Your source checkout and existing results stay unchanged.
5. **Check catalog.** First [register a native plan](#register-the-staged-test) for this review. Then select **Check catalog** to open the matching case in **All tests** and **Submit tests**. Review the worker, compiler and preset before selecting the case and submitting it. Opening either link leaves the queue untouched.

| Test mode | Expected result | What to upload for `hello.c` |
| --- | --- | --- |
| Compile and run | Successful compile, link and program exit. An optional output master enables comparison. | Raw expected output as `hello.out`. An empty file requests comparison against empty output. Omitting the file checks the exit status alone. |
| Compile only | Successful compilation, with linking and execution disabled. | Source and companions only. |
| Check diagnostics | The compiler must reject the source. A registered diagnostic comparison checks both the exit code and exact stderr. | For a rejection alone, omit the master. For comparison, use one C source and a nonempty `hello.err`. The plan owner must register that file and expected compiler exit in [regression-suite.json](../../validation/regression-suite/README.md). |

For example, if the compiler should return 1, the entry for `hello.c` under `cases` in the worker's suite manifest is `{"diagnostic":{"baseline":"hello.err","phase":"compile","exit_code":1}}`. The resolver rejects a missing registration or a different diagnostic master.

The form accepts up to 128 KiB per file and 32 changed files per review, including generated files. The encoded request and saved review each have a 2 MiB limit. Use distinct filenames, including when case is ignored. The form rejects overwrites. To change an existing baseline, use [baseline promotion](scheduling.md#promote-a-saved-output-baseline-in-react).

For an operator-prepared regression, application, benchmark or script suite, expand **Open an enrollment draft**, enter its name without `.json` and select **Review draft**. The [laptop demo](#try-the-add-test-demo-on-your-laptop) creates an example named `hello.json`.

### Classic and React Add tests

| Task | Classic site form | React form for Git suites |
| --- | --- | --- |
| Choose the destination | Enter `CTI_GROUPS`, a target path and site user ID. | The operator configures the checkout once. Choose a relative unit from Git or type its path. |
| Supply inputs | Paste paths accessible to the site. | Select local files. Review generated `Src/hello.tmconfig`, source lists and companion files. |
| Configure a test | Use the configuration file and extra variables. `show_tmconfig` and `show_all_vars` expose inherited site settings. | Choose supported literal options with inline descriptions. **Browse test options** opens the registry. Inspect inherited settings in the suite or resolved plan. Use the site form for environment listings and cycle-count presets. Custom commands require separate qualification. |
| Compare masters | The Classic tool adds a leading and trailing newline to runtime output masters. The form also has a master error field. | Raw output is the default. For Classic padding, set `RUN_TESTS_PAD_OUTPUT=true` and supply unpadded output. Qualified output variants must include the selected master. Use a separate diagnostic test for compiler stderr. |
| Review and publish | **Preview it!** shows the site operation. **Do it!** invokes the configured repository tool. | Preview pins the Git revision. Staging is private. The suite owner publishes approved changes through the project's usual Git process. |
| Record authorship | The site uses a user ID and supports email notifications. | **Author and comment** stores optional author, email and comment with the private review. It sends no email and grants no permissions. |

### Configure Git enrollment

Save a local adoption configuration outside the checkout. Use absolute paths and generate a private token with `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'`.

```json
{
  "checkout": "/absolute/path/to/git-suite",
  "state": "/absolute/path/to/private/adoption-state",
  "drafts": "/absolute/path/to/private/drafts",
  "client_token": "replace_with_your_generated_token"
}
```

Create the drafts directory even if it is empty. Keep drafts and adoption state outside the checkout, separate from results and failure archives. Use mode `0700` for private directories and `0600` for the configuration and draft files. The state directory retains uploaded files, contact details and reviews. Keep it and the token private. If Docker API access is also configured, both configurations must use the same client token.

Start the dashboard with the existing results store. Add `--enable-launcher` when this dashboard should also submit tests.

```sh
python3 -m cti.serve --state-dir /absolute/path/to/results \
  --adoption-config /absolute/path/to/private/adoption.json
```

### Register the staged test

**Staging alone leaves the test catalog unchanged.** The operator resolves a native plan in the dashboard's results store. Use the [base input archive and worker image](web-dashboard-quickstart.md#2-register-one-cpu-test-with-your-compiler). The archive must match the Git files before the reviewed changes. Include the original parent `tmconfig` when changing `CHILDREN`. In `run.opt`, select the staged unit, for example `export SELECTIONS=Regression/Hello`. The resolver adds the reviewed files before test discovery.

Set `state` to the dashboard results directory, `image` to the full worker image ID and `review` to the **Review ID** from the ready generation.

```sh
python3 -B -m cti.native_catalog --state-dir "$state" resolve \
  --archive /absolute/path/to/base-inputs.tar --image "$image" --native-only \
  --adoption-config /absolute/path/to/private/adoption.json --generation "$review"
```

If **Check catalog** finds no matching plan, verify the store, selection, generation ID and preset. A plan with the same test name from another generation does not qualify. To stop using a staged generation for new resolutions, reopen its review and choose **Withdraw generation**, then **Confirm withdrawal**. Existing readers retain their files and previously pinned plans retain their inputs. [Browser and catalog checks](../../validation/git-adoption-dashboard/README.md)

## Legacy add-test tools

For a separately administered Classic site, configure `--legacy-dashboard-url` to offer **Classic Add tests for site repositories**. Without Git enrollment configured, **Add tests** opens that site directly. To offer a return link, include `--git-enrollment` when [publishing the Classic navigation index](scheduling.md#connect-classic-pages-to-registered-react-views).

The [Classic CGI form](../../www/cgi-bin/addtest.cgi) invokes [bin/www/addtest.pl](../../bin/www/addtest.pl). The command takes an absolute test root through `-CTI_GROUPS` and refuses Git-owned groups. Site-specific SVN check-in, access controls and mail remain with that deployment. `TM.pl` has no `add` command.
