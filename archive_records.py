"""Disk-backed archive records and incremental reading of portable manifests.

Only one top-level array record is decoded at a time. SQLite's temporary database
owns spill files and removes them on close/process exit. No optional parser is needed.
"""
import io
import json
import sqlite3

from . import cancellation


class Store:
    def __init__(self):
        self.conn = sqlite3.connect('', check_same_thread=False)
        self.conn.execute('PRAGMA cache_size=-2048')
        self.conn.execute('CREATE TABLE records(bucket INTEGER,position INTEGER,body TEXT,PRIMARY KEY(bucket,position))')
        self.conn.execute('CREATE TABLE lookup(bucket TEXT,key TEXT,value TEXT,PRIMARY KEY(bucket,key))')
        self.buckets = 0

    def array(self, values=()):
        self.buckets += 1
        result = Records(self, self.buckets)
        for value in values:
            result.append(value)
        return result

    def mapping(self, name):
        return Mapping(self, name)

    def __del__(self):
        if hasattr(self, 'conn'):
            self.conn.close()


class Records(list):
    """List contract used by validation and JSONEncoder.iterencode, backed by disk."""
    def __init__(self, store, bucket):
        self.store, self.bucket, self.length = store, bucket, 0

    def append(self, value):
        cancellation.checkpoint()
        self.store.conn.execute('INSERT INTO records VALUES (?,?,?)',
            (self.bucket, self.length, json.dumps(value, ensure_ascii=False)))
        self.length += 1

    def __len__(self):
        return self.length

    def __iter__(self):
        cursor = self.store.conn.execute('SELECT body FROM records WHERE bucket=? ORDER BY position', (self.bucket,))
        for row in cursor:
            cancellation.checkpoint()
            yield json.loads(row[0])

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(self.length))]
        if index < 0:
            index += self.length
        row = self.store.conn.execute('SELECT body FROM records WHERE bucket=? AND position=?', (self.bucket, index)).fetchone()
        if row is None:
            raise IndexError(index)
        return json.loads(row[0])

    def __eq__(self, other):
        return isinstance(other, list) and len(self) == len(other) and all(a == b for a, b in zip(self, other))

    def __ne__(self, other):
        return not self == other


class Mapping:
    def __init__(self, store, bucket):
        self.store, self.bucket = store, bucket

    def __setitem__(self, key, value):
        self.store.conn.execute('INSERT OR REPLACE INTO lookup VALUES (?,?,?)', (self.bucket, str(key), json.dumps(value)))

    def __getitem__(self, key):
        row = self.store.conn.execute('SELECT value FROM lookup WHERE bucket=? AND key=?', (self.bucket, str(key))).fetchone()
        if row is None:
            raise KeyError(key)
        return json.loads(row[0])

    def __contains__(self, key):
        return isinstance(key, (str, int)) and self.store.conn.execute('SELECT 1 FROM lookup WHERE bucket=? AND key=?', (self.bucket, str(key))).fetchone() is not None

    def items(self):
        for key, value in self.store.conn.execute('SELECT key,value FROM lookup WHERE bucket=? ORDER BY key', (self.bucket,)):
            yield key, json.loads(value)


class Reader:
    def __init__(self, source, limit):
        self.source = io.TextIOWrapper(source, encoding='utf-8')
        self.limit, self.read_bytes = limit, 0
        self.buffer = ''
        self.eof = False
        self.decoder = json.JSONDecoder()

    def more(self):
        cancellation.checkpoint()
        chunk = self.source.read(65536)
        self.read_bytes += len(chunk.encode('utf-8'))
        if self.read_bytes > self.limit:
            raise ValueError('Archive manifest exceeds limit')
        self.eof = not chunk
        self.buffer += chunk

    def peek(self):
        self.buffer = self.buffer.lstrip(' \t\r\n')
        while not self.buffer and not self.eof:
            self.more()
            self.buffer = self.buffer.lstrip(' \t\r\n')
        return self.buffer[:1]

    def take(self, expected):
        if self.peek() != expected:
            raise ValueError('Invalid archive JSON: expected ' + expected)
        self.buffer = self.buffer[1:]

    def value(self):
        self.peek()
        while True:
            try:
                value, end = self.decoder.raw_decode(self.buffer)
                # A number can be a valid prefix of an unfinished token.
                if end == len(self.buffer) and not self.eof:
                    self.more()
                    continue
                self.buffer = self.buffer[end:]
                return value
            except json.JSONDecodeError as exc:
                if self.eof:
                    raise ValueError('Invalid archive JSON') from exc
                self.more()


def read_manifest(source, limit):
    reader = Reader(source, limit)
    store = Store()
    result = {}
    reader.take('{')
    if reader.peek() != '}':
        while True:
            key = reader.value()
            if not isinstance(key, str) or key in result:
                raise ValueError('Invalid or duplicate manifest key')
            reader.take(':')
            if reader.peek() == '[':
                reader.take('[')
                values = store.array()
                if reader.peek() != ']':
                    while True:
                        values.append(reader.value())
                        if reader.peek() == ']':
                            break
                        reader.take(',')
                reader.take(']')
                result[key] = values
            else:
                result[key] = reader.value()
            if reader.peek() == '}':
                break
            reader.take(',')
    reader.take('}')
    if reader.peek():
        raise ValueError('Trailing archive JSON')
    return result
