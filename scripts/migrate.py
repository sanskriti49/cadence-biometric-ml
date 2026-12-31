"""Apply each file in db/migrations once, in name order, and remember it in schema_migrations."""
import argparse
import os
from pathlib import Path

import psycopg

MIGRATIONS = Path(__file__).resolve().parents[1] / "db/migrations"
LOCK = 253784
# Databases made before schema_migrations existed ran every file up to this one on each deploy.
LAST_UNTRACKED = "016_authenticator_rescue.sql"
# True when that older setup finished. A half-finished one is left to run its files again.
ALREADY_SET_UP = """
SELECT EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema = current_schema() AND table_name = 'user_authenticators' AND column_name = 'removal_at')
   AND EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = to_regclass('browser_live_sessions')
               AND conname = 'browser_live_sessions_reason_check' AND pg_get_constraintdef(oid) LIKE '%manual%')
   AND EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = to_regclass('browser_risk_windows')
               AND conname = 'browser_risk_windows_observation_check' AND pg_get_constraintdef(oid) LIKE '%spoof%')
"""


def migrate(connection, folder=MIGRATIONS):
    """Return the names applied now. ``connection`` must be in autocommit mode: the files manage their own transactions."""
    files = sorted(folder.glob("*.sql"))
    connection.execute("SELECT pg_advisory_lock(%s)", (LOCK,))
    try:
        if connection.execute("SELECT to_regclass('schema_migrations')").fetchone()[0] is None:
            adopted = connection.execute(ALREADY_SET_UP).fetchone()[0]
            with connection.transaction():
                connection.execute("""CREATE TABLE schema_migrations (
                    name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp())""")
                for path in files if adopted else ():
                    if path.name <= LAST_UNTRACKED:
                        connection.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
        done = {name for name, in connection.execute("SELECT name FROM schema_migrations").fetchall()}
        applied = []
        for path in files:
            if path.name in done:
                continue
            connection.execute(path.read_text(encoding="utf-8"))
            # Stopping between these two lines runs the file again next time, so files stay safe to repeat.
            connection.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
            applied.append(path.name)
        return applied
    finally:
        if not connection.closed:
            connection.execute("ROLLBACK")
            connection.execute("SELECT pg_advisory_unlock(%s)", (LOCK,))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-env", default="BBA_DATABASE_URL")
    args = parser.parse_args()
    database_url = os.getenv(args.database_env)
    if not database_url:
        parser.error("configure the database URL in the specified environment variable")
    with psycopg.connect(database_url, connect_timeout=5, autocommit=True) as connection:
        applied = migrate(connection)
    for name in applied:
        print("applied", name)
    print("database is up to date")


if __name__ == "__main__":
    main()
