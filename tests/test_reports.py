"""Problem reports, the admin inbox, locking by hand and signing out everywhere, against a real PostgreSQL."""
import psycopg
import pytest
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.main import create_app
from tests.auth_testing import CADENCE
from tests.test_cadence_api import (
    URL, account, app, check, client, create_passkey, enrolled, grant, post, pytestmark, scores, session_check,  # noqa: F401
    sign_in, status,
)

REPORTS = "/api/v1/cadence/reports"


@pytest.fixture
def staffed(app):  # noqa: F811
    """The same app with "boss" as its admin."""
    with TestClient(create_app(Settings(**{**CADENCE, "database_url": URL, "admin_usernames": ("boss",)}))) as test_client:
        yield test_client


def report(client, headers, status_code=201, **body):  # noqa: F811
    return post(client, headers, "/reports", {"kind": "wrong_lock", **body}, status_code)


def inbox(client, boss, **params):  # noqa: F811
    response = client.get(REPORTS + "/inbox", auth=boss, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def own(client, headers):  # noqa: F811
    return client.get(REPORTS, auth=headers).json()["reports"]


def test_a_wrong_lock_is_reported_answered_and_read(staffed, scores):  # noqa: F811
    boss, user = enrolled(staffed, "boss"), enrolled(staffed, "eli")
    scores.value = .05
    for seed in range(300, 303):
        check(staffed, user, seed)
    assert status(staffed, user)["restricted"]
    report(staffed, user, cause="keyboard", message="  I got a new keyboard  ")
    assert status(staffed, user)["restricted"], "a report must not unlock anything"
    assert staffed.get(REPORTS, auth=user).status_code == 403, "a locked session can't read earlier reports"

    assert status(staffed, boss)["reports"] == {"admin": True, "replies": 0, "waiting": 1}
    page = inbox(staffed, boss)
    row, = page["reports"]
    assert (page["waiting"], page["wrong_locks"], page["causes"]) == (1, 1, {"keyboard": 1})
    assert row["username"] == "eli" and row["message"] == "I got a new keyboard" and row["confirmed"] is False
    assert row["facts"]["lock"]["reason"] == "behavior"
    assert [item["observation"] for item in row["facts"]["checks"]] == ["suspicious"] * 3
    assert row["facts"]["checks"][0]["score"] == .05 and row["facts"]["rhythm"]["days_old"] == 0

    session_check(staffed, user, "eli")
    report(staffed, user)
    assert inbox(staffed, boss)["reports"][0]["confirmed"] is True

    post(staffed, boss, f"/reports/{row['id']}/answer", {"reply": "Teach it again."})
    assert [item["id"] for item in inbox(staffed, boss, state="done")["reports"]] == [row["id"]]
    assert status(staffed, user)["reports"] == {"admin": False, "replies": 1, "waiting": 0}
    newest, answered = own(staffed, user)
    assert newest["reply"] is None and answered["reply"] == "Teach it again." and answered["new"]
    assert set(answered) == {"id", "kind", "message", "sent_at", "reply", "done_at", "new"}, "no scores for the sender"
    post(staffed, user, "/reports/seen")
    assert status(staffed, user)["reports"]["replies"] == 0 and not own(staffed, user)[1]["new"]


def test_the_inbox_is_for_admins_with_an_open_session(staffed):
    user = enrolled(staffed, "eli")
    report(staffed, user, kind="other", message="hello")
    assert staffed.get(REPORTS + "/inbox", auth=user).status_code == 404
    post(staffed, user, "/reports/1/answer", {"reply": "x"}, 404)
    assert staffed.get(REPORTS + "/inbox").status_code == 401

    boss = account(staffed, "boss")
    assert staffed.get(REPORTS + "/inbox", auth=boss).status_code == 403, "an admin needs a passkey"
    create_passkey(staffed, boss, "boss")
    assert inbox(staffed, boss)["reports"][0]["message"] == "hello"
    post(staffed, boss, "/session/lock")
    assert staffed.get(REPORTS + "/inbox", auth=boss).status_code == 403
    post(staffed, boss, "/reports/1/answer", {"reply": "x"}, 403)
    session_check(staffed, boss, "boss")
    post(staffed, boss, "/reports/999/answer", {"reply": "x"}, 404)


def test_reports_are_private_limited_and_checked(staffed):
    first, second = account(staffed, "eli"), account(staffed, "fay")
    report(staffed, first, 422, kind="other", message="   ")
    report(staffed, first, 422, message="x" * 1001)
    report(staffed, first, 422, kind="praise")
    report(staffed, first, kind="missed", cause="keyboard")
    assert own(staffed, second) == [] and len(own(staffed, first)) == 1
    for _ in range(5):
        report(staffed, first)
    report(staffed, first, 429)
    report(staffed, second)


def test_the_inbox_pages_through_older_reports(staffed):
    boss = enrolled(staffed, "boss")
    for number in range(3):
        report(staffed, boss, message=str(number))
    page = inbox(staffed, boss, limit=2)
    assert [row["message"] for row in page["reports"]] == ["2", "1"]
    older = inbox(staffed, boss, limit=2, before=page["next_cursor"])
    assert [row["message"] for row in older["reports"]] == ["0"] and older["next_cursor"] is None


def test_deleting_a_rhythm_removes_check_results_from_reports(staffed, scores):  # noqa: F811
    user = enrolled(staffed, "eli")
    scores.value = .9
    check(staffed, user, 300)
    report(staffed, user, message="still here")
    post(staffed, user, "/profile/delete", {"grant": grant(staffed, user, "eli", "profile_delete")})
    with psycopg.connect(URL) as connection:
        assert connection.execute("SELECT message, facts FROM session_reports").fetchall() == [("still here", {})]


def test_reports_are_off_without_an_admin(client):  # noqa: F811
    user = account(client, "eli")
    assert status(client, user)["reports"] is None
    report(client, user, 404)
    assert client.get(REPORTS + "/inbox", auth=user).status_code == 404


def test_locking_by_hand_needs_a_passkey_to_open_again(client):  # noqa: F811
    unprotected = account(client, "fay")
    post(client, unprotected, "/session/lock", status=403)
    user = enrolled(client, "eli")
    other = sign_in(client, "eli")
    assert 500 < status(client, user)["idle_lock_in_seconds"] <= 600
    post(client, user, "/session/lock")
    body = status(client, user)
    assert body["restriction_reason"] == "manual" and body["idle_lock_in_seconds"] is None
    assert client.get("/api/v1/cadence/note", auth=user).status_code == 403
    assert not status(client, other)["restricted"]
    assert session_check(client, user, "eli")["restored"] is True


def test_a_lock_by_hand_does_not_replace_the_reason_for_an_earlier_one(client, scores):  # noqa: F811
    user = enrolled(client, "eli")
    scores.value = .05
    for seed in range(300, 303):
        check(client, user, seed)
    post(client, user, "/session/lock")
    assert status(client, user)["restriction_reason"] == "behavior"


def test_signing_out_everywhere_ends_only_that_accounts_sessions(client):  # noqa: F811
    first = account(client, "eli")
    second, bystander = sign_in(client, "eli"), account(client, "fay")
    assert client.post("/api/v1/auth/sessions/end", auth=second).status_code == 204
    for old in (first, second):
        assert client.get("/api/v1/auth/me", auth=old).status_code == 401
    assert client.get("/api/v1/auth/me", auth=bystander).status_code == 200
    assert client.get("/api/v1/auth/me", auth=sign_in(client, "eli")).status_code == 200
