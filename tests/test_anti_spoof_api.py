"""Adversarial API tests against a real PostgreSQL (set TEST_DATABASE_URL to an isolated, disposable database).

Each test is one attack on the deployed API: behavior-only saves, stale or
reused passkey verifications, grants used for another payload or session,
exact and modified replays, scripted input, injected events and profile
poisoning. WebAuthn signature checks are stubbed as in test_cadence_api.py.
"""
import base64
from hashlib import sha256
import random

import psycopg
import pytest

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


def test_stale_passkey_verification_is_not_reused(client, scores):
    headers = enrolled(client, "bea")
    scores.value = .95
    submit(client, headers, dense(20))
    assert post(client, headers, "/note", {"note": "within the passkey window"})["note"]
    sql("UPDATE browser_live_sessions SET verified_at = verified_at - interval '11 minutes'")
    submit(client, headers, dense(21))
    response = client.post(NOTE, auth=headers, json={"note": "after it expired"})
    assert response.json()["error"]["code"] == "fresh_passkey_required"


def test_note_grant_is_bound_to_text_session_and_single_use(client):
    headers = enrolled(client, "cid")
    sql("UPDATE browser_live_sessions SET verified_at = NULL")
    token = note_grant(client, headers, "cid", "exact text")
    wrong = client.post(NOTE, auth=headers, json={"note": "different text", "grant": token})
    assert wrong.status_code == 403 and wrong.json()["error"]["code"] == "grant_mismatch"
    token = note_grant(client, headers, "cid", "exact text")
    other = sign_in(client, "cid")
    stolen = client.post(NOTE, auth=other, json={"note": "exact text", "grant": token})
    assert stolen.status_code == 403
    assert post(client, headers, "/note", {"note": "exact text", "grant": token})["note"] == "exact text"
    reused = client.post(NOTE, auth=headers, json={"note": "exact text", "grant": token})
    assert reused.status_code == 403 and reused.json()["error"]["code"] == "fresh_proof_required"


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
    assert status(client, sign_in(client, "gus"))["restriction_reason"] == "account"


def test_replay_of_an_enrollment_window_restricts(client, scores):
    headers = enrolled(client, "hal")
    scores.value = .95
    result = submit(client, headers, shifted(dense(2), 11.))
    assert result["restricted"] and result["restriction_reason"] == "liveness"


def test_scripted_constant_timing_restricts_even_with_a_perfect_score(client, scores):
    headers = enrolled(client, "ida")
    scores.value = .99
    result = submit(client, headers, dense(50, constant=True))
    assert result["liveness"] == "fail" and result["restriction_reason"] == "liveness"


def test_injected_events_are_never_fresh_evidence(client, scores):
    headers = enrolled(client, "jon")
    scores.value = .95
    result = submit(client, headers, {**dense(60), "untrusted_events": 3})
    assert result["observation"] == "suspicious" and result["liveness"] == "suspect"
    sql("UPDATE browser_live_sessions SET verified_at = verified_at - interval '5 minutes'")
    response = client.post(NOTE, auth=headers, json={"note": "x"})
    assert response.json()["error"]["code"] == "fresh_evidence_required"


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
