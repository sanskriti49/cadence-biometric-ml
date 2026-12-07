"""DPoP session binding: a stolen access token alone must never authorize a request.

These tests run against the in-memory repository (no database). The same
checks against PostgreSQL, including concurrent replay, are in
``tests/test_dpop_postgres.py``; the browser-level demonstration is
``scripts/e2e_dpop.py``.
"""
from __future__ import annotations

import base64
import json
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from fastapi.testclient import TestClient

from backend.app.auth.dpop import (
    DPoPNonceError, DPoPProofError, NonceIssuer, access_token_hash, jwk_thumbprint, normalize_uri, verify_proof,
)
from backend.app.main import create_app
from tests.auth_testing import TEST_JWT_SECRET, VALID_PASSWORD, register, settings
from tests.dpop_testing import DPoPAuth, DPoPKey, sign_in

ME = "/api/v1/auth/me"
ME_URL = "http://testserver" + ME
LOGIN = "/api/v1/auth/login"
LOGIN_URL = "http://testserver" + LOGIN


@pytest.fixture
def app():
    return create_app(settings())


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def owner(client):
    assert register(client, "owner").status_code == 201
    return sign_in(client, "owner", VALID_PASSWORD)


def fresh_nonce(client):
    return client.get("/api/v1/health").headers["dpop-nonce"]


def call(client, token, proof, *, method="GET", path=ME, scheme="DPoP"):
    headers = {"DPoP": proof} if proof is not None else {}
    if token is not None:
        headers["Authorization"] = f"{scheme} {token}"
    return client.request(method, path, headers=headers)


def proof_for(client, key, token, **overrides):
    """A proof that is valid for GET /auth/me unless ``overrides`` break it."""
    key.nonce = fresh_nonce(client)
    method, url = overrides.pop("htm", "GET"), overrides.pop("htu", ME_URL)
    return key.proof(method, url, token, **overrides)


def error(response):
    return response.json()["error"]["code"]


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def raw_jws(private_key, header, payload):
    """Sign arbitrary header/payload bytes with ES256, for structurally unusual proofs."""
    signing_input = (b64(header if isinstance(header, bytes) else json.dumps(header).encode()) + "."
                     + b64(payload if isinstance(payload, bytes) else json.dumps(payload).encode()))
    r, s = decode_dss_signature(private_key.sign(signing_input.encode(), ec.ECDSA(hashes.SHA256())))
    return signing_input + "." + b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))


def claims_for(key, token, nonce, **extra):
    claims = {"jti": secrets.token_urlsafe(16), "htm": "GET", "htu": ME_URL, "iat": int(time.time()),
              "ath": access_token_hash(token), "nonce": nonce}
    claims.update(extra)
    return claims


# -- the legitimate client ---------------------------------------------------------------------------------


