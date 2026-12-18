"""Compare Classic operator commands on disposable local fixtures."""

from contextlib import contextmanager, redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import re
import runpy
import socket
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest
from unittest.mock import call, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "dtm/lib"))

from cti.dtm_provider import TARGET
from cti.records import identity
from cti.store import Store, sha256
from cti.test_launcher import TICKET
from validation.phase6 import test_retention
from validation.retired_perl import oracle_root


@contextmanager
def reply(payload, received=None, *, probe=False):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(5)

        def serve():
            if probe:
                with listener.accept()[0]:
                    pass
            with listener.accept()[0] as client:
                if received is not None:
                    with client.makefile("rb") as request:
                        received.append(request.readline().decode().rstrip())
                client.sendall(payload)

        worker = Thread(target=serve, daemon=True)
        worker.start()
        try:
            yield str(listener.getsockname()[1])
        finally:
            worker.join(5)


class ClassicOperatorTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = dict(os.environ, CTI_HOME=str(self.root), DTM_HOME=str(self.root / "dtm"), TZ="UTC")
        for key in ("WRKROOT", "CTI_GROUPS", "CTI_PERL"):
            self.env.pop(key, None)

    def invoke(self, script, *args, legacy=False):
        directory = (oracle_root() if legacy else ROOT) / "bin"
        interpreter, suffix = ("perl", ".pl") if legacy else (sys.executable, ".py")
        return subprocess.run([interpreter, directory / (script + suffix), *args], cwd=self.root, env=self.env,
                              text=True, capture_output=True, timeout=20)

    def compare(self, script, *args, status=0, normalize=lambda out: out):
        classic = self.invoke(script, *args, legacy=True)
        python = self.invoke(script, *args)
        self.assertEqual(classic.returncode, status, classic.stderr)
        self.assertEqual(python.returncode, status, python.stderr)
        self.assertEqual(normalize(classic.stdout), normalize(python.stdout))
        return python.stdout

    def schedule(self, name, *, log=None, day="mon", key="smoke"):
        option = self.root / "case.opt"
        option.touch()
        work = self.root / "work.DAY"
        log = log or self.root / "results.DAY.log"
        cache = self.root / f"{name}-cache"
        path = self.root / f"{name}.sched"
        path.write_text(
            f"$SCHED_Cache_dir = '{cache}';\n"
            f"new TestInfo OPTIONS => '{option}', WRKROOT => 'source', WORKDIR => '{work}',\n"
            f"LOGNAME => '{log}', DAYS => ['{day}'], KEY => '{key}', ACTIONS => 'clean run';\n1;\n"
        )
        return path, cache

    def test_load_success_and_threshold_boundaries(self):
        for payload, status in ((b"97:15:3&Sys=Linux", 0), (b"2:95:90&Sys=Linux", 1),
                                (b"1:96:91", 1), (b"unrecognized", 255), (b"", 255)):
            with self.subTest(payload=payload):
                results = []
                for legacy in (True, False):
                    with reply(payload) as port:
                        result = self.invoke("get_load_info", "-m", "127.0.0.1", "-p", port, legacy=legacy)
                    self.assertEqual(result.returncode, status, result.stderr)
                    results.append(result.stdout)
                self.assertEqual(*results)

    def test_load_selector_validates_real_loopback_replies(self):
        for payload, status, selected in ((b"97:15:3&Sys=Linux", 0, "127.0.0.1"),
                                          (b"2:95:90", 0, "127.0.0.1"),
                                          (b"", 1, "ALLDOWN!"),
                                          (b"bad:15:3", 1, "ALLDOWN!"),
                                          (b"97:999:3", 1, "ALLDOWN!"),
                                          (b"97:15:-1", 1, "ALLDOWN!")):
            with self.subTest(payload=payload), reply(payload) as port:
                result = self.invoke("get_load_info", "--select-workers", "--port", port, "127.0.0.1", "")
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual(result.stdout.strip(), selected)

    def test_load_probe_classifies_connection_failure_and_stalled_reply(self):
        with socket.socket() as unserved:
            unserved.bind(("127.0.0.1", 0))
            port = str(unserved.getsockname()[1])
            refused = self.invoke("get_load_info", "-m", "127.0.0.1", "-p", port)
            no_worker = self.invoke("get_load_info", "--select-workers", "--port", port, "127.0.0.1")
        self.assertEqual(refused.returncode, 255, refused.stderr)
        self.assertEqual((no_worker.returncode, no_worker.stdout.strip()), (1, "ALLDOWN!"))
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            listener.settimeout(5)
            port = str(listener.getsockname()[1])
            process = subprocess.Popen([sys.executable, ROOT / "bin/get_load_info.py", "-m", "127.0.0.1", "-p", port],
                                       env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            with process, listener.accept()[0] as client:
                client.sendall(b"80:")
                _, diagnostic = process.communicate(timeout=5)
                self.assertEqual(process.returncode, 255, diagnostic)

    def test_load_selector_prefers_available_and_probes_each_worker_once(self):
        load_cli = runpy.run_path(str(ROOT / "bin/get_load_info.py"))
        choose = load_cli["select_worker"]
        with patch.dict(choose.__globals__) as code, patch("random.shuffle", side_effect=lambda _: None):
            attempts = []

            def read(host, port):
                self.assertEqual(port, 5010)
                attempts.append(host)
                if host == "offline":
                    raise OSError("fixture refused")
                return (0, 10, 10) if host == "busy" else (90, 10, 10)

            code["read_load"] = read
            self.assertEqual(choose([" ", "offline", "busy", "offline", "busy", "ready"], 5010), "ready")
            self.assertEqual(attempts, ["offline", "busy", "ready"])
            self.assertEqual(choose(["offline", "busy"], 5010), "busy")
            self.assertIsNone(choose(["offline", " "], 5010))

    def test_selector_command_accepts_a_literal_host_list(self):
        home = self.root / "configured CTI"
        probe = home / "bin/get_load_info.py"
        probe.parent.mkdir(parents=True)
        probe.write_bytes((ROOT / "bin/get_load_info.py").read_bytes())
        command = [sys.executable, probe, "--select-workers"]
        with reply(b"97:15:3&Sys=Linux") as port:
            selected = subprocess.run([*command, "--port", port, "--", "", "127.0.0.1", "127.0.0.1", " "],
                                      capture_output=True, text=True, timeout=5)
        self.assertEqual((selected.returncode, selected.stdout.strip()), (0, "127.0.0.1"), selected.stderr)
        empty = subprocess.run([*command, "--", "", " "], capture_output=True, text=True, timeout=5)
        self.assertEqual((empty.returncode, empty.stdout.strip()), (1, "ALLDOWN!"), empty.stderr)

    def test_spec_options_with_normal_and_profile_passes(self):
        config = self.root / "spec.cfg"
        config.write_text("# comments\nCC = /tools/cc\nCXX = /tools/cxx\nCC = ignored\n")
        runspec = self.root / "runspec"
        runspec.write_text(r'''#!/bin/sh
cat <<'OUT'
Building 123.demo base pass
%% Fake commands from options1 during build
echo "COMP: demo.cc"
echo "C: CXXC=\"/other/cxx\""
echo "O: OPTIMIZE=\"-O2 -fprofile-generate\""
echo "LINK: demo"
%% End of fake output from options
%% Fake commands from options during build
echo "COMP: demo.cc"
echo "C: CXXC=\"/other/cxx\""
echo "O: OPTIMIZE=\"-O2 -fprofile-use\""
echo "LINK: demo"
%% End of fake output from options
OUT
''')
        runspec.chmod(0o755)
        self.env["PATH"] = f"{self.root}:{os.environ['PATH']}"

        def normalize(text):
            return sorted(line for line in text.splitlines() if line.strip())

        normal = self.compare("generate_SPEC_CTI_options", "-config", config, normalize=normalize)
        profile = self.compare("generate_SPEC_CTI_options", "-config", config, "-profile", normalize=normalize)
        self.assertIn('123.demo_CXX_OPTIONS=" -O2 -fprofile-use"', normal)
        self.assertIn('123.demo_CXX_OPTIONS=" -O2 -fprofile-generate"', profile)
        self.assertEqual(normal.count('123.demo_CXX="/other/cxx"'), 1)
        runspec.write_text("#!/bin/sh\nexit 3\n")
        for legacy in (True, False):
            self.assertNotEqual(self.invoke("generate_SPEC_CTI_options", "-config", config,
                                            legacy=legacy).returncode, 0)

    def test_timings_cover_multiple_schedules_and_days(self):
        one, _ = self.schedule("first")
        two, _ = self.schedule("second", log=self.root / "other.DAY.log")
        (self.root / "results.mon.log").write_text("# TIME_TAKEN --> 00:00:20 [1700000030 - 1700000010]\n")
        (self.root / "other.mon.log").write_text("# TIME_TAKEN --> 00:01:00 [1700000060 - 1700000000]\n")
        (self.root / "results.tue.log").write_text("no timing\n")
        self.assertIn("Elapsed time: 00:00:20",
                      self.compare("check_test_times", "-s", one, "-day", "MON,tue"))
        result = self.invoke("check_test_times", "-s", f"{one},{two}", "-day", "MON,tue")
        self.assertEqual(result.returncode, 0, result.stderr)
        output = result.stdout
        self.assertIn("Elapsed time: 00:01:00", output)
        self.assertEqual(output.count("Elapsed time:"), 1)
        result = self.invoke("check_test_times", "-s", self.root / "missing.sched")
        self.assertEqual(result.returncode, 1)

    def test_regression_comparison_and_cache_refresh(self):
        one, reference = self.schedule("first")
        two, candidate = self.schedule("second")
        reference.mkdir()
        candidate.mkdir()
        left = reference / "errors.mon.cache"
        right = candidate / "errors.mon.cache"
        left.write_text("$Cache_data = {'/ref/test.log'=>{'old'=>{'ERR'=>'C'},'STATUS'=>[]}};\n")
        candidate_data = "$Cache_data = {'/now/test.log'=>{'old'=>{'ERR'=>'C'},'new'=>{'ERR'=>'E'},'STATUS'=>[]},'TIME_STAMP'=>0};\n"
        right.write_text(candidate_data)
        args = ("-between", one, "-and", two, "-day", "mon")
        output = self.compare("show_regressions", *args)
        self.assertIn("test.log: new", output)
        self.assertNotIn("test.log: old", output)
        right.write_text(left.read_text())
        self.assertIn("No regressions found.", self.compare("show_regressions", *args))

        # Use the real updater on disposable schedules. A missing log produces
        # an empty bucket in both clean refreshes.
        updater = self.root / "bin/www/update_cache.pl"
        updater.parent.mkdir(parents=True)
        updater.write_text((ROOT / "bin/www/update_cache.pl").read_text().replace(
            "#!/usr/local/bin/perl -w", "#!/usr/bin/env perl", 1))
        updater.chmod(0o755)
        (self.root / "lib").symlink_to(ROOT / "lib", target_is_directory=True)
        (self.root / "cti").symlink_to(ROOT / "cti", target_is_directory=True)
        (self.root / "tools").symlink_to(ROOT / "tools", target_is_directory=True)
        python_updater = self.root / "bin/www/update_cache.py"
        python_updater.write_bytes((ROOT / "bin/www/update_cache.py").read_bytes())
        python_updater.chmod(0o755)
        self.assertIn("No regressions found.", self.compare("show_regressions", *args, "-refresh"))
        self.assertTrue(left.is_file() and right.is_file())

    def test_schedule_selection_validation_and_launch(self):
        schedule, _ = self.schedule("weekly")
        (self.root / "work.mon").mkdir()
        (self.root / "results.mon.log").touch()
        args = ("-s", schedule)
        self.compare("tm-schedule", *args, "-validate")
        normalize = lambda text: "\n".join(" ".join(line.split()) for line in text.splitlines())
        selected = (*args, "-no_match", "-run", "-dryrun", "-day", "Mon", "-key", "smoke", "case.opt,source")
        output = self.compare("tm-schedule", *selected, normalize=normalize)
        self.assertIn("test_setting -nomail", output)
        self.assertNotIn("TM.pl", self.compare("tm-schedule", *args, "-w", "wrong", "-run", "-dryrun",
                                               "-day", "mon", "-trace"))
        self.assertIn("TM.pl", self.compare("tm-schedule", *args, "-no_match", "-run", "-dryrun",
                                            "-day", "fri", "-ignore_days", normalize=normalize))

        manager = self.root / "bin/TM.pl"
        manager.parent.mkdir()
        manager.write_text("#!/bin/sh\nprintf '%s\\n' \"$WRKROOT\" \"$@\"\n")
        manager.chmod(0o755)
        log = self.root / "results.mon.log.tmout"
        outputs = []
        for legacy in (True, False):
            result = self.invoke("tm-schedule", *args, "-w", "source", "-run", "-day", "mon", legacy=legacy)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertRegex(result.stdout, r"PID\(\d+\) completed with return code 0")
            outputs.append(log.read_text())
            log.unlink()
        self.assertEqual(*outputs)
        self.assertIn("\n-nod\n", outputs[0])
        Path(str(schedule) + ".frozen").touch()
        for legacy in (True, False):
            self.assertNotEqual(self.invoke("tm-schedule", *selected, legacy=legacy).returncode, 0)


class DtmClassicTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def invoke(self, script, *args, legacy=False, env=None):
        suffix = ".pl" if legacy else ".py"
        interpreter = "perl" if legacy else sys.executable
        result = subprocess.run([interpreter, (oracle_root() if legacy else ROOT) / "dtm/bin" / (script + suffix), *args],
                                text=True, capture_output=True, timeout=12, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_classic_scheduler_messages(self):
        conf = self.root / "dTM_conf.xml"
        received = []
        with reply(b"CURPOOLSTATE%Default%1%worker:aarch64:8:true:true:\n", received) as port:
            conf.write_text(f"<dTM><server><host>127.0.0.1</host><port>{port}</port></server></dTM>")
            pool = self.invoke("dtm", "classic", "--config", conf, "-pool_status", "Default")
        self.assertEqual(received, ["DUMPPOOLSTATE%Default"])
        self.assertEqual(pool, "Default:worker:aarch64:8:true:true\n")

        received.clear()
        env = {**os.environ, "DTM_GROUP_ID": "11", "DTM_TASK_ID": "22"}
        with reply(b"worker\n", received) as port:
            conf.write_text(f"<dTM><server><host>127.0.0.1</host><port>{port}</port></server></dTM>")
            host = self.invoke("getlock", "--config", conf, "-locktime", "3", "-waittime", "1",
                               "-info", "fixture", "worker", env=env)
        self.assertEqual(received, ["GETLOCK%dTM%worker%3%1%11%22%fixture"])
        self.assertEqual(host, "worker\n")

        received.clear()
        with reply(b"Machine released: worker\n", received) as port:
            conf.write_text(f"<dTM><server><host>127.0.0.1</host><port>{port}</port></server></dTM>")
            release = self.invoke("releaselock", "--config", conf, "worker", env={**env, "TM_INVOKER": "fixture"})
        self.assertEqual(received, ["RELEASELOCK%worker%fixture"])
        self.assertEqual(release, "Machine released: worker\n")

    def test_archived_scheduler_lock_and_release_wire_parity(self):
        conf = self.root / "dTM_conf.xml"
        config = "<dTM><server><host>127.0.0.1</host><port>{}</port><dtmhome>" + str(self.root) + "</dtmhome><log>server.log</log><errorlog>error.log</errorlog></server></dTM>"
        environment = {**os.environ, "DTM_CONF": str(conf), "DTM_GROUP_ID": "11", "DTM_TASK_ID": "22",
                       "TM_INVOKER": "fixture"}
        for name, args, payload in (
            ("dtm", ("-pool_status", "Default"), b"CURPOOLSTATE%Default%1%worker:aarch64:8:true:true:\n"),
            ("getlock", ("-locktime=3", "-waittime=1", "-info=fixture", "worker"), b"worker\n"),
            ("releaselock", ("worker",), b"Machine released: worker\n"),
        ):
            results = []
            for legacy in (True, False):
                received = []
                with reply(payload, received, probe=legacy and name == "dtm") as port:
                    conf.write_text(config.format(port))
                    output = self.invoke(name, *args, legacy=legacy, env=environment)
                results.append((received, output))
            self.assertEqual(results[0], results[1], (name, results))

    def test_legacy_worker_binary_aliases(self):
        aliases = {"dtm_runUTM.pl": "dtm_runUTM.py", "cleanup_by_day.pl": "cleanup_workdirs.py",
                   "dtm_killPS.pl": "dtm_killPS.py", "recycle_logs.pl": "recycle_logs.py"}
        for name, target in aliases.items():
            self.assertEqual((ROOT / "dtm/bin" / name).readlink(), Path(target))
        scratch = self.root / "cleanup"
        scratch.mkdir()
        hold = scratch / "hold"
        hold.touch()
        old = scratch / "old"
        old.touch()
        (scratch / "keep").write_text("hold\n")
        aged = time.time() - 6 * 86400
        for path in scratch.iterdir():
            os.utime(path, (aged, aged))
        result = subprocess.run([ROOT / "dtm/bin/cleanup_by_day.pl", "-days=5", "-keep=keep",
                                 scratch, "-REMV"], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(old.exists())
        self.assertTrue(hold.exists())
        self.assertTrue((scratch / "keep").exists())

    @unittest.skipUnless(sys.platform == "linux", "Classic ps layout parity is qualified on Linux")
    def test_targeted_process_tree_dryrun_and_alias_cancellation(self):
        command = ("import subprocess,sys,time; "
                   "child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']); "
                   "print(child.pid,flush=True); child.wait()")
        with subprocess.Popen([sys.executable, "-c", command], stdout=subprocess.PIPE,
                              text=True, start_new_session=True) as worker:
            try:
                child = int(worker.stdout.readline())
                config = self.root / "dTM_conf.xml"
                config.write_text("<dTM><server></server></dTM>")
                env = {**os.environ, "DTM_CONF": str(config)}
                old = self.invoke("dtm_killPS", f"-pid={worker.pid}", "-dryrun", legacy=True, env=env)
                current = self.invoke("dtm_killPS", f"-pid={worker.pid}", "-dryrun", env=env)
                def victims(output):
                    lines = [line for line in output.splitlines() if line.startswith("kill ")]
                    self.assertLessEqual(len(lines), 1)
                    return set(map(int, lines[0].split()[2:])) if lines else set()
                # The archived fixed-column ps parser can miss descendants on
                # modern Linux. It must not select any unrelated process.
                self.assertLessEqual(victims(old), {worker.pid, child})
                self.assertEqual(victims(current), {worker.pid, child})
                self.assertIsNone(worker.poll())
                cancelled = subprocess.run([ROOT / "dtm/bin/dtm_killPS.pl", f"-pid={worker.pid}"],
                                           env=env, capture_output=True, timeout=10)
                self.assertEqual(cancelled.returncode, 0, cancelled.stderr)
                worker.wait(timeout=5)
                self.assertEqual(worker.returncode, -signal.SIGTERM)
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    state = subprocess.run(["ps", "-p", str(child), "-o", "stat="],
                                           capture_output=True, text=True).stdout.strip()
                    if not state or state.startswith("Z"):
                        break
                    time.sleep(0.02)
                else:
                    self.fail("The targeted descendant survived cancellation")
            finally:
                try:
                    os.killpg(worker.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass

    def invoke_getlock(self, port, environment):
        conf = self.root / "handover.xml"
        conf.write_text(f"<dTM><server><host>127.0.0.1</host><port>{port}</port></server></dTM>")
        script = ROOT / "dtm/bin/getlock.py"
        argv = [str(script), "--config", str(conf), "-locktime", "3", "-info", "handover", "worker"]
        main = runpy.run_path(str(script))["main"]
        with patch.dict(os.environ, environment, clear=True), patch.object(sys, "argv", argv):
            main()

    def test_batch_lock_retries_connection_before_sending(self):
        connected = socket.create_connection
        jobs = (({"DTM_GROUP_ID": "11", "DTM_TASK_ID": "22"}, "GETLOCK%dTM%worker%3%0%11%22%handover"),
                ({"CTI_TASK_ID": "22"}, "GETLOCK%Rerun%worker%3%0%"))
        for environment, expected in jobs:
            with self.subTest(environment=environment):
                received = []
                with reply(b"worker\n", received) as port:
                    with patch("dtm_classic.socket.create_connection") as connect, \
                            patch("dtm_classic.time.sleep") as sleep, redirect_stdout(StringIO()) as stdout, \
                            redirect_stderr(StringIO()) as stderr:
                        def connect_after_handover(endpoint, *, timeout):
                            if connect.call_count == 1:
                                raise ConnectionRefusedError("fixture handover")
                            return connected(endpoint, timeout=timeout)

                        connect.side_effect = connect_after_handover
                        self.invoke_getlock(port, environment)
                    self.assertEqual(connect.call_args_list, [call(("127.0.0.1", int(port)), timeout=10)] * 2)
                    sleep.assert_called_once_with(180)
                    self.assertIn("180", stderr.getvalue())
                    self.assertEqual(stdout.getvalue(), "worker\n")
                self.assertEqual(len(received), 1)
                self.assertTrue(received[0].startswith(expected), received)

    def test_batch_lock_does_not_repeat_a_sent_request(self):
        received = []
        with reply(b"", received) as port:
            with patch("dtm_classic.socket.create_connection", wraps=socket.create_connection) as connect, \
                    patch("dtm_classic.time.sleep") as sleep, redirect_stderr(StringIO()) as stderr:
                with self.assertRaises(SystemExit) as failed:
                    self.invoke_getlock(port, {"DTM_GROUP_ID": "11", "DTM_TASK_ID": "22"})
                self.assertEqual(failed.exception.code, 1)
                self.assertIn("no lock", stderr.getvalue())
                connect.assert_called_once()
                sleep.assert_not_called()
        self.assertEqual(received, ["GETLOCK%dTM%worker%3%0%11%22%handover"])

    def test_lock_connection_retries_are_bounded_and_batch_only(self):
        for environment, attempts in (({"DTM_TASK_ID": "22"}, 6), ({}, 1)):
            with self.subTest(environment=environment):
                with patch("dtm_classic.socket.create_connection", side_effect=ConnectionRefusedError) as connect, \
                        patch("dtm_classic.time.sleep") as sleep, redirect_stderr(StringIO()):
                    with self.assertRaises(SystemExit) as failed:
                        self.invoke_getlock(6969, environment)
                    self.assertEqual(failed.exception.code, 1)
                    self.assertEqual(connect.call_count, attempts)
                    self.assertEqual(sleep.call_args_list, [call(180)] * (attempts - 1))

    def test_ut_worker_protocol_matches_perl(self):
        driver = self.root / "Scripts/drivers/meta-driver.pl"
        driver.parent.mkdir(parents=True)
        driver.write_text('#!/bin/sh\nprintf "%s\\n" "$DTM_GROUP_ID" "$DTM_TASK_ID" "$1" "$2" "$3" "$4"\n')
        driver.chmod(0o755)
        env = self.root / "TMEnv"
        env.write_text(f'export CTI_HOME="{self.root}"\nexport TEST_WORK_DIR="{self.root}"\n')
        config = self.root / "dTM_conf.xml"
        config.write_text("<dTM>\n<server>\n</server>\n</dTM>\n")
        outcomes = []
        for lane in ("archived", "python", "alias"):
            argv = ("-w=" + str(self.root), "-id=11:22:Unit/case")
            environment = {**os.environ, "DTM_CONF": str(config)}
            if lane == "alias":
                invocation = subprocess.run([ROOT / "dtm/bin/dtm_runUTM.pl", *argv], env=environment,
                                            capture_output=True, text=True, timeout=12)
                self.assertEqual(invocation.returncode, 0, invocation.stderr)
                stdout = invocation.stdout
            else:
                stdout = self.invoke("dtm_runUTM", *argv, legacy=lane == "archived", env=environment)
            self.assertRegex(stdout, r"PID \d+")
            self.assertIn("%%RTN%% 0", stdout)
            output = self.root / "runUTM.out.22"
            outcomes.append(output.read_text())
            output.unlink()
        self.assertEqual(outcomes[0], outcomes[1])
        self.assertEqual(outcomes[0], outcomes[2])
        self.assertEqual(outcomes[0], "11\n22\n-unit\nUnit/case\n-uid\n22\n")

    def test_scratch_cleanup_preserves_symlink_target_and_keep_list(self):
        other = self.root / "outside"
        other.write_text("retain")
        scratch = self.root / "scratch"
        scratch.mkdir()
        (scratch / "keep.txt").write_text("hold\n")
        (scratch / "hold").touch()
        (scratch / "stale").mkdir()
        (scratch / "link").symlink_to(other)
        aged = time.time() - 5 * 86_400
        for path in scratch.iterdir():
            os.utime(path, (aged, aged), follow_symlinks=False)
        self.invoke("cleanup_workdirs", "-days", "2", "-keep", "keep.txt", scratch)
        self.assertTrue((scratch / "link").is_symlink())
        self.invoke("cleanup_workdirs", "-days", "2", "-keep", "keep.txt", "-REMV", scratch)
        self.assertEqual(sorted(path.name for path in scratch.iterdir()), ["hold", "keep.txt"])
        self.assertEqual(other.read_text(), "retain")

    def test_scratch_cleanup_honors_symlinked_keep_file(self):
        scratch = self.root / "scratch"
        scratch.mkdir()
        hold = scratch / "hold"
        hold.mkdir()
        evidence = hold / "saved.log"
        evidence.write_text("protected")
        discard = scratch / "discard"
        discard.touch()
        shared = self.root / "shared-keep.txt"
        shared.write_text("# Worker holds\nhold\n")
        link = scratch / "keep.txt"
        link.symlink_to("../shared-keep.txt")
        aged = time.time() - 5 * 86_400
        for path in (hold, discard, link):
            os.utime(path, (aged, aged), follow_symlinks=False)

        self.invoke("cleanup_workdirs", "--days", "2", "--keep", link.name, "--remove", scratch)
        self.assertEqual(evidence.read_text(), "protected")
        self.assertFalse(discard.exists())
        self.assertTrue(link.is_symlink())
        self.assertEqual(shared.read_text(), "# Worker holds\nhold\n")

    def test_scratch_cleanup_stops_when_keep_link_is_broken(self):
        scratch = self.root / "scratch"
        scratch.mkdir()
        hold = scratch / "hold"
        hold.touch()
        aged = time.time() - 5 * 86_400
        os.utime(hold, (aged, aged))
        link = scratch / "keep.txt"
        link.symlink_to("../missing-keep.txt")

        result = subprocess.run([sys.executable, ROOT / "dtm/bin/cleanup_workdirs.py", "--days", "2",
                                 "--keep", link.name, "--remove", scratch],
                                text=True, capture_output=True, timeout=12)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(str(link), result.stderr)
        self.assertTrue(hold.is_file())
        self.assertTrue(link.is_symlink())


class DtmDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_retention.RetentionTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root

    def invoke(self, script, *args, status=0):
        result = subprocess.run([sys.executable, ROOT / "dtm/bin" / (script + ".py"), *args],
                                check=False, text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, status, result.stderr)
        return json.loads(result.stdout) if not status else result.stderr

    def test_history_and_scoped_cleanup_on_exported_database(self):
        fixture = self.fixture
        unique, shared = b"old-run-only", b"shared-with-other-provider"
        old, _ = fixture.add_run("expired", 1, target_id=TARGET, files={"private": unique, "shared": shared})
        fixture.add_run("kept", 2, target_id=TARGET)
        fixture.add_run("active", 1, target_id=TARGET, state="running")
        fixture.add_run("recent", 8, target_id=TARGET)
        fixture.add_run("other-provider", 1, target_id="local-docker", files={"shared": shared})
        isolated = fixture.store.export(self.root / "isolated")
        old_id = identity("run", old)
        history = self.invoke("dtm", "history", "--state-dir", isolated.root, "--run-id", old_id)
        self.assertEqual(history["total"], 1)
        self.assertEqual(history["runs"][0]["attempts"][0]["state"], "passed")
        listed = self.invoke("dtm", "history", "--state-dir", isolated.root)
        self.assertEqual({run["label"] for run in listed["runs"]}, {"expired", "kept", "active", "recent"})

        keep = self.root / "keep.txt"
        keep.write_text(identity("run", [fixture.campaign, "kept"]) + " # operator hold\n")
        scope = ("--state-dir", isolated.root, "--before", "2025-01-05", "--keep", keep)
        original = fixture.store.records()
        preview = self.invoke("cleanup_by_day", *scope)
        self.assertEqual((preview["runs"], preview["objects"]), (1, 1))
        self.assertEqual(preview["samples"][0]["id"], old_id)
        self.assertEqual(isolated.records(), original)
        isolated.commit("new", [{"kind": "annotation", "key": ["new-record"], "version": 1, "data": {}}])
        self.assertIn("changed", self.invoke("cleanup_by_day", *scope, "--apply", preview["preview_id"], status=1))
        self.assertEqual(isolated.read_object(sha256(unique)), unique)
        preview = self.invoke("cleanup_by_day", *scope)
        apply = (*scope, "--apply", preview["preview_id"])
        self.assertEqual(self.invoke("cleanup_by_day", *apply), preview)
        self.assertFalse(isolated.object_file(sha256(unique)).exists())
        self.assertEqual(isolated.read_object(sha256(shared)), shared)
        self.assertEqual(self.invoke("cleanup_by_day", *apply), preview)
        isolated.recover()
        self.assertEqual({record["key"][1] for record in Store(isolated.root).records() if record["kind"] == "run"},
                         {"kept", "active", "recent", "other-provider"})
        self.assertEqual(fixture.store.records(), original)
        self.assertEqual(fixture.store.read_object(sha256(unique)), unique)

    def test_queued_and_pruned_tickets(self):
        fixture = self.fixture
        queued, expired = "1" * 32, "2" * 32
        run_key = f"web-{expired}-1"
        fixture.add_run(run_key, 1)
        for ticket in (queued, expired):
            name = f"web-{ticket}-1"
            record = {"kind": "annotation", "key": [TICKET + ticket], "version": 1, "data": {
                "selection": {"machine": TARGET}, "submitted_at": "2025-01-01T10:00:00Z",
                "jobs": [{"run_id": identity("run", [fixture.campaign, name]), "run_key": name,
                          "target": TARGET, "campaign": fixture.campaign, "tests": [fixture.test]}]}}
            fixture.store.commit(ticket, [record])
        location = ("--state-dir", fixture.store.root)
        state = self.invoke("dtm", "history", *location, "--ticket", queued)
        self.assertEqual(state["runs"][0]["state"], "queued")
        cutoff = (*location, "--before", "2025-01-05")
        preview = self.invoke("cleanup_by_day", *cutoff)
        self.assertEqual(preview["runs"], 1)
        self.invoke("cleanup_by_day", *cutoff, "--apply", preview["preview_id"])
        self.assertTrue(self.invoke("dtm", "history", *location, "--ticket", expired)["pruned"])


if __name__ == "__main__":
    unittest.main()
