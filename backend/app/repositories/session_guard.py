"""Transaction-scoped coordination between logout and sensitive pilot commits."""
from backend.app.auth.errors import InvalidTokenError


def lock_session(connection, user_id, session_id):
    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 253783))",
        (f"{user_id}:{session_id}",),
    )


def assert_active(connection, user, *, exclusive=False):
    """Hold this session, and hold its account in place, until the transaction ends.

    Ordinary work shares the account row. ``exclusive`` waits for that work to finish and
    keeps new work out, so an account can't be deleted under a request that is still writing.
    Every caller takes the session lock first and the account row second, so they can't deadlock.
    """
    lock_session(connection, user.id, user.session_id)
    held = connection.execute(
        "SELECT 1 FROM users WHERE id = %s FOR " + ("UPDATE" if exclusive else "KEY SHARE"), (user.id,)).fetchone()
    if held is None:
        raise InvalidTokenError()
    expiry = getattr(user, "expires_at", 0)
    alive, = connection.execute(
        """
        SELECT (%s = 0 OR to_timestamp(%s) > clock_timestamp()) AND NOT EXISTS (
          SELECT 1 FROM revoked_auth_sessions
          WHERE user_id = %s AND session_id = %s AND expires_at > clock_timestamp()
        )
        """, (expiry, expiry, user.id, user.session_id),
    ).fetchone()
    if not alive:
        raise InvalidTokenError()
