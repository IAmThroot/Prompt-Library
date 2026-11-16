"""Portable JSON compatibility and memory bounds for disk-backed record arrays."""
import io
import json
import tracemalloc
import unittest

from test_features import archives

records = archives.archive_records


class ArchiveRecordTests(unittest.TestCase):
    def parse(self, data):
        return records.read_manifest(io.BytesIO(data), 64 * 1024**2)

    def test_utf8_record_boundaries_and_nested_values(self):
        data = {'format': 'example', 'items': [{'text': 'é😃' * 40000, 'nested': [1, {'a': True}]}, {'n': 1e120}], 'tail': None}
        result = self.parse(json.dumps(data, ensure_ascii=False).encode('utf-8'))
        self.assertIsInstance(result['items'], records.Records)
        self.assertEqual(result['items'], data['items'])
        encoded = ''.join(json.JSONEncoder(ensure_ascii=False).iterencode(result))
        self.assertEqual(json.loads(encoded), data)
        self.assertEqual(result['items'][:1], data['items'][:1])

    def test_rejects_truncated_trailing_duplicate_and_oversized_json(self):
        for value in (b'{"rows":[1,]}', b'{"rows":[1]', b'{"x":1} garbage', b'{"x":1,"x":2}', b'{"rows": [1e]}'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.parse(value)
        with self.assertRaises(ValueError):
            records.read_manifest(io.BytesIO(b'{"x":"123456"}'), 5)

    def test_many_records_stay_off_python_heap(self):
        # Generate input outside the measured region, then parse 8 MiB of records.
        source = io.BytesIO(b'{"rows":[' + b','.join([b'{"text":"' + b'x'*1024 + b'"}']*8000) + b']}')
        tracemalloc.start()
        try:
            result = records.read_manifest(source, 16*1024**2)
            self.assertEqual(len(result['rows']), 8000)
            self.assertEqual(sum(1 for _ in result['rows']), 8000)
            self.assertLess(tracemalloc.get_traced_memory()[1], 1024*1024)
        finally:
            tracemalloc.stop()
