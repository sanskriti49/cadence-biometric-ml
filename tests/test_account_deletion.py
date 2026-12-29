"""Deleting an account, against a real PostgreSQL: who can, what goes, and what happens when requests collide."""
from concurrent.futures import ThreadPoolExecutor
import threading
import time

import jwt
import psycopg
import pytest

from backend.app.auth.dependencies import CurrentUser, _session_id_from_token
from backend.app.auth.errors import InvalidTokenError
from backend.app.errors import AppError
from tests.auth_testing import TEST_JWT_SECRET
from tests.test_account_access import finish_reset, start_reset  # noqa: F401
from tests.test_cadence_api import (
    PASSWORD, URL, account, app, check, client, create_passkey, enrolled, grant, post, pytestmark, scores,  # noqa: F401
    session_check, sign_in, status,
)
from tests.test_reports import report, staffed  # noqa: F401

DELETE = "/account/delete"


def user_id(headers):
    return jwt.decode(headers.token, TEST_JWT_SECRET, algorithms=["HS256"])["sub"]


def start(client, headers, name, status_code=200, password=PASSWORD):  # noqa: F811
    return post(client, headers, DELETE + "/options", {"username": name, "password": password}, status_code)


def finish(client, headers, ticket, credential, status_code=200):  # noqa: F811
    return post(client, headers, DELETE + "/verify",
                {"ticket": ticket, "credential": {"id": credential, "response": {}}}, status_code)


def remove(client, headers, name):  # noqa: F811
    return finish(client, headers, start(client, headers, name)["ticket"], name)


def code(body):
    return body["error"]["code"]


def account_tables(connection):
    """Every table with a user_id column, found from the live schema so a new one can't be forgotten."""
    return [name for name, in connection.execute(
        "SELECT table_name FROM information_schema.columns "
        "WHERE column_name = 'user_id' AND table_schema = 'public' ORDER BY 1")]


def test_every_table_with_account_data_is_cleared_with_the_account(client):  # noqa: F811
    with psycopg.connect(URL) as connection:
        cascading = {name for name, in connection.execute(
            """SELECT c.conrelid::regclass::text FROM pg_constraint c
               WHERE c.contype = 'f' AND c.confrelid = 'users'::regclass AND c.confdeltype = 'c'""")}
        assert set(account_tables(connection)) <= cascading


def test_deleting_removes_everything_of_that_account_and_nothing_else(staffed, scores):  # noqa: F811
    ana, ben = enrolled(staffed, "ana"), enrolled(staffed, "ben")
    other_session = sign_in(staffed, "ana")
    scores.value = .9
    for person, name in ((ana, "ana"), (ben, "ben")):
        check(staffed, person, 300)
        report(staffed, person, message="hello")
        session_check(staffed, person, name)
    gone, stays = user_id(ana), user_id(ben)
    with psycopg.connect(URL) as connection:
        def rows(owner):
            return {table: connection.execute(f"SELECT count(*) FROM {table} WHERE user_id = %s", (owner,)).fetchone()[0]
                    for table in account_tables(connection)}
        # The admin-free parts of the app are exercised above, so most tables really hold something.
        assert sum(count > 0 for count in rows(gone).values()) >= 8
        kept = rows(stays)
        connection.commit()
        assert remove(staffed, ana, "ana") == {"deleted": True}
        connection.commit()
        assert not any(rows(gone).values())
        assert rows(stays) == kept
        assert connection.execute("SELECT count(*) FROM users WHERE id = %s", (gone,)).fetchone() == (0,)
    for session in (ana, other_session):
        assert staffed.get("/api/v1/auth/me", auth=session).status_code == 401
        assert staffed.get("/api/v1/cadence/status", auth=session).status_code == 401
    assert status(staffed, ben)["has_passkey"]


def test_a_new_account_with_the_old_name_starts_empty(client):  # noqa: F811
    old = enrolled(client, "ana")
    remove(client, old, "ana")
    fresh = account(client, "ana")
    body = status(client, fresh)
    assert user_id(fresh) != user_id(old) and not body["has_passkey"] and body["revision"] is None
    assert client.get("/api/v1/auth/me", auth=old).status_code == 401
    create_passkey(client, fresh, "ana")


@pytest.mark.parametrize("name, password, status_code, expected", [
    ("Ana", PASSWORD, 422, "username_mismatch"), ("ana ", PASSWORD, 422, "username_mismatch"),
    ("ana", "wrong password", 401, "invalid_confirmation_password"), ("ana", None, 403, "password_required")])
def test_the_username_and_password_come_first(client, name, password, status_code, expected):  # noqa: F811
    ana = enrolled(client, "ana")
    assert code(start(client, ana, name, status_code, password)) == expected
    assert status(client, ana)["has_passkey"]


def test_password_guesses_run_out(client):  # noqa: F811
    ana = enrolled(client, "ana")
    for _ in range(5):
        start(client, ana, "ana", 401, "wrong password")
    assert code(start(client, ana, "ana", 429)) == "rate_limited"


