"""Problem reports: what people send, what the admins see, and the replies.

A report never changes a session. It can't unlock anything, so sending one from
a locked session is safe; ``confirmed`` says whether a passkey stood behind it.
"""
from psycopg.types.json import Jsonb

from backend.app.errors import AppError
from backend.app.repositories.cadence import iso

CHECKS_ATTACHED = 12
OWN_REPORTS = 20


class ReportRepository:
    def __init__(self, cadence):
        self.cadence = cadence

    def _facts(self, connection, user):
        """The session's last automatic lock and the checks leading up to it."""
        lock = connection.execute(
            """SELECT recorded_at, reason FROM browser_step_up_events
               WHERE user_id = %s AND session_id = %s AND outcome = 'required'
                 AND reason IN ('behavior', 'liveness', 'idle', 'account')
                 AND recorded_at > clock_timestamp() - interval '24 hours'
               ORDER BY id DESC LIMIT 1""", (user.id, user.session_id)).fetchone()
        rows = connection.execute(
            """SELECT observation, score, quality->'modalities', liveness, received_at
               FROM browser_risk_windows
               WHERE user_id = %s AND session_id = %s AND received_at <= COALESCE(%s, clock_timestamp())
               ORDER BY id DESC LIMIT %s""",
            (user.id, user.session_id, lock[0] if lock else None, CHECKS_ATTACHED)).fetchall()
        rhythm = connection.execute(
            """SELECT extract(day FROM now() - updated_at)::int, sample_count
               FROM browser_profiles WHERE user_id = %s AND bundle_id = %s""",
            (user.id, self.cadence.model_id)).fetchone()
        return {
            "lock": {"reason": lock[1], "at": iso(lock[0])} if lock else None,
            "checks": [{
                "observation": observation, "score": score, "at": iso(at),
                "keyboard": ((modalities or {}).get("keyboard") or {}).get("score"),
                "pointer": ((modalities or {}).get("pointer") or {}).get("score"),
                "liveness": (liveness or {}).get("verdict"),
            } for observation, score, modalities, liveness, at in reversed(rows)],
            "rhythm": {"days_old": rhythm[0], "samples": rhythm[1]} if rhythm else None,
        }

    def send(self, user, kind, cause, message, browser):
        with self.cadence._active(user) as connection:
            session = self.cadence._session(connection, user)
            confirmed = session["verified"] is not None and self.cadence._restriction(connection, user, session) is None
            facts = {**self._facts(connection, user), "browser": browser}
            report_id, = connection.execute(
                """INSERT INTO session_reports (user_id, kind, cause, message, confirmed, facts)
                   VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
                (user.id, kind, cause, message, confirmed, Jsonb(facts))).fetchone()
        return report_id

    def own(self, user):
        with self.cadence._active(user) as connection:
            self.cadence._require_unrestricted(connection, user)
            rows = connection.execute(
                """SELECT id, kind, message, created_at, reply, done_at, seen_at FROM session_reports
                   WHERE user_id = %s ORDER BY id DESC LIMIT %s""", (user.id, OWN_REPORTS)).fetchall()
        return {"reports": [{"id": str(row[0]), "kind": row[1], "message": row[2], "sent_at": iso(row[3]),
                             "reply": row[4], "done_at": iso(row[5]), "new": row[5] is not None and row[6] is None}
                            for row in rows]}

    def mark_seen(self, user):
        with self.cadence._active(user) as connection:
            self.cadence._require_unrestricted(connection, user)
            connection.execute("UPDATE session_reports SET seen_at = now() "
                               "WHERE user_id = %s AND done_at IS NOT NULL AND seen_at IS NULL", (user.id,))

    def counts(self, user, admin):
        """Unread replies for this person and, for an admin, reports still waiting."""
        with self.cadence.pool.connection() as connection:
            replies, waiting = connection.execute(
                """SELECT (SELECT count(*) FROM session_reports
                           WHERE user_id = %s AND done_at IS NOT NULL AND seen_at IS NULL),
                          CASE WHEN %s THEN (SELECT count(*) FROM session_reports WHERE done_at IS NULL) ELSE 0 END""",
                (user.id, admin)).fetchone()
        return {"replies": replies, "waiting": waiting}

    def _require_admin_session(self, connection, user):
        """Other people's reports need an unlocked session on an account that has a passkey."""
        if connection.execute("SELECT 1 FROM browser_passkeys WHERE user_id = %s", (user.id,)).fetchone() is None:
            raise AppError("passkey_required", "Create a passkey first.", 403)
        self.cadence._require_unrestricted(connection, user)

    def inbox(self, user, done, before, limit):
        with self.cadence._active(user) as connection:
            self._require_admin_session(connection, user)
            waiting, locks = connection.execute(
                """SELECT count(*) FILTER (WHERE done_at IS NULL),
                          count(*) FILTER (WHERE kind = 'wrong_lock' AND created_at > now() - interval '30 days')
                   FROM session_reports""").fetchone()
            causes = connection.execute(
                """SELECT cause, count(*) FROM session_reports
                   WHERE kind = 'wrong_lock' AND cause IS NOT NULL AND created_at > now() - interval '30 days'
                   GROUP BY cause""").fetchall()
            rows = connection.execute(
                """SELECT r.id, u.username, r.kind, r.cause, r.message, r.confirmed, r.facts, r.created_at,
                          r.reply, r.done_at
                   FROM session_reports r JOIN users u ON u.id = r.user_id
                   WHERE (r.done_at IS NOT NULL) = %s AND (%s::bigint IS NULL OR r.id < %s)
                   ORDER BY r.id DESC LIMIT %s""", (done, before, before, limit + 1)).fetchall()
        return {
            "waiting": waiting, "wrong_locks": locks, "causes": dict(causes),
            "reports": [{"id": str(row[0]), "username": row[1], "kind": row[2], "cause": row[3], "message": row[4],
                         "confirmed": row[5], "facts": row[6], "sent_at": iso(row[7]), "reply": row[8],
                         "done_at": iso(row[9])} for row in rows[:limit]],
            "next_cursor": str(rows[limit - 1][0]) if len(rows) > limit else None,
        }

    def answer(self, user, report_id, reply):
        with self.cadence._active(user) as connection:
            self._require_admin_session(connection, user)
            if connection.execute(
                    """UPDATE session_reports SET reply = %s, done_at = now(), seen_at = NULL
                       WHERE id = %s RETURNING id""", (reply or None, report_id)).fetchone() is None:
                raise AppError("report_not_found", "That report no longer exists.", 404)
