"""Drive a copied schedule with the SSH executable replaced, or serve it for peer review."""
import argparse
import json
from pathlib import Path
import shlex
import subprocess
from threading import Thread

from start_regressions import SiteLaunch
from cti.serve import make_server
from cti.store import Store, atomic_write, canonical


def exercise(*, demo=False):
    fixture = SiteLaunch()
    try:
        fixture.setUp()
        store = Store.create(fixture.root / "results")
        snapshot = store.records()
        export = fixture.root / "nightly.json"
        schedule = fixture.schedules["nightly"]
        if demo:
            schedule["title"] = "Demo only · simulated worker"
            # Replace the output-limit stress fixture with a short, clear response.
            fixture.ssh.write_text("#!/usr/bin/env python3\nprint('Simulated request. No connection, test launch or email.')\n")
        atomic_write(export, canonical(schedule))
        originals = {path: path.read_bytes() for path in (fixture.config, fixture.schedule, export)}
        with make_server(0, store.root, enable_launcher=True, classic_schedules=[f"nightly={export}", f"daily={export}"],
                         classic_start_config=fixture.config, legacy_url=None if demo else "https://site.invalid/cti") as server:
            origin = f"http://127.0.0.1:{server.server_address[1]}"
            if demo:
                print("Disposable Start tests demo. All site actions are simulated. Press Ctrl+C to stop.", flush=True)
                print(origin + "/classic-start?start=nightly", flush=True)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
                return
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                subprocess.run(["node", Path(__file__).with_suffix(".cjs"), origin, fixture.calls],
                               check=True, timeout=70)
            finally:
                server.shutdown()
                thread.join()
        validate, dryrun, run = [json.loads(line) for line in fixture.calls.read_text().splitlines()]
        assert validate[-2] == "secondary" and validate[validate.index("-l") + 1] == "bob"
        assert run[-2] == "primary" and run[run.index("-l") + 1] == "alice"
        first, second = (shlex.split(command[-1]) for command in (validate, run))
        rows = [row["options"] + "," + row["view"] for row in fixture.rows]
        assert "-validate" in first and "-m" not in first and first[first.index("--") + 1:] == rows[:1]
        assert "-run" in second and second[second.index("-m") + 1] == "report@example.test"
        assert second[second.index("--") + 1:] == rows
        assert dryrun[:-1] == run[:-1]
        remote = shlex.split(dryrun[-1])
        remote.remove("-dryrun")
        assert remote == second
        assert all("-dryrun" not in command for command in [first, second])
        assert store.records() == snapshot
        assert all(path.read_bytes() == original for path, original in originals.items())
        return {"page": "/classic-start", "preview_contacts": 0, "confirmed_mock_calls": 3, "site_dry_run": True,
                "subset_validation": True, "whole_schedule_run": True, "identity_and_recipient_bound": True,
                "disabled_schedule_blocked": True, "dtm_status_link": True, "reopened_without_resubmission": True,
                "no_live_ssh_or_email": True, "unchanged_schedule_config_and_results": True}
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", help="serve the isolated form on loopback until interrupted")
    result = exercise(demo=parser.parse_args().demo)
    if result is not None:
        print(json.dumps(result, indent=2))
