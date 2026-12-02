"""Bounded blocking I/O with a shared deadline and cooperative cancellation."""
import contextvars
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

active_control = contextvars.ContextVar('run_control', default=None)


class RunCancelled(Exception):
    pass


class BoundedExecutor:
    def __init__(self, workers, pending):
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix='curator')
        self.slots = threading.BoundedSemaphore(workers + pending)

    def submit(self, function, *args, blocking=True):
        control = active_control.get()
        if control:
            control.check()
        while not self.slots.acquire(timeout=.05 if blocking else 0):
            if not blocking:
                raise RuntimeError("Worker capacity busy")
            if control:
                control.check()
        try:
            if control:
                control.check()
            context = contextvars.copy_context()
            def execute():
                if control:
                    control.check()
                return function(*args)
            future = self.pool.submit(context.run, execute)
        except BaseException:
            self.slots.release()
            raise
        future.add_done_callback(lambda _: self.slots.release())
        return future


IO_WORKERS = BoundedExecutor(8, 8)
MODEL_WORKERS = BoundedExecutor(6, 0)
EVIDENCE_WORKERS = BoundedExecutor(8, 16)
WEATHER_WORKERS = BoundedExecutor(2, 0)


class RunControl:
    def __init__(self, deadline=None, cancelled=None):
        self.deadline = deadline
        self.cancelled = cancelled if cancelled is not None else threading.Event()

    def check(self):
        if self.cancelled.is_set():
            raise RunCancelled('Planning cancelled')
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise TimeoutError('Planning time budget exhausted')

    def timeout(self, maximum):
        self.check()
        return max(.001, min(maximum, self.deadline - time.monotonic())) if self.deadline else maximum

    def wait(self, future):
        try:
            while True:
                self.check()
                try:
                    return future.result(timeout=self.timeout(.05))
                except FutureTimeout:
                    if future.done():
                        return future.result()
        except BaseException:
            future.cancel()
            raise

    def call(self, function, *args):
        self.check()
        token = active_control.set(self)
        try:
            return self.wait(IO_WORKERS.submit(function, *args))
        finally:
            active_control.reset(token)


def check_active():
    control = active_control.get()
    if control:
        control.check()


def network_timeout(maximum):
    control = active_control.get()
    return control.timeout(maximum) if control else maximum


def read_response(response, limit):
    """Bound response bytes and check the run budget between available chunks.

    HTTPResponse.read1 returns available bytes without waiting to fill a large
    buffer. Refresh the socket timeout as the absolute deadline approaches.
    The caller owns the response context and closes it on every exit path.
    """
    check_active()
    read = getattr(response, 'read1', None)
    if not callable(read):  # file-like adapters used by fixtures and tests
        return response.read(limit)
    parts = []
    remaining = limit
    while remaining > 0:
        check_active()
        sock = getattr(getattr(getattr(response, 'fp', None), 'raw', None), '_sock', None)
        if sock is not None:
            current = sock.gettimeout()
            sock.settimeout(network_timeout(current if current is not None else 10))
        chunk = read(min(65536, remaining))
        check_active()
        if not chunk:
            break
        parts.append(chunk)
        remaining -= len(chunk)
    return b''.join(parts)
