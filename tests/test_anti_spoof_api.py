"""Adversarial API tests against a real PostgreSQL (set TEST_DATABASE_URL to an isolated, disposable database).

Each test is one attack on the deployed API: behavior-only saves, stale or
reused passkey verifications, grants used for another payload or session,
exact and modified replays, scripted input, injected events and profile
poisoning. WebAuthn signature checks are stubbed as in test_cadence_api.py.
"""
import base64
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import random
from secrets import token_bytes
from threading import Barrier
from types import SimpleNamespace

import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
import psycopg
import pytest
from webauthn import verify_authentication_response, verify_registration_response

import backend.app.routes.cadence as cadence_routes

from ml.cadence.events import Recording
from tests.test_cadence_api import (  # noqa: F401 - fixtures
    PASSWORD, URL, account, app, client, create_passkey, grant, post, scores, session_check, sign_in, status,
)

pytestmark = pytest.mark.skipif(not URL, reason="requires an isolated TEST_DATABASE_URL")
NOTE = "/api/v1/cadence/note"


def dense(seed, style="owner", constant=False):
    """A short (1.9 s) but evidence-rich window: about 25 keys and 60 pointer moves."""
    rng = random.Random(f"{style}:{seed}")
    dwell, gap = ((90, 14), (75, 12)) if style == "owner" else ((55, 20), (95, 30))
    keys, at = [], 20.
    while True:
        hold = 90. if constant else max(25., rng.gauss(*dwell))
        if at + hold > 1880:
            break
        keys.append({"start_ms": round(at, 2), "end_ms": round(at + hold, 2)})
        at += 70. if constant else max(40., rng.gauss(*gap))
    points, t, x, y, heading = [], 10., .3, .4, 0.
    while t < 1880:
        heading += 0 if constant else rng.gauss(0, .35)
        step = .004 if constant else .004 * rng.uniform(.4, 1.6)
        x, y = min(.98, max(.02, x + step * __import__("math").cos(heading))), min(.98, max(.02, y + step * __import__(
            "math").sin(heading)))
        points.append({"at_ms": round(t, 2), "x": round(x, 6), "y": round(y, 6), "kind": "move"})
        t += 30. if constant else rng.uniform(26, 34)
    return {"schema_version": "browser-timing-v1", "keyboard": keys, "pointer": points}


def shifted(recording, ms=37.5):
    moved = {**recording,
             "keyboard": [{"start_ms": k["start_ms"] + ms, "end_ms": k["end_ms"] + ms} for k in recording["keyboard"]],
             "pointer": [{**p, "at_ms": p["at_ms"] + ms} for p in recording["pointer"]]}
    return Recording.model_validate(moved).model_dump()


def enrolled(client, name):
    headers = account(client, name)
    create_passkey(client, headers, name)
    post(client, headers, "/profile", {"grant": grant(client, headers, name, "profile_write"),
                                       "recordings": [dense(seed) for seed in range(6)], "consent": True})
    return headers


def submit(client, headers, recording, status_code=200):
    ticket = post(client, headers, "/window/options")["ticket"]
    return post(client, headers, "/window", {"ticket": ticket, "consent": True, "recording": recording}, status_code)


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def note_grant(client, headers, name, text):
    ticket = post(client, headers, "/step-up/note_write/options",
                  {"operation": b64(sha256(text.encode()).digest())})["ticket"]
    return post(client, headers, "/step-up/note_write/verify",
                {"ticket": ticket, "credential": {"id": name, "response": {}}})["grant"]


def sql(statement, *args):
    with psycopg.connect(URL, autocommit=True) as connection:
        return connection.execute(statement, args).fetchall() if statement.lstrip().upper().startswith("SELECT") \
            else connection.execute(statement, args)


def profile_ciphertext(name):
    return sql("SELECT p.ciphertext FROM browser_profiles p JOIN users u ON u.id = p.user_id WHERE u.username = %s",
               name)[0][0]


# -- authorization: behavior is never enough -------------------------------------

def test_good_behavior_alone_never_saves_the_note(client, scores):
    enrolled(client, "ann")
    other = sign_in(client, "ann")  # a password sign-in: no passkey in this session
    scores.value = .95
    for seed in range(10, 13):
        assert submit(client, other, dense(seed))["observation"] == "genuine_like"
    response = client.post(NOTE, auth=other, json={"note": "spoofed rhythm"})
    assert response.status_code == 403 and response.json()["error"]["code"] == "fresh_passkey_required"


