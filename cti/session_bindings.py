"""Opt-in bindings between recorded attempts and the existing Terminal registry."""

from http import HTTPStatus
import json
from pathlib import Path
import subprocess

from tools.cti_session.capture import SessionError
from tools.cti_session.dashboard import Registry, link

from .api import APIError
from .records import digest_value


class SessionBindings:
    def __init__(self, config):
        data = json.loads(config.read_bytes())
        if not isinstance(data, dict) or set(data) != {"registry", "bindings"}:
            raise ValueError("session bindings require a registry path and a bindings map")
        if not isinstance(data["registry"], str) or not Path(data["registry"]).is_absolute():
            raise ValueError("expected an absolute dashboard registry path")
        if not isinstance(data["bindings"], dict):
            raise ValueError("session bindings must be keyed by attempt ID")
        self.registry = Registry(Path(data["registry"]))
        self.bindings = {digest_value(key): digest_value(value) for key, value in data["bindings"].items()}

    def launch(self, attempt_id, expected):
        registration = self.bindings.get(attempt_id)
        if not registration:
            raise APIError(HTTPStatus.CONFLICT, "session_unavailable", "No local registration exists for this attempt")
        try:
            record = self.registry.get(registration)
            spec = self.registry.validate(record)
            work = next(tree for tree in spec["trees"] if tree["id"] == spec["work_tree"])
            if (spec["attempt_id"] != expected["attempt_id"] or record["attempt"] != expected["attempt_id"]
                    or spec["cwd"] != expected["cwd"] or record["cwd"] != expected["cwd"]
                    or work["source"]["sha256"] != expected["sha256"]):
                raise SessionError("capture identity or directory changed")
            receipt = self.registry.launch(link(registration))
        except (KeyError, OSError, ValueError, SessionError, subprocess.SubprocessError) as exc:
            raise APIError(
                HTTPStatus.CONFLICT, "session_unavailable",
                "The registered capture is stale or Terminal launch is unavailable",
            ) from exc
        return {"attempt_id": attempt_id, "registration": registration, "terminal_window": receipt["terminal_window"]}
