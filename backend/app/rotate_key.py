"""Encrypt everything again with the first key in BBA_PROFILE_KEY, so the keys after it can be thrown away.

    docker compose exec backend python -m backend.app.rotate_key

Safe to run while people use Cadence, and safe to run twice. Steps: docs/DEPLOYMENT.md.
"""
import sys

from cryptography.fernet import InvalidToken
import psycopg

from backend.app.config import Settings
from backend.app.services.vault import ProfileVault

# Every encrypted column, with what identifies its row.
SEALED = (
    ("browser_profiles", ("user_id", "bundle_id"), "ciphertext"),
    ("browser_replay_sketches", ("id",), "ciphertext"),
    ("browser_adaptation_candidates", ("id",), "ciphertext"),
    ("browser_workspace_notes", ("user_id",), "ciphertext"),
    ("user_authenticators", ("user_id",), "secret"),
    ("user_authenticators", ("user_id",), "pending_secret"),
)


def rotate(database_url, vault):
    """Return ``{"table.column": (rows encrypted again, rows no key opens)}``."""
    totals = {}
    with psycopg.connect(database_url, connect_timeout=5) as reading, \
            psycopg.connect(database_url, connect_timeout=5, autocommit=True) as writing:
        for table, keys, column in SEALED:
            done = unreadable = 0
            match = " AND ".join(f"{key} = %s" for key in keys)
            with reading.cursor(name="sealed") as rows:
                rows.itersize = 200
                rows.execute(f"SELECT {column}, {', '.join(keys)} FROM {table} WHERE {column} IS NOT NULL")
                for sealed, *row in rows:
                    try:
                        fresh = vault.rekey(sealed)
                    except InvalidToken:
                        unreadable += 1
                        continue
                    # A row that changed meanwhile was just written with the first key, so it is left alone.
                    done += writing.execute(f"UPDATE {table} SET {column} = %s WHERE {match} AND {column} = %s",
                                            (fresh, *row, sealed)).rowcount
            totals[f"{table}.{column}"] = done, unreadable
    return totals


def main():
    settings = Settings.from_env()
    totals = rotate(settings.database_url, ProfileVault(settings.profile_key))
    for name, (done, unreadable) in totals.items():
        print(name, done, f"({unreadable} could not be opened)" if unreadable else "")
    if any(unreadable for _, unreadable in totals.values()):
        sys.exit("Some rows open with none of the listed keys. Keep every key until you know why.")


if __name__ == "__main__":
    main()