def test_cached_passkey_verification_never_authorizes_a_save(client, scores):
    headers = enrolled(client, "bea")
    scores.value = .95
    for minutes in (0, 4, 11):
        sql("UPDATE browser_live_sessions SET verified_at = clock_timestamp() - make_interval(mins => %s) - interval '1 second'",
            minutes)
        submit(client, headers, dense(20 + minutes))
        response = client.post(NOTE, auth=headers, json={"note": "protected"})
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "fresh_passkey_required"


def test_note_grant_is_bound_to_text_session_and_single_use(client):
    headers = enrolled(client, "cid")
    sql("UPDATE browser_live_sessions SET verified_at = NULL")
    token = note_grant(client, headers, "cid", "exact text")
    wrong = client.post(NOTE, auth=headers, json={"note": "different text", "grant": token})
    assert wrong.status_code == 403 and wrong.json()["error"]["code"] == "grant_mismatch"
    other = sign_in(client, "cid")
    stolen = client.post(NOTE, auth=other, json={"note": "exact text", "grant": token})
    assert stolen.status_code == 403
    assert post(client, headers, "/note", {"note": "exact text", "grant": token})["note"] == "exact text"
    reused = client.post(NOTE, auth=headers, json={"note": "exact text", "grant": token})
    assert reused.status_code == 403 and reused.json()["error"]["code"] == "fresh_proof_required"


def test_note_confirmation_checks_real_signature_and_user_verification(client, monkeypatch):
    # Software authenticator fixture. Registration and assertions go through the production verifier.
    monkeypatch.setattr(cadence_routes, "verify_registration_response", verify_registration_response)
    monkeypatch.setattr(cadence_routes, "verify_authentication_response", verify_authentication_response)
    headers = account(client, "signed-note")
    private_key = ec.generate_private_key(ec.SECP256R1())
    public = private_key.public_key().public_numbers()
    cose = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: public.x.to_bytes(32, "big"), -3: public.y.to_bytes(32, "big")})
    identity = token_bytes(32)
    credential = {"id": b64(identity), "rawId": b64(identity), "type": "public-key"}
    rp_hash = sha256(b"localhost").digest()

    def client_data(kind, request):
        return json.dumps({"type": kind, "challenge": request["options"]["challenge"],
                           "origin": "http://localhost:5173"}).encode()

    def assertion(request, *, flags=0x05, count=1, signing_key=private_key):
        data = client_data("webauthn.get", request)
        auth_data = rp_hash + bytes([flags]) + count.to_bytes(4, "big")
        signature = signing_key.sign(auth_data + sha256(data).digest(), ec.ECDSA(hashes.SHA256()))
        return {"ticket": request["ticket"], "credential": credential | {"response": {
            "clientDataJSON": b64(data), "authenticatorData": b64(auth_data), "signature": b64(signature),
        }}}

    request = post(client, headers, "/passkey/options", {"password": PASSWORD})
    auth_data = rp_hash + bytes([0x45]) + bytes(4 + 16) + len(identity).to_bytes(2, "big") + identity + cose
    attestation = cbor2.dumps({"fmt": "none", "authData": auth_data, "attStmt": {}})
    post(client, headers, "/passkey/verify", {"ticket": request["ticket"], "credential": credential | {
        "response": {"clientDataJSON": b64(client_data("webauthn.create", request)),
                     "attestationObject": b64(attestation)},
    }})

    request = post(client, headers, "/step-up/profile_write/options")
    token = post(client, headers, "/step-up/profile_write/verify", assertion(request))["grant"]
    post(client, headers, "/profile", {"recordings": [dense(seed) for seed in range(6)], "grant": token,
                                       "consent": True})
    text = "Signed note"
    options = "/step-up/note_write/options"
    verify = "/step-up/note_write/verify"
    operation = {"operation": b64(sha256(text.encode()).digest())}
    request = post(client, headers, options, operation)
    assert request["options"]["userVerification"] == "required"
    no_uv = post(client, headers, verify, assertion(request, flags=0x01, count=2), status=403)
    assert no_uv["error"]["code"] == "invalid_passkey"
    request = post(client, headers, options, operation)
    wrong_key = ec.generate_private_key(ec.SECP256R1())
    bad_signature = post(client, headers, verify, assertion(request, count=2, signing_key=wrong_key), status=403)
    assert bad_signature["error"]["code"] == "invalid_passkey"
    request = post(client, headers, options, operation)
    token = post(client, headers, verify, assertion(request, count=2))["grant"]
    assert post(client, headers, "/note", {"note": text, "grant": token}) == {"note": text}


