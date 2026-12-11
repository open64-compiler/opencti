"""One logical test inventory for results browsing and submission."""

from .api import APIError
from .catalog import Catalog
from .records import StoreError


class TestInventory:
    def __init__(self, sources):
        self.tests = {}
        self.views = []
        self.checks = {}
        self.unavailable = []
        for index, (label, load) in enumerate(sources):
            try:
                catalog = load()
            except (APIError, OSError, StoreError) as exc:
                self.unavailable.append((index, label, str(exc)))
                continue
            self.views.append((index, label, catalog))
            for test, case_label, _, _, _, _ in catalog.test_history:
                self.add(test, label=case_label)
            for aid in sorted(catalog.original_attempts):
                attempt = catalog.items["attempt"][aid]
                entry = self.add(catalog.logical_test(attempt), label=attempt.get("label"))
                entry["histories"].append({
                    "campaign": catalog.items["campaign"][attempt["campaign_id"]]["label"],
                    "attempt_id": aid,
                    "source": index,
                })

    @classmethod
    def for_stores(cls, stores):
        return cls([(f"Store {index + 1}", lambda store=store: Catalog(store))
                    for index, store in enumerate(stores)])

    def add(self, test, *, label=None):
        entry = self.tests.setdefault(test, {"id": test, "label": label or test,
                                            "group": test.rpartition("/")[0] or "Retained tests", "histories": []})
        if label and entry["label"] == test:
            entry["label"] = label
        return entry

    def register(self, tests):
        for test, group in tests.items():
            self.add(test)["group"] = group

    def ordered(self):
        return sorted(self.tests.values(), key=lambda entry: (
            entry["group"].casefold(), entry["label"].casefold(), entry["id"]))
