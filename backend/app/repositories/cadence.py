"""Transactional state for Cadence: passkeys, profiles, live windows and session restrictions.

Every state-changing method runs in one transaction that first takes the
per-login advisory lock and checks the session is not revoked
(``session_guard.assert_active``). Restriction rules follow
``docs/THREAT_MODEL.md``:

* behavior: accumulated low-confidence input;
* idle: no behavioral evidence and no passkey check for the idle limit
  (a window that looked like someone else is not evidence of the owner);
* liveness: a high-confidence replay matches earlier windows;
* sign_in: a Google sign-in to an account with a passkey, until that passkey is verified;
* manual: the person locked the session themselves.

Restrictions apply to the submitting login. A verified passkey clears a
restriction. Saving the note requires a single-use WebAuthn grant bound to
the exact note text.
Profile adaptation is staged and only committed by a passkey verification
(see ``ml.cadence.scoring.commit``).
"""
from contextlib import contextmanager
from datetime import timedelta
from hashlib import sha256
from hmac import compare_digest
from secrets import token_urlsafe

from psycopg.errors import ForeignKeyViolation, LockNotAvailable, QueryCanceled, UniqueViolation
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from backend.app.auth.errors import InvalidTokenError
from backend.app.errors import AppError
from backend.app.repositories.errors import iso_timestamp
from backend.app.repositories.session_guard import assert_active
from backend.app.repositories.user_repository import login_key
from ml.cadence.policy import WINDOW_SECONDS

CAPTURE_TICKET_SECONDS = 90
MIN_WINDOW_SECONDS = 2
GRANT_SECONDS = 60
SKETCH_HISTORY = 120
SKETCH_RETENTION = 240
MAX_CANDIDATES = 12


def iso(value):
    return iso_timestamp(value) if value is not None else None


# An app counts once its first code was checked, and until a requested removal takes effect.
APP_COUNTS = "secret IS NOT NULL AND (removal_at IS NULL OR removal_at > clock_timestamp())"


def digest(value):
    return sha256(value.encode() if isinstance(value, str) else value).digest()