def test_the_password_alone_is_not_enough(client):  # noqa: F811
    ana = enrolled(client, "ana")
    create_passkey(client, account(client, "mallory"), "mallory")
    ticket = start(client, ana, "ana")["ticket"]
    assert code(finish(client, ana, ticket, "mallory", 403)) == "invalid_passkey"
    assert code(finish(client, ana, ticket, "ana", 403)) == "fresh_proof_required", "a failed try burns the ticket"
    ticket = start(client, ana, "ana")["ticket"]
    response = client.post("/api/v1/cadence" + DELETE + "/verify", auth=ana, json={"ticket": ticket})
    assert response.status_code == 403, "leaving the passkey out must not skip it"
    assert status(client, ana)["has_passkey"]


def test_a_ticket_belongs_to_one_session_and_one_purpose(client):  # noqa: F811
    ana = enrolled(client, "ana")
    second, stranger = sign_in(client, "ana"), enrolled(client, "ben")
    ticket = start(client, ana, "ana")["ticket"]
    for thief, name in ((second, "ana"), (stranger, "ben")):
        assert code(finish(client, thief, ticket, name, 403)) == "fresh_proof_required"
    other = post(client, ana, "/step-up/profile_delete/options")["ticket"]
    assert code(finish(client, ana, other, "ana", 403)) == "fresh_proof_required"
    assert code(finish(client, ana, grant(client, ana, "ana", "profile_delete"), "ana", 403)) == "fresh_proof_required"
    ticket = start(client, ana, "ana")["ticket"]
    post(client, ana, "/step-up/profile_delete/verify", {"ticket": ticket, "credential": {"id": "ana"}}, 403)
    post(client, ana, "/step-up/account_delete/options", status=422)
    assert status(client, ana)["has_passkey"]


def test_an_expired_ticket_does_nothing(client):  # noqa: F811
    ana = enrolled(client, "ana")
    ticket = start(client, ana, "ana")["ticket"]
    with psycopg.connect(URL) as connection:
        connection.execute("UPDATE browser_tokens SET expires_at = now() - interval '1 second'")
    assert code(finish(client, ana, ticket, "ana", 403)) == "fresh_proof_required"


def test_a_locked_session_cannot_delete_even_mid_way(client):  # noqa: F811
    ana = enrolled(client, "ana")
    ticket = start(client, ana, "ana")["ticket"]
    post(client, ana, "/session/lock")
    assert code(finish(client, ana, ticket, "ana", 403)) == "session_step_up_required"
    assert code(start(client, ana, "ana", 403)) == "session_step_up_required"
    session_check(client, ana, "ana")
    remove(client, ana, "ana")


def test_a_reset_or_new_passkey_mid_way_cancels_the_delete(client):  # noqa: F811
    ana = enrolled(client, "ana")
    ticket = start(client, ana, "ana")["ticket"]
    with psycopg.connect(URL) as connection:
        connection.execute("UPDATE browser_passkeys SET credential_id = 'replaced' WHERE user_id = %s", (user_id(ana),))
    assert code(finish(client, ana, ticket, "ana", 409)) == "passkey_changed"
    with psycopg.connect(URL) as connection:
        connection.execute("UPDATE browser_passkeys SET credential_id = 'ana' WHERE user_id = %s", (user_id(ana),))
    ticket = start(client, ana, "ana")["ticket"]
    assert finish_reset(client, start_reset(client, "ana")["ticket"], "ana").status_code == 204
    finish(client, ana, ticket, "ana", 401)
    assert client.get("/api/v1/auth/me", auth=sign_in(client, "ana", "a brand new password")).status_code == 200


def test_an_account_without_a_passkey_uses_its_password(client):  # noqa: F811
    ana = account(client, "ana")
    start(client, ana, "ana", 401, "wrong password")
    reply = start(client, ana, "ana")
    assert reply["options"] is None
    create_passkey(client, ana, "ana")
    response = client.post("/api/v1/cadence" + DELETE + "/verify", auth=ana, json={"ticket": reply["ticket"]})
    assert code(response.json()) == "passkey_changed", "a passkey added meanwhile must be asked for"

    ben = account(client, "ben")
    ticket = start(client, ben, "ben")["ticket"]
    assert post(client, ben, DELETE + "/verify", {"ticket": ticket}) == {"deleted": True}


def test_a_google_account_needs_a_recent_sign_in(client):  # noqa: F811
    ana = account(client, "ana")
    with psycopg.connect(URL) as connection:
        connection.execute("UPDATE users SET password_hash = '' WHERE username = 'ana'")
    assert post(client, ana, DELETE + "/options", {"username": "ana"})["options"] is None
    claims = jwt.decode(ana.token, TEST_JWT_SECRET, algorithms=["HS256"])
    ana.token = jwt.encode({**claims, "iat": claims["iat"] - 700}, TEST_JWT_SECRET, algorithm="HS256",
                           headers={key: value for key, value in jwt.get_unverified_header(ana.token).items()})
    assert code(post(client, ana, DELETE + "/options", {"username": "ana"}, 403)) == "fresh_sign_in_required"


