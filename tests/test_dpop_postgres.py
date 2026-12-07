"""DPoP against a real PostgreSQL (set TEST_DATABASE_URL to an isolated, disposable database).

* replay protection is atomic under concurrency, at the repository and at the HTTP level;
* used proofs are retained only until their nonce expires, and purged in bounded batches;
* every authenticated route refuses a stolen token, with no proof or with someone else's key;
* a new sign-in with a new key does not lift an account-level restriction.
"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
import secrets
import threading
import time

import psycopg
import pytest
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.main import create_app
from backend.app.repositories import postgres_user_repository
from backend.app.repositories.postgres_user_repository import PostgresUserRepository
from tests.auth_testing import CADENCE
from tests.dpop_testing import DPoPAuth, DPoPKey
from tests.test_cadence_api import (
    PASSWORD, Scores, account, check, enrolled, reset_database, session_check, sign_in, status,
)

URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="requires an isolated TEST_DATABASE_URL")


@pytest.fixture
def app(monkeypatch):
    reset_database()
    import backend.app.repositories.cadence as cadence_repository
    import backend.app.routes.cadence as cadence_routes
    from types import SimpleNamespace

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


@pytest.fixture
def repository():
    reset_database()
    repo = PostgresUserRepository(URL, max_pool_size=16)
    yield repo
    repo.close()


def rows(sql, *params):
    with psycopg.connect(URL, autocommit=True) as connection:
        return connection.execute(sql, params).fetchall()


def test_migration_creates_the_replay_table():
    reset_database()  # applies every migration twice: they must stay idempotent
    columns = dict(rows("SELECT column_name, data_type FROM information_schema.columns "
                        "WHERE table_name = 'dpop_proof_jtis'"))
    assert columns == {"digest": "bytea", "expires_at": "timestamp with time zone"}
    with pytest.raises(psycopg.errors.CheckViolation):
        rows("INSERT INTO dpop_proof_jtis VALUES ('\\x00'::bytea, now())")


def test_concurrent_claims_of_one_proof_have_exactly_one_winner(repository):
    until = int(time.time()) + 600
    for _ in range(5):
        digest = secrets.token_bytes(32)
        barrier = threading.Barrier(32)

        def claim():
            barrier.wait()
            return repository.claim_dpop_proof(digest, until)

        with ThreadPoolExecutor(32) as pool:
            results = list(pool.map(lambda _: claim(), range(32)))
        assert results.count(True) == 1 and results.count(False) == 31


def test_distinct_proofs_do_not_interfere(repository):
    until = int(time.time()) + 600
    digests = [secrets.token_bytes(32) for _ in range(64)]
    with ThreadPoolExecutor(16) as pool:
        assert all(pool.map(lambda digest: repository.claim_dpop_proof(digest, until), digests))


def test_expired_entries_are_reusable_and_purged_in_bounded_batches(repository, monkeypatch):
    now = int(time.time())
    expired = [secrets.token_bytes(32) for _ in range(30)]
    live = secrets.token_bytes(32)
    for digest in expired:
        assert repository.claim_dpop_proof(digest, now - 10)
    assert repository.claim_dpop_proof(live, now + 600)
    # An entry whose proof can no longer validate (nonce expired) may be claimed again.
    assert repository.claim_dpop_proof(expired[0], now + 600)
    assert repository.claim_dpop_proof(live, now + 600) is False

    monkeypatch.setattr(postgres_user_repository, "PURGE_BATCH", 10)
    repository._proof_claims = postgres_user_repository.PURGE_EVERY - 1
    assert repository.claim_dpop_proof(secrets.token_bytes(32), now + 600)  # triggers one bounded purge
    assert rows("SELECT count(*) FROM dpop_proof_jtis WHERE expires_at <= now()")[0][0] == 29 - 10
    assert rows("SELECT count(*) FROM dpop_proof_jtis WHERE digest = %s", live)[0][0] == 1


def test_prune_script_removes_expired_proofs(repository):
    from scripts.prune_expired import prune_dpop_proofs

    repository.claim_dpop_proof(secrets.token_bytes(32), int(time.time()) - 1)
    repository.claim_dpop_proof(secrets.token_bytes(32), int(time.time()) + 600)
    with psycopg.connect(URL) as connection:
        assert prune_dpop_proofs(connection) == 1
    assert rows("SELECT count(*) FROM dpop_proof_jtis")[0][0] == 1


def test_purge_skips_a_row_being_renewed(repository):
    now = int(time.time())
    renewed, other = secrets.token_bytes(32), secrets.token_bytes(32)
    assert repository.claim_dpop_proof(renewed, now - 20)
    assert repository.claim_dpop_proof(other, now - 10)

    # Keep the renewal uncommitted while another connection runs cleanup.
    # The sweep still sees the old expiry but can clean the unlocked row.
    with psycopg.connect(URL) as claim, psycopg.connect(URL) as sweep:
        row = claim.execute(postgres_user_repository.CLAIM_DPOP_PROOF_SQL, (renewed, now + 600)).fetchone()
        assert row == (1,)
        sweep.execute("SET LOCAL statement_timeout = '5s'")
        assert sweep.execute(postgres_user_repository.PURGE_DPOP_PROOFS_SQL, (1,)).rowcount == 1

    assert rows("SELECT digest FROM dpop_proof_jtis") == [(renewed,)]
    assert repository.claim_dpop_proof(renewed, now + 600) is False
    assert rows("SELECT count(*) FROM dpop_proof_jtis")[0][0] == 1


def test_concurrent_replay_over_http_has_exactly_one_winner(client):
    owner = account(client, "rex")
    owner.key.nonce = client.get("/api/v1/health").headers["dpop-nonce"]
    proof = owner.key.proof("GET", "http://testserver/api/v1/cadence/status", owner.token)
    headers = {"Authorization": "DPoP " + owner.token, "DPoP": proof}
    barrier = threading.Barrier(12)

    def attempt(_):
        barrier.wait()
        return client.get("/api/v1/cadence/status", headers=headers).status_code

    with ThreadPoolExecutor(12) as pool:
        results = sorted(pool.map(attempt, range(12)))
    assert results == [200] + [401] * 11
    assert rows("SELECT count(*) FROM dpop_proof_jtis WHERE digest = %s",
                hashlib.sha256(f"{owner.key.jkt}.".encode() + _jti(proof).encode()).digest())[0][0] == 1


def _jti(proof):
    import base64
    import json

    return json.loads(base64.urlsafe_b64decode(proof.split(".")[1] + "=="))["jti"]


def test_concurrent_legitimate_requests_succeed(client):
    owner = enrolled(client, "sam")
    paths = ["/api/v1/cadence/status", "/api/v1/cadence/activity", "/api/v1/cadence/note", "/api/v1/auth/me"] * 4
    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(lambda path: client.get(path, auth=DPoPAuth(owner.key, owner.token)).status_code,
                              paths))
    assert codes == [200] * len(paths)


def test_every_authenticated_route_refuses_a_stolen_token(client):
    owner = enrolled(client, "tia")
    thief_key = DPoPKey()
    routes = [(path, method.upper()) for path, item in client.app.openapi()["paths"].items()
              for method in item if path.startswith("/api/v1/cadence") or path in ("/api/v1/auth/me",
                                                                                   "/api/v1/auth/logout")]
    assert len(routes) >= 18
    for path, method in routes:
        concrete = path.replace("{purpose}", "profile_write")
        url = "http://testserver" + concrete
        body = {} if method == "POST" else None
        bearer = client.request(method, concrete, json=body, headers={"Authorization": "Bearer " + owner.token})
        bare = client.request(method, concrete, json=body, headers={"Authorization": "DPoP " + owner.token})
        thief_key.nonce = bare.headers["dpop-nonce"]
        foreign = client.request(method, concrete, json=body, headers={
            "Authorization": "DPoP " + owner.token, "DPoP": thief_key.proof(method, url, owner.token)})
        for response in (bearer, bare, foreign):
            assert response.status_code == 401, (method, concrete, response.text)
    # None of that touched the owner's session: notes, telemetry and status still work.
    assert client.get("/api/v1/cadence/note", auth=owner).status_code == 200
    assert check(client, owner, 900)["observation"]
    assert status(client, owner)["restricted"] is False


def test_new_sign_in_with_a_new_key_keeps_the_account_restriction(client, monkeypatch):
    scores = Scores(monkeypatch)
    owner = enrolled(client, "uma")
    scores.value = .05
    for seed in range(700, 703):
        check(client, owner, seed)
    assert status(client, owner)["restriction_reason"] == "behavior"

    # The key is "lost": a new sign-in creates a new key and a new session.
    replacement = sign_in(client, "uma", PASSWORD)
    assert replacement.key.jkt != owner.key.jkt
    body = status(client, replacement)
    assert body["restricted"] and body["restriction_reason"] == "account"
    assert client.get("/api/v1/cadence/note", auth=replacement).status_code == 403
    # The passkey still restores the account, through DPoP-signed requests.
    assert session_check(client, replacement, "uma")["restored"] is True
    assert client.get("/api/v1/cadence/note", auth=replacement).status_code == 200


def test_logout_over_dpop_revokes_and_bad_proofs_do_not(client):
    owner = enrolled(client, "val")
    thief = DPoPAuth(DPoPKey(), owner.token)
    for _ in range(5):
        assert client.post("/api/v1/auth/logout", auth=thief).status_code == 401
    assert client.get("/api/v1/cadence/status", auth=owner).status_code == 200
    assert client.post("/api/v1/auth/logout", auth=owner).status_code == 204
    assert client.get("/api/v1/cadence/status", auth=owner).status_code == 401


def test_password_confirmation_and_revocation_have_distinct_responses(client):
    owner = account(client, "wendy")
    path = "/api/v1/cadence/passkey/options"
    wrong_password = client.post(path, auth=owner, json={"password": "wrong password"})
    assert wrong_password.status_code == 401
    assert wrong_password.json()["error"]["code"] == "invalid_confirmation_password"
    assert client.post(path, auth=owner, json={"password": PASSWORD}).status_code == 200

    assert client.post("/api/v1/auth/logout", auth=owner).status_code == 204
    revoked = client.post(path, auth=owner, json={"password": PASSWORD})
    assert revoked.status_code == 401
    assert revoked.json()["error"]["code"] == "invalid_token"
    assert 'error="invalid_token"' in revoked.headers["www-authenticate"]
