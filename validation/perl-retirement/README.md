# Perl-free acceptance

Run these commands from a clean checkout. The source check uses Git to enumerate
tracked files. The container checks use the checkout mounted read-only and need
no Git history, oracle mount or network service. The fixture opens loopback
sockets inside the isolated container.

```sh
python3 -B validation/perl-retirement/source_gate.py
python3 -B Scripts/tests/check_options.py
docker build -t opencti:qualification -f validation/perl-retirement/Dockerfile tools
docker run --rm --network none --read-only --cap-drop ALL --user 65534:65534 \
  --tmpfs /tmp:exec,nosuid,nodev,size=1g,mode=1777 -e PYTHONPATH=/src -e HOME=/tmp \
  -e PYTHONDONTWRITEBYTECODE=1 -v "$PWD:/src:ro" -w /src opencti:qualification \
  python3 -B validation/perl-retirement/source_gate.py --runtime
```

The Python-only release job runs the source check and its boundary tests on
each pull request and push to master. The [release gate](../perl-free/release_gate.py)
checks the Git checkout on the host before starting the isolated controller.
The gate checks Dockerfile packages and commands, Makefile recipes and build
variables, and executable entry points. Historical configuration aliases remain
valid. Run the boundary fixtures with
`python3 -B validation/perl-retirement/test_boundary.py`.

The [dTM pilot](../dtm-native-pilot/Dockerfile) and
[Phase 6 worker](../phase6/native-worker.Dockerfile) use `tools` as their
Docker build context. Both prepare a disposable root filesystem and audit
the final image for inherited files, modules, libraries, interpreter directives
and installed packages. A finding fails the build.

The snapshot test requires Korn shell. The pinned Open64 packets keep their original driver and comparator metadata. Both the old four-argument null-output
form and the three-argument form use Python 3. A supplied interpreter path is
accepted as a compatibility argument and is never executed.

## Contracts

Classic comparator, list, schedule, operator and worker checks use fixed input
bytes, output reports, status codes, rotation generations and protocol records.
The FT11 native fixture checks retained reconciliation records, including the
documented false pass. Controller recovery compares attempt identities before
and after a second restart. The release workflow separately verifies installed
assets, dashboard cutover, and replay.

The historical driver and comparator names ending in `.pl` in pinned packets
are metadata. Only recognized stock names resolve to native handlers. A
custom command that requires an interpreter must be migrated by its owner.
References in logs, release rejection tests and documentation are intentional.

## Historical comparisons

The [manifest](archive/manifest.json) stores 142 SHA-256 receipts for
115 distinct paths. These cover 102 retired checkout files, two superseded
files and 11 Phase 0 tools removed in PR 140. Another 27 versions preserve
the source bytes recorded when the evidence was captured. The seven CGI
sources and the interpreter-dependent migrations live in Git history.

The original commands in historical reports apply to their capture revisions.
The legacy Phase 0 image recipe and launcher are pinned to the PR #141 merge.
The offline audit restores both as data and never builds the original image.

To reproduce the archive, use a clone containing the ledger revisions and
choose a new private file outside the source tree. A reviewer with the archive
can verify it using Python alone. No network, interpreter for legacy code, or
old framework installation is needed for the offline audit.

```sh
python3 -B validation/perl-retirement/archive/verify.py --export /tmp/opencti-history.tar.gz
python3 -B validation/perl-retirement/archive/verify.py --audit /tmp/opencti-history.tar.gz
```

The export reads pinned Git objects as bytes. The audit verifies SHA-256
digests before it reconstructs the capture in a disposable directory, runs
the Python evidence and tamper tests, and removes the temporary copy.
Permissions on recorded read-only files are restored after digest checks
because Git only preserves the executable bit. Direct historical verifiers
expect the original, complete evidence trees. Run the audit command for those
checks. The standard release path uses the native fixtures above.

## Image boundary

`tools/native-worker.Dockerfile` and `tools/dtm-provider.Dockerfile` prepare
disposable compiler and scheduler root filesystems and copy them into fresh
single-layer images. The build removes inherited interpreters, support
modules, libraries and obsolete script entry points. The read-only audit
does not install or execute a compiler. Run it before assigning a new image
to a pool. Use a native Docker context and a pinned Linux image ID.

```sh
docker run --rm --network none --read-only --security-opt no-new-privileges --user 0:0 \
  -v "$PWD/tools/qualify-runtime.py:/audit.py:ro" --entrypoint /usr/bin/python3 \
  "$IMAGE_ID" -IB /audit.py
```

The image preparation command is exclusively for the disposable build stage.
Only the inspection command above is intended for installed runtime images.
