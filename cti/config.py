"""Load the installation's port and operator-owned native provider resource policy."""

import json
import os
from pathlib import Path
import sys

from .adapters.native_dsl import DSL_LIMITS
from .api import unique_keys
from .backends.docker import LIMITS, PLATFORM
from .worker_profiles import PLATFORMS, resource_ranges, resources

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PORT = 8765
CONFIG_LIMIT = 64 * 1024
LOCAL_DOCKER = "local-docker"
OPEN64_DSL = "open64-dsl"


def default_path():
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/OpenCTI/laptop/config.json"
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return config / "opencti/config.json"


def valid_port(value):
    if type(value) is not int or not 0 <= value <= 65535:
        raise ValueError("port must be an integer from 0 to 65535")
    return value


def validate_layer(layer):
    ranges = resource_ranges(expanded=True)
    if not isinstance(layer, dict) or layer.keys() - ranges.keys():
        raise ValueError("Unknown or invalid Local Docker resource setting")
    for key, value in layer.items():
        low, high = ranges[key]
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"Local Docker {key} must be an integer from {low} to {high}")


class ResourcePolicy:
    def __init__(self, value):
        if not isinstance(value, dict) or value.keys() - {LOCAL_DOCKER}:
            raise ValueError("Resource policies currently support the local-docker provider")
        self.local = value.get(LOCAL_DOCKER)
        if self.local is None and LOCAL_DOCKER not in value:
            return
        if not isinstance(self.local, dict) or self.local.keys() - {"platform", "defaults", "harnesses"}:
            raise ValueError("Local Docker policy accepts platform, defaults, and harnesses")
        platform = self.local.get("platform", PLATFORM)
        if not isinstance(platform, str) or platform not in PLATFORMS:
            raise ValueError("Local Docker policy platform must be linux/arm64 or linux/amd64")
        validate_layer(self.local.get("defaults", {}))
        harnesses = self.local.get("harnesses", {})
        if not isinstance(harnesses, dict) or harnesses.keys() - {OPEN64_DSL}:
            raise ValueError("The supported Local Docker harness override is open64-dsl")
        for layer in harnesses.values():
            validate_layer(layer)
        self.effective()
        self.effective(OPEN64_DSL)

    def effective(self, harness=None, *, platform=None, explicit=None):
        if self.local is None:
            return explicit
        local = self.local or {}
        dsl = harness == OPEN64_DSL
        defaults = local.get("defaults", {})
        override = local.get("harnesses", {}).get(harness, {})
        base = DSL_LIMITS if dsl else LIMITS
        values = {"file_mib": 8, "capture_mib": 8, "tmpfs_mib": 64, **base, **defaults, **override, **(explicit or {})}
        values["platform"] = platform or values.get("platform", local.get("platform", PLATFORM))
        inherited_timeout = min(60 if dsl else 25, values["timeout_seconds"] - 1)
        values.setdefault("phase_timeout_seconds", inherited_timeout)
        resources(values, expanded=True)
        if self.local is not None and values["file_mib"] < values["capture_mib"]:
            raise ValueError("Local Docker file_mib must be at least capture_mib so the worker can save its archive")
        return values

    def dsl_default_timeout(self, profile):
        local = self.local or {}
        configured = "phase_timeout_seconds" in local.get("defaults", {}) or (
            "phase_timeout_seconds" in local.get("harnesses", {}).get(OPEN64_DSL, {}))
        return profile["phase_timeout_seconds"] if configured else min(30, profile["phase_timeout_seconds"])


def load_config(path=None):
    explicit = path is not None
    path = Path(path).expanduser() if explicit else default_path()
    try:
        path = path.resolve(strict=True)
    except FileNotFoundError:
        if explicit:
            raise
        return DEFAULT_PORT, ResourcePolicy({})
    if path == ROOT or ROOT in path.parents:
        raise ValueError("configuration must be outside the source checkout")
    with path.open("rb") as stream:
        data = stream.read(CONFIG_LIMIT + 1)
    if len(data) > CONFIG_LIMIT:
        raise ValueError("OpenCTI configuration exceeds 64 KiB")
    try:
        config = json.loads(data, object_pairs_hook=unique_keys)
    except (ValueError, RecursionError) as exc:
        raise ValueError("OpenCTI configuration must be valid JSON with unique keys") from exc
    if not isinstance(config, dict) or config.keys() - {"port", "resources"}:
        raise ValueError("OpenCTI configuration must be an object with optional port and resources")
    return valid_port(config.get("port", DEFAULT_PORT)), ResourcePolicy(config.get("resources", {}))
