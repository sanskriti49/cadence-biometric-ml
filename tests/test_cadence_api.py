"""Cadence API against a real PostgreSQL (set TEST_DATABASE_URL to an isolated, disposable database).

WebAuthn signature checks are replaced by stubs here. They are library code
(py_webauthn) and are exercised for real by scripts/e2e_smoke.py with a
virtual authenticator. Everything else (tickets, grants, restrictions,
evidence freshness, encryption, scoring) is real.
"""
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import secrets
from types import SimpleNamespace

import jwt
import psycopg
import pytest
from backend.app.auth.dependencies import _session_id_from_token
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.main import create_app
import backend.app.repositories.cadence as cadence_repository
import backend.app.routes.cadence as cadence_routes
from ml.cadence.scoring import WindowScore
from tests.auth_testing import CADENCE, TEST_JWT_SECRET
from tests.dpop_testing import DPoPAuth, DPoPKey, sign_in as dpop_sign_in
from tests.behavior import window, windows

URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="requires an isolated TEST_DATABASE_URL")
PASSWORD = "correct horse battery staple"
MIGRATIONS = sorted((Path(__file__).parents[1] / "db" / "migrations").glob("*.sql"))


def reset_database():
    with psycopg.connect(URL, autocommit=True) as connection:
        connection.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
        for path in MIGRATIONS:
            connection.execute(path.read_text(encoding="utf-8"))
        for path in MIGRATIONS:
            connection.execute(path.read_text(encoding="utf-8"))


@pytest.fixture
def app(monkeypatch):
    reset_database()
    monkeypatch.setattr(cadence_repository, "MIN_WINDOW_SECONDS", 0)
    monkeypatch.setattr(cadence_routes, "verify_registration_response",
                        lambda credential, **_: SimpleNamespace(credential_id=credential["id"].encode(),
                                                                credential_public_key=b"key", sign_count=0))
    monkeypatch.setattr(cadence_routes, "verify_authentication_response",
                        lambda credential, credential_current_sign_count, **_: SimpleNamespace(
                            credential_id=credential["id"].encode(),
                            new_sign_count=credential_current_sign_count + 1))
    return create_app(Settings(**{**CADENCE, "database_url": URL}))


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


class Scores:
    """Replace the model score with a fixed value to drive session decisions deterministically."""

    def __init__(self, monkeypatch):
        self.value = None
        real = cadence_routes.score

        def fake(model, profile, recording):
            result = real(model, profile, recording)
            if self.value is None:
                return result
            return WindowScore(self.value, result.quality, result.modalities, result.vectors)

        monkeypatch.setattr(cadence_routes, "score", fake)


@pytest.fixture
def scores(monkeypatch):
    return Scores(monkeypatch)


def sign_in(client, name, password=PASSWORD):
    """A fresh key pair and a token bound to it: the credentials of one browser session."""
    return dpop_sign_in(client, name, password)


def account(client, name):
    assert client.post("/api/v1/auth/register", json={"username": name, "password": PASSWORD}).status_code == 201
    return sign_in(client, name)


