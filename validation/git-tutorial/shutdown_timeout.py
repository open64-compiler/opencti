"""Run the interrupted replay controller with one unconfirmed process group."""

import os
from pathlib import Path
import signal
import subprocess
import sys
import unittest
from unittest.mock import patch

import check
import ci
import dashboard


def exercise(role, receipt):
    case = ci.DockerRegressionTest("test_interrupted_replay_after_restart")
    cancel_group = dashboard.cancel_group
    killpg = os.killpg
    cancelled = []
    timeouts = []

    def cancel(lab, child):
        if child.args[0] == "node":
            name = "browser"
        elif "validation.git-tutorial.dashboard" in child.args:
            name = "server"
        else:
            return cancel_group(lab, child)
        cancelled.append((name, child.pid))
        # An operator can stop the standalone runner before the fixture's
        # injection. In that case both groups need their real shutdown probes.
        if name != role or case.interruption is None:
            return cancel_group(lab, child)

        probes = 0

        def still_present(group, sig):
            nonlocal probes
            # Let the real TERM and KILL through. Only the selected group's
            # existence probe keeps succeeding until the real deadline expires.
            if group == child.pid and sig == 0:
                probes += 1
                return
            return killpg(group, sig)

        with patch.object(os, "killpg", still_present):
            try:
                cancel_group(lab, child)
            except TimeoutError:
                # A timeout in an earlier wait cannot stand in for a failed
                # shutdown probe. Require polling through the deadline.
                case.assertGreater(probes, 1)
                timeouts.append(child.pid)
                raise

    try:
        with patch.object(dashboard, "cancel_group", cancel), \
                patch.object(check, "retry_interrupted_replay", wraps=check.retry_interrupted_replay) as retry, \
                patch.object(check, "reopen_failure", wraps=check.reopen_failure) as reopen, \
                patch.object(check, "release_resources", wraps=check.release_resources) as release:
            unittest.TextTestRunner(resultclass=ci.ControllerResult).run(case)
    except SystemExit as stopped:
        if stopped is not getattr(case, "interruption", None):
            raise
        case.assertEqual(stopped.code, 143)
        case.assertCountEqual([name for name, _ in cancelled], ["browser", "server"])
        groups = dict(cancelled)
        case.assertEqual(timeouts, [groups[role]])
        lab = case.lab
        case.assertEqual(lab.unconfirmed_groups, {groups[role]})
        retry.assert_not_called()
        reopen.assert_called_once()
        release.assert_not_called()

        # check.main has already tried to close the lab. Use the unpatched
        # kernel probe before inspecting the retained store or removing anything.
        for group in groups.values():
            with case.assertRaises(ProcessLookupError):
                killpg(group, 0)
        previous = case.check_interrupted_replay()
        registry = lab.store.root / "debug-sessions"
        case.assertEqual(list(registry.iterdir()), [registry / previous])
        case.assertEqual((registry / previous / "session.json").read_bytes(), case.sessions[0][1])
        tag, = lab.image_tags
        image = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", tag],
                                        text=True, timeout=5)
        case.assertEqual(image.strip(), lab.env["image"])

        # Only this fixture's simulated uncertainty remains. Use the usual
        # ownership checks to release the private session and worker image.
        lab.unconfirmed_groups.remove(groups[role])
        case.assertTrue(lab.close())
        case.assertFalse(lab.root.exists())
        with receipt.open("x") as verified:
            verified.write(role)
        raise
    raise AssertionError(f"The controller swallowed the {role} shutdown timeout")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, check.terminate)
    exercise(sys.argv[1], Path(sys.argv[2]))
