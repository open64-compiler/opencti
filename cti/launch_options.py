"""Bounded browser overrides for the native and CUDA compiler drivers."""

import re
import shlex

LEVELS = ("", "0", "1", "2", "3")
COMMON_FLAGS = re.compile(r"-g[0-3]?|-f(?:no-)?(?:inline|fast-math|unroll-loops|omit-frame-pointer|strict-aliasing)")
CUDA_FLAGS = {"-g", "-G", "-lineinfo", "--generate-line-info", "--use_fast_math", "--fmad=true", "--fmad=false"}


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


def check_flags(flags, target):
    for flag in flags:
        valid = flag in CUDA_FLAGS if target == "h20" else COMMON_FLAGS.fullmatch(flag)
        if not valid:
            raise ValueError(f"Unsupported {target.upper()} compiler flag {flag!r}. Choose a retained options preset for custom commands.")