def test_activity_history_is_account_scoped_filterable_and_paginated(client):
    first = account(client, "activity-owner")
    current = sign_in(client, "activity-owner")
    stranger = account(client, "activity-other")
    path = "/api/v1/cadence/activity/history"
    assert client.get(path).status_code == 401
    now = datetime.now(timezone.utc)

    def add_check(connection, headers, at, outcome, quality='{}'):
        token = headers.token
        user_id = jwt.decode(token, TEST_JWT_SECRET, algorithms=["HS256"])["sub"]
        return str(connection.execute(
            """INSERT INTO browser_risk_windows
               (user_id, session_id, bundle_id, revision, observation, quality, received_at)
               VALUES (%s, %s, 'activity-test', 1, %s, %s::jsonb, %s) RETURNING id""",
            (user_id, _session_id_from_token(token), outcome, quality, at),
        ).fetchone()[0])

    with psycopg.connect(URL) as connection:
        old_login_id = add_check(connection, first, now, "uncertain")
        current_id = add_check(connection, current, now, "genuine_like",
                               '{"modalities":{"keyboard":{"score":0.78}},"key_pairs":11}')
        old_check_id = add_check(connection, first, now - timedelta(days=8), "suspicious")
        add_check(connection, first, now - timedelta(days=31), "insufficient")
        stranger_id = add_check(connection, stranger, now, "suspicious")

    def history(**params):
        response = client.get(path, auth=current, params=params)
        assert response.status_code == 200, response.text
        return response.json()

    page = history(limit=1)
    assert page["summary"] == {"total": 2, "outcomes": {"genuine_like": 1, "uncertain": 1}}
    assert page["next_cursor"] == current_id
    check, = page["checks"]
    assert check["current_session"] and check["modalities"] == {"keyboard": {"score": 0.78}}
    assert set(check) == {"id", "recorded_at", "observation", "current_session", "session_ref", "modalities"}
    assert check["session_ref"] not in _session_id_from_token(current.token)

    page_two = history(limit=1, before=page["next_cursor"])
    other, = page_two["checks"]
    assert other["id"] == old_login_id and not other["current_session"]
    assert page_two["next_cursor"] is None
    assert [row["id"] for row in history(session="current")["checks"]] == [current_id]
    assert history(outcome="uncertain")["summary"] == page["summary"]
    assert [row["id"] for row in history(outcome="uncertain")["checks"]] == [old_login_id]
    assert [row["id"] for row in history(range="30d", outcome="suspicious")["checks"]] == [old_check_id]
    assert history(range="all")["summary"]["total"] == 4
    assert client.get(path, auth=current, params={"before": stranger_id}).status_code == 400
    assert client.get(path, auth=current, params={"limit": 61}).status_code == 422
    assert client.post("/api/v1/auth/logout", auth=current).status_code == 204
    assert client.get(path, auth=current).status_code == 401


def post(client, headers, path, body=None, status=200):
    response = client.post("/api/v1/cadence" + path, auth=headers, json=body)
    assert response.status_code == status, response.text
    return response.json()


def create_passkey(client, headers, name):
    ticket = post(client, headers, "/passkey/options", {"password": PASSWORD})["ticket"]
    return post(client, headers, "/passkey/verify", {"ticket": ticket, "credential": {"id": name}})


def grant(client, headers, name, purpose):
    ticket = post(client, headers, f"/step-up/{purpose}/options")["ticket"]
    return post(client, headers, f"/step-up/{purpose}/verify",
                {"ticket": ticket, "credential": {"id": name, "response": {}}})["grant"]


def session_check(client, headers, name):
    ticket = post(client, headers, "/session-check/options")["ticket"]
    return post(client, headers, "/session-check/verify", {"ticket": ticket, "credential": {"id": name, "response": {}}})


def enrolled(client, name):
    headers = account(client, name)
    create_passkey(client, headers, name)
    recordings = [row.model_dump() for row in windows("owner", 6, seconds=1.8)]
    post(client, headers, "/profile", {"grant": grant(client, headers, name, "profile_write"),
                                       "recordings": recordings, "consent": True})
    return headers


def check(client, headers, seed, style="owner", status=200):
    ticket = post(client, headers, "/window/options")["ticket"]
    return post(client, headers, "/window", {"ticket": ticket, "consent": True,
                                             "recording": window(style, seed, seconds=1.8).model_dump()}, status)


