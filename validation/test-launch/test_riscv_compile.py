"""A retained compile-only case keeps its source, identity, and assembly oracle."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from cti.adapters.native_regression import ASSEMBLY_CHECK
from cti.riscv_compile import packet
from cti.riscv_recipes import profile_id
from cti.snapshots import archive_entries
from cti.store import sha256


class RetainedCompileTests(unittest.TestCase):
    def setUp(self):
        self.test = "Regression/riscv-gcc-regression/part12/00076-amo-table-a-6-subword-amo-add-1.case"
        self.case = {"source": "gcc.target/riscv/amo-table-a-6-subword-amo-add-1.c",
                     "coverage": "compile", "action": "compile", "march": "rv64gc", "abi": "lp64d",
                     "optimization": "-O0", "frontend_options": [], "code_model": None, "scalar_alignment": None,
                     "directives": ["dg-do compile", "dg-add-options riscv_a",
                                    r'dg-final { scan-assembler-times "lr.w\t" 1 }',
                                    r'dg-final { scan-assembler-times "sc.w\t" 1 }']}
        self.profile = {"name": "riscv64-local", "platform": "linux/arm64", "march": "rv64gc", "abi": "lp64d",
                        "compiler": "/usr/bin/riscv64-linux-gnu-gcc", "sysroot": "/usr/riscv64-linux-gnu"}

    def retained(self):
        source = ("\n".join("/* { " + directive + " } */" for directive in self.case["directives"])
                  + "\nvoid foo(void) {}\n").encode()
        store = Mock()
        store.read_object.return_value = source
        spec = {"test": self.test, "source_sha256": sha256(source), "profile": profile_id(self.case),
                "case": self.case}
        return store, spec, source

    def test_packet_preserves_the_logical_id_source_and_oracle(self):
        store, spec, source = self.retained()
        entries = archive_entries(packet(store, spec, self.profile))
        unit, name = self.test.rsplit("/", 1)
        filename = self.case["source"].split("/")[-1]
        self.assertEqual(entries[f"groups/{unit}/Src/{filename}"].data, source)
        self.assertEqual(entries[f"groups/{unit}/tmconfig.list"].data.decode().strip(), f"{name}: {filename}")
        manifest = json.loads(entries["regression-suite.json"].data)
        self.assertEqual(manifest["cases"][name]["assembly"],
                         [{"mnemonic": "lr.w", "count": 1}, {"mnemonic": "sc.w", "count": 1}])
        self.assertIn(b"OPT_LEVEL=0", entries["run.opt"].data)

    def test_rejects_unpreserved_assembly_checks_and_changed_source_directives(self):
        self.case["directives"][2] = r'dg-final { scan-assembler "lr.w\t" }'
        store, spec, _ = self.retained()
        with self.assertRaisesRegex(ValueError, "cannot preserve"):
            packet(store, spec, self.profile)
        store.read_object.return_value += b"/* { dg-options \"-O2\" } */\n"
        with self.assertRaisesRegex(ValueError, "captured source does not match"):
            packet(store, spec, self.profile)

    def test_requires_the_retained_isa_and_abi(self):
        store, spec, _ = self.retained()
        with self.assertRaisesRegex(ValueError, "ISA and ABI"):
            packet(store, spec, {**self.profile, "abi": "lp64"})
        store.read_object.assert_not_called()

    def test_assembly_oracle_requires_the_exact_mnemonic_and_count(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / "case.s"
            source.write_text("lr.w:\n\tlr.w a0, (a1)\n\tsc.w a2, a0, (a1)\n")
            for expected, exit_code in ((1, 0), (2, 1)):
                with self.subTest(expected=expected):
                    rules = [{"mnemonic": "lr.w", "count": expected}, {"mnemonic": "sc.w", "count": 1}]
                    result = subprocess.run([sys.executable, "-B", "-c", ASSEMBLY_CHECK, str(source),
                                             json.dumps(rules)], text=True, capture_output=True, check=False)
                    self.assertEqual(result.returncode, exit_code)
                    self.assertIn(f"lr.w: expected {expected}, observed 1", result.stdout)
