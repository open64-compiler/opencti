"""Exercise direct Git enrollment against disposable CTI groups and native recipes."""
import base64
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cti.adapters import regression_suite
from cti.adapters.native_recipe import build_recipe
from cti.adapters.regression_catalog import RegressionCatalog, ResolutionError, setting
from cti.adoption import git
from cti.api import APIError
from cti.enrollment import preview
from cti.config import ResourcePolicy
from cti.native_catalog import OPEN64_DEFAULTS, resolve_plan
from cti.phase_worker import decide
from cti.registries import registry
from cti.snapshots import Entry, pack
from cti.store import Store
from cti.test_launcher import TestLauncher, selected_native_plan

DEMO = runpy.run_path(str(ROOT / "tools/add-test-demo"))
REGISTRY = registry("options")
CC = shutil.which("cc")


def upload(name, content=b"int main(void) {return 0;}\n"):
    return {"name": name, "content_base64": base64.b64encode(content).decode()}


class DirectEnrollment(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="direct-enrollment-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.service, _, _ = DEMO["create_demo"](self.root / "repo")
        self.before = self.service.head()
        self.base = {"groups/" + path.removeprefix("cti_groups/"): Entry(0o644, data)
                     for path, data in DEMO["BASE_FILES"].items()}

    def tearDown(self):
        self.assertEqual(self.service.head(), self.before)
        self.assertEqual(git(self.service.checkout, "status", "--porcelain"), b"")

    def draft(self, **options):
        body = {"unit": "Regression/New", "sources": [upload("main.c")], "mode": "run",
                "author": "Contributor", "email": "user@example.test", "comment": "A new case", **options}
        return preview(self.service, body, REGISTRY)

    def stage(self, **options):
        review = self.draft(**options)
        identifier = review["id"]
        self.assertEqual(review["state"], "prepared")
        self.assertEqual(review["base_revision"], self.before)
        self.assertEqual(review["enrollment"]["comment"], "A new case")
        self.service.apply(identifier)
        entries = self.service.overlay(identifier, self.base)
        defaults = {**OPEN64_DEFAULTS, "SELECTIONS": "Regression", "CC": CC or "/usr/bin/cc"}
        settings = dict(setting(key + "=" + value, "fixture") for key, value in defaults.items())
        tests = RegressionCatalog(entries, settings, [row["key"] for row in REGISTRY["entries"]]).resolve()["tests"]
        cases = {row["id"]: row for row in tests}
        self.assertEqual(set(cases), {DEMO["EXISTING_TEST"], review["enrollment"]["test"]})
        self.assertNotIn("OPT_LEVEL", cases[DEMO["EXISTING_TEST"]]["options"])
        return identifier, cases[review["enrollment"]["test"]], entries

    def test_new_unit_multisource_companions_and_raw_output(self):
        ident, test, entries = self.stage(
            sources=[upload("api.h", b"void work(void);\n"), upload("main.c"), upload("helper.c", b"void work(void){}\n")],
            config=upload("tmconfig", b'# local options\nOPT_LEVEL="0"\n'),
            options={"CC_OPTIONS": "-g -Wall"}, outputs=[upload("main.out", b"expected\n")])
        self.assertEqual(test["id"], "Regression/New/main.list")
        self.assertEqual(entries["groups/Regression/New/Src/main.list"].data, b"main.c helper.c\n")
        self.assertEqual([Path(row["path"]).name for row in test["auxiliary"]], ["api.h"])
        recipe = build_recipe(test, entries, native_only=True)
        self.assertEqual(len(recipe["phases"][0]["argv"]), 2)
        self.assertIn("-O0", recipe["phases"][0]["argv"][0])
        self.assertIn("-Wall", recipe["phases"][0]["argv"][1])
        self.assertFalse(recipe["phases"][2]["pad"])
        self.assertEqual(entries[recipe["baseline"]["main.out.master"]].data, b"expected\n")
        self.service.rollback(ident)
        with self.assertRaises(APIError):
            self.service.select(ident)

    def test_existing_unit_explicit_list_and_qualified_padded_output(self):
        _, test, entries = self.stage(unit="Regression/Existing",
            sources=[upload("main.c"), upload("extra.c", b""), upload("pair.list", b"extra.c main.c\n")],
            options={"OPT_LEVEL": "2", "RUNTIME_OUTPUT_QUALIFIERS": "OPT_LEVEL", "RUN_TESTS_PAD_OUTPUT": "true"},
            outputs=[upload("pair.2.out", b"selected\n"), upload("pair.3.out", b"other\n")])
        self.assertEqual(entries["groups/Regression/tmconfig"], self.base["groups/Regression/tmconfig"])
        self.assertEqual([Path(row["path"]).name for row in test["sources"]], ["extra.c", "main.c"])
        recipe = build_recipe(test, entries, native_only=True)
        self.assertTrue(recipe["phases"][2]["pad"])
        self.assertEqual(entries[recipe["baseline"]["pair.out.master"]].data, b"\nselected\n\n")

    def test_option_overrides_cannot_skip_or_redirect_reviewed_output(self):
        ident, _, _ = self.stage(outputs=[upload("main.out", b"expected\n")])
        store = Store.create(self.root / "results")
        entries = {**self.base, "groups/Regression/New/Other/main.out": Entry(0o644, b"wrong\n"),
                   "run.opt": Entry(0o644, b"export SELECTIONS=Regression/New\nexport CC=/usr/bin/cc\n")}
        packet = pack(entries)

        def resolve(*args):
            return resolve_plan(store, packet, "sha256:" + "1" * 64, late=args,
                                resource_policy=ResourcePolicy({}), generation=(self.service, ident))

        with patch("cti.native_catalog.DockerWorker") as docker:
            docker.return_value.platform = "linux/arm64"
            for flag in ("OUTPUT_COMPARE=false", "MASTER_FILE_PATH=../Other ../Masters", "RUN_TESTS_PAD_OUTPUT=true"):
                with self.subTest(flag=flag), self.assertRaises(ResolutionError) as error:
                    resolve("Regression_New_main_" + flag)
                self.assertEqual(error.exception.code, "enrollment_comparison_changed")
            docker.return_value.preflight.assert_not_called()
            self.assertEqual(store.records(), [])
            self.assertEqual(resolve()["adoption_generation"], ident)

    def resolve(self, store, ident, *late, extra=None):
        packet = pack({**self.base, **(extra or {}),
                       "run.opt": Entry(0o644, b"export SELECTIONS=Regression/New\nexport CC=/usr/bin/cc\n")})
        with patch("cti.native_catalog.DockerWorker") as docker:
            docker.return_value.platform = "linux/arm64"
            return resolve_plan(store, packet, "sha256:" + "1" * 64, late=late,
                                resource_policy=ResourcePolicy({}), generation=(self.service, ident))

    def test_logical_alias_cannot_pass_a_rejected_upload(self):
        checkout = self.service.checkout
        path = "cti_groups/Regression/Existing/tmconfig.list"
        (checkout / path).write_text("main.c: existing.c\n")
        git(checkout, "add", "--", path)
        git(checkout, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "-qm", "Existing logical test")
        self.before = self.service.head()
        with self.assertRaises(APIError) as error:
            self.draft(unit="Regression/Existing", sources=[upload("main.c", b"#error deliberate rejection\n")])
        self.assertEqual(error.exception.code, "existing_test")

    def test_packet_alias_cannot_replace_reorder_or_hide_reviewed_sources(self):
        ident, _, _ = self.stage(sources=[upload("main.c"), upload("other.c", b"")])
        store = Store.create(self.root / "results")
        for alias in ("main.list: other.c main.c", "main.list: other.c"):
            with self.subTest(alias=alias), self.assertRaises(ResolutionError) as error:
                self.resolve(store, ident, extra={"groups/Regression/New/tmconfig.list": Entry(0o644, alias.encode())})
            self.assertEqual(error.exception.code, "enrollment_sources_changed")
        self.assertEqual(store.records(), [])
        plan = self.resolve(store, ident)
        test, = plan["tests"]
        self.assertEqual([Path(source["path"]).name for source in test["sources"]], ["main.c", "other.c"])
        test["sources"][0]["sha256"] = "0" * 64
        with self.assertRaises(ResolutionError) as error:
            selected_native_plan(store, plan, {test["id"]}, "cc", "Preset", "", [])
        self.assertEqual(error.exception.code, "enrollment_sources_changed")

    def test_inherited_and_late_settings_cannot_change_reviewed_phases_or_exits(self):
        store = Store.create(self.root / "results")
        for mode, flags in (("compile", ["Regression_New_main_LINK_TESTS=true", "Regression_New_main_RUN_TESTS=true"]),
                            ("diagnostic", ["Regression_New_main_CT_NEG=false"]),
                            ("run", ["RUN_TESTS_NEG=true"]), ("run", ["LT_NEG=true"]),
                            ("run", ["Regression_New_main_RUN_TESTS_CHECK_EXIT=false"])):
            ident, _, _ = self.stage(mode=mode, author=flags[0])
            with self.subTest(mode=mode, flags=flags), self.assertRaises(ResolutionError) as error:
                self.resolve(store, ident, *flags)
            self.assertEqual(error.exception.code, "enrollment_mode_changed")
        self.assertEqual(store.records(), [])
        ident, _, _ = self.stage(options={"RUN_TESTS_NEG": "true"})
        self.resolve(store, ident)

    def test_enrollment_binding_and_master_are_verified_again_before_submit(self):
        store = Store.create(self.root / "results")
        ident, _, _ = self.stage(options={"OPT_LEVEL": "2", "RUNTIME_OUTPUT_QUALIFIERS": "OPT_LEVEL"},
                                 outputs=[upload("main.2.out", b"reviewed\n")])
        plan = self.resolve(store, ident, extra={"groups/Regression/New/Masters/main.3.out": Entry(0o644, b"other\n")})
        stale, _, _ = self.stage()
        self.resolve(store, stale)
        with patch("cti.test_launcher.repository_tests", return_value={}), patch("cti.test_launcher.Thread"):
            launcher = TestLauncher(ROOT, store, [store], {}, {plan["id"]: {"Reviewed"}})
        self.addCleanup(launcher.close)
        case = "Regression/New/main.c"
        link = launcher.enrollment(self.service.review(ident))["bindings"][case]
        choices = next(row for row in launcher.catalog()["tests"] if row["id"] == case)["choices"]
        self.assertEqual([row["preset"] for row in choices if row["binding"] == link], ["Reviewed"])
        request = {"request_id": "f" * 32, "tests": [case], "compiler": plan["image_id"], "binding": link}
        snapshot = store.records()
        with self.assertRaises(APIError) as error:
            launcher.submit(request)
        self.assertEqual(error.exception.code, "enrollment_changed")
        for level in ("0", "3"):
            with self.subTest(level=level), self.assertRaises(APIError) as error:
                launcher.submit({**request, "preset": "Reviewed", "optimization": level})
            self.assertEqual(error.exception.code, "invalid_launch")
        self.assertEqual(store.records(), snapshot)
        selected_native_plan(store, plan, {case}, "cc", "Reviewed", "2", [])

    def test_run_compile_and_negative_without_masters(self):
        for mode, expected in (("compile", ["checked"]), ("diagnostic", ["negative"]),
                               ("run", ["checked", "checked", "checked"])):
            _, test, entries = self.stage(mode=mode)
            recipe = build_recipe(test, entries, native_only=True)
            self.assertEqual([p["mode"] for p in recipe["phases"]], expected)

    @unittest.skipUnless(CC, "A local C compiler is required")
    def test_diagnostic_requires_registered_comparison_and_matches_real_stderr(self):
        source = b"#error enrolled diagnostic\n"
        (self.root / "main.c").write_bytes(source)
        result = subprocess.run([CC, "-c", "main.c"], cwd=self.root, capture_output=True, timeout=20)
        self.assertIn(b"enrolled diagnostic", result.stderr)
        ident, test, entries = self.stage(mode="diagnostic", sources=[upload("main.c", source)],
                                          diagnostics=[upload("main.err", result.stderr)])
        check = self.service.check_promotion_comparisons
        with self.assertRaises(APIError):
            check(ident, [test])
        for spec in ({"baseline": "wrong.err"}, {"phase": "link"}, {}):
            manifest = {"schema": "opencti.regression-suite/v1", "unit": "Regression/New",
                        "worker": {"compiler": CC, "platform": "linux/arm64"},
                        "cases": {"main.c": {"diagnostic": {"baseline": "main.err", "exit_code": result.returncode, **spec}}}}
            regression_suite.attach({"tests": [test]}, manifest)
            if spec:
                with self.assertRaises(APIError):
                    check(ident, [test])
        check(ident, [test])
        recipe = build_recipe(test, entries, native_only=True)
        phase, = recipe["phases"]
        observed = subprocess.run(phase["argv"][0], cwd=self.root, capture_output=True, timeout=20)
        steps = [{"returncode": observed.returncode, "signal": None, "timed_out": False, "launch_error": False}]
        path = self.root / phase["diagnostic"]["baseline"]
        path.write_bytes(entries[recipe["baseline"]["main.err.master"]].data)
        self.assertEqual(decide(phase, steps, b"", self.root, observed.stderr)[1], "SuccessExec")
        path.write_bytes(b"wrong diagnostics")
        self.assertEqual(decide(phase, steps, b"", self.root, observed.stderr)[1], "DiagnosticMismatch")
        self.assertEqual(entries[recipe["baseline"]["main.err.master"]].data, result.stderr)

    def test_conflicts_invalid_names_and_unsupported_options_do_not_create_a_plan(self):
        before = set((self.service.root / "plans").iterdir())
        for bad in ({"unit": "../bad"}, {"unit": "Applications/Hello"}, {"unit": "Regression/existing"},
                    {"unit": "Regression/Existing", "sources": [upload("existing.cpp")]},
                    {"unit": "Regression/Existing", "sources": [upload("EXISTING.c")]},
                    {"unit": "Regression/Existing/New"}, {"unit": "Regression/Missing/New"}, {"unit": "Regression/Src"},
                    {"sources": [upload("../bad.c")]}, {"sources": [upload("api.h")]},
                    {"sources": [upload("huge.c", b"x" * (128 * 1024 + 1))]},
                    {"sources": [upload("main.c"), upload("missing.list", b"other.c")]},
                    {"sources": [upload("main.c"), upload("main.c.list", b"main.c")]},
                    {"sources": [upload("main.c"), upload("main.cpp")]},
                    {"sources": [upload("main.c"), upload("main.tmconfig")]},
                    {"diagnostics": [upload("main.err")]}, {"outputs": [upload("other.out")]},
                    {"outputs": [upload("main.c")], "options": {"OUTPUT_MASTER_SUFFIX": "c"}},
                    {"config": upload("tmconfig", b"RUN_TESTS=false")},
                    {"config": upload("tmconfig", b"OPT_LEVEL=2"), "options": {"OPT_LEVEL": "3"}},
                    {"config": upload("tmconfig", b"CC_OPTIONS=$(uname)")},
                    {"options": {"CC_OPTIONS": "-fplugin=bad.so"}}, {"options": {"PRE_RUN_HOOKS": "custom"}},
                    {"options": {"OUTPUT_COMPARE": "true"}}, {"options": {"CHILDREN": "other"}},
                    {"options": {"TEST_AUXFILES": "missing.h"}},
                    {"checkout": "/other"}):
            with self.subTest(bad=list(bad)), self.assertRaises(APIError):
                self.draft(**bad)
        self.assertEqual(set((self.service.root / "plans").iterdir()), before)


if __name__ == "__main__":
    unittest.main()
