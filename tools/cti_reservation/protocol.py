"""Input validation shared by the reservation client and gateway."""

import json
from pathlib import Path
import re

REQUEST = "opencti.reservation-request/v1"
RESPONSE = "opencti.reservation-response/v1"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
RESERVATION_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
MAX_REQUEST_BYTES = 65536


class RequestError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def absolute(value):
    return isinstance(value, str) and value.startswith("/") and len(value) > 1 and "\0" not in value


def validate_request(request):
    if not isinstance(request, dict):
        raise RequestError("invalid_request", "expected a JSON object")
    if request.get("schema") != REQUEST:
        raise RequestError("unsupported_version", f"expected {REQUEST}")

    operation = request.get("operation")
    fields = {"schema", "profile", "operation"}
    if operation in ("submit", "get", "cancel"):
        fields.add("reservation_id")
        if not matches(RESERVATION_ID, request.get("reservation_id")):
            raise RequestError("invalid_request", "expected a lowercase UUIDv4 reservation ID")
    elif operation != "list":
        raise RequestError("invalid_request", "expected submit, get, list, or cancel")

    if operation == "submit":
        fields.add("job")
        job = request.get("job")
        if not isinstance(job, dict) or set(job) != {"work_dir", "argv", "time_minutes"}:
            raise RequestError("invalid_request", "expected work_dir, argv, and time_minutes in job")
        argv = job["argv"]
        if not absolute(job["work_dir"]) or not isinstance(argv, list) or not argv or not absolute(argv[0]):
            raise RequestError("invalid_request", "expected absolute work_dir and executable paths")
        if any(not isinstance(arg, str) or "\0" in arg for arg in argv):
            raise RequestError("invalid_request", "expected string arguments without NUL")
        if type(job["time_minutes"]) is not int or job["time_minutes"] < 1:
            raise RequestError("invalid_request", "expected positive integer time_minutes")
    if set(request) != fields or not matches(NAME, request.get("profile")):
        raise RequestError("invalid_request", "invalid profile or fields for this operation")
    return request


def load_profile(config, name):
    profiles = json.loads(config.read_text())["profiles"]
    if name not in profiles:
        raise RequestError("policy_rejected", "profile is unavailable on this submit host")
    profile = profiles[name]
    required = {"cluster", "partition", "staging_root", "max_time_minutes"}
    if not isinstance(profile, dict) or not required <= profile.keys() or profile.keys() - required - {"account", "node"}:
        raise ValueError(f"incomplete or unknown settings in profile {name}")
    for field in ("cluster", "partition", "account", "node"):
        if field in profile and not matches(NAME, profile[field]):
            raise ValueError(f"invalid {field} in profile {name}")
    if profile["cluster"].lower() == "all":
        raise ValueError(f"profile {name} must name one Slurm cluster")
    limit = profile["max_time_minutes"]
    if type(limit) is not int or not 1 <= limit <= 2147483647 or not absolute(profile["staging_root"]):
        raise ValueError(f"invalid wall-time limit or staging root in profile {name}")
    root = Path(profile["staging_root"]).resolve(strict=True)
    if not root.is_dir() or root == Path("/"):
        raise ValueError(f"invalid staging directory in profile {name}")
    return {**profile, "staging_root": str(root)}


def error_response(code, message):
    return {"schema": RESPONSE, "ok": False, "error": {"code": code, "message": message}}
