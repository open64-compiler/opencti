"""Read source filenames using the Classic Regression .list grammar."""

import re
import sys


def read_sources(path):
    token = re.compile(rb"\S+")
    sources = []
    with open(path, "rb") as stream:
        for line in stream:
            if line.startswith(b"#"):
                continue
            # Classic splits on literal spaces and takes the first non-space
            # run within each field. A tab does not start another field.
            for field in line.split(b" "):
                if match := token.search(field):
                    sources.append(match[0])
    return sources


def main(argv):
    if len(argv) != 1:
        return 2
    try:
        sources = read_sources(argv[0])
    except OSError:
        return 1
    # A parsed source cannot contain a newline, even for a non-UTF-8 list.
    sys.stdout.buffer.write(b"\n".join(sources))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
