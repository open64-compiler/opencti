"""Exercise actual worker range verification and reconnecting local chunk publication."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from cti.backends import h20_worker
from cti.remote_gpu import SOURCE, TransportError, fetch_artifact
from cti.store import sha256


class ResumableTests(unittest.TestCase):
    def test_large_artifact_restarts_from_saved_chunks(self):
        with tempfile.TemporaryDirectory() as temp:
            parent = Path(temp)
            rid = '12345678-1234-4123-8123-123456789abc'
            work = parent / ('phase5-' + rid)
            work.mkdir()
            cache = parent / 'cache'
            cache.mkdir()
            body = (b'large retained artifact\n' * 450000)
            self.assertGreater(len(body), 8 * 1024 * 1024)
            (work / 'artifact').write_bytes(body)
            spec = h20_worker.manifest(work, ['artifact'])['files']['artifact']
            offsets = []

            class Backend:
                def transfer(self, plan, action, *args):
                    offset = int(args[2])
                    offsets.append(offset)
                    if len(offsets) == 3:
                        raise TransportError('simulated disconnect')
                    return subprocess.check_output([
                        sys.executable, '-B', str(SOURCE), action, str(parent), rid, *args,
                    ], timeout=5)

            backend = Backend()
            with self.assertRaisesRegex(TransportError, 'simulated disconnect'):
                fetch_artifact(backend, {}, cache, 'artifact', spec)
            self.assertFalse((cache / spec['sha256']).exists())
            result = fetch_artifact(backend, {}, cache, 'artifact', spec)
            self.assertEqual(sha256(result), sha256(body))
            self.assertEqual(offsets.count(0), 1)
            self.assertEqual(offsets.count(h20_worker.CHUNK_SIZE), 1)
            self.assertEqual(offsets.count(2 * h20_worker.CHUNK_SIZE), 2)