def test_concurrent_requests_consume_one_confirmation_once(client):
    headers = enrolled(client, "concurrent")
    text = "Exact note"
    token = note_grant(client, headers, "concurrent", text)
    start = Barrier(2, timeout=5)

    def save():
        start.wait()
        return client.post(NOTE, auth=headers, json={"note": text, "grant": token})

    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(save) for _ in range(2)]
        replies = sorted((request.result() for request in requests), key=lambda reply: reply.status_code)
    assert [reply.status_code for reply in replies] == [200, 403]
    assert replies[1].json()["error"]["code"] == "fresh_proof_required"
    assert client.get(NOTE, auth=headers).json() == {"note": text}


def test_note_confirmation_preserves_existing_capture_ticket(client, scores):
    headers = enrolled(client, "uninterrupted")
    scores.value = .95
    ticket = post(client, headers, "/window/options")["ticket"]
    verified = status(client, headers)["verified_at"]
    token = note_grant(client, headers, "uninterrupted", "")
    assert status(client, headers)["verified_at"] == verified
    assert post(client, headers, "/note", {"note": "", "grant": token}) == {"note": ""}
    result = post(client, headers, "/window", {"ticket": ticket, "consent": True, "recording": dense(900)})
    assert result["observation"] == "genuine_like"


def test_grants_cannot_change_purpose_or_skip_the_operation(client):
    headers = enrolled(client, "dov")
    sql("UPDATE browser_live_sessions SET verified_at = NULL")
    unbound = client.post("/api/v1/cadence/step-up/note_write/options", auth=headers)
    assert unbound.status_code == 422 and unbound.json()["error"]["code"] == "operation_required"
    other_purpose = grant(client, headers, "dov", "profile_delete")
    sql("UPDATE browser_live_sessions SET verified_at = NULL")
    response = client.post(NOTE, auth=headers, json={"note": "x", "grant": other_purpose})
    assert response.status_code == 403 and response.json()["error"]["code"] == "fresh_proof_required"


def test_expired_grant_is_refused(client):
    headers = enrolled(client, "eve")
    sql("UPDATE browser_live_sessions SET verified_at = NULL")
    token = note_grant(client, headers, "eve", "late")
    sql("UPDATE browser_tokens SET expires_at = now() - interval '1 second' WHERE purpose = 'grant:note_write'")
    assert client.post(NOTE, auth=headers, json={"note": "late", "grant": token}).status_code == 403


def test_restricted_session_cannot_use_a_grant(client, scores):
    headers = enrolled(client, "fin")
    token = note_grant(client, headers, "fin", "while restricted")
    scores.value = .05
    for seed in range(30, 33):
        submit(client, headers, dense(seed, "other"))
    assert status(client, headers)["restricted"]
    response = client.post(NOTE, auth=headers, json={"note": "while restricted", "grant": token})
    assert response.status_code == 403 and response.json()["error"]["code"] == "session_step_up_required"
    assert session_check(client, headers, "fin")["restored"] is True
    response = client.post(NOTE, auth=headers, json={"note": "while restricted", "grant": token})
    assert response.status_code == 403 and response.json()["error"]["code"] == "fresh_proof_required"


# -- liveness: replay, scripted and injected input ------------------------------------

def test_exact_replay_is_refused_and_modified_replay_restricts(client, scores):
    headers = enrolled(client, "gus")
    scores.value = .95
    original = dense(40)
    assert submit(client, headers, original)["liveness"] == "pass"
    assert submit(client, headers, original, 409)["error"]["code"] == "duplicate_recording"
    result = submit(client, headers, shifted(original))
    assert result["observation"] == "spoof" and result["liveness"] == "fail"
    assert result["restricted"] and result["restriction_reason"] == "liveness"
    assert not status(client, sign_in(client, "gus"))["restricted"]


def test_replay_of_an_enrollment_window_restricts(client, scores):
    headers = enrolled(client, "hal")
    scores.value = .95
    result = submit(client, headers, shifted(dense(2), 11.))
    assert result["restricted"] and result["restriction_reason"] == "liveness"


