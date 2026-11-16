"""Single daemon supervisor; expensive archive work lives in killable child processes."""
from concurrent.futures import Future
import queue
import threading


class Executor:
    def __init__(self):
        self.queue = queue.Queue()
        self.closed = False
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self._run, name='prompt-library-jobs', daemon=True)
        self.thread.start()

    def _run(self):
        while True:
            item = self.queue.get()
            if item is None:
                return
            future, fn = item
            if future.set_running_or_notify_cancel():
                try:
                    future.set_result(fn())
                except BaseException as exc:
                    future.set_exception(exc)
            # Do not keep the last callable/result alive while waiting for work.
            del item, future, fn

    def submit(self, fn):
        with self.lock:
            if self.closed:
                raise RuntimeError('Job executor has stopped')
            future = Future()
            self.queue.put((future, fn))
            return future

    def shutdown(self, wait=True, cancel_futures=False):
        with self.lock:
            if not self.closed:
                self.closed = True
                if cancel_futures:
                    while True:
                        try:
                            item = self.queue.get_nowait()
                        except queue.Empty:
                            break
                        if item is not None:
                            item[0].cancel()
                self.queue.put(None)
        if wait:
            self.thread.join()
