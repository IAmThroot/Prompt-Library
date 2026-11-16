"""Owned scratch directories, recoverable after an interrupted archive operation."""
from contextlib import contextmanager
from pathlib import Path
import os
import shutil
import tempfile


def _lock(file):
    if os.name == 'nt':
        import msvcrt
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextmanager
def directory(root):
    with tempfile.TemporaryDirectory(prefix='prompt-library-stage-', dir=root) as path:
        with open(Path(path)/'owner.lock', 'w+b') as owner:
            owner.write(b'1')
            owner.flush()
            _lock(owner)
            yield path


def reclaim(root):
    """Only delete marked directories whose owner no longer holds the lock."""
    for path in Path(root).glob('prompt-library-stage-*'):
        if path.is_symlink() or not path.is_dir():
            continue
        marker = path/'owner.lock'
        if marker.is_symlink() or not marker.is_file():
            continue
        try:
            with open(marker, 'r+b') as owner:
                if owner.read() != b'1':
                    continue
                _lock(owner)
            shutil.rmtree(path)
        except OSError:
            # Active owner, permissions, or an operation that has just cleaned itself up.
            continue
