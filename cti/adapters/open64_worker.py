"""Preflight profiles for existing Open64 regression worker images."""

from typing import NamedTuple


class CompilerProbe(NamedTuple):
    command: str
    version_prefix: str
    unavailable: str


STOCK_OPEN64_PROBE = (
    'test -r /opt/cti/bin/TM.pl && test -x /usr/bin/perl && test -x /bin/bash '
    '&& test -x /usr/local/bin/perl && test -x /opt/open64/bin/opencc '
    '&& test -x /usr/bin/timeout && command -v sha256sum >/dev/null && command -v ksh >/dev/null '
    '&& /usr/bin/perl -e "exit 0" && /opt/open64/bin/opencc --version'
)
NATIVE_OPEN64_PROBE = (
    'test -x /usr/bin/python3 && test -x /bin/bash && test -x /usr/bin/timeout '
    '&& test -x /usr/bin/diff && command -v tar >/dev/null && /opt/open64/bin/opencc --version'
)

STOCK_OPEN64 = CompilerProbe(STOCK_OPEN64_PROBE, "Open64 Compiler Suite:",
                             "Worker cannot run stock Test Manager, Perl and Open64")
NATIVE_OPEN64 = CompilerProbe(NATIVE_OPEN64_PROBE, "Open64 Compiler Suite:",
                              "Native worker requires Open64, Python 3, Bash, diff, tar and timeout")
