# Classic shell audit verification

Run the Python operator parity suite on loopback and disposable results stores. It checks the Classic selector's status codes, finite candidate traversal, busy fallback, and its portable shell entry point.

```sh
python3 -B validation/python-operator-tools/check.py
```

Use the existing Linux ARM64 legacy fixture for the shell syntax inventory and runtime checks. These commands run with a read-only source mount, private temporary storage, no external network, and a non-root user. The characterization invokes the host sweeper only with an explicit disposable scratch root. It checks top-level and nested dTM protection, explicit roots inside dTM, ordinary removal, and a blocked directory change in the legacy unit launcher.

```sh
shell_syntax_capture=$(mktemp)
git ls-files '*.sh' | docker run --rm -i --pull=never --network none --read-only \
  --tmpfs /tmp:rw,exec,nosuid,mode=1777 --user "$(id -u):$(id -g)" \
  --mount "type=bind,source=$(pwd -P),target=/src,readonly" \
  --entrypoint /usr/bin/python3 opencti:phase0-legacy-ft01-ft03 \
  -B /src/validation/classic-shell-audit/inventory.py --syntax-only > "$shell_syntax_capture"
python3 -B validation/classic-shell-audit/inventory.py --linux-syntax "$shell_syntax_capture"
rm "$shell_syntax_capture"

docker run --rm --pull=never --network none --read-only \
  --tmpfs /tmp:rw,exec,nosuid,mode=1777 --user "$(id -u):$(id -g)" \
  --mount "type=bind,source=$(pwd -P),target=/src,readonly" \
  --entrypoint /usr/bin/python3 opencti:phase0-legacy-ft01-ft03 \
  -B /src/validation/classic-shell-audit/characterize.py
```

The launcher checks use a disposable command with spaces in its path, a mock ClearCase client that runs the quoted command through `/bin/sh`, and a dummy driver reached through the Classic schedule command. The load-daemon checks invoke a copied dispatcher through a `loadd` symlink and exercise zero and empty arguments, exit status, missing and non-executable variants, and simulated HP-UX mapping. The [ARM64 observations](arm64-results.json) record these checks. These fixtures use neither a ClearCase server nor a running load daemon.

The [audit](../../doc/audits/classic-shell-audit.md) gives the cutover priorities. The [inventory](../../doc/audits/classic-shell-inventory.tsv) combines the Linux checks with the macOS interpreter checks and source references. Syntax checks do not execute the audited scripts.
