"""Authenticator apps, and the password changes they confirm."""
from psycopg.errors import LockNotAvailable, QueryCanceled

from backend.app.errors import AppError
from backend.app.repositories.cadence import APP_COUNTS
from backend.app.repositories.user_repository import login_key

PENDING_SECONDS = 600
# Long enough for the real owner to open Cadence somewhere and see the warning.
REMOVAL_WAIT_SECONDS = 3 * 24 * 3600
CODE_USED = ("authenticator_code_used", "That code was already used. Wait for the next one in your app.", 403)
CODE_WRONG = ("invalid_authenticator_code", "That code is not right.", 403)


class AuthenticatorRepository:
    def __init__(self, store):
        self.store = store

    def get(self, user_id):
        """(sealed secret, last used step, unused backup digests), or None before setup is finished."""
        with self.store.pool.connection() as connection:
            return connection.execute(
                f"SELECT secret, last_step, backups FROM user_authenticators WHERE user_id = %s AND {APP_COUNTS}",
                (user_id,)).fetchone()

    @staticmethod
    def _spend(connection, user_id, factor):
        """Use up a checked code. Two requests with the same code can't both get past this row.

        Whoever has a working code has the app, so a removal that was waiting is called off.
        """
        kind, value, sealed = factor
        if kind == "step":
            row = connection.execute(
                f"""UPDATE user_authenticators SET last_step = %s, removal_at = NULL
                    WHERE user_id = %s AND secret = %s AND last_step < %s AND {APP_COUNTS} RETURNING 1""",
                (value, user_id, sealed, value)).fetchone()
        else:
            row = connection.execute(
                f"""UPDATE user_authenticators SET backups = array_remove(backups, %s), removal_at = NULL
                    WHERE user_id = %s AND secret = %s AND %s = ANY(backups) AND {APP_COUNTS} RETURNING 1""",
                (value, user_id, sealed, value)).fetchone()
        if row is None:
            raise AppError(*CODE_USED)

    @staticmethod
    def _has_app(connection, user):
        return connection.execute(f"SELECT 1 FROM user_authenticators WHERE user_id = %s AND {APP_COUNTS}",
                                  (user.id,)).fetchone() is not None

    def _confirmed(self, connection, user, key, factor):
        """Everything checked before the passkey prompt, checked again under the account lock."""
        self.store._require_unrestricted(connection, user)
        self.store._update_sign_count(connection, user, *key)
        if factor is not None:
            self._spend(connection, user.id, factor)
        elif self._has_app(connection, user):
            raise AppError("authenticator_required", "Enter a code from your authenticator app.", 403)

    def start(self, user, key, factor, sealed):
        with self.store._active(user, exclusive=True) as connection:
            self._confirmed(connection, user, key, factor)
            connection.execute(
                """INSERT INTO user_authenticators (user_id, pending_secret, pending_session, pending_until)
                   VALUES (%s, %s, %s, clock_timestamp() + make_interval(secs => %s))
                   ON CONFLICT (user_id) DO UPDATE SET pending_secret = excluded.pending_secret,
                     pending_session = excluded.pending_session, pending_until = excluded.pending_until""",
                (user.id, sealed, user.session_id, PENDING_SECONDS))

    def finish(self, user, match, backups):
        """Switch to the waiting app once ``match`` finds the step its first code belongs to."""
        with self.store._active(user, exclusive=True) as connection:
            self.store._require_unrestricted(connection, user)
            row = connection.execute(
                """SELECT pending_secret FROM user_authenticators
                   WHERE user_id = %s AND pending_session = %s AND pending_until > clock_timestamp()""",
                (user.id, user.session_id)).fetchone()
            if row is None:
                raise AppError("authenticator_setup_expired", "Setup took too long. Start again.", 409)
            step = match(row[0])
            if step is None:
                raise AppError(*CODE_WRONG)
            connection.execute(
                """UPDATE user_authenticators SET secret = pending_secret, last_step = %s, backups = %s,
                     pending_secret = NULL, pending_session = NULL, pending_until = NULL, removal_at = NULL
                   WHERE user_id = %s""",
                (step, backups, user.id))
            # Confirmations started with the previous app are void.
            connection.execute("DELETE FROM browser_tokens WHERE user_id = %s", (user.id,))

    def request_removal(self, user, key):
        """Start the wait. Asking again doesn't restart it, and never brings it forward."""
        with self.store._active(user, exclusive=True) as connection:
            self.store._require_unrestricted(connection, user)
            self.store._update_sign_count(connection, user, *key)
            row = connection.execute(
                f"""UPDATE user_authenticators
                    SET removal_at = COALESCE(removal_at, clock_timestamp() + make_interval(secs => %s))
                    WHERE user_id = %s AND {APP_COUNTS} RETURNING removal_at""",
                (REMOVAL_WAIT_SECONDS, user.id)).fetchone()
            if row is None:
                raise AppError("authenticator_missing", "Set up an authenticator app first.", 409)
            return row[0]

    def cancel_removal(self, user):
        with self.store._active(user, exclusive=True) as connection:
            self.store._require_unrestricted(connection, user)
            if connection.execute(f"UPDATE user_authenticators SET removal_at = NULL WHERE user_id = %s AND {APP_COUNTS} RETURNING 1",
                                  (user.id,)).fetchone() is None:
                raise AppError("authenticator_removed", "The app already came off. Add a new one.", 409)

    @staticmethod
    def _set_password(connection, user, new_hash):
        connection.execute(
            """UPDATE users SET password_hash = %s, session_epoch = session_epoch + 1, updated_at = now()
               WHERE id = %s""", (new_hash, user.id))
        connection.execute("DELETE FROM browser_tokens WHERE user_id = %s", (user.id,))
        connection.execute(
            """UPDATE user_authenticators SET pending_secret = NULL, pending_session = NULL, pending_until = NULL
               WHERE user_id = %s""", (user.id,))
        connection.execute("DELETE FROM auth_login_failures WHERE key = %s", (login_key(user.username),))

    def change_password(self, user, key, factor, old_hash, new_hash):
        """Set the password and end every session, or change nothing."""
        try:
            with self.store._active(user, exclusive=True) as connection:
                self._confirmed(connection, user, key, factor)
                if connection.execute("SELECT password_hash FROM users WHERE id = %s", (user.id,)).fetchone() != (old_hash,):
                    raise AppError("password_changed", "Your password was just changed somewhere else.", 409)
                self._set_password(connection, user, new_hash)
        except (LockNotAvailable, QueryCanceled):
            raise AppError("password_busy", "Your account is busy, so your password is unchanged. Try again in a moment.",
                           503, headers={"Retry-After": "2"}) from None

    def reset_password(self, user, factor, new_hash):
        """The forgotten-password route: no session, so the passkey was checked by the caller."""
        with self.store.pool.connection() as connection:
            if connection.execute("SELECT 1 FROM users WHERE id = %s FOR UPDATE", (user.id,)).fetchone() is None:
                raise AppError("invalid_passkey", "The passkey could not be verified.", 403)
            if factor is not None:
                self._spend(connection, user.id, factor)
            elif self._has_app(connection, user):
                raise AppError("authenticator_required", "Enter a code from your authenticator app.", 403)
            self._set_password(connection, user, new_hash)