def status(client, headers):
    response = client.get("/api/v1/cadence/status", auth=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_setup_issues_recovery_codes_once_and_requires_a_passkey_grant(client):
    headers = account(client, "ana")
    assert status(client, headers)["has_passkey"] is False
    codes = create_passkey(client, headers, "ana")["recovery_codes"]
    assert len(codes) == 8 and len(set(codes)) == 8
    post(client, headers, "/passkey/options", {"password": PASSWORD}, 409)
    recordings = [row.model_dump() for row in windows("owner", 6, seconds=1.8)]
    post(client, headers, "/profile", {"grant": "x" * 43, "recordings": recordings, "consent": True}, 403)
    result = post(client, headers, "/profile", {"grant": grant(client, headers, "ana", "profile_write"),
                                                "recordings": recordings, "consent": True})
    assert result["inputs"] == {"keyboard": True, "pointer": True}
    body = status(client, headers)
    assert body["revision"] == result["revision"] and body["recovery_codes_left"] == 8
    assert body["restricted"] is False


def test_enrollment_without_enough_typing_is_rejected(client):
    headers = account(client, "ben")
    create_passkey(client, headers, "ben")
    recordings = [row.model_dump() for row in windows("owner", 6, keys=0, seconds=1.8)]
    response = client.post("/api/v1/cadence/profile", auth=headers, json={
        "grant": grant(client, headers, "ben", "profile_write"), "recordings": recordings, "consent": True})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "insufficient_evidence"


def test_real_scoring_window_round_trip(client):
    headers = enrolled(client, "cai")
    result = check(client, headers, 100)
    assert result["observation"] in {"genuine_like", "uncertain", "suspicious"}
    assert set(result["quality"]) >= {"keyboard", "pointer", "key_pairs", "pointer_moves"}
    assert "score" not in result and "modalities" not in result
    activity = client.get("/api/v1/cadence/activity", auth=headers).json()
    assert len(activity["checks"]) == 1 and "score" not in activity["checks"][0]


def test_session_verification_and_fresh_behavior_do_not_authorize_a_save(client, scores):
    headers = enrolled(client, "dee")
    assert session_check(client, headers, "dee") == {"verified": True, "restored": False}
    assert status(client, headers)["evidence_fresh"] is False
    for evidence_available in (False, True):
        if evidence_available:
            scores.value = .9
            check(client, headers, 200)
            assert status(client, headers)["evidence_fresh"] is True
        response = client.post("/api/v1/cadence/note", auth=headers, json={"note": "protected"})
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "fresh_passkey_required"


def test_sustained_mismatch_restricts_only_the_submitting_session(client, scores):
    owner = enrolled(client, "eli")
    other = sign_in(client, "eli")
    scores.value = .05
    states = [check(client, other, seed)["risk"] for seed in range(300, 303)]
    assert states[-1] == "suspicious"
    body = status(client, other)
    assert body["restricted"] and body["restriction_reason"] == "behavior"
    assert client.get("/api/v1/cadence/note", auth=other).status_code == 403
    assert not status(client, owner)["restricted"]
    assert session_check(client, other, "eli")["restored"] is True
    assert not status(client, other)["restricted"]


def rewind(seconds):
    """Move everything recorded so far into the past, as if the person had paused."""
    with psycopg.connect(URL) as connection:
        connection.execute("""UPDATE browser_risk_windows SET received_at = received_at - make_interval(secs => %(s)s),
            captured_from = captured_from - make_interval(secs => %(s)s),
            captured_until = captured_until - make_interval(secs => %(s)s)""", {"s": seconds})
        connection.execute("""UPDATE browser_live_sessions SET
            verified_at = verified_at - make_interval(secs => %(s)s),
            last_window_at = last_window_at - make_interval(secs => %(s)s),
            last_capture_end = last_capture_end - make_interval(secs => %(s)s),
            last_evidence_at = last_evidence_at - make_interval(secs => %(s)s)""", {"s": seconds})


def test_an_intruder_who_works_in_slow_bursts_is_restricted(client, scores):
    headers = enrolled(client, "slowburst")
    scores.value = .05
    assert check(client, headers, 350)["restricted"] is False
    rewind(240)
    assert check(client, headers, 351)["restricted"] is False
    rewind(240)
    result = check(client, headers, 352)
    assert result["restricted"] and result["restriction_reason"] == "behavior"


def test_input_that_looks_like_someone_else_does_not_hold_off_the_idle_limit(client, scores):
    headers = enrolled(client, "idlehold")

    def last_evidence():
        with psycopg.connect(URL) as connection:
            return connection.execute("SELECT max(last_evidence_at) FROM browser_live_sessions").fetchone()[0]

    before = last_evidence()
    scores.value = .05
    check(client, headers, 360)
    assert last_evidence() == before
    scores.value = .9
    check(client, headers, 361)
    assert last_evidence() > before


def test_a_single_low_window_does_not_restrict(client, scores):
    headers = enrolled(client, "fay")
    for seed, value in enumerate((.9, .05, .9, .9)):
        scores.value = value
        check(client, headers, 400 + seed)
    assert status(client, headers)["restricted"] is False


def test_idle_session_is_restricted(client):
    enrolled(client, "gus")
    user_id = client.get("/api/v1/auth/me", auth=sign_in(client, "gus")).json()["id"]
    issued = datetime.now(timezone.utc) - timedelta(hours=2)
    key = DPoPKey()
    token = jwt.encode({"sub": user_id, "iat": issued, "exp": issued + timedelta(hours=8),
                        "cnf": {"jkt": key.jkt}}, TEST_JWT_SECRET,
                       algorithm="HS256", headers={"nonce": secrets.token_urlsafe(18)})
    body = status(client, DPoPAuth(key, token))
    assert body["restricted"] and body["restriction_reason"] == "idle"


def test_recovery_code_replaces_a_lost_passkey_without_lifting_a_restriction(client, scores):
    headers = account(client, "hal")
    codes = create_passkey(client, headers, "hal")["recovery_codes"]
    recordings = [row.model_dump() for row in windows("owner", 6, seconds=1.8)]
    post(client, headers, "/profile", {"grant": grant(client, headers, "hal", "profile_write"),
                                       "recordings": recordings, "consent": True})
    scores.value = .05
    for seed in range(500, 503):
        check(client, headers, seed)
    post(client, headers, "/passkey/recover", {"password": PASSWORD, "code": "WRONG-CODE-1"}, 403)
    post(client, headers, "/passkey/recover", {"password": PASSWORD, "code": codes[3]})
    body = status(client, headers)
    assert body["has_passkey"] is False and body["restricted"] is True
    create_passkey(client, headers, "hal-new-device")
    assert session_check(client, headers, "hal-new-device")["restored"] is True
    assert status(client, headers)["restricted"] is False


def test_recovery_flow_end_to_end(client):
    headers = account(client, "ivy")
    codes = create_passkey(client, headers, "ivy")["recovery_codes"]
    post(client, headers, "/passkey/recover", {"password": "wrong password!!", "code": codes[0]}, 401)
    post(client, headers, "/passkey/recover", {"password": PASSWORD, "code": codes[0].lower()})
    body = status(client, headers)
    assert body["has_passkey"] is False and body["recovery_codes_left"] == 0
    post(client, headers, "/passkey/recover", {"password": PASSWORD, "code": codes[1]}, 403)
    assert len(create_passkey(client, headers, "ivy-new")["recovery_codes"]) == 8


def test_sign_in_is_throttled_per_username(client):
    account(client, "joe")
    for _ in range(5):
        assert client.post("/api/v1/auth/login", json={"username": "joe", "password": "not it at all"},
                           auth=DPoPAuth()).status_code == 401
    blocked = client.post("/api/v1/auth/login", json={"username": "joe", "password": PASSWORD}, auth=DPoPAuth())
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) > 0
    assert client.post("/api/v1/auth/login", json={"username": "someone-else", "password": "x" * 9},
                       auth=DPoPAuth()).status_code == 401


