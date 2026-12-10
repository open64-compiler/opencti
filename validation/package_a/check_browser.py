"""Run a disposable dashboard fixture check; no workers or real sessions are used."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
from threading import Thread

from cti.serve import make_server
from cti.store import Store
from validation.package_a.fixture import populate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='opencti-package-a-') as temporary:
        root = Path(temporary)
        store = Store.create(root / 'primary')
        identifiers = populate(store)
        snapshot = store.records()
        other = store.export(root / 'secondary')
        fixture = root / 'fixture.json'
        fixture.write_text(json.dumps(identifiers))
        with make_server(0, store.root, overview_sources=[f'Fixture archive={other.root}'],
                         enable_replay=True, enable_annotations=True) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                subprocess.run(['node', 'validation/package_a/browser.cjs',
                                f'http://127.0.0.1:{server.server_address[1]}', str(fixture), str(output)],
                               check=True, timeout=180)
            finally:
                server.shutdown()
                thread.join()
        assert store.records() == snapshot and other.records() == snapshot, 'fixture evidence changed'
        assert not (store.root / 'debug-sessions').exists(), 'a real session was created'
        print(output / 'browser.json')


if __name__ == '__main__':
    main()
