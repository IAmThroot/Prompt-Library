"""Cooperative cancellation scoped to the owning background job thread."""
from contextlib import contextmanager
import threading

_local = threading.local()


class Cancelled(RuntimeError):
    pass


@contextmanager
def scope(event):
    previous = getattr(_local, 'event', None)
    _local.event = event
    try:
        yield
    finally:
        _local.event = previous


def checkpoint():
    event = getattr(_local, 'event', None)
    if event is not None and event.is_set():
        raise Cancelled('Interrupted during shutdown; operation was not replayed')


def copy_stream(source, target, chunk_size=1024 * 1024):
    while True:
        checkpoint()
        chunk = source.read(chunk_size)
        if not chunk:
            return
        target.write(chunk)
