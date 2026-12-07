"""Transaction-scoped coordination between logout and sensitive pilot commits."""
from backend.app.auth.errors import InvalidTokenError


def lock_session(connection, user_id, session_id):
    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 253783))",
        (f"{user_id}:{session_id}",),
    )


def assert_active(connection, user):
    lock_session(connection, user.id, user.session_id)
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
