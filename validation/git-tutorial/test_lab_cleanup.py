"""Check cleanup ownership, ordering and recovery without touching Docker."""

from contextlib import redirect_stderr
from io import StringIO
import json
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import call, patch

import check
from cti.backends.docker import DockerWorker, OWNER_LABEL, STORE_LABEL, WorkerError
import lab_cleanup


class WorkerCleanupTest(unittest.TestCase):
    def setUp(self):
        self.image = "sha256:" + "a" * 64
        self.scope = "b" * 64
        self.owner = "c" * 64
        self.identifier = "d" * 64
        self.name = f"opencti-native-{self.scope[:16]}-{self.owner}"
        self.labels = {OWNER_LABEL: self.owner, STORE_LABEL: self.scope}
        self.dispatch = {"scope": self.scope, "engine": "local", "container_id": self.identifier}
        self.attempt = {"native_plan_id": "plan", "native_dispatch": self.dispatch}
        self.metadata = {"Name": "/" + self.name, "Id": self.identifier, "Image": self.image,
                         "Config": {"Labels": self.labels}, "State": {"Status": "running", "ExitCode": 0}}

    def remove(self):
        plan = {"image_id": self.image, "platform": "linux/arm64"}
        with patch.object(lab_cleanup, "retained_plan", return_value=plan), \
                patch.object(DockerWorker, "engine_id", return_value="local"):
            lab_cleanup.remove_worker(None, [], self.scope, self.owner, self.attempt)

    def test_running_worker_is_stopped_and_removed_by_verified_id(self):
        with patch.object(DockerWorker, "cli", return_value=CompletedProcess([], 0, json.dumps([self.metadata]))) as cli:
            self.remove()
        self.assertEqual(cli.call_args_list, [
            call("container", "inspect", self.identifier, missing=True),
            call("container", "stop", "--time", "1", self.identifier),
            call("container", "rm", self.identifier, missing=True),
        ])

    def test_no_removal_on_identity_mismatch(self):
        for target, field in ((self.labels, STORE_LABEL), (self.labels, OWNER_LABEL),
                              (self.metadata, "Name"), (self.metadata, "Image"), (self.metadata, "Id")):
            with self.subTest(field=field), patch.dict(target, {field: "foreign"}), \
                    patch.object(DockerWorker, "cli", return_value=CompletedProcess([], 0, json.dumps([self.metadata]))) as cli:
                with self.assertRaises((WorkerError, ValueError)):
                    self.remove()
                cli.assert_called_once_with("container", "inspect", self.identifier, missing=True)

    def test_missing_worker_on_another_engine_is_not_confirmation(self):
        self.dispatch["engine"] = "foreign"
        with patch.object(DockerWorker, "cli", return_value=None) as cli:
            with self.assertRaisesRegex(ValueError, "different Docker engine"):
                self.remove()
            cli.assert_not_called()

    def test_unconfirmed_cleanup_keeps_store_and_tags_for_recovery(self):
        with TemporaryDirectory() as directory:
            lab = check.Lab(Path(directory))
            lab.store = check.Store.create(lab.root / "results")
            errors = StringIO()
            with patch.object(DockerWorker, "cli", return_value=CompletedProcess([], 0, b"retained-id\n")), \
                    patch.object(lab, "remove_images") as remove, redirect_stderr(errors):
                self.assertFalse(lab.close())
            remove.assert_not_called()
            self.assertTrue(lab.store.root.is_dir())
            self.assertIn("retained-id", errors.getvalue())
            self.assertIn(directory, errors.getvalue())


if __name__ == "__main__":
    unittest.main()
