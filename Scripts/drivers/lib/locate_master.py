"""Locate a qualified Classic regression master without rewriting its path."""

import os
import sys


def fields(value):
    # Perl's split / / keeps leading and internal empty fields.
    value = value.rstrip(b" ")
    return value.split(b" ") if value else ()


def locate(test, driver, tag, qualifier, source_dir, environment):
    setting = environment.get(qualifier, b"")
    values = (
        environment.get(key, b"")
        for key in fields(setting)
        if key != b"COMPILER_VERSION" or driver != b"FC"
    )
    name = b".".join([test, *(value for value in values if value), tag])
    if any(byte in b" \t\n\r\v\f" for byte in name):
        raise ValueError("master name contains whitespace")

    directories = fields(environment.get(b"MASTER_FILE_PATH", b""))
    if not directories:
        raise ValueError("no master search path")
    search = [part if part.startswith(b"/") else source_dir + b"/" + part for part in directories]
    link = name + b".master"
    expected = search[0] + b"/" + name
    for directory in search:
        candidate = directory + b"/" + name
        if os.path.isfile(candidate):
            return candidate, candidate, link, b""
    return b"", expected, link, b'could not locate master "' + name + b'" in: ' + b"".join(
        b" " + directory for directory in search
    )


def main(argv):
    if len(argv) != 5:
        return 2
    try:
        result = locate(*map(os.fsencode, argv), os.environb)
    except (OSError, ValueError):
        return 1
    sys.stdout.buffer.write(b"\0".join(result))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