def test_scripted_timing_needs_repeated_votes_even_with_a_perfect_score(client, scores):
    headers = enrolled(client, "ida")
    scores.value = .99
    for seed in range(50, 53):
        recording = dense(seed, constant=True)
        recording["keyboard"] = recording["keyboard"][:seed - 33]
        result = submit(client, headers, recording)
        assert result["liveness"] == "suspect"
        assert result["restricted"] is (seed == 52)
    assert result["restriction_reason"] == "behavior"


def test_injected_events_are_never_fresh_evidence(client, scores):
    headers = enrolled(client, "jon")
    scores.value = .95
    result = submit(client, headers, {**dense(60), "untrusted_events": 3})
    assert result["observation"] == "suspicious" and result["liveness"] == "suspect"
    assert not status(client, headers)["evidence_fresh"]


def test_enrollment_with_copied_windows_is_rejected(client):
    headers = account(client, "kim")
    create_passkey(client, headers, "kim")
    recordings = [dense(seed) for seed in range(5)] + [shifted(dense(0), 9.)]
    response = client.post("/api/v1/cadence/profile", auth=headers,
                           json={"grant": grant(client, headers, "kim", "profile_write"),
                                 "recordings": recordings, "consent": True})
    assert response.status_code == 422 and response.json()["error"]["code"] == "enrollment_rejected"


# -- adaptation: staged, passkey-committed, never after a restriction -----------------

def test_adaptation_waits_for_a_passkey_and_is_then_committed(client, scores):
    headers = enrolled(client, "lea")
    before = profile_ciphertext("lea")
    scores.value = .95
    for seed in range(70, 76):
        assert submit(client, headers, dense(seed))["observation"] == "genuine_like"
    assert profile_ciphertext("lea") == before  # nothing changes on behavior alone
    staged, = sql("SELECT count(*) FROM browser_adaptation_candidates")[0]
    assert staged >= 3
    assert session_check(client, headers, "lea") == {"verified": True, "restored": False}
    assert profile_ciphertext("lea") != before
    assert sql("SELECT count(*) FROM browser_adaptation_candidates")[0][0] == 0


def test_candidates_need_a_prior_passkey_in_the_session(client, scores):
    enrolled(client, "max")
    other = sign_in(client, "max")
    scores.value = .95
    for seed in range(80, 84):
        submit(client, other, dense(seed))
    assert sql("SELECT count(*) FROM browser_adaptation_candidates")[0][0] == 0


def stage_candidates(client, scores, name, first_seed):
    headers = enrolled(client, name)
    scores.value = .95
    for seed in range(first_seed, first_seed + 6):
        assert submit(client, headers, dense(seed))["observation"] == "genuine_like"
    assert sql("SELECT count(*) FROM browser_adaptation_candidates")[0][0] >= 3
    return headers


def test_exact_replay_invalidates_staged_candidates(client, scores):
    headers = stage_candidates(client, scores, "exact-adaptation", 300)
    before = profile_ciphertext("exact-adaptation")
    assert submit(client, headers, dense(305), 409)["error"]["code"] == "duplicate_recording"
    assert sql("SELECT count(*) FROM browser_adaptation_candidates")[0][0] == 0
    session_check(client, headers, "exact-adaptation")
    assert profile_ciphertext("exact-adaptation") == before


def test_logout_discards_staged_candidates(client, scores):
    headers = stage_candidates(client, scores, "logout-adaptation", 310)
    assert client.post("/api/v1/auth/logout", auth=headers).status_code == 204
    assert sql("SELECT count(*) FROM browser_adaptation_candidates")[0][0] == 0


def test_pruning_expired_session_discards_staged_candidates(client, scores):
    stage_candidates(client, scores, "expired-adaptation", 330)
    sql("UPDATE browser_live_sessions SET expires_at = clock_timestamp() - interval '1 second'")
    sql("DELETE FROM browser_live_sessions WHERE expires_at <= now()")
    assert sql("SELECT count(*) FROM browser_adaptation_candidates")[0][0] == 0


def test_old_enrollment_revision_cannot_be_updated_by_staged_candidates(client, scores):
    name = "revision-adaptation"
    headers = stage_candidates(client, scores, name, 340)
    # Deliberately leave obsolete rows behind to exercise the commit-time revision guard.
    sql("UPDATE browser_profiles SET revision = nextval('browser_profile_revision')")
    before = profile_ciphertext(name)
    session_check(client, headers, name)
    assert profile_ciphertext(name) == before
    assert sql("SELECT count(*) FROM browser_adaptation_candidates")[0][0] == 0


