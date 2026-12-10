"""Bind Classic schedules to approved local plans for review in Submit tests."""

import re
from urllib.parse import urlencode

from .api import APIError, Route
from .classic_schedules import NAME
from .native_catalog import require_runnable, retained_plan
from .records import SHA256, StoreError

PREFIX = "Classic schedule · "


class ClassicLaunch:
    def __init__(self, registrations, schedules, store):
        self.schedules = schedules
        self.store = store
        self.plans = {}
        records = store.records() if registrations else []
        for registration in registrations:
            name, separator, plan_id = registration.partition("=")
            if (not separator or not NAME.fullmatch(name) or name not in schedules or name in self.plans
                    or not SHA256.fullmatch(plan_id)):
                raise ValueError("Use --classic-launch NAME=PLAN_ID for a registered Classic schedule.")
            plan = retained_plan(store, plan_id, records)
            require_runnable(plan)
            if plan.get("launch_parent_plan") or plan.get("compile_profile"):
                raise ValueError("Bind a resolved native execution plan for a full campaign.")
            if not plan["tests"]:
                raise ValueError("Bind a native execution plan with at least one test.")
            self.plans[name] = plan_id

    def add_presets(self, presets):
        for name, identifier in self.plans.items():
            presets.setdefault(identifier, set()).add(PREFIX + name)

    def href(self, name):
        return "/launch?" + urlencode({"classic": name}) if name in self.plans else None

    def resolve(self, path, query, launcher):
        match = re.fullmatch(r"/v1/classic-launch/([a-zA-Z0-9_-]{1,64})", path)
        if not match or match[1] not in self.plans or launcher is None:
            return None
        if query:
            raise APIError(400, "invalid_classic_launch", "Select a registered Classic campaign.")
        name = match[1]

        def read():
            identifier = self.plans[name]
            try:
                plan = retained_plan(self.store, identifier)
                _, _, bindings = launcher.available()
            except (OSError, StoreError, ValueError) as exc:
                raise APIError(409, "classic_plan_unavailable", "The approved Classic campaign could not be read.") from exc
            tests = [test["id"] for test in plan["tests"]]
            preset = PREFIX + name
            for test in tests:
                binding = bindings.get((test, "local", plan["image_id"], preset))
                if not binding or binding[2]["id"] != identifier:
                    raise APIError(409, "classic_plan_unavailable", "The approved Classic campaign is unavailable for submission.")
            return {"title": self.schedules[name]["title"], "plan_id": identifier,
                    "machine": "local", "compiler": plan["image_id"], "preset": preset, "tests": tests}

        return Route(read=read)
