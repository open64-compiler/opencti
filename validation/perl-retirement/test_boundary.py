"""Positive and negative fixtures for Perl retirement and pinned campaigns."""

from pathlib import Path
import runpy
import unittest

gate = runpy.run_path(str(Path(__file__).with_name("source_gate.py")))


class Boundary(unittest.TestCase):
    def test_scripts(self):
        for filename, data in (
            ("example", b"#!/usr/bin/env perl -w\n"),
            ("entry.cgi", b"#!/usr/local/bin/perl5.36\n"),
            ("job.sh", b"#!/bin/sh\nexec /usr/bin/perl script\n"),
            ("probe.py", b"subprocess.run(['perl', 'program'])"),
            ("worker.py", b'from validation.retired_perl import oracle_root'),
            ("example.pm", b""),
        ):
            with self.subTest(filename=filename):
                self.assertTrue(list(gate["violations"](Path(filename), data)))

    def test_dockerfiles(self):
        for name, recipe in (
            ("Dockerfile", b"RUN apt-get install -y \\\n  bash perl gcc"),
            ("controller.Dockerfile", b"RUN apk add --no-cache curl perl-utils"),
            ("Dockerfile.ci", b"RUN apt install libwww-perl"),
            ("Dockerfile", b"RUN dnf install perl-core"),
            ("controller.Dockerfile", b"RUN curl -fsS URL | shasum -a 256"),
            ("Dockerfile", b"RUN /usr/bin/perl job"),
        ):
            with self.subTest(name=name, recipe=recipe):
                self.assertTrue(list(gate["violations"](Path(name), recipe)))

    def test_makefiles(self):
        for filename, recipe in (
            ("Makefile.in", b"dist:\n\tcp ssdk/rmanprocess.pl ./stage/"),
            ("Makefile.CTI", b"check:\n\t@/usr/bin/perl5.36 check"),
            ("Makefile", b".RECIPEPREFIX := >\ncheck:\n>@perl job"),
            ("GNUmakefile", b"all: ; $(PERL) -w job"),
            ("tools.mk", b"verify:\n\tfor f in a b; do \\\n  licenseadd.pl $$f; done"),
            ("Makefile.am", b"check:\n\tcd bin && ./checkoptions.pl --help"),
            ("Makefile", b"PERL := /usr/bin/perl\n"),
            ("makefile", b"verify:\n\tcat file | shasum -a 256"),
            ("rules.mak", b"out := $(shell perl -e 'print 1')"),
        ):
            with self.subTest(filename=filename, recipe=recipe):
                self.assertTrue(list(gate["violations"](Path(filename), recipe)))

    def test_names_are_data(self):
        for filename, data in (("Makefile.in", b"# run perl\ncheck:\n\t# old test.pl\n\t./sqc 2 exercises.sqc . ../src"),
                               ("Makefile.CTI", b"check:\n\tpython3 compare.py --alias=outDiff.pl"),
                               ("Dockerfile", b"# perl-utils\nRUN apk add python3 && ! command -v perl"),
                               ("worker.Dockerfile", b"RUN rm -f /usr/bin/perl"),
                               ("config.py", b'aliases = {"regression.pl": "regression.py"}'),
                               ("migrate.py", b'assert shutil.which("perl") is None'),
                               ("driver", b"#!/usr/bin/env python3\nprint('outDiff.pl')\n")):
            self.assertFalse(list(gate["violations"](Path(filename), data)))


if __name__ == "__main__":
    unittest.main()