def test_logout_revokes_cadence_access(client):
    headers = enrolled(client, "kit")
    assert client.post("/api/v1/auth/logout", auth=headers).status_code == 204
    assert client.get("/api/v1/cadence/status", auth=headers).status_code == 401


def test_owner_study_ends_at_restriction_before_unlock(client, scores):
    enrolled(client, "solo")
    enrolled(client, "otheruser")
    research = create_app(Settings(**{**CADENCE, "database_url": URL, "research_mode": True}))
    with TestClient(research) as study:
        headers = sign_in(study, "solo")
        url = "/api/v1/cadence/study/solo"
        context = {"pace": "slow", "task": "editing"}
        post(study, headers, "/study/solo", {"consent": True, **context})
        assert study.get(url, auth=headers).json() == []
        for seed, value in enumerate([.1, .8, .8, .1, .8, .1], 700):
            scores.value = value
            result = check(study, headers, seed)
        assert result["restricted"]
        assert study.get(url, auth=headers).status_code == 403
        assert session_check(study, headers, "solo")["restored"]
        export = post(study, headers, "/study/export")
        assert export["ended_at"] == result["recorded_at"]
        assert [event["outcome"] for event in export["step_ups"]] == ["required"]
        assert len(export["windows"]) == 6
        assert export["solo"] == context
        row, = study.get(url, auth=headers).json()
        assert row["pace"] == "slow" and row["task"] == "editing"
        assert row["scored"] == row["windows"] == 6
        assert row["different"] == 3 and row["restriction"] == "behavior"
        assert study.get(url, auth=sign_in(study, "otheruser")).json() == []
        fresh = sign_in(study, "solo")
        assert study.get(url, auth=fresh).json() == [row]
        post(study, headers, "/study/withdraw")
        assert study.get(url, auth=fresh).json() == []


