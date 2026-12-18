"""Failed-attempt inspection and explicit local replay. No user-supplied commands."""

from http import HTTPStatus

from .api import APIError, Route
from .triage import describe
from .triage_replay import fresh_replay, replay_problem


def triage_route(catalog, identifier, detail, query, enable_replay):
    def require_failure():
        if catalog.lookup("attempt", identifier).get("status") != "failed":
            raise APIError(HTTPStatus.CONFLICT, "not_failed", "Choose a failed attempt to triage.")

    def inspect():
        require_failure()
        # A portable entry already has a verified manifest, collection and pins.
        # Don't materialize a potentially large session bundle just to preview a failure.
        source = catalog.portable.get(identifier)
        missing = []
        if source:
            terminal = catalog.replay.session_state is not None
            problem = replay_problem(catalog, identifier)
            if not enable_replay:
                problem = "Start the dashboard with --enable-replay to run saved commands."
            if "files" in source[1]:
                env = source[1]["stem"] + ".env"
                entries = catalog.manifests[identifier]["entries"]
                if not any(item["path"] == env and item["sha256"] for item in entries):
                    terminal = False
                    missing.append(env)
        else:
            saved = catalog.attempt_data(identifier, "preservation", "")
            terminal = saved["session_available"]
            problem = saved.get("replay_problem") or "Automatic replay requires a verified native input and result bundle."
            if saved["evidence"]["replay"] == "provider_replay":
                problem = "This attempt uses provider replay. Check Attempt details for its requirements."
            else:
                missing.extend(saved["missing"])
                for role, context in saved["evidence"]["context"].items():
                    if context["state"] == "incomplete" or (
                            role in ("sources", "commands", "environment") and context["state"] == "unrecorded"):
                        missing.append(role)
        return {
            **describe(catalog, identifier),
            "terminal_available": terminal,
            "replay_available": bool(enable_replay and source and terminal and not problem),
            "replay_problem": problem or "",
            "missing": list(dict.fromkeys(missing)),
        }

    def replay(payload):
        if payload or query:
            raise APIError(HTTPStatus.BAD_REQUEST, "invalid_replay", "Replay accepts only the saved recipe.")
        if not enable_replay or catalog.replay.session_state is None:
            raise APIError(HTTPStatus.FORBIDDEN, "replay_disabled", "Start the dashboard with --enable-replay.")
        require_failure()
        return fresh_replay(catalog, identifier)

    if detail == "triage":
        return Route(read=inspect)
    return Route(write=replay, json_body=True, json_limit=64)
