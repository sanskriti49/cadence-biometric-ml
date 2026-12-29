"""Delete expired Cadence records: tickets, rate limits, sessions, replay digests and sketches, staged adaptation, used DPoP proofs and old scores."""
import argparse
import os
from pathlib import Path
import sys

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.app.repositories.postgres_user_repository import PURGE_BATCH, PURGE_DPOP_PROOFS_SQL

DELETIONS = {
    "revoked_sessions": "DELETE FROM revoked_auth_sessions WHERE expires_at <= now()",
    "tokens": "DELETE FROM browser_tokens WHERE expires_at <= now()",
    "limits": "DELETE FROM browser_limits WHERE until_at <= now()",
    "live_sessions": "DELETE FROM browser_live_sessions WHERE expires_at <= now()",
    "takeover_runs": "DELETE FROM browser_takeover_runs WHERE started_at <= now() - interval '7 days'",
    "login_failures": "DELETE FROM auth_login_failures WHERE first_at <= now() - interval '1 day'",
    "step_ups": "DELETE FROM browser_step_up_events WHERE recorded_at <= now() - interval '7 days'",
    "replay_digests": """
        DELETE FROM browser_recording_digests WHERE received_at <= now() - interval '24 hours'
    """,
    "replay_sketches": """
        DELETE FROM browser_replay_sketches WHERE source = 'live' AND received_at <= now() - interval '24 hours'
    """,
    "adaptation_candidates": """
        DELETE FROM browser_adaptation_candidates WHERE received_at <= now() - interval '24 hours'
    """,
    "reports": "DELETE FROM session_reports WHERE done_at <= now() - interval '180 days'",
    # The date stays, so the owner still learns that the app came off.
    "removed_authenticators": """
        UPDATE user_authenticators SET secret = NULL, backups = '{}' WHERE removal_at <= now() AND secret IS NOT NULL
    """,
    "scores": """
        DELETE FROM browser_risk_windows WHERE received_at <= now() - interval '7 days'
    """,
}


def prune_dpop_proofs(connection):
    total = 0
    while True:
        with connection.transaction():
            deleted = connection.execute(PURGE_DPOP_PROOFS_SQL, (PURGE_BATCH,)).rowcount
        total += deleted
        if deleted < PURGE_BATCH:
            return total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-env", default="BBA_DATABASE_URL")
    args = parser.parse_args()
    database_url = os.getenv(args.database_env)
    if not database_url:
        parser.error("configure the database URL in the specified environment variable")
    with psycopg.connect(database_url, connect_timeout=5) as connection:
        print("dpop_proofs", prune_dpop_proofs(connection))
        for name, statement in DELETIONS.items():
            print(name, connection.execute(statement).rowcount)


if __name__ == "__main__":
    main()
