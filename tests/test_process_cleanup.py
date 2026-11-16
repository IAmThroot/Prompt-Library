"""Real process and scratch ownership checks, without a ComfyUI installation."""
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from test_features import extract, load

media = extract.media_process
scratch = load('staging')


class ProcessCleanupTests(unittest.TestCase):
    def setUp(self):
        media.resume()

    def tearDown(self):
        media.stop()
        media.resume()

    def test_deadline_reaps_stalled_child(self):
        started = time.monotonic()
        with self.assertRaises(TimeoutError):
            media.run([sys.executable, '-c', 'import time; time.sleep(60)'], timeout=0.15)
        self.assertLess(time.monotonic() - started, 3)
        self.assertFalse(media._children)

    def test_shutdown_interrupts_active_child_and_rejects_new_work(self):
        errors = []
        def decode():
            try:
                media.run([sys.executable, '-c', 'import time; time.sleep(60)'])
            except RuntimeError as exc:
                errors.append(str(exc))
        worker = threading.Thread(target=decode)
        worker.start()
        deadline = time.monotonic() + 3
        while not media._children and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(media._children)
        media.stop()
        worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertFalse(media._children)
        self.assertTrue(errors)
        with self.assertRaises(RuntimeError):
            media.run([sys.executable, '-c', 'pass'])

    def test_output_is_bounded(self):
        from unittest.mock import patch
        with patch.object(media, 'OUTPUT_LIMIT', 1024), self.assertRaises(ValueError):
            media.run([sys.executable, '-c', 'import sys; sys.stdout.write("x"*2048)'])
        self.assertFalse(media._children)

    def test_staging_preserves_live_and_unowned_directories(self):
        with tempfile.TemporaryDirectory() as root:
            unowned = Path(root)/'prompt-library-stage-unowned'
            unowned.mkdir()
            abandoned = Path(root)/'prompt-library-stage-abandoned'
            abandoned.mkdir()
            (abandoned/'owner.lock').write_bytes(b'1')
            with scratch.directory(root) as active:
                scratch.reclaim(root)
                self.assertTrue(Path(active).is_dir())
                self.assertTrue(unowned.is_dir())
                self.assertFalse(abandoned.exists())
            self.assertFalse(Path(active).exists())
