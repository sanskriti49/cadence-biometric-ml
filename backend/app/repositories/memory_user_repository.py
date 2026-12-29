"""
In-memory user repository.

Thread-safe, non-persistent fallback used when no ``database_url`` is
configured. It mirrors the real :class:`PostgresUserRepository` contract
closely enough for development and tests:

* ``create`` is atomic and rejects a duplicate ``username`` with 409
  :class:`UsernameExistsError` (the stand-in for the DB unique constraint).
* lookups return ``None`` for unknown users.
* Only identity records (id, username, password_hash, timestamps) are stored;
  behavioural data and secrets never touch this store.

Like everything in-memory, data is lost on restart. Registration therefore
only "persists" for the lifetime of the process.
"""

from __future__ import annotations

from dataclasses import replace
import threading
from time import time
from typing import Dict, Optional

from backend.app.repositories.user_repository import (
    UserRecord,
    UserRepository,
    UsernameExistsError,
    login_key,
)


class InMemoryUserRepository(UserRepository):
    """Thread-safe, non-persistent :class:`UserRepository`."""

    def __init__(self) -> None:
        self._by_username: Dict[str, UserRecord] = {}
        self._by_id: Dict[str, UserRecord] = {}
        self._google: Dict[str, str] = {}
        self._lock = threading.RLock()
        self._revoked: Dict[tuple[str, str], int] = {}
        self._failures: Dict[bytes, tuple[int, float, float]] = {}
        self._proofs: Dict[bytes, float] = {}

    def create(self, user: UserRecord) -> UserRecord:
        if not isinstance(user, UserRecord):
            raise TypeError("user must be a UserRecord")
        with self._lock:
            if user.username in self._by_username:
                raise UsernameExistsError(user.username)
            if user.id in self._by_id:
                raise ValueError("duplicate user id {!r}".format(user.id))
            self._by_username[user.username] = user
            self._by_id[user.id] = user
            return user

    def get_by_username(self, username: str) -> Optional[UserRecord]:
        with self._lock:
            return self._by_username.get(username)

    def get_by_id(self, user_id: str) -> Optional[UserRecord]:
        with self._lock:
            return self._by_id.get(user_id)

    def get_by_google(self, subject: str) -> Optional[UserRecord]:
        with self._lock:
            return self._by_id.get(self._google.get(subject, ""))

    def create_google(self, user: UserRecord, subject: str) -> UserRecord:
        with self._lock:
            if subject in self._google:
                raise UsernameExistsError(user.username)
            self.create(user)
            self._google[subject] = user.id
            return user

    def change_password(self, user_id: str, password_hash: str) -> None:
        with self._lock:
            user = self._by_id[user_id]
            changed = replace(user, password_hash=password_hash, session_epoch=user.session_epoch + 1)
            self._by_id[user_id] = self._by_username[user.username] = changed

    def end_sessions(self, user_id: str) -> None:
        self.change_password(user_id, self._by_id[user_id].password_hash)

    def get_session_user(self, user_id: str, session_id: str) -> Optional[UserRecord]:
        with self._lock:
            if self._revoked.get((user_id, session_id), 0) > time():
                return None
            return self._by_id.get(user_id)

    def revoke_session(self, user_id: str, session_id: str, expires_at: int) -> None:
        with self._lock:
            now = time()
            self._revoked = {key: expiry for key, expiry in self._revoked.items() if expiry > now}
            self._revoked[user_id, session_id] = expires_at

    def claim_dpop_proof(self, digest: bytes, expires_at: int) -> bool:
        now = time()
        with self._lock:
            if len(self._proofs) >= 1024:
                self._proofs = {key: expiry for key, expiry in self._proofs.items() if expiry > now}
            if self._proofs.get(digest, 0) > now:
                return False
            self._proofs[digest] = expires_at
            return True

    def contains_username(self, username: str) -> bool:
        with self._lock:
            return username in self._by_username

    def login_retry_after(self, username: str) -> int:
        with self._lock:
            _, _, locked_until = self._failures.get(login_key(username), (0, 0., 0.))
            return max(0, int(locked_until - time() + .999))

    def record_login_failure(self, username: str, max_failures: int, lockout_seconds: int) -> None:
        key, now = login_key(username), time()
        with self._lock:
            failures, first, _ = self._failures.get(key, (0, now, 0.))
            if now - first > lockout_seconds:
                failures, first = 0, now
            failures += 1
            self._failures[key] = (failures, first, now + lockout_seconds if failures >= max_failures else 0.)

    def clear_login_failures(self, username: str) -> None:
        with self._lock:
            self._failures.pop(login_key(username), None)

    def count(self) -> int:
        """Number of stored users (test/ops introspection)."""
        with self._lock:
            return len(self._by_username)

    def clear(self) -> int:
        """Remove all users; returns how many were removed (test/ops helper)."""
        with self._lock:
            n = len(self._by_username)
            self._by_username.clear()
            self._by_id.clear()
            self._google.clear()
            self._revoked.clear()
            self._failures.clear()
            self._proofs.clear()
            return n


__all__ = ["InMemoryUserRepository"]