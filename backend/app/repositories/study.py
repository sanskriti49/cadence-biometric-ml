"""Research mode only: takeover-study run markers and score export (no raw behavior is stored).

A run brackets one signed-in session. A control run is the owner alone. A
takeover run has a handover marker after which a different participant uses
the session. The export feeds ``research/browser/takeover_evaluation.py``.
"""
from uuid import uuid4

from psycopg.types.json import Jsonb

from backend.app.errors import AppError
from backend.app.repositories.cadence import iso


class StudyRepository:
    def __init__(self, cadence):
        self.cadence = cadence

    def _run(self, connection, user):
        return connection.execute(
            """SELECT id, bundle_id, revision, started_at, handover_at, ended_at, assignment, policy
               FROM browser_takeover_runs WHERE user_id = %s AND session_id = %s""",
            (user.id, user.session_id)).fetchone()

    def _summary(self, connection, user, run):
        if run is None:
            return None
        run_id, model, revision, start, handover, end, saved, _ = run
        windows, = connection.execute(
            """SELECT count(*) FROM browser_risk_windows
               WHERE user_id = %s AND session_id = %s AND bundle_id = %s AND revision = %s
                 AND captured_from >= %s AND active_seconds > 0
                 AND captured_until <= COALESCE(%s, %s, clock_timestamp())""",
            (user.id, user.session_id, model, revision, start, handover, end)).fetchone()
        return {"run_id": str(run_id), "started_at": iso(start), "handover_at": iso(handover), "ended_at": iso(end),
                "control": saved["takeover_actor"] is None, "split": saved["split"], "owner_windows": windows,
                "solo": saved.get("solo")}

    def solo_history(self, user, policy):
        """Compare completed solo runs for this account and current profile only."""
        with self.cadence._active(user) as connection:
            self.cadence._require_unrestricted(connection, user)
            rows = connection.execute(
                """SELECT r.started_at, r.assignment->'solo', count(w.id), count(w.score),
                          count(*) FILTER (WHERE w.observation = 'suspicious'),
                          COALESCE(sum(w.active_seconds), 0), r.assignment->>'restriction'
                   FROM browser_takeover_runs r
                   JOIN browser_profiles p ON p.user_id = r.user_id AND p.bundle_id = r.bundle_id
                                           AND p.revision = r.revision
                   LEFT JOIN browser_risk_windows w ON w.user_id = r.user_id AND w.session_id = r.session_id
                        AND w.bundle_id = r.bundle_id AND w.revision = r.revision
                        AND w.captured_from >= r.started_at AND w.received_at <= r.ended_at
                   WHERE r.user_id = %s AND r.bundle_id = %s AND r.policy = %s
                     AND r.assignment ? 'solo' AND r.ended_at IS NOT NULL
                     AND r.started_at >= now() - interval '7 days'
                   GROUP BY r.id ORDER BY r.started_at DESC""",
                (user.id, self.cadence.model_id, Jsonb(policy.model_dump()))).fetchall()
        return [{"started_at": iso(start), **context, "windows": total, "scored": scored,
                 "different": different, "active_seconds": active, "restriction": reason}
                for start, context, total, scored, different, active, reason in rows]

    def get(self, user):
        with self.cadence._active(user) as connection:
            return self._summary(connection, user, self._run(connection, user))

    def start(self, user, assignment, policy):
        cadence = self.cadence
        with cadence._active(user) as connection:
            cadence._require_unrestricted(connection, user)
            if self._run(connection, user) or cadence._session(connection, user)["last_capture_end"]:
                raise AppError("fresh_study_session", "Sign in again before starting a new study run.", 409)
            profile = connection.execute(
                "SELECT revision FROM browser_profiles WHERE user_id = %s AND bundle_id = %s",
                (user.id, cadence.model_id)).fetchone()
            if profile is None:
                raise AppError("profile_required", "Set up your rhythm first.", 409)
            connection.execute(
                """INSERT INTO browser_takeover_runs (id, user_id, session_id, bundle_id, revision, assignment, policy)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (uuid4(), user.id, user.session_id, cadence.model_id, profile[0], Jsonb(assignment),
                 Jsonb(policy.model_dump())))
            return self._summary(connection, user, self._run(connection, user))

    def mark(self, user, operation):
        with self.cadence._active(user) as connection:
            run = self._run(connection, user)
            if operation == "withdraw":
                connection.execute("DELETE FROM browser_takeover_runs WHERE user_id = %s AND session_id = %s",
                                   (user.id, user.session_id))
                return None
            if (run is None or run[5] is not None or (operation == "handover"
                    and (run[4] is not None or not run[6]["takeover_actor"]))):
                raise AppError("study_state", "That study step is not available for this run.", 409)
            column = "handover_at" if operation == "handover" else "ended_at"
            connection.execute(f"UPDATE browser_takeover_runs SET {column} = clock_timestamp() WHERE id = %s",
                               (run[0],))
            return self._summary(connection, user, self._run(connection, user))

    def export(self, user):
        with self.cadence._active(user) as connection:
            run = self._run(connection, user)
            if run is None or run[5] is None:
                raise AppError("study_state", "Finish the run before exporting it.", 409)
            run_id, model, revision, start, handover, end, saved, frozen = run
            rows = connection.execute(
                """SELECT score, received_at, captured_from, captured_until, active_seconds
                   FROM browser_risk_windows WHERE user_id = %s AND session_id = %s AND bundle_id = %s
                     AND revision = %s AND captured_from >= %s AND received_at <= %s ORDER BY id""",
                (user.id, user.session_id, model, revision, start, end)).fetchall()
            events = connection.execute(
                """SELECT outcome, recorded_at FROM browser_step_up_events WHERE user_id = %s AND session_id = %s
                   AND recorded_at >= %s AND recorded_at <= %s ORDER BY id""",
                (user.id, user.session_id, start, end)).fetchall()
        return {"schema": "cadence-takeover-v1", "run_id": str(run_id), "started_at": iso(start),
                "handover_at": iso(handover), "ended_at": iso(end), "control": saved["takeover_actor"] is None,
                **{key: saved[key] for key in ("owner", "account_ref", "takeover_actor", "split")},
                "model": model, "policy": frozen,
                **({"solo": saved["solo"]} if "solo" in saved else {}),
                "windows": [{"score": score, "recorded_at": iso(at), "from": iso(first), "until": iso(last),
                             "active_seconds": active} for score, at, first, last, active in rows],
                "step_ups": [{"outcome": outcome, "recorded_at": iso(at)} for outcome, at in events]}