class CadenceRepository:
    def __init__(self, database_url, settings):
        self.settings = settings
        min_size = int(getattr(settings, "db_pool_min_size", 1))
        max_size = int(getattr(settings, "db_pool_max_size", 12))
        timeout = float(getattr(settings, "db_pool_timeout_seconds", 5))
        self.pool = ConnectionPool(
            database_url,
            min_size=min(min_size, max_size),
            max_size=max_size,
            timeout=timeout,
            open=True,
            kwargs={"options": "-c statement_timeout=3000 -c lock_timeout=2000 -c idle_in_transaction_session_timeout=5000"},
        )

    def pool_stats(self):
        try:
            stats = self.pool.get_stats()
            return {
                "initialized": True,
                "max_size": self.pool.max_size,
                "pool_size": stats.get("pool_size", 0),
                "pool_available": stats.get("pool_available", 0),
                "requests_waiting": stats.get("requests_waiting", 0),
            }
        except Exception:
            return {"initialized": True, "max_size": self.pool.max_size}

    def close(self):
        self.pool.close()

    @contextmanager
    def _active(self, user, *, exclusive=False):
        with self.pool.connection() as connection:
            assert_active(connection, user, exclusive=exclusive)
            yield connection


    def rate(self, user, scope, count, seconds, *, per_session=False):
        if per_session:
            scope = f"{scope}:{user.session_id}"
        try:
            with self.pool.connection() as connection:
                row = connection.execute(
                    """
                    INSERT INTO browser_limits (user_id, scope, until_at, uses)
                    VALUES (%s, %s, now() + make_interval(secs => %s), 1)
                    ON CONFLICT (user_id, scope) DO UPDATE SET
                      uses = CASE WHEN browser_limits.until_at <= now() THEN 1 ELSE browser_limits.uses + 1 END,
                      until_at = CASE WHEN browser_limits.until_at <= now() THEN excluded.until_at
                                      ELSE browser_limits.until_at END
                    WHERE browser_limits.until_at <= now() OR browser_limits.uses < %s
                    RETURNING uses
                    """, (user.id, scope, seconds, count)).fetchone()
        except ForeignKeyViolation:
            # The account was deleted after this request signed in.
            raise InvalidTokenError() from None
        if row is None:
            raise AppError("rate_limited", "Too many requests. Wait a moment and try again.", 429)

    @staticmethod
    def _issue(connection, user, purpose, seconds, challenge=None, operation=None):
        """A single-use token for one purpose, bound to this login session and its DPoP key."""
        token = token_urlsafe(32)
        connection.execute(
            """
            INSERT INTO browser_tokens (digest, user_id, session_id, purpose, expires_at, challenge, jkt, operation)
            VALUES (%s, %s, %s, %s, clock_timestamp() + make_interval(secs => %s), %s, %s, %s)
            ON CONFLICT (user_id, session_id, purpose) DO UPDATE SET
              digest = excluded.digest, challenge = excluded.challenge, expires_at = excluded.expires_at,
              jkt = excluded.jkt, operation = excluded.operation
            """, (digest(token), user.id, user.session_id, purpose, seconds, challenge, user.jkt or None, operation))
        return token

    @staticmethod
    def _consume(connection, user, purpose, token, *, with_operation=False):
        row = connection.execute(
            """
            DELETE FROM browser_tokens
            WHERE digest = %s AND user_id = %s AND session_id = %s AND purpose = %s
              AND expires_at > clock_timestamp() AND jkt IS NOT DISTINCT FROM %s
            RETURNING challenge, expires_at, operation
            """, (digest(token), user.id, user.session_id, purpose, user.jkt or None)).fetchone()
        if row is None:
            raise AppError("fresh_proof_required", "That request expired. Please try again.", 403)
        return row if with_operation else row[:2]

    @staticmethod
    def _require_current_key(connection, user, expected):
        if expected is None:
            return
        key = connection.execute("SELECT credential_id FROM browser_passkeys WHERE user_id = %s FOR SHARE",
                                 (user.id,)).fetchone()
        if key != (expected,):
            raise AppError("passkey_changed", "Your passkey changed. Verify it again.", 409)

    def issue(self, user, purpose, seconds, challenge=None, expected_key=None, operation=None):
        with self._active(user) as connection:
            if purpose.startswith("webauthn:") and purpose != "webauthn:session":
                self._require_unrestricted(connection, user)
            self._require_current_key(connection, user, expected_key)
            return self._issue(connection, user, purpose, seconds, challenge, operation)

    def consume(self, user, purpose, token, *, with_operation=False):
        with self._active(user) as connection:
            row = self._consume(connection, user, purpose, token, with_operation=with_operation)
            return (row[0], row[2]) if with_operation else row[0]

    def _consume_grant(self, connection, user, purpose, token, operation=None):
        self._require_unrestricted(connection, user)
        key, _, bound = self._consume(connection, user, "grant:" + purpose, token, with_operation=True)
        if (bound is None) != (operation is None) or (
                bound is not None and not compare_digest(bound, operation)):
            raise AppError("grant_mismatch", "That confirmation was for a different change. Please try again.", 403)
        self._require_current_key(connection, user, key)
        return key

    def consume_grant(self, user, purpose, token, operation=None):
        """Burn a passkey-backed grant and return the passkey it was issued for."""
        with self._active(user) as connection:
            return self._consume_grant(connection, user, purpose, token, operation)


    def passkey(self, user):
        with self.pool.connection() as connection:
            return connection.execute(
                "SELECT credential_id, public_key, sign_count FROM browser_passkeys WHERE user_id = %s",
                (user.id,)).fetchone()

    def recovery_codes_left(self, user):
        with self.pool.connection() as connection:
            return connection.execute("SELECT count(*) FROM browser_recovery_codes WHERE user_id = %s",
                                      (user.id,)).fetchone()[0]

    def add_passkey(self, user, verified, codes):
        try:
            with self._active(user) as connection:
                row = connection.execute(
                    """INSERT INTO browser_passkeys (user_id, credential_id, public_key, sign_count)
                       VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING user_id""",
                    (user.id, verified.credential_id, verified.credential_public_key, verified.sign_count),
                ).fetchone()
                if row is None:
                    raise AppError("passkey_exists", "A passkey is already registered.", 409)
                self._replace_codes(connection, user, codes)
        except UniqueViolation:
            raise AppError("passkey_exists", "This passkey is already registered.", 409) from None

    @staticmethod
    def _replace_codes(connection, user, codes):
        connection.execute("DELETE FROM browser_recovery_codes WHERE user_id = %s", (user.id,))
        for code in codes:
            connection.execute("INSERT INTO browser_recovery_codes (user_id, digest) VALUES (%s, %s)",
                               (user.id, digest(code)))

    def recover(self, user, code):
        """Use a one-time recovery code to remove a lost passkey. Restrictions stay until a new passkey check."""
        with self._active(user) as connection:
            used = connection.execute(
                "DELETE FROM browser_recovery_codes WHERE user_id = %s AND digest = %s RETURNING 1",
                (user.id, digest(code))).fetchone()
            if used is None:
                raise AppError("invalid_recovery_code", "That recovery code is not valid.", 403)
            connection.execute("DELETE FROM browser_recovery_codes WHERE user_id = %s", (user.id,))
            connection.execute("DELETE FROM browser_passkeys WHERE user_id = %s", (user.id,))
            connection.execute("DELETE FROM browser_tokens WHERE user_id = %s", (user.id,))
            self._event(connection, user, "recovered")

    @staticmethod
    def _update_sign_count(connection, user, key_id, old_count, new_count):
        row = connection.execute(
            """UPDATE browser_passkeys SET sign_count = %s
               WHERE user_id = %s AND credential_id = %s AND sign_count = %s RETURNING user_id""",
            (new_count, user.id, key_id, old_count)).fetchone()
        if row is None:
            raise AppError("passkey_changed", "Start a new passkey request.", 409)

    def record_passkey_use(self, user, key_id, old_count, new_count):
        """Store the new sign count for a passkey check made outside any session (a password reset)."""
        with self.pool.connection() as connection:
            self._update_sign_count(connection, user, key_id, old_count, new_count)

    def authorize_passkey_action(self, user, key_id, old_count, new_count, purpose, operation=None, adapt=None):
        """Issue a short-lived, single-use grant for one purpose (and optionally one exact payload).

        Note confirmations leave the capture clock and pending risk votes intact.
        Other passkey actions also verify the session and can apply staged adaptation.
        """
        with self._active(user) as connection:
            self._require_unrestricted(connection, user)
            self._update_sign_count(connection, user, key_id, old_count, new_count)
            if purpose != "note_write":
                self._verified(connection, user, adapt)
            return self._issue(connection, user, f"grant:{purpose}", GRANT_SECONDS, key_id, operation)

    def _verified(self, connection, user, adapt=None):
        """Record a passkey verification in an unrestricted session and commit staged adaptation."""
        now, = connection.execute("SELECT clock_timestamp()").fetchone()
        session = self._session(connection, user)
        self._commit_candidates(connection, user, session["verified"], adapt)
        self._save_session(connection, user, verified_at=now)
        return now

    def _commit_candidates(self, connection, user, since, adapt):
        """Apply this session's candidates staged since its previous passkey verification, then drop them."""
        if since is not None and adapt is not None:
            profile = connection.execute(
                """SELECT revision, ciphertext FROM browser_profiles p
                   WHERE p.user_id = %s AND p.bundle_id = %s AND EXISTS (
                       SELECT 1 FROM browser_adaptation_candidates c
                       WHERE c.user_id = p.user_id AND c.session_id = %s
                         AND c.bundle_id = p.bundle_id AND c.revision = p.revision)
                   FOR UPDATE""", (user.id, self.model_id, user.session_id)).fetchone()
            if profile is not None:
                rows = connection.execute(
                    """SELECT ciphertext FROM browser_adaptation_candidates
                       WHERE user_id = %s AND session_id = %s AND bundle_id = %s
                         AND revision = %s AND received_at > %s ORDER BY id""",
                    (user.id, user.session_id, self.model_id, profile[0], since)).fetchall()
                sealed = adapt(profile[1], [row[0] for row in rows])
                if sealed is not None:
                    connection.execute(
                        "UPDATE browser_profiles SET ciphertext = %s WHERE user_id = %s AND bundle_id = %s "
                        "AND revision = %s", (sealed, user.id, self.model_id, profile[0]))
        connection.execute("DELETE FROM browser_adaptation_candidates WHERE user_id = %s AND session_id = %s",
                           (user.id, user.session_id))

    def rotate_passkey(self, user, previous_key, verified, codes):
        if previous_key == verified.credential_id:
            raise AppError("passkey_unchanged", "Register a different passkey.", 409)
        try:
            with self._active(user) as connection:
                self._require_unrestricted(connection, user)
                row = connection.execute(
                    """UPDATE browser_passkeys SET credential_id = %s, public_key = %s, sign_count = %s,
                         created_at = now() WHERE user_id = %s AND credential_id = %s RETURNING user_id""",
                    (verified.credential_id, verified.credential_public_key, verified.sign_count,
                     user.id, previous_key)).fetchone()
                if row is None:
                    raise AppError("passkey_changed", "Start a new passkey request.", 409)
                self._replace_codes(connection, user, codes)
                connection.execute("DELETE FROM browser_tokens WHERE user_id = %s", (user.id,))
        except UniqueViolation:
            raise AppError("passkey_exists", "This passkey is already registered.", 409) from None


    def _session(self, connection, user):
        row = connection.execute(
            """SELECT pending_since, restriction_reason, verified_at, last_window_at, last_capture_end,
                      last_revision, state, last_evidence_at
               FROM browser_live_sessions WHERE user_id = %s AND session_id = %s""",
            (user.id, user.session_id)).fetchone()
        keys = ("pending", "reason", "verified", "last_window", "last_capture_end", "last_revision", "state",
                "last_evidence")
        return dict(zip(keys, row)) if row else dict.fromkeys(keys) | {"state": "insufficient"}

    def _save_session(self, connection, user, **values):
        columns = ", ".join(values)
        placeholders = ", ".join(["%s"] * len(values))
        updates = ", ".join(f"{name} = excluded.{name}" for name in values)
        connection.execute(
            f"""INSERT INTO browser_live_sessions (user_id, session_id, expires_at, {columns})
                VALUES (%s, %s, to_timestamp(%s), {placeholders})
                ON CONFLICT (user_id, session_id) DO UPDATE SET {updates}""",
            (user.id, user.session_id, user.expires_at, *values.values()))

    def _event(self, connection, user, outcome, recorded_at=None, reason=None):
        connection.execute(
            """INSERT INTO browser_step_up_events (user_id, session_id, outcome, recorded_at, reason)
               VALUES (%s, %s, %s, COALESCE(%s, clock_timestamp()), %s)""",
            (user.id, user.session_id, outcome, recorded_at, reason))

    def _has_profile(self, connection, user):
        return connection.execute("SELECT 1 FROM browser_profiles WHERE user_id = %s AND bundle_id = %s",
                                  (user.id, self.model_id)).fetchone() is not None

    def _restrict(self, connection, user, reason, at=None):
        at = at or connection.execute("SELECT clock_timestamp()").fetchone()[0]
        self._save_session(connection, user, pending_since=at, restriction_reason=reason, state="suspicious")
        connection.execute("DELETE FROM browser_adaptation_candidates WHERE user_id = %s AND session_id = %s",
                           (user.id, user.session_id))
        connection.execute(
            """DELETE FROM browser_tokens WHERE user_id = %s AND session_id = %s
               AND purpose IN ('grant:note_write', 'webauthn:note_write')""", (user.id, user.session_id))
        self._event(connection, user, "required", at, reason)
        connection.execute(
            """UPDATE browser_takeover_runs SET ended_at = %s,
                   assignment = assignment || jsonb_build_object('restriction', %s::text)
               WHERE user_id = %s AND session_id = %s AND ended_at IS NULL""",
            (at, reason, user.id, user.session_id))
        return at

    def _restriction(self, connection, user, session=None):
        """Return the active restriction reason for this session, creating one when a rule applies."""
        session = session or self._session(connection, user)
        if session["pending"] is not None:
            return session["reason"] or "behavior"
        if not self._has_profile(connection, user):
            return None
        idle, = connection.execute(
            """SELECT GREATEST(%s::timestamptz, %s::timestamptz, to_timestamp(%s))
                      < clock_timestamp() - make_interval(secs => %s)""",
            (session["last_evidence"], session["verified"], user.issued_at,
             self.settings.idle_timeout_seconds)).fetchone()
        if idle:
            self._restrict(connection, user, "idle")
            return "idle"
        return None

    def hold_sign_in(self, user):
        """Start a session locked until its passkey is verified. Accounts still being set up are let in."""
        with self._active(user) as connection:
            if connection.execute("SELECT 1 FROM browser_passkeys WHERE user_id = %s", (user.id,)).fetchone():
                self._restrict(connection, user, "sign_in")

    def lock(self, user):
        """Lock this session now. Only its passkey opens it again, so an account without one can't lock."""
        with self._active(user) as connection:
            if connection.execute("SELECT 1 FROM browser_passkeys WHERE user_id = %s", (user.id,)).fetchone() is None:
                raise AppError("passkey_required", "Create a passkey first.", 403)
            if not self._restriction(connection, user):
                self._restrict(connection, user, "manual")

    def _require_unrestricted(self, connection, user):
        if self._restriction(connection, user):
            raise AppError("session_step_up_required", "Confirm it's you with your passkey to continue.", 403)

    def _evidence_fresh(self, connection, user, session):
        fresh, = connection.execute(
            """SELECT EXISTS (
                 SELECT 1 FROM browser_risk_windows
                 WHERE user_id = %s AND session_id = %s AND bundle_id = %s
                   AND observation IN ('genuine_like', 'uncertain')
                   AND COALESCE(liveness->>'verdict', 'pass') = 'pass'
                   AND received_at > clock_timestamp() - make_interval(secs => %s)
                   AND received_at > COALESCE(%s::timestamptz, '-infinity'))""",
            (user.id, user.session_id, self.model_id, self.settings.evidence_max_age_seconds, session["verified"])).fetchone()
        return bool(fresh)


    def status(self, user, policy):
        with self._active(user) as connection:
            profile = connection.execute(
                "SELECT revision, sample_count FROM browser_profiles WHERE user_id = %s AND bundle_id = %s",
                (user.id, self.model_id)).fetchone()
            session = self._session(connection, user)
            restriction = self._restriction(connection, user, session)
            if restriction and session["pending"] is None:
                session = {**session, "state": "suspicious"}
            now, codes, passkey, backups, removal_at = connection.execute(
                f"""SELECT clock_timestamp(),
                          (SELECT count(*) FROM browser_recovery_codes WHERE user_id = %s),
                          EXISTS (SELECT 1 FROM browser_passkeys WHERE user_id = %s),
                          (SELECT cardinality(backups) FROM user_authenticators
                           WHERE user_id = %s AND {APP_COUNTS}),
                          (SELECT removal_at FROM user_authenticators WHERE user_id = %s)""",
                (user.id,) * 4).fetchone()
            recent = (session["last_window"] is not None
                      and now - session["last_window"] < timedelta(seconds=policy.recent_seconds)
                      and profile is not None and session["last_revision"] == profile[0])
            fresh = profile is not None and not restriction and self._evidence_fresh(connection, user, session)
            idle_reference = max(value for value in (session["last_evidence"], session["verified"]) if value) \
                if (session["last_evidence"] or session["verified"]) else None
            quiet_since = max(user.issued_at, idle_reference.timestamp() if idle_reference else 0)
            locks_in = quiet_since + self.settings.idle_timeout_seconds - now.timestamp()
        return {
            "has_passkey": bool(passkey), "recovery_codes_left": codes,
            "has_authenticator": backups is not None, "backup_codes_left": backups or 0,
            # In the future: the app comes off then unless someone cancels. In the past: it already did.
            "authenticator_removal_at": iso(removal_at),
            "revision": profile[0] if profile else None, "sample_count": profile[1] if profile else 0,
            "restricted": restriction is not None, "restriction_reason": restriction,
            "risk": "suspicious" if restriction else session["state"] if recent else "insufficient",
            "evidence_fresh": fresh, "last_evidence_at": iso(idle_reference),
            "verified_at": iso(session["verified"]),
            "idle_lock_in_seconds": max(0, int(locks_in)) if profile and not restriction else None,
        }

    def activity(self, user):
        with self._active(user) as connection:
            windows = connection.execute(
                """SELECT w.observation, w.score, w.quality, w.received_at, w.liveness
                   FROM browser_risk_windows w JOIN browser_profiles p USING (user_id, bundle_id, revision)
                   WHERE w.user_id = %s AND w.session_id = %s AND w.bundle_id = %s
                   ORDER BY w.id DESC LIMIT 10""", (user.id, user.session_id, self.model_id)).fetchall()
            events = connection.execute(
                """SELECT outcome, recorded_at FROM browser_step_up_events
                   WHERE user_id = %s AND session_id = %s ORDER BY id DESC LIMIT 10""",
                (user.id, user.session_id)).fetchall()
        return {"checks": [{"observation": name, "score": score, "quality": quality, "recorded_at": iso(at),
                            "liveness": (live or {}).get("verdict")}
                           for name, score, quality, at, live in windows],
                "passkey_checks": [{"outcome": outcome, "recorded_at": iso(at)} for outcome, at in events]}

    def activity_history(self, user, days, current_session, outcome, before, limit):
        with self._active(user) as connection:
            counts = connection.execute(
                """SELECT observation, count(*) FROM browser_risk_windows
                   WHERE user_id = %s AND received_at >= COALESCE(now() - make_interval(days => %s), '-infinity')
                   GROUP BY observation""", (user.id, days)).fetchall()
            cursor_at = None
            if before is not None:
                cursor = connection.execute(
                    "SELECT received_at FROM browser_risk_windows WHERE user_id = %s AND id = %s",
                    (user.id, before)).fetchone()
                if cursor is None:
                    raise AppError("activity_cursor_unavailable", "Newer history is available. Reload the list.", 400)
                cursor_at = cursor[0]
            records = connection.execute(
                """SELECT id, session_id, observation, quality->'modalities', received_at
                   FROM browser_risk_windows WHERE user_id = %s
                    AND received_at >= COALESCE(now() - make_interval(days => %s), '-infinity')
                    AND (%s::text IS NULL OR session_id = %s)
                    AND (%s::text IS NULL OR observation = %s)
                    AND (%s::timestamptz IS NULL OR (received_at, id) < (%s, %s::bigint))
                   ORDER BY received_at DESC, id DESC LIMIT %s""",
                (user.id, days, user.session_id if current_session else None, user.session_id,
                 outcome, outcome, cursor_at, cursor_at, before, limit + 1)).fetchall()
        return {
            "summary": {"total": sum(count for _, count in counts), "outcomes": dict(counts)},
            "checks": [{
                "id": str(row_id),
                "recorded_at": iso(at),
                "observation": observation,
                "current_session": session_id == user.session_id,
                "session_ref": digest(f"cadence-activity:{user.id}:{session_id}").hex()[:8],
                "modalities": {name: modalities[name] for name in ("keyboard", "pointer")
                               if modalities and name in modalities},
            } for row_id, session_id, observation, modalities, at in records[:limit]],
            "next_cursor": str(records[limit - 1][0]) if len(records) > limit else None,
        }


    def profile(self, user):
        with self.pool.connection() as connection:
            return connection.execute(
                "SELECT revision, ciphertext FROM browser_profiles WHERE user_id = %s AND bundle_id = %s",
                (user.id, self.model_id)).fetchone()

    def save_profile(self, user, ciphertext, count, expected_revision, digests, expected_key, sketches=()):
        with self._active(user) as connection:
            self._require_unrestricted(connection, user)
            self._require_current_key(connection, user, expected_key)
            if expected_revision is None:
                row = connection.execute(
                    """INSERT INTO browser_profiles (user_id, bundle_id, revision, ciphertext, sample_count)
                       VALUES (%s, %s, nextval('browser_profile_revision'), %s, %s)
                       ON CONFLICT DO NOTHING RETURNING revision""",
                    (user.id, self.model_id, ciphertext, count)).fetchone()
            else:
                row = connection.execute(
                    """UPDATE browser_profiles SET revision = nextval('browser_profile_revision'), ciphertext = %s,
                         sample_count = %s, updated_at = now()
                       WHERE user_id = %s AND bundle_id = %s AND revision = %s RETURNING revision""",
                    (ciphertext, count, user.id, self.model_id, expected_revision)).fetchone()
            if row is None:
                raise AppError("profile_changed", "Your saved rhythm changed. Reload and try again.", 409)
            self._claim_recordings(connection, user, digests)
            connection.execute("DELETE FROM browser_replay_sketches WHERE user_id = %s AND source = 'enrollment'",
                               (user.id,))
            connection.execute("DELETE FROM browser_adaptation_candidates WHERE user_id = %s", (user.id,))
            for sealed in sketches:
                connection.execute("INSERT INTO browser_replay_sketches (user_id, source, ciphertext) "
                                   "VALUES (%s, 'enrollment', %s)", (user.id, sealed))
            self._save_session(connection, user, last_evidence_at=connection.execute(
                "SELECT clock_timestamp()").fetchone()[0])
            return row[0]

    def delete_profiles(self, user, expected_key):
        with self._active(user, exclusive=True) as connection:
            self._require_unrestricted(connection, user)
            self._require_current_key(connection, user, expected_key)
            for table in ("browser_profiles", "browser_risk_windows", "browser_recording_digests",
                          "browser_takeover_runs", "browser_workspace_notes", "browser_replay_sketches",
                          "browser_adaptation_candidates"):
                connection.execute(f"DELETE FROM {table} WHERE user_id = %s", (user.id,))
            # Reports already sent stay readable, without the check results that came with them.
            connection.execute("UPDATE session_reports SET facts = '{}' WHERE user_id = %s", (user.id,))

    def delete_account(self, user, proof):
        """Delete the account and everything stored for it, or nothing at all.

        ``proof`` is the passkey just verified, as (id, old sign count, new sign count), or None for
        an account that has no passkey. Both are checked again here, under the lock, because the
        session or the passkey may have changed while the person was answering the prompt.
        Every table that holds account data references users with ON DELETE CASCADE.
        """
        try:
            with self.pool.connection() as connection:
                connection.execute("SET LOCAL statement_timeout = '15s'")
                connection.execute("SET LOCAL lock_timeout = '5s'")
                assert_active(connection, user, exclusive=True)
                self._require_unrestricted(connection, user)
                if proof is not None:
                    self._update_sign_count(connection, user, *proof)
                elif connection.execute("SELECT 1 FROM browser_passkeys WHERE user_id = %s", (user.id,)).fetchone():
                    raise AppError("passkey_changed", "Your passkey changed. Verify it again.", 409)
                connection.execute("DELETE FROM auth_login_failures WHERE key = %s", (login_key(user.username),))
                connection.execute("DELETE FROM users WHERE id = %s", (user.id,))
        except (LockNotAvailable, QueryCanceled):
            raise AppError("account_busy", "Your account is busy, so nothing was deleted. Try again in a moment.",
                           503, headers={"Retry-After": "2"}) from None

    @staticmethod
    def _claim_recordings(connection, user, digests):
        if len(set(digests)) != len(digests):
            raise AppError("duplicate_recording", "The same recording was sent twice.", 409)
        for value in sorted(digests):
            row = connection.execute(
                """INSERT INTO browser_recording_digests (user_id, digest) VALUES (%s, %s)
                   ON CONFLICT (user_id, digest) DO UPDATE SET received_at = now()
                   WHERE browser_recording_digests.received_at <= now() - interval '24 hours'
                   RETURNING digest""", (user.id, value)).fetchone()
            if row is None:
                raise AppError("duplicate_recording", "This recording was already submitted.", 409)


    @contextmanager
    def _observe_transaction(self, user):
        """On replay, roll back the observation but durably discard its session's candidates."""
        replay = None
        with self._active(user) as connection:
            try:
                with connection.transaction():
                    yield connection
            except AppError as error:
                if error.code != "duplicate_recording":
                    raise
                connection.execute(
                    "DELETE FROM browser_adaptation_candidates WHERE user_id = %s AND session_id = %s",
                    (user.id, user.session_id))
                replay = error
        if replay is not None:
            raise replay

    def issue_capture(self, user):
        with self._active(user) as connection:
            profile = connection.execute(
                "SELECT revision FROM browser_profiles WHERE user_id = %s AND bundle_id = %s",
                (user.id, self.model_id)).fetchone()
            if profile is None:
                raise AppError("profile_required", "Set up your rhythm first.", 409)
            return self._issue(connection, user, "capture-live", CAPTURE_TICKET_SECONDS, str(profile[0]).encode())

    def consume_capture(self, user, token, span_ms, held=()):
        """Burn a capture ticket and load what scoring needs. Sketches whose id is in ``held`` are not sent again."""
        with self._active(user) as connection:
            revision, expires = self._consume(connection, user, "capture-live", token)
            started = expires - timedelta(seconds=CAPTURE_TICKET_SECONDS)
            finished, = connection.execute("SELECT clock_timestamp()").fetchone()
            elapsed = (finished - started).total_seconds()
            if not MIN_WINDOW_SECONDS <= elapsed <= WINDOW_SECONDS + 10 or span_ms / 1000 > elapsed + 2:
                raise AppError("capture_timing", "That check did not match its time window. It will try again.", 409)
            profile = connection.execute(
                "SELECT revision, ciphertext FROM browser_profiles WHERE user_id = %s AND bundle_id = %s",
                (user.id, self.model_id)).fetchone()
            if profile is None or str(profile[0]).encode() != revision:
                raise AppError("profile_changed", "Your saved rhythm changed during the check.", 409)
            ids = [row[0] for row in connection.execute(
                """(SELECT id FROM browser_replay_sketches WHERE user_id = %s AND source = 'enrollment')
                   UNION ALL
                   (SELECT id FROM browser_replay_sketches
                    WHERE user_id = %s AND source = 'live' AND received_at > clock_timestamp() - interval '24 hours'
                      AND (session_id IS NULL OR session_id = %s)
                    ORDER BY id DESC LIMIT %s)""", (user.id, user.id, user.session_id, SKETCH_HISTORY)).fetchall()]
            missing = [row_id for row_id in ids if row_id not in held]
            sketches = dict(connection.execute(
                "SELECT id, ciphertext FROM browser_replay_sketches WHERE user_id = %s AND id = ANY(%s)",
                (user.id, missing)).fetchall()) if missing else {}
        return *profile, started, finished, ids, sketches

    def observe(self, user, revision, window, observation, active_seconds, started, finished, policy, digests,
                liveness=None, sketch=None, candidate=None):
        """Record one scored window and advance the session.

        ``liveness`` is the anti-spoofing verdict. A failed check restricts at
        once; a suspect one counts as a low score and is never fresh evidence.
        ``candidate`` (sealed embeddings) is staged for adaptation only after a
        passkey verification in this session and only while it stays clean.
        """
        verdict = (liveness or {}).get("verdict", "pass")
        effective = 0. if verdict == "suspect" else None if verdict == "doubt" else window.score
        with self._observe_transaction(user) as connection:
            current = connection.execute(
                "SELECT revision FROM browser_profiles WHERE user_id = %s AND bundle_id = %s FOR SHARE",
                (user.id, self.model_id)).fetchone()
            if current != (revision,):
                raise AppError("profile_changed", "Your saved rhythm changed during the check.", 409)
            session = self._session(connection, user)
            for boundary in (session["last_capture_end"], session["last_window"], session["verified"]):
                if boundary and started < boundary:
                    raise AppError("capture_stale", "That check overlapped an earlier one. It will try again.", 409)
            restriction = self._restriction(connection, user, session)
            self._claim_recordings(connection, user, digests)
            if sketch is not None and verdict == "pass" and not restriction:
                partition = None if session["verified"] and observation == "genuine_like" else user.session_id
                connection.execute(
                    """INSERT INTO browser_replay_sketches (user_id, source, ciphertext, session_id)
                       VALUES (%s, 'live', %s, %s)""", (user.id, sketch, partition))
                connection.execute(
                    """DELETE FROM browser_replay_sketches WHERE user_id = %s AND source = 'live'
                         AND (session_id IS NULL) = %s AND id <= (
                         SELECT id FROM browser_replay_sketches WHERE user_id = %s AND source = 'live'
                           AND (session_id IS NULL) = %s
                         ORDER BY id DESC OFFSET %s LIMIT 1)""",
                    (user.id, partition is None, user.id, partition is None, SKETCH_RETENTION // 2))
            at, = connection.execute(
                """INSERT INTO browser_risk_windows (user_id, session_id, bundle_id, revision, observation, score,
                          received_at, captured_from, captured_until, quality, active_seconds, liveness)
                   VALUES (%s, %s, %s, %s, %s, %s, clock_timestamp(), %s, %s, %s, %s, %s) RETURNING received_at""",
                (user.id, user.session_id, self.model_id, revision, observation, effective, started, finished,
                 Jsonb(window.public()["quality"] | {"modalities": window.public()["modalities"]}),
                 active_seconds, Jsonb(liveness) if liveness else None)).fetchone()
            values = {"last_window_at": at, "last_capture_end": finished, "last_revision": revision}
            if restriction:
                state = "suspicious"
            elif verdict == "fail":
                state = "suspicious"
                values["last_evidence_at"] = at
                self._restrict(connection, user, "liveness", at)
                restriction = "liveness"
            else:
                prior = connection.execute(
                    """SELECT received_at, score FROM browser_risk_windows
                       WHERE user_id = %s AND session_id = %s AND bundle_id = %s AND revision = %s
                         AND score IS NOT NULL AND received_at < %s
                         AND received_at > %s - make_interval(secs => %s)
                         AND received_at > COALESCE(%s::timestamptz, '-infinity')
                       ORDER BY received_at DESC LIMIT %s""",
                    (user.id, user.session_id, self.model_id, revision, at, at, policy.horizon_seconds,
                     session["verified"], policy.history_size)).fetchall()[::-1]
                last_at = session["last_window"].timestamp() if (
                    session["last_window"] and session["last_revision"] == revision) else None
                state = policy.next_state([(stamp.timestamp(), value) for stamp, value in prior], at.timestamp(),
                                          effective, session["state"], last_at)
                if effective is not None and verdict == "pass" and observation != "suspicious":
                    values["last_evidence_at"] = at
                if state == "suspicious":
                    self._restrict(connection, user, "behavior", at)
                    restriction = "behavior"
                elif observation != "genuine_like" or verdict != "pass":
                    connection.execute(
                        "DELETE FROM browser_adaptation_candidates WHERE user_id = %s AND session_id = %s",
                        (user.id, user.session_id))
                elif candidate is not None and session["verified"] is not None:
                    connection.execute(
                        """INSERT INTO browser_adaptation_candidates
                             (user_id, session_id, bundle_id, revision, ciphertext) VALUES (%s, %s, %s, %s, %s)""",
                        (user.id, user.session_id, self.model_id, revision, candidate))
                    connection.execute(
                        """DELETE FROM browser_adaptation_candidates WHERE user_id = %s AND session_id = %s
                             AND id <= (SELECT id FROM browser_adaptation_candidates
                                        WHERE user_id = %s AND session_id = %s
                                        ORDER BY id DESC OFFSET %s LIMIT 1)""",
                        (user.id, user.session_id, user.id, user.session_id, MAX_CANDIDATES))
            values["state"] = state
            self._save_session(connection, user, **values)
        return {"observation": observation, "score": window.score, "quality": window.quality,
                "liveness": (liveness or {}).get("verdict", "pass"),
                "modalities": window.public()["modalities"], "risk": state, "active_seconds": active_seconds,
                "restricted": restriction is not None, "restriction_reason": restriction, "recorded_at": iso(at)}


    def issue_session_check(self, user, challenge, key):
        with self._active(user) as connection:
            self._require_current_key(connection, user, key)
            if self._restriction(connection, user):
                self._event(connection, user, "requested")
            return self._issue(connection, user, "webauthn:session", 90, challenge + key)

    def consume_session_check(self, user, token, abandon=False):
        with self._active(user) as connection:
            proof, _ = self._consume(connection, user, "webauthn:session", token)
            if abandon and self._session(connection, user)["pending"] is not None:
                self._event(connection, user, "abandoned")
        return proof

    def finish_session_check(self, user, verified_key=None, adapt=None):
        with self._active(user) as connection:
            session = self._session(connection, user)
            pending = session["pending"] is not None
            if verified_key is None:
                if pending:
                    self._event(connection, user, "failed")
                return
            self._update_sign_count(connection, user, *verified_key)
            restricted = pending or self._restriction(connection, user, session) is not None
            if restricted:
                connection.execute("DELETE FROM browser_adaptation_candidates WHERE user_id = %s AND session_id = %s",
                                   (user.id, user.session_id))
                verified_at = connection.execute("SELECT clock_timestamp()").fetchone()[0]
            else:
                verified_at = self._verified(connection, user, adapt)
            self._save_session(connection, user, pending_since=None, restriction_reason=None,
                               verified_at=verified_at, last_window_at=None, state="insufficient")
            connection.execute(
                "DELETE FROM browser_tokens WHERE user_id = %s AND session_id = %s AND purpose = 'capture-live'",
                (user.id, user.session_id))
            self._event(connection, user, "verified")
        return pending


    def note(self, user):
        """The saved note as ``(plain text, ciphertext)``. At most one matters: see migration 017."""
        with self._active(user) as connection:
            if not self._has_profile(connection, user):
                raise AppError("profile_required", "Set up your rhythm first.", 409)
            self._require_unrestricted(connection, user)
            return connection.execute("SELECT note, ciphertext FROM browser_workspace_notes WHERE user_id = %s",
                                      (user.id,)).fetchone() or (None, None)

    def save_note(self, user, operation, sealed, grant):
        """Atomically consume the confirmation given for this exact text and save it, encrypted."""
        with self._active(user) as connection:
            self._consume_grant(connection, user, "note_write", grant, operation)
            profile = connection.execute(
                "SELECT 1 FROM browser_profiles WHERE user_id = %s AND bundle_id = %s FOR SHARE",
                (user.id, self.model_id)).fetchone()
            if profile is None:
                raise AppError("profile_required", "Set up your rhythm first.", 409)
            connection.execute(
                """INSERT INTO browser_workspace_notes (user_id, ciphertext) VALUES (%s, %s)
                   ON CONFLICT (user_id) DO UPDATE SET ciphertext = excluded.ciphertext, note = NULL""",
                (user.id, sealed))

    def encrypt_notes(self, seal, batch=200):
        """Replace plain text notes with ``seal(user id, text)``. Several workers can run this at once."""
        moved = 0
        while True:
            with self.pool.connection() as connection:
                rows = connection.execute(
                    """SELECT user_id, note FROM browser_workspace_notes WHERE note IS NOT NULL
                       LIMIT %s FOR UPDATE SKIP LOCKED""", (batch,)).fetchall()
                for user_id, text in rows:
                    connection.execute(
                        "UPDATE browser_workspace_notes SET ciphertext = %s, note = NULL WHERE user_id = %s",
                        (seal(user_id, text), user_id))
            moved += len(rows)
            if len(rows) < batch:
                return moved
