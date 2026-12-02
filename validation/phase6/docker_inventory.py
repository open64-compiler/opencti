"""Track qualification resources independently of other local Docker projects."""

import subprocess


def inventory():
    resources = {}
    for kind, options, field in (("container", ["-a", "--no-trunc"], "Names"), ("volume", [], "Name")):
        output = subprocess.check_output(["docker", kind, "ls", *options, "--format", "{{." + field + "}}"],
                                         text=True, timeout=10)
        resources[kind] = {name for name in output.splitlines() if name.startswith(("opencti-", "cti-session-"))}
    return resources
