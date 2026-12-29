"""Production subprocess protocol, forced shutdown, and restore crash recovery."""
import json
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

from test_features import archives, db, library, service, scanner, base


class JobProcessTests(unittest.TestCase):
    setUp = base.StorageTests.setUp
    tearDown = base.StorageTests.tearDown

    def wait(self, jid):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            job = service.job(jid)
            if job['state'] not in service.ACTIVE:
                self.assertEqual(job['state'], 'complete', job)
                return job['result']
            time.sleep(.01)
        self.fail('Job did not complete')

    def test_isolated_export_preview_import_and_backup(self):
        db.save_prompt({'positive': 'portable', 'notes': 'large notes'})
        exported = self.wait(service.submit_operation('export', {'selection': {}}))
        self.assertEqual(exported['count'], 1)
        upload = library.uid()
        preview = self.wait(service.submit_operation('import_preview', {'path': exported['path'], 'upload': upload}))
        self.assertEqual(preview['duplicates'], 1)
        self.assertEqual(preview['upload'], upload)
        imported = self.wait(service.submit_operation('import', {'path': exported['path']}))
        self.assertEqual(imported['duplicates'], 1)
        backup = self.wait(service.submit_operation('backup', {}))
        self.assertTrue(archives.backup_path(backup['id']).is_file())

    def test_shutdown_kills_a_worker_that_never_checks_cancellation(self):
        real = subprocess.Popen
        entered = threading.Event()
        children = []
        def stalled(*args, **kwargs):
            child = real([sys.executable, '-c', 'import time; time.sleep(60)'], **kwargs)
            children.append(child)
            entered.set()
            return child
        with patch.object(service.job_process.subprocess, 'Popen', side_effect=stalled):
            jid = service.submit_operation('backup', {})
            self.assertTrue(entered.wait(2))
            started = time.monotonic()
            with patch.object(service, 'SHUTDOWN_GRACE', .4):
                service.stop()
            self.assertLess(time.monotonic() - started, .8)
        self.assertEqual(service.job(jid)['state'], 'failed')
        self.assertTrue(all(child.poll() is not None for child in children))
        self.assertFalse(service.job_process._children)
        self.assertFalse(service._futures)
        with self.assertRaises(service.JobCapacityError):
            service.submit_operation('backup', {})

    def test_restart_reclaims_only_unowned_preview_files(self):
        from PIL import Image
        pid = db.save_prompt({'positive': 'keep'})[0]
        good = Path(db.thumb_path(pid))
        orphan = good.parent/'999999.jpg'
        unrelated = good.parent/'custom-file.jpg'
        for path in (good, orphan, unrelated):
            with Image.new('RGB', (8, 8), 'blue') as image:
                image.save(path, 'JPEG')
        db.cleanup_orphan_previews()
        self.assertTrue(good.exists())
        self.assertTrue(unrelated.exists())
        self.assertFalse(orphan.exists())

    def test_failed_recovery_blocks_library_access_and_keeps_journal(self):
        db.save_prompt({'positive': 'keep'})
        backup = archives.create_backup()
        archives.restore_recovery.begin(backup, archives.list_backups())
        with patch.object(archives, 'validate_recovery', side_effect=ValueError('corrupt safety backup')):
            with self.assertRaisesRegex(ValueError, 'corrupt safety backup'):
                archives.restore_recovery.recover()
        self.assertTrue(archives.restore_recovery.journal_path().exists())
        with self.assertRaisesRegex(RuntimeError, 'requires recovery'):
            db.save_prompt({'positive': 'must wait'})
        self.assertTrue(archives.restore_recovery.recover())
        self.assertEqual(db.list_prompts()['total'], 1)

    def test_restore_crash_is_recovered_before_next_database_init(self):
        from PIL import Image
        pid = db.save_prompt({'positive': 'before'})[0]
        with Image.new('RGB', (8, 8), 'red') as image:
            image.save(db.thumb_path(pid), 'JPEG')
        backup = archives.create_backup()
        db.save_prompt({'positive': 'accepted edit'})
        before = Path(db.thumb_path(pid)).read_bytes()
        # A subprocess simulates abrupt death immediately after replacing the DB.
        script = self.base/'crash.py'
        source = Path(__file__).resolve().parents[1]
        script.write_text('''import sys, types, importlib, os
from pathlib import Path
root, database, output, bid = sys.argv[1:]
p = types.ModuleType('_crash_test'); p.__path__ = [root]; sys.modules[p.__name__] = p
folders = types.ModuleType('folder_paths')
folders.get_user_directory = lambda: str(Path(database).parent.parent)
folders.get_output_directory = lambda: output
sys.modules['folder_paths'] = folders
db = importlib.import_module(p.__name__ + '.db'); db._db_path = database
a = importlib.import_module(p.__name__ + '.archives')
original = a.backup_database
def crash(source, target):
    original(source, target)
    if os.path.normcase(os.path.realpath(target.execute('PRAGMA database_list').fetchone()[2])) == os.path.normcase(os.path.realpath(database)):
        os._exit(17)
a.backup_database = crash
a.restore_backup(bid)
''')
        result = subprocess.run([sys.executable, str(script), str(source), db._db_path, str(self.output), backup['id']], timeout=10)
        self.assertEqual(result.returncode, 17)
        self.assertTrue(archives.restore_recovery.journal_path().exists())
        db.init()
        self.assertEqual(db.list_prompts()['total'], 2)
        self.assertEqual(db.list_prompts(search='accepted edit')['total'], 1)
        self.assertEqual(Path(db.thumb_path(pid)).read_bytes(), before)
        self.assertFalse(archives.restore_recovery.journal_path().exists())
        self.assertFalse(db._blocked_for_recovery)
        self.assertGreaterEqual(len(archives.list_backups()), 2)

    def test_executor_continues_after_failure_and_handles_started_cancel(self):
        executor = service.job_executor.Executor()
        started = threading.Event()
        release = threading.Event()
        try:
            def fail():
                started.set()
                release.wait(2)
                raise RuntimeError('boom')
            first = executor.submit(fail)
            second = executor.submit(lambda: 'recovered')
            self.assertTrue(started.wait(1))
            self.assertFalse(first.cancel())
            release.set()
            with self.assertRaisesRegex(RuntimeError, 'boom'):
                first.result(timeout=2)
            self.assertEqual(second.result(timeout=2), 'recovered')
        finally:
            executor.shutdown(wait=True)

    def test_scanner_detects_replacement_with_same_mtime_and_size(self):
        import os
        from types import SimpleNamespace
        path = Path(db.output_root()) / 'replaced.png'
        path.write_bytes(b'1234567890')
        os.utime(path, (time.time() - 10, time.time() - 10))
        st = os.stat(path)
        swapped = SimpleNamespace(st_mtime=st.st_mtime, st_mtime_ns=st.st_mtime_ns,
                                  st_size=st.st_size, st_dev=st.st_dev, st_ino=st.st_ino + 1)
        real_stat = os.stat
        target_norm = os.path.normcase(os.path.realpath(path))
        calls = {'count': 0}
        def fake_stat(target, *args, **kwargs):
            if os.path.normcase(os.path.realpath(target)) == target_norm:
                calls['count'] += 1
                if calls['count'] >= 2:
                    return swapped
            return real_stat(target, *args, **kwargs)
        with patch.object(scanner.extract, 'read_media', return_value=({'parameters': 'prompt'}, 'image', None)), \
             patch.object(scanner.os, 'stat', side_effect=fake_stat):
            scanner._scan(True)
        self.assertEqual(db.known_files()['replaced.png']['status'], 'failed')
        self.assertIn('changed during metadata read', db.known_files()['replaced.png']['error'])
