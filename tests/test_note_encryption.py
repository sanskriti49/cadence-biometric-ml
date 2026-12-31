"""Encrypted notes and key replacement, against a real PostgreSQL (see test_cadence_api.py)."""
import json

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
import psycopg
import pytest

from backend.app.config import Settings
from backend.app.main import create_app
from backend.app.rotate_key import SEALED, rotate
from backend.app.services.vault import ProfileVault
from tests.auth_testing import CADENCE
from tests.test_anti_spoof_api import NOTE, note_grant
from tests.test_cadence_api import URL, app, client, enrolled  # noqa: F401  (fixtures)

pytestmark = pytest.mark.skipif(not URL, reason="requires an isolated TEST_DATABASE_URL")
TEXT = "Meet Sam at 6, bring the blue folder"


def rows(query, *values):
    with psycopg.connect(URL, autocommit=True) as connection:
        cursor = connection.execute(query, values)
        return cursor.fetchall() if cursor.description else None


def save(client, owner, name, text=TEXT):
    reply = client.post(NOTE, auth=owner, json={"note": text, "grant": note_grant(client, owner, name, text)})
    assert reply.status_code == 200, reply.text
    return reply.json()


def test_a_saved_note_is_not_readable_in_the_database(client):
    owner = enrolled(client, "ana")
    assert client.get(NOTE, auth=owner).json() == {"note": ""}
    assert save(client, owner, "ana") == {"note": TEXT}
    (plain, sealed), = rows("SELECT note, ciphertext FROM browser_workspace_notes")
    assert plain is None and TEXT.encode() not in bytes(sealed)
    assert client.get(NOTE, auth=owner).json() == {"note": TEXT}
    assert save(client, owner, "ana", "") == {"note": ""}
    assert client.get(NOTE, auth=owner).json() == {"note": ""}


def test_older_notes_are_encrypted_when_the_api_starts(client, app):
    owner = enrolled(client, "ana")
    rows("INSERT INTO browser_workspace_notes (user_id, note) SELECT id, %s FROM users", TEXT)
    assert client.get(NOTE, auth=owner).json() == {"note": TEXT}
    app.state.cadence.encrypt_saved_notes()
    (plain, sealed), = rows("SELECT note, ciphertext FROM browser_workspace_notes")
    assert plain is None and sealed
    assert client.get(NOTE, auth=owner).json() == {"note": TEXT}


def test_a_note_copied_to_another_account_does_not_open(client):
    ana, ben = enrolled(client, "ana"), enrolled(client, "ben")
    save(client, ana, "ana")
    rows("INSERT INTO browser_workspace_notes (user_id, ciphertext) "
         "SELECT (SELECT id FROM users WHERE username = 'ben'), ciphertext FROM browser_workspace_notes")
    reply = client.get(NOTE, auth=ben)
    assert reply.status_code == 503 and reply.json()["error"]["code"] == "note_unavailable"


def test_replacing_the_key_keeps_everything_readable(client):
    owner = enrolled(client, "ana")
    save(client, owner, "ana")
    old, new = CADENCE["profile_key"], Fernet.generate_key().decode()
    rows("INSERT INTO user_authenticators (user_id, secret) SELECT id, %s FROM users",
         ProfileVault(old).seal("app", "secret"))
    before = {name: count for name, (count, _) in rotate(URL, ProfileVault(f"{new},{old}")).items()}
    assert before["browser_profiles.ciphertext"] == before["browser_workspace_notes.ciphertext"] == 1
    assert before["browser_replay_sketches.ciphertext"] >= 5 and before["user_authenticators.secret"] == 1
    for table, _, column in SEALED:
        for sealed, in rows(f"SELECT {column} FROM {table} WHERE {column} IS NOT NULL"):
            assert json.loads(Fernet(new).decrypt(bytes(sealed)))
    with TestClient(create_app(Settings(**{**CADENCE, "database_url": URL, "profile_key": new}))) as only_new:
        assert only_new.get(NOTE, auth=owner).json() == {"note": TEXT}
    lost = rotate(URL, ProfileVault(old))
    assert lost["browser_workspace_notes.ciphertext"] == (0, 1)


def test_no_encrypted_column_is_left_out_of_key_replacement(client):
    sealed = {(table, column) for table, column in rows(
        """SELECT table_name, column_name FROM information_schema.columns
           WHERE table_schema = 'public' AND column_name IN ('ciphertext', 'secret', 'pending_secret')""")}
    assert sealed == {(table, column) for table, _, column in SEALED}
