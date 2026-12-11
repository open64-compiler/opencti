"""Read the declared keys from the Classic test-level options registry."""

import sys


def read_options(path):
    keys = set()
    with open(path, "rb") as stream:
        for line in stream:
            if line.startswith(b"#"):
                continue
            key = line.rstrip(b"\n").partition(b"@")[0]
            if key in keys:
                raise ValueError("duplicate key")
            keys.add(key)
    return keys


def main(argv):
    if len(argv) != 1:
        return 2
    try:
        keys = read_options(argv[0])
    except (OSError, ValueError):
        return 1
    # Keys cannot contain line feeds. Terminate each record so that an empty
    # key differs from a file with no definitions.
    sys.stdout.buffer.write(b"".join(key + b"\n" for key in sorted(keys)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
