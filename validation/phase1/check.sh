#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
CTI_TEST_PYTHON="${CTI_TEST_PYTHON:-python3}"
"$CTI_TEST_PYTHON" -B validation/phase0/contracts/validate.py
"$CTI_TEST_PYTHON" -B -m unittest discover -s validation/phase0/contracts
"$CTI_TEST_PYTHON" -B -m unittest discover -s validation/phase1 -v
