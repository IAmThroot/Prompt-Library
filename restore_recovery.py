"""Crash recovery for a restore terminated between database and preview publication."""
import json
import os
from pathlib import Path
import sqlite3
import zipfile
from contextlib import closing

from . import db, staging


def journal_path():
    return Path(db.data_dir())/'restore-pending.json'


def begin(safety, catalog):
    path = journal_path()
    temporary = path.with_suffix('.tmp')
    with open(temporary, 'w', encoding='utf-8') as output:
        json.dump({'safety': safety, 'catalog': catalog}, output)
        output.flush()
        os.fsync(output.fileno())
    os.replace(temporary, path)


def finish():
    journal_path().unlink(missing_ok=True)


def _recover():
    path = journal_path()
    if not path.exists():
        db._blocked_for_recovery = False
        return False
    from . import archives, library
    data = json.loads(path.read_text(encoding='utf-8'))
    bid = data['safety']['id']
    if not archives._identifier(bid):
        raise ValueError('Invalid interrupted restore journal')
    backup = Path(db.data_dir())/'backups'/(bid + '.zip')
    with db._lock, staging.directory(db.data_dir()) as temp:
        db._blocked_for_recovery = False
        snapshot = Path(temp)/'recovery.db'
        manifest = archives.validate_recovery(backup, snapshot)
        with closing(sqlite3.connect(snapshot)) as source, closing(sqlite3.connect(db._db_path)) as target:
            source.backup(target)
        with db.db() as conn:
            conn.execute('DELETE FROM backups')
            conn.executemany('INSERT INTO backups VALUES (?,?,?,?,?)',
                [(r['id'],r['filename'],r['created_at'],r['scheduled'],r['digest']) for r in data['catalog']])
            prompt_ids = {r['uuid']: r['id'] for r in conn.execute('SELECT id,uuid FROM prompts')}
        for folder in ('thumbs', 'previews'):
            directory = Path(db.data_dir())/folder
            directory.mkdir(exist_ok=True)
            for old in directory.glob('*.jpg'):
                old.unlink()
        with zipfile.ZipFile(backup) as archive:
            for name in manifest['previews']:
                identifier = Path(name).stem
                destination = db.thumb_path(prompt_ids[identifier]) if name.startswith('thumbs/') else library.asset_thumb(identifier)
                Path(destination).write_bytes(archives.bounded_read(archive, name, archives.PREVIEW_LIMIT))
        db.invalidate_thumbs()
        finish()
    return True


def recover():
    try:
        return _recover()
    except BaseException:
        db._blocked_for_recovery = True
        raise
