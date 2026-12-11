"""Apply a Classic TESTS or SKIP_SELECTIONS filter in collector order."""

import os
import sys


def refine(mode, unit, setting, tests):
    selected = set(setting.split())
    if mode == b"include":
        return [test for test in tests if test in selected]
    if mode == b"skip":
        prefix = unit + b"/"
        return [test for test in tests if prefix + test not in selected]
    raise ValueError("unsupported Classic test selection mode")


def main(argv):
    if len(argv) < 3:
        return 2
    mode, unit, setting, *tests = map(os.fsencode, argv)
    try:
        pruned = refine(mode, unit, setting, tests)
    except ValueError:
        return 2
    sys.stdout.buffer.write(b"".join(test + b"\0" for test in pruned))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
