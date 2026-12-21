"""
Phase 11 — PostgreSQL-backed user repository.

Implements the :class:`~backend.app.repositories.user_repository.UserRepository`
contract on PostgreSQL. It reuses the :class:`UserRecord` value object
unchanged, so the auth routes behave the same whether the user lives in
PostgreSQL or the in-memory fallback — only WHERE the record lives changes.

Storage & privacy
-----------------
The repository persists ONLY identity records:

    id, username, password_hash, created_at, updated_at

``password_hash`` is an Argon2id hash (never plaintext). Raw behavioural
events, embeddings, JWT secrets and tokens are never written here.

Connection strategy
-------------------
Same as the Phase 10 profile repository: a small psycopg3 ``ConnectionPool``
is created lazily on the first database operation — never at import time and
never during ``create_app()`` or dependency resolution. Connections are
borrowed with ``with pool.connection():`` and always returned. The pool runs
``autocommit=True``; INSERTs are wrapped in an explicit transaction block.

Failure behaviour
-----------------
* Missing database URL                 -> ``DatabaseUnavailableError`` (503).
* Connect failure / pool timeout       -> ``DatabaseUnavailableError`` (503).
* Unique-violation on insert           -> ``UsernameExistsError`` (409).
* Any other database error             -> ``DatabaseOperationError`` (500).

No SQL, connection strings, hostnames, credentials, hashes or behavioural
data are ever exposed in these errors.

Lazy driver import
------------------
``psycopg`` / ``psycopg_pool`` are imported inside method bodies so that
importing the application, the routes, or serving ``/health`` never touches
the database stack.
"""

from __future__ import annotations

import threading
from typing import Any, Callable, Optional, Tuple

from backend.app.repositories.errors import (
    DatabaseOperationError,
    DatabaseUnavailableError,
)
from backend.app.repositories.errors import (
    iso_timestamp,
    is_unique_violation,
    raise_for_database_error,
)
from backend.app.repositories.user_repository import (
    UserRecord,
    UserRepository,
    UsernameExistsError,
    login_key,
)

# ---------------------------------------------------------------------------
# SQL (module-level constants; deterministic, non-destructive, inspectable)
# ---------------------------------------------------------------------------

USER_COLUMNS: Tuple[str, ...] = (
    "id",
    "username",
    "password_hash",
    "created_at",
    "updated_at",
)

INSERT_USER_SQL = """
INSERT INTO users
    (id, username, password_hash, created_at, updated_at)
VALUES (%s, %s, %s, %s, %s)
"""

SELECT_USER_BY_USERNAME_SQL = """
SELECT id, username, password_hash, created_at, updated_at
FROM users
WHERE username = %s
"""

SELECT_USER_BY_ID_SQL = """
SELECT id, username, password_hash, created_at, updated_at
FROM users
WHERE id = %s
"""

SELECT_USER_EXISTS_SQL = "SELECT 1 FROM users WHERE username = %s"

# DPoP replay protection. The primary key makes the claim atomic: of two
# concurrent inserts of one digest, the second waits for the first to commit,
# then conflicts. An expired row (its proof's nonce has expired) may be reused.
CLAIM_DPOP_PROOF_SQL = """
INSERT INTO dpop_proof_jtis (digest, expires_at) VALUES (%s, to_timestamp(%s))
ON CONFLICT (digest) DO UPDATE SET expires_at = excluded.expires_at
WHERE dpop_proof_jtis.expires_at <= clock_timestamp()
RETURNING 1
"""

# Lock candidates before deletion so a concurrent renewal cannot change their
# expiry. Skip rows locked by claims or other sweeps rather than delaying requests.
PURGE_DPOP_PROOFS_SQL = """
WITH expired AS (
    SELECT digest FROM dpop_proof_jtis
    WHERE expires_at <= statement_timestamp()
    ORDER BY expires_at
    LIMIT %s
    FOR UPDATE SKIP LOCKED
)
DELETE FROM dpop_proof_jtis AS proofs
USING expired
WHERE proofs.digest = expired.digest AND proofs.expires_at <= statement_timestamp()
"""
PURGE_EVERY = 256
PURGE_BATCH = 2000


