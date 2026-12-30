#!/bin/sh
# Run from the repository root with Python, Node, ksh and Docker installed.
set -eu
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
python3 -m venv "$work/phase0"
"$work/phase0/bin/python" -m pip install -q -r validation/phase0/contracts/requirements.txt
"$work/phase0/bin/python" -B validation/phase0/current.py --output "$work/phase0-current.json"

python3 -B Scripts/tests/check_options.py

docker build --pull=false -t opencti:qualification -f validation/perl-retirement/Dockerfile tools
docker run --rm --network none --read-only --user 0:0 --security-opt no-new-privileges \
  -v "$PWD/tools/qualify-runtime.py:/audit.py:ro" opencti:qualification python3 -IB /audit.py
docker run --rm --network none --user 65534:65534 --cap-drop ALL --read-only \
  --tmpfs /tmp:exec,nosuid,nodev,size=1g,mode=1777 -e HOME=/tmp -e PYTHONPATH=/src \
  -e PYTHONDONTWRITEBYTECODE=1 -v "$PWD:/src:ro" -w /src opencti:qualification \
  python3 -B validation/perl-retirement/source_gate.py --runtime
