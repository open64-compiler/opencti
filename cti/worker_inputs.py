"""Shared Open64 defaults and bounded result-file reads."""

import stat

DEFAULT_OPTIONS = """\
export CTI_TARGET_COMPILER=OPENCC
export DATA_MODE=+DD64
export DATA_MODE_MAPPING='+DD64/-m64'
export CTI_OPT_SIGN=-
export OPT_LEVEL=0
export CTI_COMPILE_HOST_OS=Linux
export CTI_RUN_HOST_OS=Linux
export DTM_CPUARCH=x86_64
export DTM_OPSYS=Linux
export LANG=C LC_ALL=C
"""



def collect_artifacts(directory, filenames):
    files = {}
    for label, filename in filenames.items():
        path = directory / filename
        try:
            details = path.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISREG(details.st_mode) and details.st_size <= 1024 * 1024:
            files[label] = path.read_bytes()
    return files