def test_an_admin_name_is_never_freed(staffed):  # noqa: F811
    boss = enrolled(staffed, "boss")
    assert code(start(staffed, boss, "boss", 409)) == "admin_account"
    assert code(finish(staffed, boss, "x" * 43, "boss", 409)) == "admin_account"


def test_a_failure_half_way_deletes_nothing(client):  # noqa: F811
    ana = enrolled(client, "ana")
    ticket = start(client, ana, "ana")["ticket"]
    with psycopg.connect(URL) as connection:
        connection.execute("""CREATE FUNCTION refuse() RETURNS trigger LANGUAGE plpgsql AS
                              $$ BEGIN RAISE EXCEPTION 'no'; END $$""")
        connection.execute("CREATE TRIGGER refuse BEFORE DELETE ON browser_profiles FOR EACH ROW EXECUTE FUNCTION refuse()")
    finish(client, ana, ticket, "ana", 503)
    body = status(client, ana)
    assert body["has_passkey"] and body["revision"] and body["recovery_codes_left"] == 8


def test_deleting_waits_for_work_in_progress_then_stops_new_work(client):  # noqa: F811
    ana = enrolled(client, "ana")
    ticket = start(client, ana, "ana")["ticket"]
    writer = psycopg.connect(URL)
    writer.execute("SELECT 1 FROM users WHERE id = %s FOR KEY SHARE", (user_id(ana),))
    writer.execute("INSERT INTO browser_step_up_events (user_id, session_id, outcome) VALUES (%s, 'x', 'failed')", (user_id(ana),))
    done = threading.Event()
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(lambda: (finish(client, ana, ticket, "ana"), done.set()))
        assert not done.wait(.7), "the delete must wait for a request that is still writing"
        writer.commit()
        future.result(timeout=10)
    writer.close()
    with psycopg.connect(URL) as connection:
        assert connection.execute("SELECT count(*) FROM browser_step_up_events").fetchone() == (0,)


def test_a_long_running_request_makes_the_delete_give_up_cleanly(client):  # noqa: F811
    ana = enrolled(client, "ana")
    ticket = start(client, ana, "ana")["ticket"]
    with psycopg.connect(URL) as writer:
        writer.execute("SELECT 1 FROM users WHERE id = %s FOR KEY SHARE", (user_id(ana),))
        assert code(finish(client, ana, ticket, "ana", 503)) == "account_busy"
    remove(client, ana, "ana")


def test_two_sessions_deleting_at_once_and_a_busy_third(client):  # noqa: F811
    """No deadlock and no server error: one delete wins, and everyone else is signed out."""
    sessions = [enrolled(client, "ana"), sign_in(client, "ana")]
    busy = sign_in(client, "ana")
    tickets = [start(client, session, "ana")["ticket"] for session in sessions]
    stop = time.time() + 6

    def delete(session, ticket):
        return client.post("/api/v1/cadence" + DELETE + "/verify", auth=session, json={
            "ticket": ticket, "credential": {"id": "ana", "response": {}}}).status_code

    def work():
        seen = set()
        while time.time() < stop:
            seen.add(client.post("/api/v1/cadence/window/options", auth=busy).status_code)
            seen.add(client.get("/api/v1/cadence/status", auth=busy).status_code)
            if 401 in seen:
                break
        return seen

    with ThreadPoolExecutor(3) as pool:
        worker = pool.submit(work)
        time.sleep(.3)
        results = sorted(pool.map(delete, sessions, tickets))
        seen = worker.result(timeout=20)
    # The loser is signed out (401), or its passkey count moved first (409).
    assert results[0] == 200 and results[1] in (401, 409)
    assert 401 in seen and seen <= {200, 401, 429}


def signed_in(headers, name):
    """The account as a request sees it once past sign-in checks, to act as one that was already under way."""
    claims = jwt.decode(headers.token, TEST_JWT_SECRET, algorithms=["HS256"])
    return CurrentUser(id=claims["sub"], username=name, session_id=_session_id_from_token(headers.token),
                       expires_at=claims["exp"], issued_at=claims["iat"], jkt=claims["cnf"]["jkt"])


def test_a_passkey_added_at_the_last_moment_stops_the_delete(client):  # noqa: F811
    ana = account(client, "ana")
    create_passkey(client, ana, "ana")
    with pytest.raises(AppError) as refused:
        client.app.state.cadence.store.delete_account(signed_in(ana, "ana"), None)
    assert refused.value.code == "passkey_changed" and status(client, ana)["has_passkey"]


def test_a_request_already_under_way_is_signed_out_not_broken(client):  # noqa: F811
    ana = enrolled(client, "ana")
    user, store = signed_in(ana, "ana"), client.app.state.cadence.store
    remove(client, ana, "ana")
    for late in (lambda: store.activity(user), lambda: store.issue_capture(user), lambda: store.lock(user),
                 lambda: store.rate(user, "late", 5, 60), lambda: store.delete_account(user, None)):
        with pytest.raises(InvalidTokenError):
            late()
    client.app.state.user_repository.revoke_session(user.id, user.session_id, user.expires_at)
    with psycopg.connect(URL) as connection:
        assert connection.execute("SELECT count(*) FROM revoked_auth_sessions").fetchone() == (0,)
