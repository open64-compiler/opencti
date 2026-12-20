"""Check the Open64 worker's argument and output contract without Docker."""

from contextlib import redirect_stderr
from io import StringIO
import json
import os
from pathlib import Path
import runpy
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
WRAPPER = HERE.parents[1] / "tools/open64-rvcc"
DRIVER = "/opt/open64-rv/bin/opencc"
ASSEMBLER = "/usr/bin/clang-19"
DEFAULTS = ("-march=rv64gc", "-mabi=lp64d", "-O0")


def elf_header(flags, *, machine=243, kind=1, version=1, size=64):
    """Little-endian ELF64 relocatable object header with RISC-V e_flags."""
    return struct.pack("<16sHHIQQQIHHHHHH", b"\x7fELF\x02\x01\x01", kind, machine, version,
                       0, 0, 0, flags, size, 0, 0, 64, 0, 0)


class WrapperTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(folder.name)
        Path("case.c").write_text("int x;\n")
        self.assembly = b".text\n"
        self.commands = []
        self.status = {}
        self.header = elf_header(5)  # RVC and double-float ABI

    def fake_run(self, args, **kwargs):
        self.assertFalse(kwargs.get("shell"))
        argv = list(map(str, args))
        self.commands.append(argv)
        program = argv[0]
        self.assertIn(program, (DRIVER, ASSEMBLER))
        output = Path(argv[argv.index("-o") + 1])
        self.assertTrue(output.resolve().is_relative_to(Path.cwd()))
        # A failing assembler can still leave partial output.
        output.write_bytes(self.assembly if program == DRIVER else self.header)
        return subprocess.CompletedProcess(argv, self.status.get(program, 0))

    def invoke(self, *args):
        self.commands.clear()
        stderr = StringIO()
        with patch("subprocess.run", self.fake_run), patch.object(sys, "argv", [str(WRAPPER), *args]), \
                redirect_stderr(stderr):
            try:
                runpy.run_path(str(WRAPPER), run_name="__main__")
            except SystemExit as error:
                if isinstance(error.code, str):
                    stderr.write(error.code)
                    return 1, stderr.getvalue()
                return error.code or 0, stderr.getvalue()
        return 0, stderr.getvalue()

    def test_driver_and_integrated_assembler_share_the_exact_target(self):
        profiles = json.loads((HERE / "profiles.json").read_text())
        self.assertEqual(len(profiles), 7)
        for name, profile in profiles.items():
            with self.subTest(case=name):
                source = Path(name).name
                Path(source).write_text("int x;\n")
                self.header = elf_header(5 if profile["abi"] == "lp64d" else 1)
                target = ("-march=" + profile["march"], "-mabi=" + profile["abi"])
                flags = ("-O0", *profile["flags"], "-Iheaders with spaces")
                code, log = self.invoke(*target, "--sysroot=/opt/open64-rv/target-include",
                                        *flags, "-c", source)
                self.assertEqual(code, 0, log)
                driver, assembler = self.commands
                self.assertEqual((driver[0], assembler[0]), (DRIVER, ASSEMBLER))
                for arg in target:
                    self.assertEqual(driver.count(arg), 1)
                    self.assertEqual(assembler.count(arg), 1)
                for arg in ("-clang", "-S", *flags):
                    self.assertIn(arg, driver)
                self.assertIn("-isysroot/opt/open64-rv/target-include", driver)
                self.assertIn("--sysroot=/opt/open64-rv/target-include", assembler)
                self.assertIn("-fintegrated-as", assembler)
                self.assertIn("-c", assembler)
                self.assertIn(driver[driver.index("-o") + 1], assembler)
                self.assertEqual(Path(source).with_suffix(".s").read_bytes(), b".text\n")
                self.assertEqual(Path(source).with_suffix(".o").read_bytes(), self.header)

    def test_assembly_only_preserves_dialect_pic_and_optimization(self):
        for level in ("-O0", "-O1", "-O2", "-O3"):
            with self.subTest(level=level):
                flags = ("-march=rv64gc", "-mabi=lp64d", level, "-std=gnu89", "-fpic")
                path = Path(f"{level[1:]}.s")
                code, log = self.invoke(*flags, "-S", "case.c", "-o", str(path))
                self.assertEqual(code, 0, log)
                driver, = self.commands
                self.assertEqual(driver[0], DRIVER)
                self.assertEqual([a for a in driver if a.startswith("-O")], [level])
                self.assertEqual("-fno-inline" in driver, level == "-O0")
                for arg in (*flags, "-S", "-clang"):
                    self.assertIn(arg, driver)
                self.assertEqual(path.read_bytes(), b".text\n")
                self.assertFalse(Path("case.o").exists())

    def test_assembly_scan_replaces_only_the_private_assembly(self):
        code, log = self.invoke(*DEFAULTS, "-c", "case.c")
        self.assertEqual(code, 0, log)
        self.assertEqual(Path("case.s").read_bytes(), self.assembly)
        self.assembly = b".text\n\tcbo.clean (a0)\n"
        code, log = self.invoke(*DEFAULTS, "-S", "case.c", "-o", "case.s")
        self.assertEqual(code, 0, log)
        self.assertEqual(Path("case.s").read_bytes(), self.assembly)
        self.assertEqual(Path("case.o").read_bytes(), self.header)
        self.assertEqual([args[0] for args in self.commands], [DRIVER])

    def test_linked_targets_preserve_original_evidence(self):
        original = Path("saved")
        original.write_bytes(b"prior attempt")
        for filename in ("case.s", "case.o", "case.B", "case.t"):
            for kind in ("symlink", "hardlink"):
                with self.subTest(filename=filename, kind=kind):
                    path = Path(filename)
                    if kind == "symlink":
                        path.symlink_to(original)
                    else:
                        path.hardlink_to(original)
                    try:
                        code, log = self.invoke(*DEFAULTS, "-c", "case.c")
                        self.assertNotEqual(code, 0, log)
                        self.assertEqual(self.commands, [])
                        self.assertTrue(path.samefile(original))
                        self.assertEqual(original.read_bytes(), b"prior attempt")
                    finally:
                        path.unlink()

    def test_output_cannot_alias_a_driver_intermediate(self):
        for name in ("case.B", "case.t"):
            code, log = self.invoke(*DEFAULTS, "-c", "case.c", "-o", name)
            self.assertNotEqual(code, 0, log)
            self.assertEqual(self.commands, [])

    def test_conflicts_and_unreviewed_options_stop_before_launch(self):
        for extra in ("-O2", "-S", "-mabi=lp64", "-march=rv64imac", "-Yf,/tmp",
                      "-Wf,-load,plugin.so", "@unreviewed", "another.c"):
            with self.subTest(extra=extra):
                code, log = self.invoke(*DEFAULTS, "-c", "case.c", extra)
                self.assertNotEqual(code, 0, log)
                self.assertEqual(self.commands, [])

    def test_phase_failures_propagate_without_publishing_an_object(self):
        for program, status in ((DRIVER, 19), (ASSEMBLER, 27)):
            with self.subTest(program=program):
                self.status = {program: status}
                code, log = self.invoke(*DEFAULTS, "-c", "case.c", "-o", "result.o")
                self.assertEqual(code, status, log)
                self.assertEqual(self.commands[-1][0], program)
                self.assertFalse(Path("result.o").exists())
                if program == ASSEMBLER:
                    self.assertEqual(Path("case.s").read_bytes(), self.assembly)

    def test_invalid_objects_cannot_replace_evidence(self):
        Path("case.o").write_bytes(b"original object")
        for header in (elf_header(1), elf_header(5, machine=62), elf_header(5, kind=2),
                       elf_header(5, version=0), elf_header(5, size=52), b"\x7fELF"):
            with self.subTest(header=header):
                self.header = header
                code, log = self.invoke(*DEFAULTS, "-c", "case.c")
                self.assertNotEqual(code, 0, log)
                self.assertIn(ASSEMBLER, [cmd[0] for cmd in self.commands])
                self.assertEqual(Path("case.o").read_bytes(), b"original object")


if __name__ == "__main__":
    unittest.main()
