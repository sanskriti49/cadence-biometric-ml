"""Limits how much password hashing runs at once.

Argon2id is slow on purpose, and every request runs on one of a few shared threads. Without a limit
on waiting, a burst of anonymous sign-ups holds all of those threads and rhythm checks stop too.
"""
from threading import BoundedSemaphore, Lock

from backend.app.errors import AppError


class PasswordGate:
    """``with gate:`` around a hash. A few callers may wait briefly; the rest are turned away at once."""

    def __init__(self, slots, waiting=4, timeout=1.5):
        self._slots = BoundedSemaphore(slots)
        self._timeout = timeout
        self._lock = Lock()
        self._room = waiting

    def _acquire(self):
        if self._slots.acquire(blocking=False):
            return True
        with self._lock:
            if self._room <= 0:
                return False
            self._room -= 1
        try:
            return self._slots.acquire(timeout=self._timeout)
        finally:
            with self._lock:
                self._room += 1

    def __enter__(self):
        if not self._acquire():
            raise AppError("auth_busy", "Try again in a moment.", 503, headers={"Retry-After": "1"})
        return self

    def __exit__(self, *_):
        self._slots.release()
