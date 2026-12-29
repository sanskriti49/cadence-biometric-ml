"""Password reset and Google sign-in against a real PostgreSQL (set TEST_DATABASE_URL).

Google is replaced at its one network call; passkey signatures are stubbed as in test_cadence_api.
"""
import base64
from hashlib import sha256
import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import psycopg
import pytest
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.main import create_app
from backend.app.services import google
from tests.auth_testing import CADENCE, TEST_JWT_SECRET
from tests.dpop_testing import DPoPAuth
from tests.behavior import windows
from tests.test_cadence_api import (
    MIGRATIONS, PASSWORD, URL, account, app, client, create_passkey, enrolled, grant, post, pytestmark, session_check, sign_in,  # noqa: F401
    status,
)

NEW_PASSWORD = "a brand new password"
RESET = "/api/v1/auth/password/reset"
CLIENT_ID = "cadence-test.apps.googleusercontent.com"


def start_reset(client, name):
    response = client.post(RESET + "/options", json={"username": name})
    assert response.status_code == 200, response.text
    return response.json()


def finish_reset(client, ticket, credential, password=NEW_PASSWORD):
    return client.post(RESET + "/verify", json={
        "ticket": ticket, "credential": {"id": credential, "response": {}}, "password": password})


def login_status(client, name, password):
    return client.post("/api/v1/auth/login", json={"username": name, "password": password}, auth=DPoPAuth()).status_code


def test_reset_with_the_passkey_changes_the_password_and_ends_every_session(client):
    first = account(client, "ana")
    create_passkey(client, first, "ana")
    second = sign_in(client, "ana")
    bystander = account(client, "ben")

    assert finish_reset(client, start_reset(client, "ana")["ticket"], "ana").status_code == 204

    for old in (first, second):
        assert client.get("/api/v1/cadence/status", auth=old).status_code == 401
        assert client.get("/api/v1/auth/me", auth=old).status_code == 401
    assert client.get("/api/v1/auth/me", auth=bystander).status_code == 200
    assert login_status(client, "ana", PASSWORD) == 401
    fresh = sign_in(client, "ana", NEW_PASSWORD)
    assert status(client, fresh)["has_passkey"] is True


def test_reset_needs_the_right_passkey_and_each_ticket_works_once(client):
    create_passkey(client, account(client, "ana"), "ana")
    create_passkey(client, account(client, "mallory"), "mallory")

    ticket = start_reset(client, "ana")["ticket"]
    assert finish_reset(client, ticket, "mallory").status_code == 403
    assert finish_reset(client, ticket, "ana").json()["error"]["code"] == "fresh_proof_required"
    assert finish_reset(client, "not-a-ticket", "ana").status_code == 403
    assert finish_reset(client, start_reset(client, "ana")["ticket"], "ana", "short").status_code == 422
    assert login_status(client, "ana", PASSWORD) == 200


def test_reset_ticket_expires(client, monkeypatch):
    import backend.app.routes.account as account_routes

    create_passkey(client, account(client, "ana"), "ana")
    ticket = start_reset(client, "ana")["ticket"]
    later = time.time() + account_routes.RESET_SECONDS + 1
    monkeypatch.setattr(account_routes, "time", lambda: later)
    assert finish_reset(client, ticket, "ana").json()["error"]["code"] == "fresh_proof_required"


def test_reset_does_not_reveal_which_accounts_exist(client):
    create_passkey(client, account(client, "ana"), "ana")
    account(client, "no-passkey")
    replies = [start_reset(client, name) for name in ("ana", "no-passkey", "nobody")]
    assert {frozenset(reply["options"]) for reply in replies} == {frozenset(replies[0]["options"])}
    assert all(len(reply["options"]["allowCredentials"]) == 1 for reply in replies)
    for name in ("no-passkey", "nobody"):
        repeat = start_reset(client, name)["options"]["allowCredentials"]
        assert repeat == start_reset(client, name)["options"]["allowCredentials"]
        assert finish_reset(client, start_reset(client, name)["ticket"], name).json()["error"]["code"] == "invalid_passkey"


def test_reset_lifts_the_wrong_password_pause(client):
    create_passkey(client, account(client, "ana"), "ana")
    for _ in range(5):
        login_status(client, "ana", "wrong password")
    assert login_status(client, "ana", PASSWORD) == 429
    assert finish_reset(client, start_reset(client, "ana")["ticket"], "ana").status_code == 204
    assert login_status(client, "ana", NEW_PASSWORD) == 200