def test_other_login_cannot_commit_and_concurrent_assertions_commit_once(client, scores):
    name = "concurrent-adaptation"
    headers = stage_candidates(client, scores, name, 320)
    before = profile_ciphertext(name)
    other = sign_in(client, name)
    session_check(client, other, name)
    assert profile_ciphertext(name) == before
    request = post(client, headers, "/session-check/options")
    body = {"ticket": request["ticket"], "credential": {"id": name, "response": {}}}
    start = Barrier(2, timeout=5)

    def confirm():
        start.wait()
        return client.post("/api/v1/cadence/session-check/verify", auth=headers, json=body).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(confirm) for _ in range(2)]
        assert sorted(attempt.result() for attempt in attempts) == [200, 403]
    assert profile_ciphertext(name) != before
    assert sql("SELECT count(*) FROM browser_adaptation_candidates")[0][0] == 0


def test_concurrent_verified_sessions_preserve_both_updates(client, app, scores, monkeypatch):
    name = "parallel-adaptation"
    first = stage_candidates(client, scores, name, 350)
    second = sign_in(client, name)
    session_check(client, second, name)
    for seed in range(360, 366):
        assert submit(client, second, dense(seed))["observation"] == "genuine_like"

    # Model a supported authenticator with no signature counter, so both distinct
    # challenges can succeed even if the verifications overlap.
    sql("UPDATE browser_passkeys SET sign_count = 0")
    monkeypatch.setattr(cadence_routes, "verify_authentication_response",
                        lambda credential, **_: SimpleNamespace(credential_id=credential["id"].encode(),
                                                                new_sign_count=0))
    requests = [(headers, post(client, headers, "/session-check/options")["ticket"])
                for headers in (first, second)]
    start = Barrier(2, timeout=5)

    def confirm(headers, ticket):
        start.wait()
        return post(client, headers, "/session-check/verify",
                    {"ticket": ticket, "credential": {"id": name, "response": {}}})

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(confirm, *request) for request in requests]
        assert all(attempt.result()["verified"] for attempt in attempts)

    user_id, = sql("SELECT id FROM users WHERE username = %s", name)[0]
    profile = app.state.cadence.open_profile(SimpleNamespace(id=str(user_id)), profile_ciphertext(name))
    assert profile.adaptations == 2
    assert sql("SELECT count(*) FROM browser_adaptation_candidates")[0][0] == 0


def test_restriction_discards_staged_candidates_and_restore_commits_nothing(client, scores):
    headers = enrolled(client, "ned")
    scores.value = .95
    for seed in range(90, 94):
        submit(client, headers, dense(seed))
    before = profile_ciphertext("ned")
    scores.value = .05
    for seed in range(94, 97):
        submit(client, headers, dense(seed, "other"))
    assert status(client, headers)["restricted"]
    assert sql("SELECT count(*) FROM browser_adaptation_candidates")[0][0] == 0
    assert session_check(client, headers, "ned")["restored"] is True
    assert profile_ciphertext("ned") == before


def test_a_suspicious_window_discards_the_session_candidates(client, scores):
    headers = enrolled(client, "oli")
    scores.value = .95
    for seed in range(100, 104):
        submit(client, headers, dense(seed))
    scores.value = .05
    submit(client, headers, dense(104, "other"))
    assert sql("SELECT count(*) FROM browser_adaptation_candidates")[0][0] == 0


def test_another_session_restriction_leaves_owner_candidates_and_note_confirmation_intact(client, scores):
    owner = enrolled(client, "independent")
    other = sign_in(client, "independent")
    scores.value = .95
    for seed in range(200, 204):
        assert submit(client, owner, dense(seed))["observation"] == "genuine_like"
    staged = sql("SELECT count(*) FROM browser_adaptation_candidates")[0][0]
    assert staged >= 3
    text = "Owner's note"
    token = note_grant(client, owner, "independent", text)
    scores.value = .05
    for seed in range(204, 207):
        result = submit(client, other, dense(seed, "other"))
    assert result["restricted"] and not status(client, owner)["restricted"]
    assert sql("SELECT count(*) FROM browser_adaptation_candidates")[0][0] == staged
    assert post(client, owner, "/note", {"note": text, "grant": token}) == {"note": text}
