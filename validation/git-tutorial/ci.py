"""Run isolated fault injections and both tutorial passes in the ARM64 controller."""

from contextlib import nullcontext
import signal
import unittest
from unittest.mock import patch

import check
from cti import native_harness
from cti.backends.docker import DockerWorker
from dashboard import browser_session


class ControllerResult(unittest.TextTestResult):
    def addError(self, test, err):
        # An external SIGTERM must stop the controller, even during a regression.
        if isinstance(err[1], SystemExit):
            raise err[1]
        super().addError(test, err)


class DockerRegressionTest(unittest.TestCase):
    def one_case(self, lab):
        self.root = lab.root
        lab.setup()
        with (browser_session(lab) if lab.dashboard else nullcontext()) as lab.browser:
            check.lno(lab)

    def test_interrupted_before_container_id_commit(self):
        create = DockerWorker.create
        created = []

        def interrupt(worker, name, owner, scope, *args):
            create(worker, name, owner, scope, *args)
            container = worker.inspect(name, owner, scope)
            created.append((worker, name, owner, scope, container.id))
            signal.raise_signal(signal.SIGTERM)

        with patch.object(check, "run_examples", self.one_case), patch.object(DockerWorker, "create", interrupt):
            with self.assertRaises(SystemExit) as result:
                check.main()
        self.assertEqual(result.exception.code, 143)
        (worker, name, owner, scope, identifier), = created
        self.assertIsNone(worker.inspect(name, owner, scope, identifier))
        self.assertFalse(self.root.exists())

    def test_dashboard_rejects_unfinished_run(self):
        # The attempt already has a success tag and artifacts at this boundary.
        def fail_after_collection(boundary):
            if boundary == "after_collection":
                raise OSError("injected post-collection error")

        with patch.object(check, "run_examples", self.one_case), \
                patch.object(native_harness, "dispatch_boundary", fail_after_collection):
            with self.assertRaisesRegex(RuntimeError, r"(?s)Launcher error for .*injected post-collection error"):
                check.main(dashboard=True)
        self.assertFalse(self.root.exists())


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, check.terminate)
    loader = unittest.defaultTestLoader
    suite = loader.discover(str(check.HERE))
    suite.addTests(loader.loadTestsFromTestCase(DockerRegressionTest))
    if not unittest.TextTestRunner(verbosity=2, resultclass=ControllerResult).run(suite).wasSuccessful():
        raise SystemExit(1)
    check.main()
    check.main(dashboard=True)
