"""Disk-backed scan snapshot and work queue; Python retains only the current file."""
import sqlite3
from pathlib import Path


class ScanIndex:
    def __init__(self, directory, source, root, stopped=lambda: False):
        self.conn = sqlite3.connect(Path(directory)/'scan.sqlite')
        self.conn.row_factory = sqlite3.Row
        self.conn.execute('PRAGMA cache_size=-2048')
        self.conn.execute('PRAGMA temp_store=FILE')
        self.conn.set_progress_handler(lambda: int(stopped()), 10000)
        try:
            self.conn.execute('ATTACH DATABASE ? AS source', (source,))
            self.conn.execute('CREATE TABLE known(path TEXT PRIMARY KEY,prompt_id,media_type,mtime,size,status,extractor,attempts,retry_at)')
            self.conn.execute('INSERT INTO known SELECT path,prompt_id,media_type,mtime,size,status,extractor,attempts,retry_at FROM source.files WHERE root=?', (root,))
            self.conn.execute('CREATE TABLE assets(path TEXT,id TEXT,mtime,size)')
            self.conn.execute('INSERT INTO assets SELECT path,id,mtime,size FROM source.assets WHERE root=? AND trusted=1', (root,))
            self.conn.execute('CREATE INDEX asset_path ON assets(path)')
            self.conn.commit()
            self.conn.execute('DETACH DATABASE source')
            self.conn.executescript('''
                CREATE TABLE seen(path TEXT PRIMARY KEY);
                CREATE TABLE todo(path TEXT,full TEXT,media TEXT,mtime REAL,size INTEGER,mtime_ns TEXT,device TEXT,inode TEXT);
                CREATE TABLE visited(device TEXT,inode TEXT,PRIMARY KEY(device,inode));
                CREATE TABLE excluded(prefix TEXT PRIMARY KEY);
            ''')
        except BaseException:
            self.conn.close()
            raise

    def close(self):
        self.conn.close()

    def get(self, path):
        return self.conn.execute('SELECT * FROM known WHERE path=?', (path,)).fetchone()

    def assets(self, path):
        return self.conn.execute('SELECT * FROM assets WHERE path=?', (path,))

    def see(self, path):
        self.conn.execute('INSERT OR IGNORE INTO seen VALUES (?)', (path,))

    def exclude(self, prefix):
        self.conn.execute('INSERT OR IGNORE INTO excluded VALUES (?)', (prefix,))

    def visit(self, device, inode):
        # Text avoids signed SQLite overflow for filesystem inode identifiers.
        return bool(self.conn.execute('INSERT OR IGNORE INTO visited VALUES (?,?)', (str(device), str(inode))).rowcount)

    def enqueue(self, item):
        self.conn.execute('INSERT INTO todo VALUES (?,?,?,?,?,?,?,?)', item)

    def count(self):
        return self.conn.execute('SELECT COUNT(*) FROM todo').fetchone()[0]

    def work(self):
        return self.conn.execute('SELECT * FROM todo ORDER BY mtime,rowid')

    def observed(self):
        for row in self.conn.execute('SELECT prefix FROM excluded'):
            prefix = row[0]
            self.conn.execute('INSERT OR IGNORE INTO seen SELECT path FROM known WHERE substr(path,1,?)=?', (len(prefix), prefix))
        return (row[0] for row in self.conn.execute('SELECT path FROM seen'))