class TestLegitimateClient:
    def test_signed_requests_succeed_repeatedly(self, client, owner):
        for _ in range(5):
            response = client.get(ME, auth=owner)
            assert response.status_code == 200, response.text
            assert response.json()["username"] == "owner"

    def test_token_is_bound_to_the_login_key(self, client, owner):
        claims = jwt.decode(owner.token, TEST_JWT_SECRET, algorithms=["HS256"])
        assert claims["cnf"] == {"jkt": owner.key.jkt}

    def test_every_api_response_carries_a_server_nonce(self, client, owner):
        assert client.get("/api/v1/health").headers["dpop-nonce"]
        assert client.get(ME, auth=owner).headers["dpop-nonce"]
        assert call(client, owner.token, None).headers["dpop-nonce"]

    def test_cors_exposes_the_dpop_headers(self, client):
        response = client.get("/api/v1/health", headers={"Origin": "http://localhost:5173"})
        exposed = response.headers["access-control-expose-headers"].lower()
        assert "dpop-nonce" in exposed and "www-authenticate" in exposed

    def test_query_string_is_not_part_of_htu(self, client, owner):
        proof = proof_for(client, owner.key, owner.token, htu=ME_URL + "?ignored=1#frag")
        assert call(client, owner.token, proof, path=ME + "?other=2").status_code == 200

    def test_concurrent_legitimate_requests_all_succeed(self, client, owner):
        results = []

        def work():
            results.append(client.get(ME, auth=DPoPAuth(owner.key, owner.token)).status_code)

        threads = [threading.Thread(target=work) for _ in range(12)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert results == [200] * 12

    def test_logout_revokes_the_session_even_with_valid_proofs(self, client, owner):
        assert client.post("/api/v1/auth/logout", auth=owner).status_code == 204
        response = client.get(ME, auth=owner)
        assert response.status_code == 401 and error(response) == "invalid_token"

    def test_key_loss_is_recovered_by_signing_in_again(self, client, owner):
        lost = owner.token
        replacement = sign_in(client, "owner", VALID_PASSWORD)  # new key, new token, new session
        assert replacement.key.jkt != owner.key.jkt
        assert client.get(ME, auth=replacement).status_code == 200
        # The old token cannot be moved onto the new key.
        response = client.get(ME, auth=DPoPAuth(replacement.key, lost))
        assert response.status_code == 401 and error(response) == "invalid_dpop_proof"


# -- a thief who copied the access token --------------------------------------------------------------------


class TestStolenToken:
    def test_token_without_any_proof_is_rejected(self, client, owner):
        response = call(client, owner.token, None)
        assert response.status_code == 401
        assert error(response) == "invalid_dpop_proof"
        assert response.headers["www-authenticate"].startswith("DPoP ")

    def test_token_as_bearer_is_rejected_even_with_a_valid_proof(self, client, owner):
        proof = proof_for(client, owner.key, owner.token)
        response = call(client, owner.token, proof, scheme="Bearer")
        assert response.status_code == 401
        assert error(response) == "invalid_token"
        assert response.headers["www-authenticate"] == 'DPoP algs="ES256", error="invalid_token"'

    def test_token_with_an_unrelated_key_is_rejected(self, client, owner):
        thief = DPoPKey()
        response = call(client, owner.token, proof_for(client, thief, owner.token))
        assert response.status_code == 401 and error(response) == "invalid_dpop_proof"

    def test_token_with_the_thiefs_own_bound_token_key_is_rejected(self, client, owner):
        assert register(client, "thief").status_code == 201
        thief = sign_in(client, "thief", VALID_PASSWORD)
        response = call(client, owner.token, proof_for(client, thief.key, owner.token))
        assert response.status_code == 401 and error(response) == "invalid_dpop_proof"

    def test_failed_attempts_do_not_revoke_the_legitimate_session(self, client, owner):
        thief = DPoPKey()
        for _ in range(20):
            assert call(client, owner.token, proof_for(client, thief, owner.token)).status_code == 401
            assert call(client, owner.token, None).status_code == 401
            assert call(client, owner.token, "garbage").status_code == 401
        assert client.get(ME, auth=owner).status_code == 200

    def test_a_captured_proof_cannot_be_replayed(self, client, owner):
        proof = proof_for(client, owner.key, owner.token)
        assert call(client, owner.token, proof).status_code == 200
        replay = call(client, owner.token, proof)
        assert replay.status_code == 401 and error(replay) == "invalid_dpop_proof"

    def test_a_captured_proof_is_useless_for_another_endpoint(self, client, owner):
        proof = proof_for(client, owner.key, owner.token)  # signed for GET /auth/me
        response = call(client, owner.token, proof, method="POST", path="/api/v1/auth/logout")
        assert response.status_code == 401
        assert client.get(ME, auth=owner).status_code == 200  # the session was not signed out

    def test_concurrent_replays_only_one_succeeds(self, client, owner):
        proof = proof_for(client, owner.key, owner.token)
        barrier = threading.Barrier(16)
        results = []

        def attempt():
            barrier.wait()
            results.append(call(client, owner.token, proof).status_code)

        threads = [threading.Thread(target=attempt) for _ in range(16)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert sorted(results) == [200] + [401] * 15


# -- proof validation ------------------------------------------------------------------------------------


class TestProofValidation:
    @pytest.mark.parametrize("seconds", [-301, -3600, 301, 86400])
    def test_iat_outside_the_window_is_rejected(self, client, owner, seconds):
        proof = proof_for(client, owner.key, owner.token, iat=int(time.time()) + seconds)
        assert error(call(client, owner.token, proof)) == "invalid_dpop_proof"

    @pytest.mark.parametrize("iat", ["now", 1.5, True, None])
    def test_iat_must_be_an_integer(self, client, owner, iat):
        overrides = {"drop": ("iat",)} if iat is None else {"claims": {"iat": iat}}
        proof = proof_for(client, owner.key, owner.token, **overrides)
        assert error(call(client, owner.token, proof)) == "invalid_dpop_proof"

    @pytest.mark.parametrize("htm", ["POST", "get", "PUT", ""])
    def test_wrong_method_is_rejected(self, client, owner, htm):
        assert error(call(client, owner.token, proof_for(client, owner.key, owner.token, htm=htm))) \
            == "invalid_dpop_proof"

    @pytest.mark.parametrize("htu", [
        "http://testserver/api/v1/cadence/note", "https://testserver/api/v1/auth/me",
        "http://evil.example/api/v1/auth/me", "http://testserver:8080/api/v1/auth/me",
        "http://testserver/api/v1/auth/me/", "/api/v1/auth/me", "ftp://testserver/api/v1/auth/me",
        "http://user:pass@testserver/api/v1/auth/me",
    ])
    def test_wrong_target_uri_is_rejected(self, client, owner, htu):
        assert error(call(client, owner.token, proof_for(client, owner.key, owner.token, htu=htu))) \
            == "invalid_dpop_proof"

    def test_wrong_or_missing_token_hash_is_rejected(self, client, owner):
        other = proof_for(client, owner.key, owner.token, claims={"ath": access_token_hash(owner.token + "x")})
        assert error(call(client, owner.token, other)) == "invalid_dpop_proof"
        missing = proof_for(client, owner.key, owner.token, drop=("ath",))
        assert error(call(client, owner.token, missing)) == "invalid_dpop_proof"

    @pytest.mark.parametrize("jti", ["short", "x" * 129, "has space in it!!!", 12345678901234567890])
    def test_malformed_jti_is_rejected(self, client, owner, jti):
        proof = proof_for(client, owner.key, owner.token, claims={"jti": jti})
        assert error(call(client, owner.token, proof)) == "invalid_dpop_proof"

    @pytest.mark.parametrize("proof", [
        "", "garbage", "a.b", "a.b.c", "a.b.c.d", "....", "x" * 5000, "eyJhbGciOiJub25lIn0.e30.",
    ])
    def test_malformed_proofs_are_rejected(self, client, owner, proof):
        assert error(call(client, owner.token, proof)) == "invalid_dpop_proof"

    def test_proof_signed_by_another_key_with_owner_jwk_is_rejected(self, client, owner):
        nonce = fresh_nonce(client)
        forged = raw_jws(ec.generate_private_key(ec.SECP256R1()),
                         {"typ": "dpop+jwt", "alg": "ES256", "jwk": owner.key.jwk},
                         claims_for(owner.key, owner.token, nonce))
        assert error(call(client, owner.token, forged)) == "invalid_dpop_proof"

    def test_tampered_payload_is_rejected(self, client, owner):
        header, payload, signature = proof_for(client, owner.key, owner.token).split(".")
        claims = json.loads(base64.urlsafe_b64decode(payload + "=="))
        claims["htm"] = "POST"
        tampered = ".".join((header, b64(json.dumps(claims).encode()), signature))
        assert error(call(client, owner.token, tampered, method="POST", path="/api/v1/auth/logout")) \
            == "invalid_dpop_proof"

    @pytest.mark.parametrize("header", [
        {"typ": "JWT", "alg": "ES256"},
        {"typ": "dpop+jwt", "alg": "ES384"},
        {"typ": "dpop+jwt", "alg": "none"},
        {"typ": "dpop+jwt", "alg": "HS256"},
        {"typ": "dpop+jwt", "alg": "ES256", "kid": "k1"},
        {"typ": "dpop+jwt", "alg": "ES256", "crit": ["exp"]},
    ])
    def test_header_outside_the_allowlist_is_rejected(self, client, owner, header):
        nonce = fresh_nonce(client)
        proof = raw_jws(owner.key.private_key, {**header, "jwk": owner.key.jwk},
                        claims_for(owner.key, owner.token, nonce))
        assert error(call(client, owner.token, proof)) == "invalid_dpop_proof"

    def test_missing_jwk_is_rejected(self, client, owner):
        proof = raw_jws(owner.key.private_key, {"typ": "dpop+jwt", "alg": "ES256"},
                        claims_for(owner.key, owner.token, fresh_nonce(client)))
        assert error(call(client, owner.token, proof)) == "invalid_dpop_proof"

    def test_hmac_proof_keyed_with_the_public_key_is_rejected(self, client, owner):
        # Classic algorithm confusion: alg=HS256 "signed" with the public JWK as the secret.
        # PyJWT refuses to produce this, so the JWS is assembled by hand.
        import hashlib
        import hmac
        header = b64(json.dumps({"typ": "dpop+jwt", "alg": "HS256", "jwk": owner.key.jwk}).encode())
        payload = b64(json.dumps(claims_for(owner.key, owner.token, fresh_nonce(client))).encode())
        mac = hmac.new(json.dumps(owner.key.jwk).encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest()
        assert error(call(client, owner.token, f"{header}.{payload}.{b64(mac)}")) == "invalid_dpop_proof"

    def test_private_key_in_jwk_is_rejected(self, client, owner):
        d = owner.key.private_key.private_numbers().private_value.to_bytes(32, "big")
        jwk = {**owner.key.jwk, "d": b64(d)}
        proof = raw_jws(owner.key.private_key, {"typ": "dpop+jwt", "alg": "ES256", "jwk": jwk},
                        claims_for(owner.key, owner.token, fresh_nonce(client)))
        assert error(call(client, owner.token, proof)) == "invalid_dpop_proof"

    @pytest.mark.parametrize("change", [
        {"crv": "P-384"}, {"kty": "RSA"}, {"x": "AAAA"}, {"x": b64(b"\x00" * 32)}, {"y": b64(b"\x01" * 32)},
        {"x": None},
    ])
    def test_invalid_public_keys_are_rejected(self, client, owner, change):
        jwk = {**owner.key.jwk, **change}
        proof = raw_jws(owner.key.private_key, {"typ": "dpop+jwt", "alg": "ES256", "jwk": jwk},
                        claims_for(owner.key, owner.token, fresh_nonce(client)))
        assert error(call(client, owner.token, proof)) == "invalid_dpop_proof"

    def test_duplicate_claims_are_rejected(self, client, owner):
        claims = claims_for(owner.key, owner.token, fresh_nonce(client))
        body = json.dumps(claims)[:-1] + ', "htm": "POST"}'
        proof = raw_jws(owner.key.private_key, {"typ": "dpop+jwt", "alg": "ES256", "jwk": owner.key.jwk},
                        body.encode())
        assert error(call(client, owner.token, proof)) == "invalid_dpop_proof"

    def test_repeated_dpop_or_authorization_headers_are_rejected(self, client, owner):
        first = proof_for(client, owner.key, owner.token)
        second = owner.key.proof("GET", ME_URL, owner.token)
        auth = ("Authorization", "DPoP " + owner.token)
        assert client.get(ME, headers=[auth, ("DPoP", first), ("DPoP", second)]).status_code == 401
        assert client.get(ME, headers=[auth, auth, ("DPoP", first)]).status_code == 401
        assert client.get(ME, auth=owner).status_code == 200


class TestServerNonce:
    def test_missing_nonce_is_answered_with_use_dpop_nonce(self, client, owner):
        proof = proof_for(client, owner.key, owner.token, nonce=None)
        response = call(client, owner.token, proof)
        assert response.status_code == 401 and error(response) == "use_dpop_nonce"
        assert response.headers["www-authenticate"] == 'DPoP algs="ES256", error="use_dpop_nonce"'
        retry = owner.key.proof("GET", ME_URL, owner.token, nonce=response.headers["dpop-nonce"])
        assert call(client, owner.token, retry).status_code == 200

    def test_expired_nonce_is_refused(self, client, owner):
        stale = NonceIssuer(TEST_JWT_SECRET).issue(time.time() - 301)
        response = call(client, owner.token, proof_for(client, owner.key, owner.token, nonce=stale))
        assert error(response) == "use_dpop_nonce"

    @pytest.mark.parametrize("nonce", [
        NonceIssuer("another-secret-that-is-long-enough-to-use!!").issue(), "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "not base64!", "x" * 65, 42,
    ])
    def test_forged_nonces_are_refused(self, client, owner, nonce):
        response = call(client, owner.token, proof_for(client, owner.key, owner.token, nonce=nonce))
        assert error(response) == "use_dpop_nonce"

    def test_unit_nonce_lifetime(self):
        issuer = NonceIssuer(TEST_JWT_SECRET)
        now = int(time.time())
        nonce = issuer.issue(now)
        assert issuer.expiry(nonce, now) == now + 300
        assert issuer.expiry(nonce, now + 300) == now + 300
        assert issuer.expiry(nonce, now + 301) is None
        assert issuer.expiry(issuer.issue(now + 60), now) is None  # minted in the future


# -- tokens that were never bound, and attempts to bind a token afterwards --------------------------------------


class TestLegacyAndKeyReplacement:
    def legacy_token(self, client, cnf=None):
        user_id = client.get(ME, auth=sign_in(client, "owner", VALID_PASSWORD)).json()["id"]
        now = datetime.now(timezone.utc)
        claims = {"sub": user_id, "iat": now, "exp": now + timedelta(hours=1)}
        if cnf is not None:
            claims["cnf"] = cnf
        return jwt.encode(claims, TEST_JWT_SECRET, algorithm="HS256", headers={"nonce": secrets.token_urlsafe(18)})

    def test_unbound_legacy_token_is_rejected_as_bearer(self, client, owner):
        response = call(client, self.legacy_token(client), None, scheme="Bearer")
        assert response.status_code == 401 and error(response) == "invalid_token"

    def test_unbound_legacy_token_is_rejected_with_any_proof(self, client, owner):
        token = self.legacy_token(client)
        key = DPoPKey()
        response = call(client, token, proof_for(client, key, token))
        assert response.status_code == 401 and error(response) == "invalid_token"

    @pytest.mark.parametrize("cnf", [{}, {"jkt": "short"}, {"jkt": 123}, "jkt", {"x5t#S256": "a" * 43}])
    def test_malformed_confirmation_is_rejected(self, client, owner, cnf):
        token = self.legacy_token(client, cnf)
        response = call(client, token, proof_for(client, DPoPKey(), token))
        assert response.status_code == 401 and error(response) == "invalid_token"

    def test_a_token_alone_cannot_obtain_a_binding(self, client, owner):
        stolen = {"Authorization": "DPoP " + owner.token}
        attempts = [
            # The stolen token plus a proof over it (with ath): sign-in proofs never carry a token.
            client.post(LOGIN, json={"username": "owner", "password": "wrong-password"},
                        auth=DPoPAuth(DPoPKey(), owner.token)),
            # The stolen token next to a clean sign-in proof: sign-in still needs the password.
            client.post(LOGIN, json={"username": "owner", "password": "wrong-password"}, headers=stolen,
                        auth=DPoPAuth(DPoPKey())),
            client.post(LOGIN, json={"username": "owner"}, headers=stolen, auth=DPoPAuth(DPoPKey())),
        ]
        assert [response.status_code for response in attempts] == [400, 401, 422]
        assert all("access_token" not in response.text for response in attempts)
        paths = client.app.openapi()["paths"]
        assert [path for path in paths if "dpop" in path or "key" in path] == []  # nothing registers or swaps a key

    def test_a_refreshed_proof_from_a_new_key_cannot_take_over_the_token(self, client, owner):
        response = client.get(ME, auth=DPoPAuth(DPoPKey(), owner.token))
        assert response.status_code == 401
        assert client.get(ME, auth=owner).status_code == 200


# -- sign-in (token endpoint) ----------------------------------------------------------------------------


class TestSignIn:
    @pytest.fixture(autouse=True)
    def account(self, client):
        assert register(client, "owner").status_code == 201

    def post(self, client, proof):
        headers = {"DPoP": proof} if proof is not None else {}
        return client.post(LOGIN, json={"username": "owner", "password": VALID_PASSWORD}, headers=headers)

    def test_sign_in_without_a_proof_issues_no_token(self, client):
        response = self.post(client, None)
        assert response.status_code == 400 and error(response) == "invalid_dpop_proof"
        assert "access_token" not in response.text

    def test_sign_in_without_nonce_gets_one(self, client):
        response = self.post(client, DPoPKey().proof("POST", LOGIN_URL, nonce=None))
        assert response.status_code == 400 and error(response) == "use_dpop_nonce"
        assert response.headers["dpop-nonce"]

    def test_sign_in_proof_must_not_carry_a_token_hash(self, client):
        key = DPoPKey()
        key.nonce = fresh_nonce(client)
        assert error(self.post(client, key.proof("POST", LOGIN_URL, "some.access.token"))) == "invalid_dpop_proof"

    def test_sign_in_proof_must_target_sign_in(self, client):
        key = DPoPKey()
        key.nonce = fresh_nonce(client)
        assert error(self.post(client, key.proof("POST", ME_URL))) == "invalid_dpop_proof"
        assert error(self.post(client, key.proof("GET", LOGIN_URL))) == "invalid_dpop_proof"

    def test_sign_in_proof_cannot_be_replayed(self, client):
        key = DPoPKey()
        key.nonce = fresh_nonce(client)
        proof = key.proof("POST", LOGIN_URL)
        assert self.post(client, proof).status_code == 200
        assert error(self.post(client, proof)) == "invalid_dpop_proof"


# -- deployment: the target URI comes from configuration, not from request headers --------------------------


class TestConfiguredOrigin:
    @pytest.fixture
    def client(self):
        app = create_app(settings(api_origin="https://cadence.example"))
        with TestClient(app) as test_client:
            assert register(test_client, "owner").status_code == 201
            yield test_client

    def sign_in_at(self, client, base):
        key = DPoPKey()
        key.nonce = fresh_nonce(client)
        response = client.post(LOGIN, json={"username": "owner", "password": VALID_PASSWORD},
                               headers={"DPoP": key.proof("POST", base + LOGIN)})
        return key, response

    def test_htu_uses_the_configured_origin(self, client):
        key, response = self.sign_in_at(client, "https://cadence.example")
        assert response.status_code == 200, response.text
        token = response.json()["access_token"]
        key.nonce = fresh_nonce(client)
        assert call(client, token, key.proof("GET", "https://cadence.example" + ME, token)).status_code == 200
        # Default port and host case are normalized.
        key.nonce = fresh_nonce(client)
        assert call(client, token, key.proof("GET", "HTTPS://Cadence.Example:443" + ME, token)).status_code == 200

    def test_request_host_and_forwarded_headers_are_ignored(self, client):
        _, response = self.sign_in_at(client, "http://testserver")
        assert error(response) == "invalid_dpop_proof"
        key = DPoPKey()
        key.nonce = fresh_nonce(client)
        spoofed = client.post(LOGIN, json={"username": "owner", "password": VALID_PASSWORD}, headers={
            "DPoP": key.proof("POST", "https://evil.example" + LOGIN), "Host": "evil.example",
            "X-Forwarded-Host": "evil.example", "X-Forwarded-Proto": "https", "Forwarded": "host=evil.example"})
        assert error(spoofed) == "invalid_dpop_proof"

    def test_production_requires_https_api_origin(self):
        with pytest.raises(ValueError, match="api_origin"):
            settings(api_origin="http://cadence.example", environment="production", origin="https://cadence.example",
                     cors_origins=("https://cadence.example",), database_url="postgresql://u:p@db/x",
                     profile_key="A" * 43 + "=")
        for bad in ("https://cadence.example/api", "https://user@cadence.example", "cadence.example"):
            with pytest.raises(ValueError, match="api_origin"):
                settings(api_origin=bad)


# -- unit level: thumbprints and URI normalization ---------------------------------------------------------


def test_thumbprint_matches_rfc_9449_example():
    # RFC 9449 section 4.2 example key; section 6.1 gives its thumbprint.
    jwk = {"kty": "EC", "x": "l8tFrhx-34tV3hRICRDY9zCkDlpBhF42UQUfWVAWBFs",
           "y": "9VE4jf_Ok_o64zbTTlcuNJajHmt6v9TDVrU0CdvGRDA", "crv": "P-256"}
    assert jwk_thumbprint(jwk) == "0ZcOCORZNYy-DWpqq30jZyJGHTN0d2HglBV3uiguA4I"


def test_uri_normalization():
    assert normalize_uri("HTTPS://Example.COM:443/a/b?q=1#f") == "https://example.com/a/b"
    assert normalize_uri("http://example.com:80") == "http://example.com/"
    assert normalize_uri("http://[::1]:8019/x") == "http://[::1]:8019/x"
    for bad in ("", "/relative", "mailto:a@b", "http://", "http://h:99999/", None, "x" * 2000):
        with pytest.raises(DPoPProofError):
            normalize_uri(bad)


def test_verifier_never_accepts_without_a_nonce():
    key = DPoPKey()
    with pytest.raises(DPoPNonceError):
        verify_proof(key.proof("GET", ME_URL, nonce=None), method="GET", url=ME_URL,
                     nonces=NonceIssuer(TEST_JWT_SECRET))
