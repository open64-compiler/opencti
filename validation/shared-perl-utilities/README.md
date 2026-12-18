# Shared Classic Perl utility migration checks

See the [P1 disposition](../../doc/audits/shared-perl-utilities.md).

Create an isolated reference tree from the merge of PR #105.

```sh
old=$(mktemp -d)
git archive e01d3ecaef7f95f0d3b9e29eae6ab95a69a74231 \
  Scripts bin dtm lib conf tools configure.py | tar -x -C "$old"
chmod 755 "$old"
```

Use the cached [Classic workspace hook container setup](../classic-shell-audit/README.md#classic-workspace-hooks)
with the additional read-only mount `--mount "type=bind,source=$old,target=/old,readonly"`
and final arguments `-B /src/validation/shared-perl-utilities/check.py --oracle /old`.
The seven fixture groups compare the archived scripts and current
primary implementations for the nine utility paths. They cover
private comparator file bytes and permissions, summary reconstruction,
time limits, signal and tree handling, file limits, raw remote wait
status, auxiliary objects, make arguments, declarative schedule loops,
cache output, no-Perl static export and the retained trusted fallback.
A sparse diagnostic log exceeds the dashboard web-view size bound
while still supplying the same cached diagnostic. Original replay
masters and linked evidence targets stay intact.

The numeric loop check compares the exported rows for levels 0 and 1
and inspects the actual `tm-schedule.py -dryrun` commands. The diagnostic
check uses an in-workspace link to a new compiler error with an older
known-failure annotation. It checks the filtered dashboard response,
the saved bytes and link, and refusal of external, chained external,
cyclic, dangling and FIFO targets. Web reads still reject the local link.

Run the two-account test separately in the disposable container. The
controller needs SETUID and SETGID to launch each updater as a different
unprivileged user in group 12000. Both start with umask 0022.

```sh
docker run --rm --pull=never --network none --read-only \
  --tmpfs /tmp:rw,exec,nosuid,mode=1777 --user 0:12000 \
  --cap-drop ALL --cap-add SETUID --cap-add SETGID \
  --mount "type=bind,source=$PWD,target=/src,readonly" \
  --mount "type=bind,source=$old,target=/old,readonly" \
  --entrypoint /usr/bin/python3 opencti:phase0-legacy-ft01-ft03 \
  -B /src/validation/shared-perl-utilities/cache_access.py --oracle /old
```

Both accounts must publish different totals and retain the first
cache in a backup. The Python check also verifies the shared lock mode,
reuse of an older 0644 lock, and rejection of a symlink at the lock path.

Run the existing [Classic comparison and reporting](../classic-shell-audit/README.md)
fixtures with the current container overlays. In particular use
`comparison_evidence.py`, `result_reporting.py`, `auxiliary_build.py`,
`campaign_scripts.py`, and `options_limit_cross_host.py` with
`--classic-home /opt/cti`. Run `remote_recipes.py` in the same
offline container to exercise both mock HP-UX limiter branches.
For `comparison_evidence.py`, provide the older comparator archive
using `--mount "type=bind,source=$retired,target=/retired,readonly"`
and `--env OPENCTI_PERL_ORACLE=/retired`. Prepare it on the host with
the revision pinned in `validation/retired_perl.py`.

```sh
retired=$(mktemp -d)
git archive e514eb87547a94fba1627e947185285682fafef1 \
  Scripts bin dtm lib conf configure.pl | tar -x -C "$retired"
chmod 755 "$retired"
```

From the checkout on the laptop, run:

```sh
python3 -B validation/python-operator-tools/check.py
python3 -B validation/dashboard-metadata/check.py
python3 -B validation/artifact-cgi/check.py
PYTHONPATH=. python3 -B validation/cutover-b11-b13/check.py
```

The first check compares the P0 operators to their archived Perl
oracles, now exercising the Python schedule/cache bridge. The
metadata fixture uses a frozen clock and a disposable deployment;
the artifact fixture verifies the web-view access and size boundary.
B11–B13 uses private local Docker inputs, state stores and evidence.
Remove the disposable archive directories after the validation containers
exit. B02 remains with the verification computer.