class Google:
    """Stands in for Google's token endpoint."""

    def __init__(self, monkeypatch):
        self.claims = {}
        self.sent = None
        monkeypatch.setattr(google.httpx, "post", self.exchange)

    def exchange(self, url, *, data, timeout):
        assert url == google.TOKEN_URL
        self.sent = data
        if data["code"] == "bad":
            return httpx.Response(400, json={"error": "invalid_grant"})
        claims = {"iss": "https://accounts.google.com", "aud": CLIENT_ID, "sub": "google-1", "email": "ana.b+x@example.com",
                  "iat": int(time.time()), "exp": int(time.time()) + 3600, "nonce": self.nonce, **self.claims}
        return httpx.Response(200, json={"id_token": jwt.encode(claims, "x" * 32, algorithm="HS256")})

    def start(self, client):
        auth = DPoPAuth()
        response = client.post("/api/v1/auth/google/start", auth=auth)
        assert response.status_code == 200, response.text
        self.query = {name: value for name, (value,) in parse_qs(urlsplit(response.json()["url"]).query).items()}
        self.nonce = self.query["nonce"]
        return auth, self.query["state"]

    def finish(self, client, auth, state, code="good"):
        return client.post("/api/v1/auth/google/finish", json={"code": code, "state": state}, auth=auth)

    def sign_in(self, client):
        auth, state = self.start(client)
        response = self.finish(client, auth, state)
        assert response.status_code == 200, response.text
        auth.token = response.json()["access_token"]
        auth.username = response.json()["username"]
        return auth


@pytest.fixture
def google_client(app, monkeypatch):  # noqa: F811
    with TestClient(create_app(Settings(**{**CADENCE, "database_url": URL, "google_client_id": CLIENT_ID,
                                           "google_client_secret": "test-secret"}))) as test_client:
        test_client.google = Google(monkeypatch)
        yield test_client


def test_google_is_off_until_it_is_configured(client, google_client):
    assert client.get("/api/v1/auth/methods").json() == {"google": False}
    assert client.post("/api/v1/auth/google/start", auth=DPoPAuth()).status_code == 404
    assert google_client.get("/api/v1/auth/methods").json() == {"google": True}
    with pytest.raises(ValueError, match="both"):
        Settings(google_client_id=CLIENT_ID)
    assert "test-secret" not in repr(Settings(google_client_id=CLIENT_ID, google_client_secret="test-secret"))


def test_google_request_uses_pkce_and_asks_for_little(google_client):
    fake = google_client.google
    auth, state = fake.start(google_client)
    assert fake.query["scope"] == "openid email" and fake.query["code_challenge_method"] == "S256"
    assert fake.query["redirect_uri"] == CADENCE["origin"] + "/login/google"
    assert fake.finish(google_client, auth, state).status_code == 200
    challenge = base64.urlsafe_b64encode(sha256(fake.sent["code_verifier"].encode()).digest()).rstrip(b"=").decode()
    assert challenge == fake.query["code_challenge"] and fake.sent["code_verifier"] not in state
    assert "test-secret" not in json.dumps(fake.query)


def test_google_creates_one_account_and_stores_no_email(google_client):
    first = google_client.google.sign_in(google_client)
    again = google_client.google.sign_in(google_client)
    assert first.username == again.username == "ana.b-x"
    with psycopg.connect(URL) as connection:
        rows = connection.execute("SELECT * FROM users").fetchall()
    assert len(rows) == 1 and "example.com" not in str(rows)
    assert login_status(google_client, "ana.b-x", "anything") == 401


def test_google_never_joins_an_existing_account_with_the_same_name(google_client):
    owner = account(google_client, "ana.b-x")
    visitor = google_client.google.sign_in(google_client)
    assert visitor.username.startswith("ana.b-x-")
    ids = [google_client.get("/api/v1/auth/me", auth=auth).json()["id"] for auth in (owner, visitor)]
    assert ids[0] != ids[1]


def test_google_answer_only_works_once_and_only_in_the_browser_that_asked(google_client):
    fake = google_client.google
    auth, state = fake.start(google_client)
    assert fake.finish(google_client, DPoPAuth(), state).status_code == 403
    assert fake.finish(google_client, auth, state).status_code == 403

    auth, state = fake.start(google_client)
    assert fake.finish(google_client, auth, state).status_code == 200
    assert fake.finish(google_client, auth, state).json()["error"]["code"] == "fresh_proof_required"
    assert fake.finish(google_client, *fake.start(google_client), code="bad").status_code == 403
    assert google_client.post("/api/v1/auth/google/start").status_code == 400


@pytest.mark.parametrize("claims", [
    {"aud": "someone-else"}, {"iss": "https://evil.example"}, {"nonce": "other"}, {"exp": 1}, {"sub": ""},
])
def test_google_identity_must_be_meant_for_this_sign_in(google_client, claims):
    google_client.google.claims = claims
    auth, state = google_client.google.start(google_client)
    assert google_client.google.finish(google_client, auth, state).status_code == 403


