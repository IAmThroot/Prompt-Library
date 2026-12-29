"""Snapshot consistency and bounded Python memory for large scan work queues."""
import tempfile
import tracemalloc
import unittest

from test_features import db, scanner, base


class ScanIndexTests(unittest.TestCase):
    setUp = base.StorageTests.setUp
    tearDown = base.StorageTests.tearDown

    def test_snapshot_exclusions_and_queue_order(self):
        root = str(self.output)
        with db.db() as conn:
            conn.executemany('INSERT INTO files(root,path,media_type,mtime,size) VALUES (?,?,?,?,?)',
                             ((root, name, 'image', 1, 100) for name in ('hidden/a.png', 'missing.png')))
        with tempfile.TemporaryDirectory() as directory:
            index = scanner.scan_index.ScanIndex(directory, db._db_path, root)
            try:
                with db.db() as conn:
                    conn.execute('DELETE FROM files')
                self.assertIsNotNone(index.get('hidden/a.png'))
                index.exclude('hidden/')
                index.see('fresh.png')
                self.assertEqual(set(index.observed()), {'hidden/a.png', 'fresh.png'})
                index.enqueue(('later', 'later', 'image', 2, 1, '2000000000', '1', '10'))
                index.enqueue(('earlier', 'earlier', 'image', 1, 1, '1000000000', '1', '11'))
                self.assertEqual([row['path'] for row in index.work()], ['earlier', 'later'])
                self.assertTrue(index.visit(1, 2**64 - 1))
                self.assertFalse(index.visit(1, 2**64 - 1))
            finally:
                index.close()

    def test_ten_thousand_queue_items_do_not_accumulate_python_records(self):
        with tempfile.TemporaryDirectory() as directory:
            tracemalloc.start()
            index = scanner.scan_index.ScanIndex(directory, db._db_path, str(self.output))
            try:
                for number in range(10000):
                    name = f'{number}.png'
                    index.see(name)
                    index.enqueue((name, name, 'image', number, 100, str(number * 10**9), '1', str(number)))
                self.assertEqual(index.count(), 10000)
                self.assertEqual(sum(1 for _ in index.work()), 10000)
                self.assertEqual(sum(1 for _ in index.observed()), 10000)
                self.assertLess(tracemalloc.get_traced_memory()[1], 1024 * 1024)
            finally:
                index.close()
                tracemalloc.stop()
