"""Verify that input packets can be retained without unsafe host extraction."""

from io import BytesIO
from pathlib import Path
import os
import tarfile
import tempfile
import unittest

from cti.snapshots import Entry, archive_entries, pack, read_regular, test_paths


def malformed(items):
    stream = BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for name, kind in items:
            member = tarfile.TarInfo(name)
            member.type = kind
            if kind in (tarfile.LNKTYPE, tarfile.SYMTYPE):
                member.linkname = "groups/source.c"
            archive.addfile(member, BytesIO())
    return stream.getvalue()


class SnapshotTests(unittest.TestCase):
    def test_packet_is_reproducible_and_keeps_case_modes_and_empty_directories(self):
        inputs = {
            "groups/Regression/Unit/Src/same.C": Entry(0o644, b"C++"),
            "groups/Regression/Unit/Src/same.c": Entry(0o444, b"C"),
            "initial-work/empty": Entry(0o755, None),
            "dependencies/filter.sh": Entry(0o755, b"#!/bin/sh\n"),
        }
        self.assertEqual(archive_entries(pack(inputs)), inputs)
        self.assertEqual(pack(dict(reversed(list(inputs.items())))), pack(inputs))
        self.assertNotEqual(test_paths("Regression/Unit/same.C")[2], test_paths("Regression/Unit/same.c")[2])

    def test_rejects_archive_links_paths_and_ambiguous_directory_members(self):
        for items in (
            [("groups/../elsewhere", tarfile.REGTYPE)],
            [("/groups/write", tarfile.REGTYPE)],
            [("groups/link", tarfile.SYMTYPE)],
            [("groups/link", tarfile.LNKTYPE)],
            [("groups/same", tarfile.REGTYPE), ("groups/same", tarfile.REGTYPE)],
            [("groups/file", tarfile.REGTYPE), ("groups/file/child", tarfile.REGTYPE)],
            [("run.opt", tarfile.DIRTYPE)],
            [("undeclared/source.c", tarfile.REGTYPE)],
        ):
            with self.subTest(items=items), self.assertRaises(ValueError):
                archive_entries(malformed(items))

    def test_declared_links_require_a_regular_target_in_the_same_namespace(self):
        entries = {"groups/unit/Src/Header": Entry(0o644, b"upper"),
                   "groups/unit/Src/header": Entry(0o755, b"lower"),
                   "groups/unit/Src/alias": Entry(0o777, None, "header")}
        returned = archive_entries(pack(entries), allow_links=True)
        self.assertEqual(returned["groups/unit/Src/alias"], Entry(0o755, b"lower", "header"))
        for invalid in ("missing", "../../../../etc/passwd", "/etc/passwd", "alias"):
            with self.subTest(target=invalid):
                entries["groups/unit/Src/alias"] = Entry(0o777, None, invalid)
                with self.assertRaisesRegex(ValueError, "link target|dependency"):
                    archive_entries(pack(entries), allow_links=True)

    def test_refuses_linked_archive_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            original = root / "input.tar"
            original.write_bytes(b"packet")
            symbolic = root / "symbolic.tar"
            symbolic.symlink_to(original)
            hard = root / "hard.tar"
            os.link(original, hard)
            with self.assertRaises(OSError):
                read_regular(symbolic)
            with self.assertRaises(ValueError):
                read_regular(hard)


if __name__ == "__main__":
    unittest.main()