def test_google_sign_in_starts_locked_once_the_account_has_a_passkey(google_client):
    owner = google_client.google.sign_in(google_client)
    assert status(google_client, owner)["restricted"] is False and status(google_client, owner)["has_password"] is False
    ticket = post(google_client, owner, "/passkey/options", {})["ticket"]
    post(google_client, owner, "/passkey/verify", {"ticket": ticket, "credential": {"id": "key"}})

    post(google_client, owner, "/profile", {
        "grant": grant(google_client, owner, "key", "profile_write"), "consent": True,
        "recordings": [row.model_dump() for row in windows("owner", 6, seconds=1.8)]})

    # Someone at the desk uses a browser that is still signed in to Google.
    visitor = google_client.google.sign_in(google_client)
    body = status(google_client, visitor)
    assert body["restricted"] and body["restriction_reason"] == "sign_in"
    assert google_client.get("/api/v1/cadence/note", auth=visitor).status_code == 403
    assert status(google_client, owner)["restricted"] is False

    assert session_check(google_client, visitor, "key")["verified"]
    assert google_client.get("/api/v1/cadence/note", auth=visitor).status_code == 200


def test_google_only_account_needs_a_recent_sign_in_for_passkey_changes(google_client, monkeypatch):
    import backend.app.routes.cadence as cadence_routes

    owner = google_client.google.sign_in(google_client)
    later = time.time() + cadence_routes.FRESH_SIGN_IN_SECONDS + 5
    monkeypatch.setattr(cadence_routes, "time", lambda: later)
    reply = google_client.post("/api/v1/cadence/passkey/options", json={}, auth=owner)
    assert reply.status_code == 403 and reply.json()["error"]["code"] == "fresh_sign_in_required"


def test_google_only_account_can_set_a_password_with_its_passkey(google_client):
    owner = google_client.google.sign_in(google_client)
    ticket = post(google_client, owner, "/passkey/options", {})["ticket"]
    post(google_client, owner, "/passkey/verify", {"ticket": ticket, "credential": {"id": "key"}})
    assert finish_reset(google_client, start_reset(google_client, owner.username)["ticket"], "key").status_code == 204
    assert status(google_client, sign_in(google_client, owner.username, NEW_PASSWORD))["has_password"] is True


def test_first_passkey_needs_no_repeated_password_right_after_signing_in(client, monkeypatch):
    import backend.app.routes.cadence as cadence_routes

    owner = account(client, "ana")
    options = "/api/v1/cadence/passkey/options"
    assert status(client, owner)["needs_password"] is False
    assert client.post(options, json={"password": "not my password"}, auth=owner).status_code == 401
    assert client.post(options, json={}, auth=owner).status_code == 200
    later = time.time() + cadence_routes.FRESH_SIGN_IN_SECONDS + 5
    monkeypatch.setattr(cadence_routes, "time", lambda: later)
    reply = client.post(options, json={}, auth=owner)
    assert reply.status_code == 403 and reply.json()["error"]["code"] == "password_required"
    assert status(client, owner)["needs_password"] is True


def test_an_account_that_has_been_set_up_always_repeats_its_password(client):
    owner = enrolled(client, "ana")
    assert status(client, owner)["needs_password"] is True
    with psycopg.connect(URL, autocommit=True) as connection:
        connection.execute("DELETE FROM browser_passkeys")
    reply = client.post("/api/v1/cadence/passkey/options", json={}, auth=owner)
    assert reply.status_code == 403 and reply.json()["error"]["code"] == "password_required"


def test_migrations_run_again_over_sessions_locked_for_any_reason(client):
    owner = enrolled(client, "ana")
    user_id = jwt.decode(owner.token, TEST_JWT_SECRET, algorithms=["HS256"])["sub"]
    with psycopg.connect(URL, autocommit=True) as connection:
        for index, reason in enumerate(("behavior", "idle", "account", "liveness", "sign_in")):
            connection.execute(
                """INSERT INTO browser_live_sessions (user_id, session_id, expires_at, pending_since, restriction_reason)
                   VALUES (%s, %s, now() + interval '1 hour', now(), %s)""", (user_id, str(index) * 64, reason))
        connection.execute(
            """INSERT INTO browser_risk_windows (user_id, session_id, bundle_id, revision, observation, quality)
               VALUES (%s, %s, 'x', 1, 'spoof', '{}')""", (user_id, "9" * 64))
        for path in MIGRATIONS:
            connection.execute(path.read_text(encoding="utf-8"))
        with pytest.raises(psycopg.errors.CheckViolation):
            connection.execute("UPDATE browser_live_sessions SET restriction_reason = 'made-up'")
