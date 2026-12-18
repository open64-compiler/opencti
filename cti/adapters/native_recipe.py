"""Route native plans to their existing harness-specific recipe builders."""

from . import native_dsl
from .native_regression import regression_recipe
from .native_wrappers import application_recipe, script_recipe
from .regression_catalog import fail
from ..snapshots import link_destination
from ..store import sha256

ADAPTERS = {
    "regression": regression_recipe,
    "application": application_recipe,
    "script": script_recipe,
}


def verify_enrollment(test, entries, recipe):
    """Validate the final recipe, including any overrides from Submit tests."""
    contract = test["enrollment_contract"]
    actual = [{"path": item["path"], "sha256": item["sha256"]} for item in test.get("sources", ())]
    if (actual != contract["sources"] or any(
            entries[item["path"]].link or sha256(entries[item["path"]].data) != item["sha256"]
            for item in actual)):
        fail("enrollment_sources_changed", "Resolve the same ordered source files reviewed in Add tests.")
    mode, masters = contract["mode"], contract["masters"]
    compile_mode = "checked"
    if mode == "diagnostic":
        compile_mode = "diagnostic_baseline" if masters else "negative"
    expected = [("compile", compile_mode)]
    if mode == "run":
        expected.extend([("link", "checked"), ("run", "negative" if contract["negative_run"] else "checked")])
    phases = {step["name"]: step for step in recipe["phases"]}
    actual = [(step["name"], step["mode"]) for step in recipe["phases"]
              if step["name"] in ("compile", "link", "run")]
    if actual != expected:
        fail("enrollment_mode_changed", "Restore the reviewed phases and exit expectations from Add tests.")
    if ("compare" in phases) != (mode == "run" and bool(masters)):
        fail("enrollment_comparison_changed", "Restore the reviewed output comparison from Add tests.")
    if masters:
        suffix = ".err.master" if mode == "diagnostic" else ".out.master"
        path = recipe.get("baseline", {}).get(recipe["stem"] + suffix)
        if (path not in masters or entries[path].link or sha256(entries[path].data) != masters[path]
                or mode == "run" and phases["run"]["pad"] != contract["padding"]):
            fail("enrollment_comparison_changed", "Choose an uploaded master and its reviewed output padding.")


def build_recipe(test, entries, *, native_only=False):
    # Early regression plans omit the driver. DSL plans already contain the
    # resolved recipe from their versioned manifest.
    driver = test.get("driver", "regression")
    if driver == "dsl":
        return native_dsl.dsl_recipe(test, entries)
    adapter = ADAPTERS.get(driver) if isinstance(driver, str) else None
    if adapter is None:
        fail("unsupported_driver", f"{test.get('id', 'Test')}: this driver has no native recipe adapter")
    recipe = adapter(test, entries, native_only=native_only)
    if "enrollment_contract" in test:
        verify_enrollment(test, entries, recipe)
    if tools := test.get("regression_extension", {}).get("tools"):
        recipe["tools"] = tools
    staged = dict(recipe["files"])
    for source in staged:
        entry = entries.get(source)
        if entry and entry.link is not None and link_destination(source, entry.link) not in staged:
            fail("link_dependency", f"{test['id']}: also stage the regular target for {source} -> {entry.link}")
    return recipe