# ---------------------------------------------------------------------------
# Pure mapping helpers (fully unit-testable without a database)
# ---------------------------------------------------------------------------


def user_to_values(user: UserRecord) -> Tuple[Any, ...]:
    """Convert a :class:`UserRecord` into INSERT values (no behavioural data)."""
    if not isinstance(user, UserRecord):
        raise TypeError("user must be a UserRecord")
    return (
        user.id,
        user.username,
        user.password_hash,
        user.created_at,
        user.updated_at,
    )


def _to_iso(value: Any) -> str:
    """Render a driver timestamp (or ISO string) as ISO-8601 text."""
    if value is None:
        raise DatabaseOperationError("user timestamps are missing")
    return iso_timestamp(value)


def row_to_user(row: Tuple[Any, ...]) -> UserRecord:
    """Convert a SELECT row (in :data:`USER_COLUMNS` order) back to a user."""
    user_id, username, password_hash, created_at, updated_at = row
    return UserRecord(
        id=str(user_id),
        username=str(username),
        password_hash=str(password_hash),
        created_at=_to_iso(created_at),
        updated_at=_to_iso(updated_at),
    )


# ---------------------------------------------------------------------------
# Repository
# ---------------------------------------------------------------------------


class PostgresUserRepository(UserRepository):
    """PostgreSQL-backed :class:`UserRepository` (lazy pool, race-safe create)."""

    def __init__(
        self,
        database_url: str = "",
        *,
        max_pool_size: int = 8,
        min_pool_size: int = 0,
        connect_timeout: float = 5.0,
        pool_timeout: float = 5.0,
    ) -> None:
        self._conninfo = database_url
        self._max_pool_size = max(1, int(max_pool_size))
        self._min_pool_size = max(0, min(self._max_pool_size, int(min_pool_size)))
        self._connect_timeout = float(connect_timeout)
        self._pool_timeout = float(pool_timeout)
        self._pool: Any = None
        self._lock = threading.RLock()
        self._proof_claims = 0

    @classmethod
    def from_settings(cls, settings: Any) -> "PostgresUserRepository":
        return cls(
            getattr(settings, "database_url", "") or "",
            max_pool_size=int(getattr(settings, "user_db_pool_max_size", 8)),
            min_pool_size=min(int(getattr(settings, "db_pool_min_size", 0)), int(getattr(settings, "user_db_pool_max_size", 8))),
            pool_timeout=float(getattr(settings, "db_pool_timeout_seconds", 5.0)),
        )

    # -- pool lifecycle ------------------------------------------------------

    def _ensure_pool(self) -> Any:
        if not self._conninfo:
            raise DatabaseUnavailableError()
        if self._pool is not None:
            return self._pool
        with self._lock:
            if self._pool is not None:
                return self._pool
            from psycopg_pool import ConnectionPool  # lazy

            self._pool = ConnectionPool(
                self._conninfo,
                min_size=self._min_pool_size,
                max_size=self._max_pool_size,
                open=False,
                timeout=self._pool_timeout,
                kwargs={
                    "connect_timeout": self._connect_timeout,
                    "autocommit": True,
                    "options": "-c statement_timeout=3000 -c lock_timeout=2000 -c idle_in_transaction_session_timeout=5000",
                },
            )
            self._pool.open()
        return self._pool

    def ping(self) -> bool:
        """Lightweight pool-reusing database connectivity probe (never leaks exceptions)."""
        if not self._conninfo:
            return False
        try:
            pool = self._ensure_pool()
            with pool.connection(timeout=min(self._pool_timeout, 3.0)) as conn:
                conn.execute("SELECT 1")
            return True
        except Exception:  # noqa: BLE001 - any failure means "not reachable"
            return False

    def pool_stats(self) -> dict[str, Any]:
        """Return safe aggregate connection-pool statistics."""
        pool = self._pool
        if pool is None:
            return {"initialized": False, "max_size": self._max_pool_size}
        try:
            stats = pool.get_stats()
            return {
                "initialized": True,
                "max_size": self._max_pool_size,
                "pool_size": stats.get("pool_size", 0),
                "pool_available": stats.get("pool_available", 0),
                "requests_waiting": stats.get("requests_waiting", 0),
            }
        except Exception:  # noqa: BLE001
            return {"initialized": True, "max_size": self._max_pool_size}

    def close(self) -> None:
        """Close the pool (if created). Safe to call multiple times."""
        with self._lock:
            if self._pool is not None:
                try:
                    self._pool.close()
                except Exception:  # noqa: BLE001 - nothing to leak to callers
                    pass
                self._pool = None

    @property
    def pool(self) -> Any:
        """The underlying connection pool (created lazily); tests inspect it."""
        return self._pool

    # -- shared execution ----------------------------------------------------

    def _run(
        self,
        operation: Callable[[Any], Any],
        *,
        unique_username: Optional[str] = None,
    ) -> Any:
        pool = self._ensure_pool()
        try:
            with pool.connection() as conn:
                return operation(conn)
        except Exception as exc:  # noqa: BLE001 - translated to domain errors
            if is_unique_violation(exc):
                if unique_username is not None:
                    raise UsernameExistsError(unique_username) from None
                raise DatabaseOperationError() from None
            raise_for_database_error(exc)  # noqa: B904 - already inside except
        raise AssertionError("raise_for_database_error must always raise")  # pragma: no cover

    # -- repository contract -------------------------------------------------

    def create(self, user: UserRecord) -> UserRecord:
        """Insert ``user``; the DB unique constraint guards duplicates.

        The repository does NOT pre-check the username — the INSERT raises a
        unique-violation on a duplicate, which is translated into the
        structured 409 :class:`UsernameExistsError`.
        """
        values = user_to_values(user)
        self._run(
            lambda conn: _insert_values(conn, values),
            unique_username=user.username,
        )
        return user

    def get_by_username(self, username: str) -> Optional[UserRecord]:
        row = self._run(
            lambda conn: conn.execute(SELECT_USER_BY_USERNAME_SQL, (username,)).fetchone()
        )
        return row_to_user(row) if row is not None else None

    def get_by_id(self, user_id: str) -> Optional[UserRecord]:
        row = self._run(
            lambda conn: conn.execute(SELECT_USER_BY_ID_SQL, (user_id,)).fetchone()
        )
        return row_to_user(row) if row is not None else None

    def get_session_user(self, user_id: str, session_id: str) -> Optional[UserRecord]:
        row = self._run(lambda conn: conn.execute(
            """
            SELECT id, username, password_hash, created_at, updated_at
            FROM users WHERE id = %s AND NOT EXISTS (
                SELECT 1 FROM revoked_auth_sessions AS revoked
                WHERE revoked.user_id = users.id AND revoked.session_id = %s
                  AND revoked.expires_at > now()
            )
            """, (user_id, session_id),
        ).fetchone())
        return row_to_user(row) if row else None

    def revoke_session(self, user_id: str, session_id: str, expires_at: int) -> None:
        from backend.app.repositories.session_guard import lock_session

        def revoke(connection):
            with connection.transaction():
                lock_session(connection, user_id, session_id)
                connection.execute(
                    """
                    INSERT INTO revoked_auth_sessions (user_id, session_id, expires_at)
                    VALUES (%s, %s, to_timestamp(%s))
                    ON CONFLICT DO NOTHING
                    """, (user_id, session_id, expires_at),
                )
                connection.execute(
                    "DELETE FROM browser_adaptation_candidates WHERE user_id = %s AND session_id = %s",
                    (user_id, session_id),
                )

        self._run(revoke)

    def claim_dpop_proof(self, digest: bytes, expires_at: int) -> bool:
        with self._lock:
            self._proof_claims += 1
            purge = self._proof_claims % PURGE_EVERY == 0

        def _claim_and_maybe_purge(conn):
            row = conn.execute(CLAIM_DPOP_PROOF_SQL, (digest, expires_at)).fetchone()
            if purge:
                try:
                    conn.execute(PURGE_DPOP_PROOFS_SQL, (PURGE_BATCH,))
                except Exception:  # noqa: BLE001 - cleanup must not fail a valid auth claim
                    pass
            return row

        row = self._run(_claim_and_maybe_purge)
        return row is not None

    def get_session_user_and_claim_dpop(
        self, user_id: str, session_id: str, digest: bytes, expires_at: int
    ) -> tuple[Optional[UserRecord], bool]:
        """Resolve an active session user and claim the DPoP proof in one pool checkout.

        Returns ``(user, claimed)``. If the user does not exist or the session is
        revoked, returns ``(None, False)`` without burning the proof.
        """
        with self._lock:
            self._proof_claims += 1
            purge = self._proof_claims % PURGE_EVERY == 0

        def _op(conn):
            user_row = conn.execute(
                """
                SELECT id, username, password_hash, created_at, updated_at
                FROM users WHERE id = %s AND NOT EXISTS (
                    SELECT 1 FROM revoked_auth_sessions AS revoked
                    WHERE revoked.user_id = users.id AND revoked.session_id = %s
                      AND revoked.expires_at > now()
                )
                """, (user_id, session_id),
            ).fetchone()
            if not user_row:
                return None, False
            claimed_row = conn.execute(CLAIM_DPOP_PROOF_SQL, (digest, expires_at)).fetchone()
            if purge:
                try:
                    conn.execute(PURGE_DPOP_PROOFS_SQL, (PURGE_BATCH,))
                except Exception:  # noqa: BLE001 - cleanup must not fail a valid auth claim
                    pass
            return user_row, claimed_row is not None

        user_row, claimed = self._run(_op)
        return (row_to_user(user_row), claimed) if user_row else (None, False)

    def contains_username(self, username: str) -> bool:
        row = self._run(
            lambda conn: conn.execute(SELECT_USER_EXISTS_SQL, (username,)).fetchone()
        )
        return row is not None


    def login_retry_after(self, username: str) -> int:
        row = self._run(lambda conn: conn.execute(
            """SELECT ceil(extract(epoch FROM locked_until - clock_timestamp()))::int FROM auth_login_failures
               WHERE key = %s AND locked_until > clock_timestamp()""", (login_key(username),)).fetchone())
        return max(1, row[0]) if row else 0

    def record_login_failure(self, username: str, max_failures: int, lockout_seconds: int) -> None:
        self._run(lambda conn: conn.execute(
            """
            INSERT INTO auth_login_failures (key, failures, first_at, locked_until)
            VALUES (%(key)s, 1, clock_timestamp(),
                    CASE WHEN %(max)s <= 1 THEN clock_timestamp() + make_interval(secs => %(lock)s) END)
            ON CONFLICT (key) DO UPDATE SET
              failures = CASE WHEN auth_login_failures.first_at < clock_timestamp() - make_interval(secs => %(lock)s)
                              THEN 1 ELSE auth_login_failures.failures + 1 END,
              first_at = CASE WHEN auth_login_failures.first_at < clock_timestamp() - make_interval(secs => %(lock)s)
                              THEN clock_timestamp() ELSE auth_login_failures.first_at END,
              locked_until = CASE WHEN (CASE WHEN auth_login_failures.first_at < clock_timestamp() - make_interval(secs => %(lock)s)
                                             THEN 1 ELSE auth_login_failures.failures + 1 END) >= %(max)s
                                  THEN clock_timestamp() + make_interval(secs => %(lock)s) END
            """, {"key": login_key(username), "max": max_failures, "lock": lockout_seconds}))

    def clear_login_failures(self, username: str) -> None:
        self._run(lambda conn: conn.execute("DELETE FROM auth_login_failures WHERE key = %s", (login_key(username),)))


def _insert_values(conn: Any, values: Tuple[Any, ...]) -> None:
    with conn.transaction():
        conn.execute(INSERT_USER_SQL, values)


__all__ = [
    "CLAIM_DPOP_PROOF_SQL",
    "INSERT_USER_SQL",
    "PURGE_DPOP_PROOFS_SQL",
    "PostgresUserRepository",
    "SELECT_USER_BY_ID_SQL",
    "SELECT_USER_BY_USERNAME_SQL",
    "SELECT_USER_EXISTS_SQL",
    "USER_COLUMNS",
    "row_to_user",
    "user_to_values",
]
