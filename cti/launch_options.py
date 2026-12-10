"""Bounded browser overrides for the native and CUDA compiler drivers."""

import re
import shlex

DEFAULT_PRESET = "Suite defaults"
LEVELS = ("", "0", "1", "2", "3")
COMMON_FLAGS = re.compile(r"-g[0-3]?|-f(?:no-)?(?:inline|fast-math|unroll-loops|omit-frame-pointer|strict-aliasing)")


def flags_from_text(value):
    if not isinstance(value, str) or len(value) > 180 or any(ord(char) < 32 for char in value):
        raise ValueError("Enter up to 180 characters of compiler flags.")
    try:
        flags = shlex.split(value)
    except ValueError as exc:
        raise ValueError("The compiler flags contain an unmatched quote.") from exc
    if len(flags) > 16:
        raise ValueError("Choose at most 16 extra compiler flags.")
    return flags


def check_flags(flags, accepts=COMMON_FLAGS.fullmatch, label="native"):
    for flag in flags:
        if not accepts(flag):
            raise ValueError(f"Unsupported {label} compiler flag {flag!r}. Choose a retained options preset for custom commands.")