def test_solo_comparison_keeps_only_recent_matching_runs(client, scores):
    enrolled(client, "week")
    research = create_app(Settings(**{**CADENCE, "database_url": URL, "research_mode": True}))
    url = "/api/v1/cadence/study/solo"
    with TestClient(research) as study:
        for i, pace in enumerate(["usual", "fast"]):
            headers = sign_in(study, "week")
            post(study, headers, "/study/solo", {"consent": True, "pace": pace, "task": "writing"})
            scores.value = .9 if i == 0 else .1
            check(study, headers, 810 + i)
            post(study, headers, "/study/finish")
            if i == 0:
                with psycopg.connect(URL) as connection:
                    connection.execute("""UPDATE browser_takeover_runs
                        SET started_at = started_at - interval '1 day', ended_at = ended_at - interval '1 day'""")
                    connection.execute("""UPDATE browser_risk_windows SET received_at = received_at - interval '1 day',
                        captured_from = captured_from - interval '1 day', captured_until = captured_until - interval '1 day'""")
        rows = study.get(url, auth=headers).json()
        assert [(r["pace"], r["scored"], r["different"]) for r in rows] == [("fast", 1, 1), ("usual", 1, 0)]
        with psycopg.connect(URL) as connection:
            connection.execute("UPDATE browser_takeover_runs SET started_at = started_at - interval '8 days' "
                               "WHERE assignment->'solo'->>'pace' = 'usual'")
        assert study.get(url, auth=headers).json() == rows[:1]
        with psycopg.connect(URL) as connection:
            connection.execute("UPDATE browser_profiles SET revision = revision + 1")
        assert study.get(url, auth=headers).json() == []


def test_research_routes_only_exist_in_research_mode(client, monkeypatch, scores):
    headers = enrolled(client, "lee")
    assert client.get("/api/v1/cadence/study", auth=headers).status_code == 404
    research = create_app(Settings(**{**CADENCE, "database_url": URL, "research_mode": True}))
    with TestClient(research) as study_client:
        headers = sign_in(study_client, "lee")
        assert study_client.post("/api/v1/cadence/study/start", auth=headers, json={
            "consent": True, "owner": "p-lee1", "takeover_actor": "p-max2", "split": "test"}).status_code == 200
        scores.value = .9
        for seed in range(600, 602):
            check(study_client, headers, seed)
        assert study_client.post("/api/v1/cadence/study/handover", auth=headers).status_code == 200
        assert study_client.post("/api/v1/cadence/study/finish", auth=headers).status_code == 200
        export = study_client.post("/api/v1/cadence/study/export", auth=headers).json()
        assert export["schema"] == "cadence-takeover-v1" and len(export["windows"]) == 2
        assert "recording" not in str(export)
