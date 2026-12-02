"""Transactional state for Cadence: passkeys, profiles, live windows and session restrictions.

Every state-changing method runs in one transaction that first takes the
per-login advisory lock and checks the session is not revoked
(``session_guard.assert_active``). Restriction rules follow
``docs/THREAT_MODEL.md``:

* behavior: the risk policy reached "suspicious" (also stored on the account,
  so a new password sign-in stays restricted);
* idle: no behavioral evidence and no passkey check for the idle limit;
* account: carried over from an earlier session's behavior restriction.

Only a passkey verification clears a restriction.
"""
from contextlib import contextmanager
from datetime import timedelta
from hashlib import sha256
from secrets import token_urlsafe

from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from backend.app.errors import AppError
from backend.app.repositories.errors import iso_timestamp
from backend.app.repositories.session_guard import assert_active
from ml.cadence.policy import WINDOW_SECONDS

CAPTURE_TICKET_SECONDS = 90
MIN_WINDOW_SECONDS = 2


def iso(value):
    return iso_timestamp(value) if value is not None else None


def digest(value):
    return sha256(value.encode() if isinstance(value, str) else value).digest()


class CadenceRepository:
    def __init__(self, database_url, settings):
        self.settings = settings
        self.pool = ConnectionPool(database_url, min_size=0, max_size=6, timeout=3, open=True,
                                   kwargs={"options": "-c statement_timeout=3000 -c lock_timeout=2000"})

    def close(self):
        self.pool.close()

    @contextmanager
    def _active(self, user):
        with self.pool.connection() as connection:
            assert_active(connection, user)
            yield connection

    # -- rate limits and single-use tickets ---------------------------------

    def rate(self, user, scope, count, seconds):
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
        if row is None:
            raise AppError("rate_limited", "Too many requests. Wait a moment and try again.", 429)

    @staticmethod
    def _issue(connection, user, purpose, seconds, challenge=None):
        token = token_urlsafe(32)
        connection.execute(
            """
            INSERT INTO browser_tokens (digest, user_id, session_id, purpose, expires_at, challenge)
            VALUES (%s, %s, %s, %s, clock_timestamp() + make_interval(secs => %s), %s)
            ON CONFLICT (user_id, session_id, purpose) DO UPDATE SET
              digest = excluded.digest, challenge = excluded.challenge, expires_at = excluded.expires_at
            """, (digest(token), user.id, user.session_id, purpose, seconds, challenge))
        return token

    @staticmethod
    def _consume(connection, user, purpose, token):
        row = connection.execute(
            """
            DELETE FROM browser_tokens
            WHERE digest = %s AND user_id = %s AND session_id = %s AND purpose = %s
              AND expires_at > clock_timestamp()
            RETURNING challenge, expires_at
            """, (digest(token), user.id, user.session_id, purpose)).fetchone()
        if row is None:
            raise AppError("fresh_proof_required", "That request expired. Please try again.", 403)
        return row

    @staticmethod
    def _require_current_key(connection, user, expected):
        if expected is None:
            return
        key = connection.execute("SELECT credential_id FROM browser_passkeys WHERE user_id = %s FOR SHARE",
                                 (user.id,)).fetchone()
        if key != (expected,):
            raise AppError("passkey_changed", "Your passkey changed. Verify it again.", 409)

    def issue(self, user, purpose, seconds, challenge=None, expected_key=None):
        with self._active(user) as connection:
            self._require_current_key(connection, user, expected_key)
            return self._issue(connection, user, purpose, seconds, challenge)

    def consume(self, user, purpose, token):
        with self._active(user) as connection:
            return self._consume(connection, user, purpose, token)[0]

    def consume_grant(self, user, purpose, token, *, unrestricted=True):
        """Burn a passkey-backed grant and return the passkey it was issued for."""
        with self._active(user) as connection:
            if unrestricted:
                self._require_unrestricted(connection, user)
            key, _ = self._consume(connection, user, "grant:" + purpose, token)
            self._require_current_key(connection, user, key)
            return key

    # -- passkeys and recovery codes ----------------------------------------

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

    def authorize_passkey_action(self, user, key_id, old_count, new_count, purpose):
        with self._active(user) as connection:
            self._update_sign_count(connection, user, key_id, old_count, new_count)
            return self._issue(connection, user, f"grant:{purpose}", 120, key_id)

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

    # -- session restriction --------------------------------------------------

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

    def _event(self, connection, user, outcome, recorded_at=None):
        connection.execute(
            """INSERT INTO browser_step_up_events (user_id, session_id, outcome, recorded_at)
               VALUES (%s, %s, %s, COALESCE(%s, clock_timestamp()))""",
            (user.id, user.session_id, outcome, recorded_at))

    def _has_profile(self, connection, user):
        return connection.execute("SELECT 1 FROM browser_profiles WHERE user_id = %s AND bundle_id = %s",
                                  (user.id, self.model_id)).fetchone() is not None

    def _restrict(self, connection, user, reason, at=None):
        at = at or connection.execute("SELECT clock_timestamp()").fetchone()[0]
        self._save_session(connection, user, pending_since=at, restriction_reason=reason, state="suspicious")
        if reason == "behavior":
            connection.execute(
                "INSERT INTO browser_account_restrictions (user_id, since) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                (user.id, at))
        self._event(connection, user, "required", at)
        return at

    def _restriction(self, connection, user, session=None):
        """Return the active restriction reason for this session, creating one when a rule applies."""
        session = session or self._session(connection, user)
        if session["pending"] is not None:
            return session["reason"] or "behavior"
        if not self._has_profile(connection, user):
            return None
        if connection.execute("SELECT 1 FROM browser_account_restrictions WHERE user_id = %s",
                              (user.id,)).fetchone():
            self._restrict(connection, user, "account")
            return "account"
        idle, = connection.execute(
            """SELECT GREATEST(%s::timestamptz, %s::timestamptz, to_timestamp(%s))
                      < clock_timestamp() - make_interval(secs => %s)""",
            (session["last_evidence"], session["verified"], user.issued_at,
             self.settings.idle_timeout_seconds)).fetchone()
        if idle:
            self._restrict(connection, user, "idle")
            return "idle"
        return None

    def _require_unrestricted(self, connection, user):
        if self._restriction(connection, user):
            raise AppError("session_step_up_required", "Confirm it's you with your passkey to continue.", 403)

    def _evidence_fresh(self, connection, user, session):
        fresh, = connection.execute(
            """SELECT %s::timestamptz > clock_timestamp() - make_interval(secs => %s) OR EXISTS (
                 SELECT 1 FROM browser_risk_windows
                 WHERE user_id = %s AND session_id = %s AND bundle_id = %s
                   AND observation IN ('genuine_like', 'uncertain')
                   AND received_at > clock_timestamp() - make_interval(secs => %s)
                   AND received_at > COALESCE(%s::timestamptz, '-infinity'))""",
            (session["verified"], self.settings.evidence_max_age_seconds, user.id, user.session_id, self.model_id,
             self.settings.evidence_max_age_seconds, session["verified"])).fetchone()
        return bool(fresh)

    # -- status and activity --------------------------------------------------

    def status(self, user, policy):
        with self._active(user) as connection:
            profile = connection.execute(
                "SELECT revision, sample_count FROM browser_profiles WHERE user_id = %s AND bundle_id = %s",
                (user.id, self.model_id)).fetchone()
            restriction = self._restriction(connection, user)
            session = self._session(connection, user)
            now, = connection.execute("SELECT clock_timestamp()").fetchone()
            recent = (session["last_window"] is not None
                      and now - session["last_window"] < timedelta(seconds=policy.horizon_seconds)
                      and profile is not None and session["last_revision"] == profile[0])
            fresh = profile is not None and not restriction and self._evidence_fresh(connection, user, session)
            idle_reference = max(value for value in (session["last_evidence"], session["verified"]) if value) \
                if (session["last_evidence"] or session["verified"]) else None
            codes, = connection.execute("SELECT count(*) FROM browser_recovery_codes WHERE user_id = %s",
                                        (user.id,)).fetchone()
            passkey = connection.execute("SELECT 1 FROM browser_passkeys WHERE user_id = %s",
                                         (user.id,)).fetchone() is not None
        return {
            "has_passkey": passkey, "recovery_codes_left": codes,
            "revision": profile[0] if profile else None, "sample_count": profile[1] if profile else 0,
            "restricted": restriction is not None, "restriction_reason": restriction,
            "risk": "suspicious" if restriction else session["state"] if recent else "insufficient",
            "evidence_fresh": fresh, "last_evidence_at": iso(idle_reference),
            "verified_at": iso(session["verified"]),
        }

    def activity(self, user):
        with self._active(user) as connection:
            windows = connection.execute(
                """SELECT w.observation, w.score, w.quality, w.received_at
                   FROM browser_risk_windows w JOIN browser_profiles p USING (user_id, bundle_id, revision)
                   WHERE w.user_id = %s AND w.session_id = %s AND w.bundle_id = %s
                   ORDER BY w.id DESC LIMIT 10""", (user.id, user.session_id, self.model_id)).fetchall()
            events = connection.execute(
                """SELECT outcome, recorded_at FROM browser_step_up_events
                   WHERE user_id = %s AND session_id = %s ORDER BY id DESC LIMIT 10""",
                (user.id, user.session_id)).fetchall()
        return {"checks": [{"observation": name, "score": score, "quality": quality, "recorded_at": iso(at)}
                           for name, score, quality, at in windows],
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

    # -- profiles --------------------------------------------------------------

    def profile(self, user):
        with self.pool.connection() as connection:
            return connection.execute(
                "SELECT revision, ciphertext FROM browser_profiles WHERE user_id = %s AND bundle_id = %s",
                (user.id, self.model_id)).fetchone()

    def save_profile(self, user, ciphertext, count, expected_revision, digests, expected_key):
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
            # A fresh enrollment counts as evidence, so the idle clock starts now.
            self._save_session(connection, user, last_evidence_at=connection.execute(
                "SELECT clock_timestamp()").fetchone()[0])
            return row[0]

    def delete_profiles(self, user, expected_key):
        with self._active(user) as connection:
            self._require_unrestricted(connection, user)
            self._require_current_key(connection, user, expected_key)
            connection.execute("SELECT id FROM users WHERE id = %s FOR UPDATE", (user.id,))
            for table in ("browser_profiles", "browser_risk_windows", "browser_recording_digests",
                          "browser_takeover_runs", "browser_workspace_notes"):
                connection.execute(f"DELETE FROM {table} WHERE user_id = %s", (user.id,))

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

    # -- live windows ----------------------------------------------------------

    def issue_capture(self, user):
        with self._active(user) as connection:
            profile = connection.execute(
                "SELECT revision FROM browser_profiles WHERE user_id = %s AND bundle_id = %s",
                (user.id, self.model_id)).fetchone()
            if profile is None:
                raise AppError("profile_required", "Set up your rhythm first.", 409)
            return self._issue(connection, user, "capture-live", CAPTURE_TICKET_SECONDS, str(profile[0]).encode())

    def consume_capture(self, user, token, span_ms):
        with self._active(user) as connection:
            revision, expires = self._consume(connection, user, "capture-live", token)
            started = expires - timedelta(seconds=CAPTURE_TICKET_SECONDS)
            finished, = connection.execute("SELECT clock_timestamp()").fetchone()
            elapsed = (finished - started).total_seconds()
            # The client asks for the ticket after its first event, so the window
            # can be a little longer than the server-measured span.
            if not MIN_WINDOW_SECONDS <= elapsed <= WINDOW_SECONDS + 10 or span_ms / 1000 > elapsed + 2:
                raise AppError("capture_timing", "That check did not match its time window. It will try again.", 409)
            profile = connection.execute(
                "SELECT revision, ciphertext FROM browser_profiles WHERE user_id = %s AND bundle_id = %s",
                (user.id, self.model_id)).fetchone()
            if profile is None or str(profile[0]).encode() != revision:
                raise AppError("profile_changed", "Your saved rhythm changed during the check.", 409)
        return *profile, started, finished

    def observe(self, user, revision, window, observation, active_seconds, started, finished, policy, digests,
                adapted=None):
        with self._active(user) as connection:
            current = connection.execute(
                "SELECT revision FROM browser_profiles WHERE user_id = %s AND bundle_id = %s FOR UPDATE",
                (user.id, self.model_id)).fetchone()
            if current != (revision,):
                raise AppError("profile_changed", "Your saved rhythm changed during the check.", 409)
            session = self._session(connection, user)
            for boundary in (session["last_capture_end"], session["last_window"], session["verified"]):
                if boundary and started < boundary:
                    raise AppError("capture_stale", "That check overlapped an earlier one. It will try again.", 409)
            restriction = self._restriction(connection, user, session)
            self._claim_recordings(connection, user, digests)
            at, = connection.execute(
                """INSERT INTO browser_risk_windows (user_id, session_id, bundle_id, revision, observation, score,
                          received_at, captured_from, captured_until, quality, active_seconds)
                   VALUES (%s, %s, %s, %s, %s, %s, clock_timestamp(), %s, %s, %s, %s) RETURNING received_at""",
                (user.id, user.session_id, self.model_id, revision, observation, window.score, started, finished,
                 Jsonb(window.public()["quality"] | {"modalities": window.public()["modalities"]}),
                 active_seconds)).fetchone()
            values = {"last_window_at": at, "last_capture_end": finished, "last_revision": revision}
            if restriction:
                state = "suspicious"
            else:
                prior = connection.execute(
                    """SELECT received_at, score FROM browser_risk_windows
                       WHERE user_id = %s AND session_id = %s AND bundle_id = %s AND revision = %s
                         AND score IS NOT NULL AND received_at < %s
                         AND received_at > %s - make_interval(secs => %s)
                         AND received_at > COALESCE(%s::timestamptz, '-infinity')
                       ORDER BY received_at""",
                    (user.id, user.session_id, self.model_id, revision, at, at, policy.horizon_seconds,
                     session["verified"])).fetchall()
                last_at = session["last_window"].timestamp() if (
                    session["last_window"] and session["last_revision"] == revision) else None
                state = policy.next_state([(stamp.timestamp(), value) for stamp, value in prior], at.timestamp(),
                                          window.score, session["state"], last_at)
                if observation != "insufficient":
                    values["last_evidence_at"] = at
                if state == "suspicious":
                    self._restrict(connection, user, "behavior", at)
                    restriction = "behavior"
                elif adapted is not None:
                    connection.execute(
                        "UPDATE browser_profiles SET ciphertext = %s WHERE user_id = %s AND bundle_id = %s "
                        "AND revision = %s", (adapted, user.id, self.model_id, revision))
            values["state"] = state
            self._save_session(connection, user, **values)
        return {"observation": observation, "score": window.score, "quality": window.quality,
                "modalities": window.public()["modalities"], "risk": state, "active_seconds": active_seconds,
                "restricted": restriction is not None, "restriction_reason": restriction, "recorded_at": iso(at)}

    # -- passkey session checks (restore a restricted session, or confirm a save) ----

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

    def finish_session_check(self, user, verified_key=None):
        with self._active(user) as connection:
            pending = self._session(connection, user)["pending"] is not None
            if verified_key is None:
                if pending:
                    self._event(connection, user, "failed")
                return
            self._update_sign_count(connection, user, *verified_key)
            self._save_session(connection, user, pending_since=None, restriction_reason=None,
                               verified_at=connection.execute("SELECT clock_timestamp()").fetchone()[0],
                               last_window_at=None, state="insufficient")
            connection.execute("DELETE FROM browser_account_restrictions WHERE user_id = %s", (user.id,))
            connection.execute(
                "DELETE FROM browser_tokens WHERE user_id = %s AND session_id = %s AND purpose = 'capture-live'",
                (user.id, user.session_id))
            self._event(connection, user, "verified")
        return pending

    # -- the protected resource -----------------------------------------------

    def note(self, user, text=None):
        with self._active(user) as connection:
            if not self._has_profile(connection, user):
                raise AppError("profile_required", "Set up your rhythm first.", 409)
            self._require_unrestricted(connection, user)
            if text is not None:
                if not self._evidence_fresh(connection, user, self._session(connection, user)):
                    raise AppError("fresh_evidence_required",
                                   "Cadence needs a recent check before saving. Confirm with your passkey to save now.",
                                   403)
                connection.execute(
                    """INSERT INTO browser_workspace_notes (user_id, note) VALUES (%s, %s)
                       ON CONFLICT (user_id) DO UPDATE SET note = excluded.note""", (user.id, text))
            saved = connection.execute("SELECT note FROM browser_workspace_notes WHERE user_id = %s",
                                       (user.id,)).fetchone()
        return {"note": saved[0] if saved else ""}
