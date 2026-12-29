"""Changing a password with an authenticator code, against a real PostgreSQL. Passkey signatures are stubbed."""
from base64 import b32decode
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import time
from urllib.parse import parse_qs, urlsplit

import jwt
import psycopg
import pytest

from backend.app.auth.dependencies import CurrentUser, _session_id_from_token
from backend.app.errors import AppError
import backend.app.routes.password as password_routes
from backend.app.services import totp
from tests.auth_testing import TEST_JWT_SECRET
from tests.test_account_access import NEW_PASSWORD, RESET, login_status, start_reset
from tests.test_cadence_api import (
    PASSWORD, URL, account, app, client, create_passkey, enrolled, post, pytestmark, session_check, sign_in,  # noqa: F401
    status,
)

CHANGE, APP = "/password", "/authenticator"


@pytest.fixture
def clock(monkeypatch):
    """The server's clock for codes. Real time still runs tokens and tickets."""
    class Clock:
        now = time.time()

        def next_code(self, secret):
            self.now += totp.STEP_SECONDS
            return self.code(secret)

        def code(self, secret, steps=0):
            return totp.code_at(secret, int(self.now) // totp.STEP_SECONDS + steps)

        def wrong(self, secret):
            right = {self.code(secret, step) for step in range(-2, 3)}
            return next(code for code in (f"{n:06d}" for n in range(9)) if code not in right)

    ticking = Clock()
    monkeypatch.setattr(password_routes, "time", lambda: ticking.now)
    return ticking


def code_of(body):
    return body["error"]["code"]


def begin(client, headers, path, code=None, status_code=200, password=PASSWORD):  # noqa: F811
    return post(client, headers, path + "/options", {"password": password, "code": code}, status_code)


def verify(client, headers, path, ticket, name, status_code=200, **extra):  # noqa: F811
    return post(client, headers, path + "/verify",
                {"ticket": ticket, "credential": {"id": name, "response": {}}, **extra}, status_code)


def add_app(client, headers, name, clock, code=None):  # noqa: F811
    reply = verify(client, headers, APP, begin(client, headers, APP, code)["ticket"], name)
    secret = b32decode(reply["key"])
    backups = post(client, headers, APP + "/confirm", {"code": clock.next_code(secret)})["backup_codes"]
    return secret, backups


def change(client, headers, name, code, status_code=200, new=NEW_PASSWORD):  # noqa: F811
    return verify(client, headers, CHANGE, begin(client, headers, CHANGE, code)["ticket"], name, status_code, new_password=new)


def reset(client, name, code=None, password=NEW_PASSWORD):  # noqa: F811
    body = {"ticket": start_reset(client, name)["ticket"], "credential": {"id": name, "response": {}}, "password": password}
    return client.post(RESET + "/verify", json={**body, **({"code": code} if code else {})})


def forget_limits():
    with psycopg.connect(URL) as connection:
        connection.execute("DELETE FROM browser_limits")


@pytest.mark.parametrize("at, code", [(59, "287082"), (1111111109, "081804"), (1111111111, "050471"),
                                      (1234567890, "005924"), (2000000000, "279037"), (20000000000, "353130")])
def test_codes_match_the_published_values(at, code):
    secret = b"12345678901234567890"
    assert totp.code_at(secret, at // 30) == code
    assert totp.matching_steps(secret, code, at + 30) == [at // 30] and not totp.matching_steps(secret, code, at + 90)


def test_changing_the_password_ends_every_session(client, clock):  # noqa: F811
    ana, ben = enrolled(client, "ana"), account(client, "ben")
    elsewhere = sign_in(client, "ana")
    assert status(client, ana)["has_authenticator"] is False
    secret, backups = add_app(client, ana, "ana", clock)
    state = status(client, ana)
    assert state["has_authenticator"] and state["backup_codes_left"] == len(set(backups)) == 8

    assert change(client, ana, "ana", clock.next_code(secret)) == {"changed": True}
    for old in (ana, elsewhere):
        assert client.get("/api/v1/auth/me", auth=old).status_code == 401
    assert client.get("/api/v1/auth/me", auth=ben).status_code == 200
    assert login_status(client, "ana", PASSWORD) == 401
    after = status(client, sign_in(client, "ana", NEW_PASSWORD))
    assert after["revision"] and after["has_passkey"] and after["has_authenticator"], "only the password changes"


def test_every_factor_is_needed(client, clock):  # noqa: F811
    ana = enrolled(client, "ana")
    create_passkey(client, account(client, "mallory"), "mallory")
    assert code_of(begin(client, ana, CHANGE, "123456", 409)) == "authenticator_missing"
    secret, _ = add_app(client, ana, "ana", clock)
    good = clock.next_code(secret)
    forget_limits()
    assert code_of(begin(client, ana, CHANGE, good, 401, "wrong password")) == "invalid_confirmation_password"
    assert code_of(begin(client, ana, CHANGE, good, 403, None)) == "password_required"
    assert code_of(begin(client, ana, CHANGE, None, 403)) == "authenticator_required"
    assert code_of(begin(client, ana, CHANGE, clock.wrong(secret), 403)) == "invalid_authenticator_code"
    ticket = begin(client, ana, CHANGE, good)["ticket"]
    assert code_of(verify(client, ana, CHANGE, ticket, "mallory", 403, new_password=NEW_PASSWORD)) == "invalid_passkey"
    assert code_of(verify(client, ana, CHANGE, ticket, "ana", 403, new_password=NEW_PASSWORD)) == "fresh_proof_required"
    assert login_status(client, "ana", PASSWORD) == 200


def test_guessing_runs_out(client, clock):  # noqa: F811
    ana = enrolled(client, "ana")
    secret, _ = add_app(client, ana, "ana", clock)
    forget_limits()
    for _ in range(5):
        begin(client, ana, CHANGE, clock.wrong(secret), 403)
    assert code_of(begin(client, ana, CHANGE, clock.next_code(secret), 429)) == "rate_limited"
    assert reset(client, "ana", clock.code(secret)).status_code == 429, "resetting must not give extra guesses"


def test_a_code_works_once_and_only_near_its_time(client, clock):  # noqa: F811
    ana = enrolled(client, "ana")
    secret, _ = add_app(client, ana, "ana", clock)
    assert code_of(begin(client, ana, CHANGE, clock.code(secret), 403)) == "authenticator_code_used"
    code = clock.next_code(secret)
    begin(client, ana, CHANGE, code)  # The passkey prompt was closed: the same code must still work.
    change(client, ana, "ana", code)
    again = sign_in(client, "ana", NEW_PASSWORD)
    forget_limits()
    assert code_of(begin(client, again, CHANGE, code, 403, NEW_PASSWORD)) == "authenticator_code_used"
    clock.now += 300
    assert code_of(begin(client, again, CHANGE, code, 403, NEW_PASSWORD)) == "invalid_authenticator_code"


def test_two_changes_with_one_code_cannot_both_win(client, clock):  # noqa: F811
    first = enrolled(client, "ana")
    second = sign_in(client, "ana")
    secret, _ = add_app(client, first, "ana", clock)
    code = clock.next_code(secret)
    tickets = [begin(client, headers, CHANGE, code)["ticket"] for headers in (first, second)]

    def finish(headers, ticket, new):
        return client.post("/api/v1/cadence/password/verify", auth=headers, json={
            "ticket": ticket, "credential": {"id": "ana", "response": {}}, "new_password": new}).status_code

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(finish, (first, second), tickets, ("first new password", "second new password")))
    assert sorted(results)[0] == 200 and sorted(results)[1] in (401, 403, 409)
    winner = ("first new password", "second new password")[results.index(200)]
    assert login_status(client, "ana", winner) == 200


def test_backup_codes_replace_a_lost_phone_once_each(client, clock):  # noqa: F811
    ana = enrolled(client, "ana")
    old_secret, backups = add_app(client, ana, "ana", clock)
    forget_limits()
    assert code_of(begin(client, ana, APP, None, 403)) == "authenticator_required", "replacing needs a code too"
    new_secret, fresh = add_app(client, ana, "ana", clock, backups[0][:5].lower() + "-" + backups[0][5:].lower())
    forget_limits()
    for stale in (backups[0], backups[1], clock.next_code(old_secret)):
        assert code_of(begin(client, ana, CHANGE, stale, 403)) == "invalid_authenticator_code"
    change(client, ana, "ana", fresh[3])
    again = sign_in(client, "ana", NEW_PASSWORD)
    assert status(client, again)["backup_codes_left"] == 7
    forget_limits()
    assert code_of(begin(client, again, CHANGE, fresh[3], 403, NEW_PASSWORD)) == "invalid_authenticator_code"
    begin(client, again, CHANGE, clock.next_code(new_secret), 200, NEW_PASSWORD)


def test_passkey_recovery_codes_are_not_authenticator_codes(client, clock):  # noqa: F811
    """Replacing a passkey gives new recovery codes, so they must not stand in for the app."""
    ana = account(client, "ana")
    codes = create_passkey(client, ana, "ana")["recovery_codes"]
    add_app(client, ana, "ana", clock)
    assert code_of(begin(client, ana, CHANGE, codes[0], 403)) == "invalid_authenticator_code"


def test_forgetting_the_password_does_not_skip_the_app(client, clock):  # noqa: F811
    ana = enrolled(client, "ana")
    secret, backups = add_app(client, ana, "ana", clock)
    forget_limits()
    assert code_of(reset(client, "ana").json()) == "authenticator_required"
    assert code_of(reset(client, "ana", clock.wrong(secret)).json()) == "invalid_authenticator_code"
    assert login_status(client, "ana", PASSWORD) == 200
    # Without the passkey nobody learns that this account has an app.
    create_passkey(client, account(client, "mallory"), "mallory")
    stranger = client.post(RESET + "/verify", json={"ticket": start_reset(client, "ana")["ticket"], "password": NEW_PASSWORD,
                                                    "credential": {"id": "mallory", "response": {}}})
    assert code_of(stranger.json()) == "invalid_passkey"
    assert reset(client, "ana", clock.next_code(secret)).status_code == 204
    assert client.get("/api/v1/auth/me", auth=ana).status_code == 401
    assert reset(client, "ana", backups[2], "yet another password").status_code == 204
    assert login_status(client, "ana", "yet another password") == 200


def test_the_new_app_counts_only_after_its_first_code(client, clock):  # noqa: F811
    ana, other = enrolled(client, "ana"), None
    other = sign_in(client, "ana")
    reply = verify(client, ana, APP, begin(client, ana, APP)["ticket"], "ana")
    secret = b32decode(reply["key"])
    query = parse_qs(urlsplit(reply["uri"]).query)
    assert query["secret"] == [reply["key"]] and query["issuer"] == ["Cadence"] and "/Cadence:ana" in reply["uri"]
    assert status(client, ana)["has_authenticator"] is False
    assert code_of(post(client, ana, APP + "/confirm", {"code": clock.wrong(secret)}, 403)) == "invalid_authenticator_code"
    assert code_of(post(client, other, APP + "/confirm", {"code": clock.code(secret)}, 409)) == "authenticator_setup_expired"
    with psycopg.connect(URL) as connection:
        assert secret not in connection.execute("SELECT pending_secret FROM user_authenticators").fetchone()[0]
        connection.execute("UPDATE user_authenticators SET pending_until = now() - interval '1 second'")
    assert code_of(post(client, ana, APP + "/confirm", {"code": clock.code(secret)}, 409)) == "authenticator_setup_expired"


def test_replacing_the_app_mid_way_cancels_a_change(client, clock):  # noqa: F811
    ana = enrolled(client, "ana")
    helper = sign_in(client, "ana")
    secret, backups = add_app(client, ana, "ana", clock)
    ticket = begin(client, ana, CHANGE, clock.next_code(secret))["ticket"]
    add_app(client, helper, "ana", clock, backups[0])
    assert code_of(verify(client, ana, CHANGE, ticket, "ana", 403, new_password=NEW_PASSWORD)) == "fresh_proof_required"


def test_an_app_added_mid_way_cannot_be_replaced_without_its_code(client, clock):  # noqa: F811
    ana = enrolled(client, "ana")
    helper = sign_in(client, "ana")
    ticket = begin(client, helper, APP)["ticket"]
    secret, _ = add_app(client, ana, "ana", clock)
    verify(client, helper, APP, ticket, "ana", 403)
    begin(client, ana, CHANGE, clock.next_code(secret))


def test_tickets_stay_in_their_session_and_purpose(client, clock):  # noqa: F811
    ana = enrolled(client, "ana")
    other = sign_in(client, "ana")
    secret, _ = add_app(client, ana, "ana", clock)
    forget_limits()
    ticket = begin(client, ana, CHANGE, clock.next_code(secret))["ticket"]
    assert code_of(verify(client, other, CHANGE, ticket, "ana", 403, new_password=NEW_PASSWORD)) == "fresh_proof_required"
    assert code_of(verify(client, ana, APP, ticket, "ana", 403)) == "fresh_proof_required"
    ticket = begin(client, ana, APP, clock.next_code(secret))["ticket"]
    assert code_of(verify(client, ana, CHANGE, ticket, "ana", 403, new_password=NEW_PASSWORD)) == "fresh_proof_required"


def test_a_locked_session_cannot_change_anything(client, clock):  # noqa: F811
    ana = enrolled(client, "ana")
    secret, _ = add_app(client, ana, "ana", clock)
    ticket = begin(client, ana, CHANGE, clock.next_code(secret))["ticket"]
    post(client, ana, "/session/lock")
    assert code_of(verify(client, ana, CHANGE, ticket, "ana", 403, new_password=NEW_PASSWORD)) == "session_step_up_required"
    for path in (CHANGE, APP):
        assert code_of(begin(client, ana, path, clock.next_code(secret), 403)) == "session_step_up_required"
    session_check(client, ana, "ana")
    forget_limits()
    change(client, ana, "ana", clock.next_code(secret))


def test_the_new_password_must_be_new_and_long_enough(client, clock):  # noqa: F811
    ana = enrolled(client, "ana")
    secret, _ = add_app(client, ana, "ana", clock)
    code = clock.next_code(secret)
    assert code_of(change(client, ana, "ana", code, 422, PASSWORD)) == "password_unchanged"
    change(client, ana, "ana", code, 422, "short")
    guess = client.post("/api/v1/cadence/password/verify", auth=ana, json={
        "ticket": "x" * 43, "credential": {"id": "ana"}, "new_password": PASSWORD})
    assert code_of(guess.json()) == "fresh_proof_required", "this must not reveal whether a guess is the current password"
    change(client, ana, "ana", code)


def test_a_google_account_can_add_a_password(client, clock):  # noqa: F811
    ana = enrolled(client, "ana")
    with psycopg.connect(URL) as connection:
        connection.execute("UPDATE users SET password_hash = '' WHERE username = 'ana'")
    reply = verify(client, ana, APP, begin(client, ana, APP, password=None)["ticket"], "ana")
    secret = b32decode(reply["key"])
    post(client, ana, APP + "/confirm", {"code": clock.next_code(secret)})
    claims = jwt.decode(ana.token, TEST_JWT_SECRET, algorithms=["HS256"])
    fresh_token = ana.token
    ana.token = jwt.encode({**claims, "iat": claims["iat"] - 700}, TEST_JWT_SECRET, algorithm="HS256",
                           headers=dict(jwt.get_unverified_header(ana.token)))
    code = clock.next_code(secret)
    assert code_of(begin(client, ana, CHANGE, code, 403, None)) == "fresh_sign_in_required"
    ana.token = fresh_token
    ticket = begin(client, ana, CHANGE, code, password=None)["ticket"]
    verify(client, ana, CHANGE, ticket, "ana", new_password=NEW_PASSWORD)
    assert login_status(client, "ana", NEW_PASSWORD) == 200


def test_a_failure_half_way_changes_nothing(client, clock):  # noqa: F811
    ana = enrolled(client, "ana")
    secret, _ = add_app(client, ana, "ana", clock)
    code = clock.next_code(secret)
    with psycopg.connect(URL) as connection:
        connection.execute("CREATE FUNCTION refuse() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'no'; END $$")
        connection.execute("CREATE TRIGGER refuse BEFORE UPDATE OF password_hash ON users FOR EACH ROW EXECUTE FUNCTION refuse()")
    change(client, ana, "ana", code, 503)
    assert login_status(client, "ana", PASSWORD) == 200 and status(client, ana)["has_passkey"]
    with psycopg.connect(URL) as connection:
        connection.execute("DROP TRIGGER refuse ON users")
    change(client, ana, "ana", code)


def signed_in(headers, name):
    """The account as a request sees it once past sign-in checks, to call the database step directly."""
    claims = jwt.decode(headers.token, TEST_JWT_SECRET, algorithms=["HS256"])
    return CurrentUser(id=claims["sub"], username=name, session_id=_session_id_from_token(headers.token),
                       expires_at=claims["exp"], issued_at=claims["iat"], jkt=claims["cnf"]["jkt"])


def test_a_spent_code_is_refused_by_the_database_too(client, clock):  # noqa: F811
    ana = enrolled(client, "ana")
    secret, backups = add_app(client, ana, "ana", clock)
    parts, user = client.app.state.cadence.authenticators, signed_in(ana, "ana")
    for code in (clock.next_code(secret), backups[0]):
        checked = parts.check(user, code)
        parts.records.reset_password(user, checked, "first")
        with pytest.raises(AppError) as refused:
            parts.records.reset_password(user, checked, "second")
        assert refused.value.code == "authenticator_code_used"
        with psycopg.connect(URL) as connection:
            assert connection.execute("SELECT password_hash FROM users").fetchone() == ("first",)


def test_reset_recheck_catches_an_app_added_at_the_last_moment(client, clock):  # noqa: F811
    ana = enrolled(client, "ana")
    add_app(client, ana, "ana", clock)
    with pytest.raises(AppError) as refused:
        client.app.state.cadence.authenticators.records.reset_password(signed_in(ana, "ana"), None, "new hash")
    assert refused.value.code == "authenticator_required" and login_status(client, "ana", PASSWORD) == 200


def test_a_password_changed_meanwhile_is_not_overwritten(client, clock):  # noqa: F811
    ana = enrolled(client, "ana")
    secret, _ = add_app(client, ana, "ana", clock)
    parts, user = client.app.state.cadence.authenticators, signed_in(ana, "ana")
    key = client.app.state.cadence.store.passkey(user)
    with pytest.raises(AppError) as refused:
        parts.records.change_password(user, (key[0], key[2], key[2] + 1), parts.check(user, clock.next_code(secret)),
                                      "an older hash", "new hash")
    assert refused.value.code == "password_changed" and login_status(client, "ana", PASSWORD) == 200


def test_resets_run_out_of_guesses(client, clock):  # noqa: F811
    ana = enrolled(client, "ana")
    secret, _ = add_app(client, ana, "ana", clock)
    replies = [reset(client, "ana", clock.wrong(secret)).status_code for _ in range(6)]
    assert replies == [403] * 5 + [429]


def test_setup_recheck_catches_an_app_added_at_the_last_moment(client, clock):  # noqa: F811
    ana = enrolled(client, "ana")
    add_app(client, ana, "ana", clock)
    parts, user = client.app.state.cadence.authenticators, signed_in(ana, "ana")
    key = client.app.state.cadence.store.passkey(user)
    with pytest.raises(AppError) as refused:
        parts.records.start(user, (key[0], key[2], key[2] + 1), None, b"another app")
    assert refused.value.code == "authenticator_required"


REMOVAL = "/authenticator/removal"


def ask_removal(client, headers, name, status_code=200, password=PASSWORD):  # noqa: F811
    ticket = post(client, headers, REMOVAL + "/options", {"password": password})["ticket"]
    return verify(client, headers, REMOVAL, ticket, name, status_code)


def wait_out(seconds=3 * 24 * 3600):
    """Move a waiting removal closer, as if that much time had passed."""
    with psycopg.connect(URL) as connection:
        connection.execute("UPDATE user_authenticators SET removal_at = removal_at - make_interval(secs => %s)", (seconds,))


def test_a_lost_app_comes_off_after_three_days_and_not_before(client, clock):  # noqa: F811
    ana = enrolled(client, "ana")
    add_app(client, ana, "ana", clock)
    forget_limits()
    due = datetime.fromisoformat(ask_removal(client, ana, "ana")["removal_at"])
    assert abs((due - datetime.now(timezone.utc)).total_seconds() - 3 * 24 * 3600) < 60
    wait_out(3 * 24 * 3600 - 60)
    state = status(client, ana)
    assert state["has_authenticator"] and state["authenticator_removal_at"]
    forget_limits()
    assert code_of(begin(client, ana, APP, None, 403)) == "authenticator_required"
    assert code_of(reset(client, "ana").json()) == "authenticator_required"
    wait_out(61)
    state = status(client, ana)
    assert not state["has_authenticator"] and state["authenticator_removal_at"], "the owner must still learn it came off"
    assert code_of(begin(client, ana, CHANGE, "123456", 409)) == "authenticator_missing"
    secret, _ = add_app(client, ana, "ana", clock)
    state = status(client, ana)
    assert state["has_authenticator"] and state["authenticator_removal_at"] is None
    forget_limits()
    change(client, ana, "ana", clock.next_code(secret))


def test_asking_for_removal_needs_the_password_the_passkey_and_an_open_session(client, clock):  # noqa: F811
    ana = enrolled(client, "ana")
    create_passkey(client, account(client, "mallory"), "mallory")
    assert code_of(post(client, ana, REMOVAL + "/options", {"password": PASSWORD}, 409)) == "authenticator_missing"
    add_app(client, ana, "ana", clock)
    forget_limits()
    assert code_of(post(client, ana, REMOVAL + "/options", {"password": "wrong password"}, 401)) == "invalid_confirmation_password"
    assert code_of(post(client, ana, REMOVAL + "/options", {}, 403)) == "password_required"
    assert code_of(ask_removal(client, ana, "mallory", 403)) == "invalid_passkey"
    ticket = post(client, ana, REMOVAL + "/options", {"password": PASSWORD})["ticket"]
    assert code_of(verify(client, ana, APP, ticket, "ana", 403)) == "fresh_proof_required", "not a way to replace the app at once"
    forget_limits()
    ticket = post(client, ana, REMOVAL + "/options", {"password": PASSWORD})["ticket"]
    post(client, ana, "/session/lock")
    assert code_of(verify(client, ana, REMOVAL, ticket, "ana", 403)) == "session_step_up_required"
    assert code_of(post(client, ana, REMOVAL + "/cancel", status=403)) == "session_step_up_required"
    assert status(client, ana)["authenticator_removal_at"] is None


def test_every_session_sees_the_wait_and_any_can_cancel_it(client, clock):  # noqa: F811
    thief = enrolled(client, "ana")
    owner, stranger = sign_in(client, "ana"), enrolled(client, "ben")
    secret, _ = add_app(client, thief, "ana", clock)
    forget_limits()
    due = ask_removal(client, thief, "ana")["removal_at"]
    assert status(client, owner)["authenticator_removal_at"] == due
    assert status(client, stranger)["authenticator_removal_at"] is None
    post(client, stranger, REMOVAL + "/cancel", status=409)
    assert status(client, owner)["authenticator_removal_at"] == due
    assert post(client, owner, REMOVAL + "/cancel") == {"cancelled": True}
    assert status(client, thief)["authenticator_removal_at"] is None
    forget_limits()
    begin(client, owner, CHANGE, clock.next_code(secret))


def test_asking_again_neither_restarts_nor_shortens_the_wait(client, clock):  # noqa: F811
    ana = enrolled(client, "ana")
    add_app(client, ana, "ana", clock)
    forget_limits()
    ask_removal(client, ana, "ana")
    wait_out(24 * 3600)
    due = status(client, ana)["authenticator_removal_at"]
    assert ask_removal(client, ana, "ana")["removal_at"] == due
    post(client, ana, REMOVAL + "/cancel")
    fresh = datetime.fromisoformat(ask_removal(client, ana, "ana")["removal_at"])
    assert fresh > datetime.fromisoformat(due) + timedelta(hours=23), "after a cancel the wait starts over"


@pytest.mark.parametrize("with_backup", [False, True])
def test_using_the_app_calls_off_its_removal(client, clock, with_backup):  # noqa: F811
    ana = enrolled(client, "ana")
    secret, backups = add_app(client, ana, "ana", clock)
    forget_limits()
    ask_removal(client, ana, "ana")
    change(client, ana, "ana", backups[0] if with_backup else clock.next_code(secret))
    state = status(client, sign_in(client, "ana", NEW_PASSWORD))
    assert state["has_authenticator"] and state["authenticator_removal_at"] is None


def test_codes_from_a_removed_app_are_dead_even_mid_way(client, clock):  # noqa: F811
    ana = enrolled(client, "ana")
    secret, backups = add_app(client, ana, "ana", clock)
    forget_limits()
    ask_removal(client, ana, "ana")
    parts, user = client.app.state.cadence.authenticators, signed_in(ana, "ana")
    checked = [parts.check(user, code) for code in (clock.next_code(secret), backups[0])]
    wait_out()
    for factor in checked:
        with pytest.raises(AppError) as refused:
            parts.records.reset_password(user, factor, "new hash")
        assert refused.value.code == "authenticator_code_used"
    assert code_of(post(client, ana, REMOVAL + "/cancel", status=409)) == "authenticator_removed", "too late to bring it back"
    assert login_status(client, "ana", PASSWORD) == 200


def test_the_cleanup_job_wipes_a_removed_apps_key_but_keeps_the_date(client, clock):  # noqa: F811
    from scripts.prune_expired import DELETIONS
    ana, ben = enrolled(client, "ana"), enrolled(client, "ben")
    add_app(client, ben, "ben", clock)
    add_app(client, ana, "ana", clock)
    forget_limits()
    ask_removal(client, ana, "ana")
    with psycopg.connect(URL) as connection:
        assert connection.execute(DELETIONS["removed_authenticators"]).rowcount == 0, "still waiting"
    wait_out()
    with psycopg.connect(URL) as connection:
        assert connection.execute(DELETIONS["removed_authenticators"]).rowcount == 1
        assert connection.execute("SELECT count(*) FROM user_authenticators WHERE secret IS NOT NULL").fetchone() == (1,)
    state = status(client, ana)
    assert not state["has_authenticator"] and state["authenticator_removal_at"] and state["backup_codes_left"] == 0
    assert status(client, ben)["has_authenticator"]
