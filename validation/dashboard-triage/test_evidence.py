"""Isolated, read-only triage checks against an actual retained object store."""

from pathlib import Path
import shlex
import tempfile
import unittest

from cti.api import APIError
from cti.catalog import Catalog
from cti.ingest import Batch
from cti.records import canonical, identity
from cti.store import Store, sha256
from cti.triage import PREVIEW, READ_LIMIT, describe


class EvidenceTest(unittest.TestCase):
    key = ["campaign", "run", "Suite/sample", "original"]
    aid = identity("attempt", key)

    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.store = Store.create(Path(workspace.name) / "state")

    def capture(self, tag, phase, argv, files, *, baseline=None, compiler=None, missing=(), status="failed", **fields):
        batch = Batch()
        inputs = batch.data(b"isolated inputs")
        plan = batch.data(canonical({"git_source": {"repository": "suite", "revision": "a" * 40}}))
        roles = {"inputs.tar": inputs, "plan.json": plan, "results.tar": batch.data(b"isolated results")}
        native = {"test": self.key[2], "inputs_sha256": inputs, "image_id": "sha256:" + "b" * 64}
        attempt = {"status": status, "raw_tag": tag, "native_replay": native}
        if baseline is not None:
            roles["expected.out"] = native["baseline_sha256"] = batch.data(baseline)
            attempt["native_baseline_id"] = "original"
            batch.add("baseline", ["original"], {"sha256": native["baseline_sha256"]}, [native["baseline_sha256"]])
        batch.add("campaign", self.key[:1], {})
        batch.add("test", [self.key[0], self.key[2]], {})
        batch.add("run", self.key[:2], {"native_plan_id": plan, "compiler": compiler})
        batch.add("attempt", self.key, attempt)
        batch.add("phase", self.key + [phase], {"phase": phase, "order": 1, "outcome": "failed"})
        batch.add("pin", ["native-retention:" + self.aid], {"sha256": plan, "roles": roles}, roles.values())
        steps = [{"argv": command, "stderr": f"{phase}.{i}.stderr", "stdout": f"{phase}.{i}.stdout"}
                 for i, command in enumerate(argv)]
        recipe = {"phases": [{"name": phase, "argv": argv, **fields}], "stem": "sample",
                  "environment": {"CC": "/usr/bin/cc", "PRIVATE_SETTING": "never serialize me"}}
        observation = {"phases": [{"phase": phase, "steps": steps, "disposition": "failed"}]}
        batch.artifact(self.key, {"recipe.json": canonical(recipe), "observation.json": canonical(observation),
                                  **files}, missing=missing)
        batch.add("collection", self.key, {"state": "incomplete" if missing else "acknowledged", "manifest_version": 1})
        self.store.commit("capture", batch.records, batch.objects)
        return Catalog(self.store)

    def test_saved_application_dataset_and_exact_compared_copy(self):
        cat = self.capture("DiffPgmOut", "run", [["make", "validate", "SPECIN=test", "SPECOUT=train"]],
                           {"data/train/output/sample.out": b"97\n", "data/test/output/sample.out": b"98\n",
                            "run/00000001/sample.out": b"98\n", "run/sample.out": b"later edit\n",
                            "compare.results": b"diff failed\n", "run.0.stdout": b"make output\n"},
                           mode="marker", marker="compare.results", compiler="G++ 13.3")
        before = {path: path.read_bytes() for path in (self.store.root / "objects").iterdir()}
        view = describe(cat, self.aid)
        self.assertEqual(view, describe(cat, self.aid))
        self.assertEqual(before, {path: path.read_bytes() for path in (self.store.root / "objects").iterdir()})
        self.assertEqual((view["expected"], view["actual"]), ("97\n", "98\n"))
        self.assertEqual((view["first_difference"], view["first_column"]), (1, 2))
        self.assertEqual(view["comparison_basis"], "SPECIN=test SPECOUT=train")
        self.assertEqual(view["diagnostic"], "diff failed\n")
        self.assertEqual((view["compiler"], view["repository"], view["revision"]), ("G++ 13.3", "suite", "a" * 40))

    def test_failed_compile_step_diagnostic_and_quoted_argv(self):
        argv = ["/usr/bin/cc", "-DNAME=two words", "-c", "bad 'source'.c"]
        message = b"bad 'source'.c:1: error: missing token\n"
        cat = self.capture("CompileErr", "compile", [["cc", "-c", "ok.c"], argv], {
            "compile.0.stderr": b"warning\n", "compile.1.stderr": message, "compile.1.stdout": b"",
            "sample.out.master": b"unused\n", "sample.env": b"private"
        }, baseline=b"unused\n")
        view = describe(cat, self.aid)
        self.assertEqual(shlex.split(view["command"]), argv)
        self.assertEqual(view["diagnostic"], message.decode())
        self.assertIn("version not recorded", view["compiler"])
        self.assertEqual(view["logs"][0], {"name": "compile.1.stderr", "sha256": sha256(message)})
        for key in ("expected", "actual", "first_difference"):
            self.assertIsNone(view[key])
        self.assertNotIn(b"never serialize me", canonical(view))
        self.assertNotIn(b"sample.env", canonical(view))

    def test_compare_filtered_file_and_immutable_master(self):
        cat = self.capture("DiffPgmOut", "compare", [["diff", "sample.out.filter-1", "sample.out.master", "sample.out.diff"]],
                           {"sample.out.filter-1": b"one\ntwo", "sample.out": b"raw\n",
                            "sample.out.master": b"one\ntwo\n"}, mode="filtered_compare", baseline=b"one\ntwo\n")
        view = describe(cat, self.aid)
        self.assertEqual((view["expected"], view["actual"]), ("one\ntwo\n", "one\ntwo"))
        self.assertEqual((view["first_difference"], view["first_column"]), (2, 4))
        self.assertEqual(view["actual_sha256"], sha256(b"one\ntwo"))

    def test_native_regression_compare_uses_saved_output_suffix(self):
        argv = ["bash", "-c", "diff ...", "opencti-diff", "sample.custom", "sample.out.master"]
        cat = self.capture("DiffPgmOut", "compare", [argv], {
            "sample.custom": b"wrong", "sample.out": b"ignored", "sample.out.master": b"right",
            "sample.custom.diff": b"< wrong\n---\n> right\n",
        }, mode="exit_compare", baseline=b"right")
        view = describe(cat, self.aid)
        self.assertEqual((view["expected"], view["actual"]), ("right", "wrong"))
        self.assertIn("> right", view["diagnostic"])

    def test_arbitrary_dsl_comparator_has_no_inferred_master(self):
        cat = self.capture("DiffPgmOut", "compare", [["oracle", "left", "right"]],
                           {"left": b"input", "right": b"argument"}, mode="exit_compare")
        view = describe(cat, self.aid)
        self.assertIsNone(view["expected"])
        self.assertIsNone(view["actual"])
        self.assertEqual(view["command"], "oracle left right")

    def test_empty_baseline_and_bounded_diagnostic_preview(self):
        raw = b"warning\n" * PREVIEW
        cat = self.capture("DiagnosticMismatch", "compile", [["cc", "-c", "sample.c"]],
                           {"compile.0.stderr": raw, "sample.err.master": b""}, baseline=b"",
                           mode="diagnostic_baseline", diagnostic={"baseline": "sample.err.master"})
        view = describe(cat, self.aid)
        self.assertEqual(view["expected"], "")
        self.assertEqual(view["actual"], raw[:PREVIEW].decode())
        self.assertEqual(view["first_difference"], 1)
        self.assertTrue(view["truncated"])
        self.assertEqual(view["logs"][0]["sha256"], sha256(raw))

    def comparison(self, expected, actual):
        cat = self.capture("DiffPgmOut", "compare", [["diff", "sample.out", "sample.out.master"]],
                           {"sample.out": actual, "sample.out.master": expected},
                           mode="exit_compare", baseline=expected)
        return describe(cat, self.aid)

    def test_change_after_preview_has_absolute_utf8_position_and_context(self):
        prefix = ("測定\r\n" * 10000 + "λ🙂").encode()
        view = self.comparison(prefix + b"3\r\n", prefix + b"4\r\n")
        self.assertEqual((view["first_difference"], view["first_column"]), (10001, 3))
        self.assertEqual((view["preview_line"], view["preview_column"]), (9998, 1))
        self.assertEqual(view["expected"], "測定\r\n" * 3 + "λ🙂3\r\n")
        self.assertEqual(view["actual"], "測定\r\n" * 3 + "λ🙂4\r\n")
        self.assertTrue(view["truncated"])

    def test_long_line_at_read_limit_keeps_newline_and_eof_aligned(self):
        common = b"x" * (READ_LIMIT - 1)
        view = self.comparison(common + b"\n", common)
        self.assertEqual((view["first_difference"], view["first_column"]), (1, READ_LIMIT))
        self.assertEqual(view["preview_line"], 1)
        self.assertEqual(view["preview_column"] + len(view["actual"]), READ_LIMIT)
        self.assertEqual(view["expected"], view["actual"] + "\n")
        self.assertLess(len(view["expected"]), 100)

    def test_mid_line_utf8_change_keeps_both_ends_short(self):
        common = ("header\n" + "💡" * PREVIEW).encode()
        tail = b"y" * PREVIEW
        view = self.comparison(common + b"A" + tail, common + b"B" + tail)
        self.assertEqual((view["first_difference"], view["first_column"]), (2, PREVIEW + 1))
        self.assertEqual(view["preview_line"], 2)
        changed = view["first_column"] - view["preview_column"]
        self.assertEqual((view["expected"][changed], view["actual"][changed]), ("A", "B"))
        self.assertLessEqual(len(view["expected"]), 120)

    def test_binary_input_outside_preview_never_reports_text_difference(self):
        prefix = b"same\n" * PREVIEW
        view = self.comparison(prefix + b"\x01", prefix + b"\xff")
        for field in ("expected", "actual", "first_difference", "first_column"):
            self.assertIsNone(view[field])

    def test_oversized_file_has_link_but_no_invented_difference(self):
        raw = b"x" * (READ_LIMIT + 1)
        view = self.comparison(b"a", raw)
        self.assertIsNone(view["first_difference"])
        self.assertIsNone(view["actual"])
        self.assertEqual(view["actual_sha256"], sha256(raw))
        self.assertTrue(view["truncated"])

    def test_corrupt_stderr_never_becomes_a_link_or_preview(self):
        raw = b"original"
        cat = self.capture("CompileErr", "compile", [["cc", "sample.c"]], {"compile.0.stderr": raw})
        self.store.object_file(sha256(raw)).write_bytes(b"corrupt")
        view = describe(cat, self.aid)
        self.assertEqual(view["diagnostic"], "")
        self.assertEqual(view["logs"], [])

    def test_no_guesses_from_incomplete_manifest(self):
        cat = self.capture("CompileErr", "compile", [["cc", "sample.c"]], {"compile.0.stderr": b"unknown"},
                           missing=("verified-worker-return",))
        view = describe(cat, self.aid)
        self.assertEqual(view["phase"], "compile")
        self.assertFalse(view["command"] or view["logs"] or view["diagnostic"])
        path = "/v1/attempts/" + self.aid + "/triage"
        page = cat.resolve(path, "", {}, enable_replay=True).read()
        self.assertFalse(page["replay_available"] or page["terminal_available"])
        self.assertIn("verified-worker-return", page["missing"])
        with self.assertRaisesRegex(APIError, "enable-replay"):
            cat.resolve(path + "-replay", "", {}).write({})

    def test_corrupted_capture_explains_inspection_only(self):
        message = b"lost compiler stderr"
        self.capture("CompileErr", "compile", [["cc", "sample.c"]], {"compile.0.stderr": message})
        self.store.object_file(sha256(message)).write_bytes(b"damaged")
        records, unavailable = self.store.inspection_records()
        cat = Catalog(self.store, records=records, unavailable_objects=unavailable)
        route = cat.resolve("/v1/attempts/" + self.aid + "/triage", "", {}, enable_replay=True)
        page = route.read()
        self.assertFalse(page["replay_available"] or page["terminal_available"])
        self.assertIn("read-only", page["replay_problem"])
        self.assertIn("compile.0.stderr", page["missing"])
        self.assertEqual(page["logs"], [])

    def test_reject_passed_attempts_unknown_ids_and_payloads(self):
        cat = self.capture("SuccessExec", "compile", [["cc", "sample.c"]], {}, status="passed")
        path = "/v1/attempts/" + self.aid + "/triage"
        with self.assertRaisesRegex(APIError, "failed attempt"):
            cat.resolve(path, "", {}).read()
        with self.assertRaises(APIError) as error:
            cat.resolve(path.replace(self.aid, "f" * 64), "", {}).read()
        self.assertEqual(error.exception.status, 404)
        for query, body in (("command=other", {}), ("", {"argv": ["other"]})):
            with self.assertRaisesRegex(APIError, "saved recipe"):
                cat.resolve(path + "-replay", query, {}, enable_replay=True).write(body)
