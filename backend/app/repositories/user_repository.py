"""
User repository abstraction.

Route handlers depend on :class:`UserRepository` — an abstract contract, not on
PostgreSQL SQL. FastAPI tests swap in the in-memory implementation or a fake,
while the persistent :class:`~backend.app.repositories.postgres_user_repository.PostgresUserRepository`
implements the same contract on PostgreSQL.

Contract methods
----------------
* :meth:`UserRepository.create` — insert ``user``; raise
  :class:`UsernameExistsError` when the ``username`` already exists. The
  implementation must make this race-safe (a database unique constraint), so
  callers MUST NOT rely on a pre-check.
* :meth:`UserRepository.get_by_username` / :meth:`get_by_id` — ``None`` when
  the user is unknown.
* :meth:`UserRepository.contains_username` — cheap existence check.

Only identity records flow through this contract:

    id, username, password_hash, created_at, updated_at

``password_hash`` is an Argon2id hash and is treated as a secret: it is only
ever read by the login flow and is never returned by the API. Raw behavioral
events, embeddings and JWT secrets are never stored here.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional

from backend.app.errors import AppError


@dataclass(frozen=True)
class UserRecord:
    """Immutable persisted user record (identity + Argon2id hash).

    ``password_hash`` is internal-only, and empty for an account that only signs in with Google. The API layer maps this into a safe,
    hash-free response schema before anything leaves the process.
    """

    id: str
    username: str
    password_hash: str
    created_at: str
    updated_at: str
    session_epoch: int = 0


class UsernameExistsError(AppError):
    """A user with this username already exists (database-faithful 409)."""

    def __init__(self, username: str) -> None:
        super().__init__(
            code="username_exists",
            message="a user with username '{}' already exists".format(username),
            status_code=409,
        )


class UserRepository(ABC):
    """Abstract persistent store for application users."""

    @abstractmethod
    def create(self, user: UserRecord) -> UserRecord:
        """Insert ``user`` atomically; raise :class:`UsernameExistsError` on duplicates."""

    @abstractmethod
    def get_by_username(self, username: str) -> Optional[UserRecord]:
        """Return the user for ``username`` or ``None``."""

    @abstractmethod
    def get_by_id(self, user_id: str) -> Optional[UserRecord]:
        """Return the user for ``id`` (UUID string) or ``None``."""

    @abstractmethod
    def get_by_google(self, subject: str) -> Optional[UserRecord]:
        """Return the user linked to this Google account id or ``None``."""

    @abstractmethod
    def create_google(self, user: UserRecord, subject: str) -> UserRecord:
        """Insert ``user`` linked to a Google account id; raise :class:`UsernameExistsError` if either is taken."""

    @abstractmethod
    def change_password(self, user_id: str, password_hash: str) -> None:
        """Replace the password hash and raise the session epoch, which ends every existing session."""

    @abstractmethod
    def end_sessions(self, user_id: str) -> None:
        """Raise the session epoch, which ends every existing session."""

    @abstractmethod
    def get_session_user(self, user_id: str, session_id: str) -> Optional[UserRecord]:
        """Look up a user only if this session remains active."""

    @abstractmethod
    def revoke_session(self, user_id: str, session_id: str, expires_at: int) -> None:
        """Revoke this session until its signed expiration."""

    @abstractmethod
    def claim_dpop_proof(self, digest: bytes, expires_at: int) -> bool:
        """Record a DPoP proof as used until ``expires_at`` (epoch seconds).

        Return ``True`` exactly once per ``digest`` while it is retained, also under
        concurrent calls; ``False`` means the proof was already used (a replay).
        Entries past ``expires_at`` may be reclaimed: the proof's nonce has expired
        by then, so it can no longer pass validation anyway.
        """

    @abstractmethod
    def contains_username(self, username: str) -> bool:
        """Return whether a user exists for ``username``."""

    @abstractmethod
    def login_retry_after(self, username: str) -> int:
        """Seconds until sign-in may be attempted again for ``username`` (0 = allowed)."""

    @abstractmethod
    def record_login_failure(self, username: str, max_failures: int, lockout_seconds: int) -> None:
        """Count a failed sign-in; pause further attempts after ``max_failures``."""

    @abstractmethod
    def clear_login_failures(self, username: str) -> None:
        """Forget failures after a successful sign-in."""


def login_key(username: str) -> bytes:
    from hashlib import sha256

    return sha256(b"cadence-login:" + username.casefold().encode("utf-8")).digest()


__all__ = ["UserRecord", "UserRepository", "UsernameExistsError", "login_key"]