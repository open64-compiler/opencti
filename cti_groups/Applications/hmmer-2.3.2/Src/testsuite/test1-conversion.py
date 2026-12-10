#!/usr/bin/env python3
"""Check that hmmconvert produces identical output for byte-swapped HMMs."""

from filecmp import cmp
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def main():
    if len(sys.argv) != 2:
        print("Wrong argument number.\ntest1-conversion.py <hmmconvert>", file=sys.stderr)
        return 255

    try:
        with TemporaryDirectory(prefix="hmmer-conversion-") as directory:
            expected = Path(directory) / "fn3.hmm"
            swapped = Path(directory) / "fn3-swap.hmm"
            for source, output in (("fn3-bin", expected), ("fn3-bin-swap", swapped)):
                result = subprocess.run(
                    [sys.argv[1], "-F", source, str(output)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                if result.returncode:
                    print("FAILED")
                    return 1
            matched = cmp(expected, swapped, shallow=False)
    except OSError:
        matched = False
    print("ok" if matched else "FAILED")
    return 0 if matched else 1


if __name__ == "__main__":
    sys.exit(main())
