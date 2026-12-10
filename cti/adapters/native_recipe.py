"""Route native plans to their existing harness-specific recipe builders."""

from . import native_dsl
from .native_regression import regression_recipe
from .native_wrappers import application_recipe, script_recipe
from .regression_catalog import fail
from ..snapshots import link_destination

ADAPTERS = {
    "regression": regression_recipe,
    "application": application_recipe,
    "script": script_recipe,
}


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
    if tools := test.get("regression_extension", {}).get("tools"):
        recipe["tools"] = tools
    staged = dict(recipe["files"])
    for source in staged:
        entry = entries.get(source)
        if entry and entry.link is not None and link_destination(source, entry.link) not in staged:
            fail("link_dependency", f"{test['id']}: also stage the regular target for {source} -> {entry.link}")
    return recipe
