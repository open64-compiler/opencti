# Classic configuration

Run `python3 -B validation/perl-retirement/check_configure.py` in the
[qualification image](../perl-retirement/README.md) or a clean installation
with Python 3 and a JDK. The test installs the templates twice in a private
directory, checks the generated home and dTM endpoints, and checks that
reconfiguration produces the same bytes.

The original migration comparison is in the [historical archive](../perl-retirement/archive/manifest.json).
