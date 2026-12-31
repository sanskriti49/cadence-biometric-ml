"""Each migration runs once. Against a real PostgreSQL (see test_cadence_api.py)."""
import os

import psycopg
import pytest

from scripts.migrate import LAST_UNTRACKED, MIGRATIONS, migrate

URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="requires an isolated TEST_DATABASE_URL")
FILES = sorted(path.name for path in MIGRATIONS.glob("*.sql"))


@pytest.fixture
def database():
    with psycopg.connect(URL, autocommit=True) as connection:
        connection.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
        yield connection


def untracked(database, last):
    """A database set up before migrations were remembered."""
    for path in sorted(MIGRATIONS.glob("*.sql")):
        if path.name <= last:
            database.execute(path.read_text(encoding="utf-8"))


def test_each_file_runs_once(database):
    assert migrate(database) == FILES
    assert migrate(database) == []


def test_an_existing_database_only_gets_what_is_new(database):
    untracked(database, LAST_UNTRACKED)
    assert migrate(database) == [name for name in FILES if name > LAST_UNTRACKED]
    assert migrate(database) == []


def test_a_half_finished_older_setup_is_completed(database):
    untracked(database, LAST_UNTRACKED)
    # What stopping a deploy between 007 and 009 used to leave behind.
    database.execute((MIGRATIONS / "007_cadence_fail_closed.sql").read_text(encoding="utf-8"))
    assert migrate(database) == FILES
    assert "manual" in database.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                                        "WHERE conname = 'browser_live_sessions_reason_check'").fetchone()[0]


def test_a_failing_file_stops_there_and_is_tried_again(database, tmp_path):
    (tmp_path / "001_good.sql").write_text("BEGIN; CREATE TABLE good (id INT); COMMIT;")
    bad = tmp_path / "002_bad.sql"
    bad.write_text("BEGIN; CREATE TABLE half (id INT); SELECT nonsense; COMMIT;")
    with pytest.raises(psycopg.errors.UndefinedColumn):
        migrate(database, tmp_path)
    assert database.execute("SELECT to_regclass('half')").fetchone() == (None,)
    bad.write_text("CREATE TABLE half (id INT);")
    assert migrate(database, tmp_path) == ["002_bad.sql"]
