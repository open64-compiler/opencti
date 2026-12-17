"""Register, approve or administer compiler references through the local service."""

import argparse
from http.client import HTTPConnection
import json
from pathlib import Path

from .compiler_baselines import ADMIN_ROOT, ALIASES, Credential


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True, help="local dashboard service port")
    parser.add_argument("--credentials", type=Path, help="private grant for the operation")
    sub = parser.add_subparsers(dest="operation", required=True)
    sub.add_parser("list", help="list named references and retained snapshots")
    register = sub.add_parser("register", help="register an immutable compiler build")
    register.add_argument("version")
    register.add_argument("image")
    register.add_argument("revision")
    approve = sub.add_parser("approve", help="associate a named baseline with retained compiler results")
    approve.add_argument("alias", choices=ALIASES)
    approve.add_argument("version")
    approve.add_argument("runs", nargs="+")
    for operation in ("retire", "prune-preview", "prune-apply"):
        action = sub.add_parser(operation)
        action.add_argument("snapshot")
        action.add_argument("--reason", required=True)
        if operation == "prune-apply":
            action.add_argument("--preview-id", required=True)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    if args.operation != "list" and args.credentials is None:
        parser.error("--credentials is required for this operation")
    connection = HTTPConnection("127.0.0.1", args.port, timeout=30)
    try:
        if args.operation == "list":
            connection.request("GET", "/v1/compiler-baselines")
        else:
            grant = Credential(args.credentials)
            payload = {key: value for key, value in vars(args).items() if key not in {"port", "credentials", "operation"}}
            endpoint = args.operation.replace("prune-", "prune/")
            connection.request("POST", ADMIN_ROOT + "/" + endpoint, json.dumps(payload),
                               {"Content-Type": "application/json", "Authorization": "Bearer " + grant.token})
        response = connection.getresponse()
        data = json.load(response)
        if response.status != 200:
            parser.exit(1, data.get("error", {}).get("message", response.reason) + "\n")
        print(json.dumps(data["data"], indent=2))
    except (OSError, ValueError) as error:
        parser.exit(1, f"Compiler baseline command failed: {error}\n")
    finally:
        connection.close()


if __name__ == "__main__":
    main()
