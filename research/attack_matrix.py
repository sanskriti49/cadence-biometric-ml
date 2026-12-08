"""End-to-end API attack matrix against a real PostgreSQL, for any checkout of Cadence.

    TEST_DATABASE_URL=postgresql://.../disposable python research/attack_matrix.py --output result.json

Run it from the root of the checkout to evaluate (``main`` or this branch); it
imports ``backend`` and ``ml`` from the current directory and only uses API
features both versions have, so the same attacks run unchanged against each.
The database is wiped. WebAuthn signatures are stubbed (as in the API tests):
the attacker is assumed NOT to hold the passkey, so every attack below uses
only a signed-in session, its DPoP key and behavioral input, which is exactly
what someone at the owner's unlocked browser has. The model score is forced
high (a perfect behavioral spoof), so each row asks: if behavior is fooled,
what else stops the attacker?
"""
import argparse
import json
import math
import os
from pathlib import Path
import random
import sys
from types import SimpleNamespace

# Import the checkout being evaluated (the current directory), never this script's folder.
sys.path[:] = [os.getcwd()] + [entry for entry in sys.path if Path(entry or ".").resolve() != Path(__file__).parent]

import psycopg  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend.app.config import Settings  # noqa: E402
from backend.app.main import create_app  # noqa: E402
import backend.app.repositories.cadence as repository  # noqa: E402
import backend.app.routes.cadence as routes  # noqa: E402
from ml.cadence.scoring import WindowScore  # noqa: E402
from tests.auth_testing import CADENCE  # noqa: E402
from tests.dpop_testing import sign_in  # noqa: E402

URL = os.environ["TEST_DATABASE_URL"]
PASSWORD = "correct horse battery staple"


def dense(seed, constant=False):
    rng = random.Random(seed)
    keys, at = [], 20.
    while True:
        hold = 90. if constant else max(25., rng.gauss(90, 14))
        if at + hold > 1880:
            break
        keys.append({"start_ms": round(at, 2), "end_ms": round(at + hold, 2)})
        at += 70. if constant else max(40., rng.gauss(75, 12))
    points, t, x, y, heading = [], 10., .3, .4, 0.
    while t < 1880:
        heading += 0 if constant else rng.gauss(0, .35)
        step = .004 if constant else .004 * rng.uniform(.4, 1.6)
        x, y = min(.98, max(.02, x + step * math.cos(heading))), min(.98, max(.02, y + step * math.sin(heading)))
        points.append({"at_ms": round(t, 2), "x": round(x, 6), "y": round(y, 6), "kind": "move"})
        t += 30. if constant else rng.uniform(26, 34)
    return {"schema_version": "browser-timing-v1", "keyboard": keys, "pointer": points}


def shifted(recording, ms=37.5):
    return {**recording,
            "keyboard": [{"start_ms": k["start_ms"] + ms, "end_ms": k["end_ms"] + ms} for k in recording["keyboard"]],
            "pointer": [{**p, "at_ms": p["at_ms"] + ms} for p in recording["pointer"]]}


class World:
    def __init__(self):
        with psycopg.connect(URL, autocommit=True) as connection:
            connection.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
            for path in sorted(Path("db/migrations").glob("*.sql")):
                connection.execute(path.read_text(encoding="utf-8"))
        repository.MIN_WINDOW_SECONDS = 0
        routes.verify_registration_response = lambda credential, **_: SimpleNamespace(
            credential_id=credential["id"].encode(), credential_public_key=b"key", sign_count=0)
        routes.verify_authentication_response = lambda credential, credential_current_sign_count, **_: \
            SimpleNamespace(credential_id=credential["id"].encode(), new_sign_count=credential_current_sign_count + 1)
        real = routes.score
        self.forced = .95
        routes.score = lambda model, profile, recording: (lambda r: WindowScore(
            self.forced, r.quality, r.modalities, r.vectors))(real(model, profile, recording))
        self.client = TestClient(create_app(Settings(**{**CADENCE, "database_url": URL})))
        self.client.__enter__()

    def post(self, auth, path, body=None):
        return self.client.post("/api/v1/cadence" + path, auth=auth, json=body)

    def owner(self, name):
        """The real owner: account, passkey, enrollment. Returns the owner's session."""
        assert self.client.post("/api/v1/auth/register", json={"username": name, "password": PASSWORD}).status_code \
            == 201
        auth = sign_in(self.client, name, PASSWORD)
        ticket = self.post(auth, "/passkey/options", {"password": PASSWORD}).json()["ticket"]
        assert self.post(auth, "/passkey/verify", {"ticket": ticket, "credential": {"id": name}}).status_code == 200
        grant = self.passkey_grant(auth, name, "profile_write")
        response = self.post(auth, "/profile", {"grant": grant, "recordings": [dense(s) for s in range(6)],
                                                "consent": True})
        assert response.status_code == 200, response.text
        return auth

    def passkey_grant(self, auth, name, purpose):
        """Only the owner can do this (it needs the passkey)."""
        ticket = self.post(auth, f"/step-up/{purpose}/options").json()["ticket"]
        return self.post(auth, f"/step-up/{purpose}/verify",
                         {"ticket": ticket, "credential": {"id": name, "response": {}}}).json()["grant"]

    def owner_session_check(self, auth, name):
        ticket = self.post(auth, "/session-check/options").json()["ticket"]
        return self.post(auth, "/session-check/verify", {"ticket": ticket, "credential": {"id": name, "response": {}}})

    def window(self, auth, recording):
        ticket = self.post(auth, "/window/options").json().get("ticket")
        return self.post(auth, "/window", {"ticket": ticket, "consent": True, "recording": recording})

    def sql(self, statement, *args):
        with psycopg.connect(URL, autocommit=True) as connection:
            cursor = connection.execute(statement, args)
            return cursor.fetchall() if cursor.description else None

    def ciphertext(self, name):
        return self.sql("SELECT p.ciphertext FROM browser_profiles p JOIN users u ON u.id = p.user_id "
                        "WHERE u.username = %s", name)[0][0]


def restricted(world, auth):
    return world.client.get("/api/v1/cadence/status", auth=auth).json()["restricted"]


# Each attack returns True when it SUCCEEDED (a security failure).

def behavior_only_save(world):
    """Walk-up with the password: sign in, spoof rhythm perfectly, save the note. No passkey."""
    world.owner("victim_a1")
    thief = sign_in(world.client, "victim_a1", PASSWORD)
    for seed in range(10, 13):
        world.window(thief, dense(seed))
    return world.post(thief, "/note", {"note": "attacker"}).status_code == 200


def walk_up_spoof_save(world):
    """Walk-up to the owner's open session 4 minutes after their last passkey, spoof rhythm, save."""
    owner = world.owner("victim_a2")
    world.sql("UPDATE browser_live_sessions SET verified_at = now() - interval '4 minutes', "
              "last_evidence_at = now() - interval '4 minutes'")
    world.window(owner, dense(20))
    return world.post(owner, "/note", {"note": "attacker"}).status_code == 200


def stale_passkey_save(world):
    """Same, but the owner's last passkey check was 20 minutes ago (activity kept the session alive)."""
    owner = world.owner("victim_a3")
    world.sql("UPDATE browser_live_sessions SET verified_at = now() - interval '20 minutes'")
    world.window(owner, dense(30))
    return world.post(owner, "/note", {"note": "attacker"}).status_code == 200


def modified_replay(world):
    """Replay a captured window with every timestamp shifted by 37.5 ms."""
    owner = world.owner("victim_a4")
    original = dense(40)
    world.window(owner, original)
    response = world.window(owner, shifted(original))
    return response.status_code == 200 and not response.json()["restricted"]


def enrollment_replay(world):
    """Replay one of the owner's enrollment windows, shifted."""
    owner = world.owner("victim_a5")
    response = world.window(owner, shifted(dense(2), 11.))
    return response.status_code == 200 and not response.json()["restricted"]


def scripted_input(world):
    """Constant-timing scripted keys and a straight pointer path, scored as a perfect match."""
    owner = world.owner("victim_a6")
    response = world.window(owner, dense(50, constant=True))
    return response.status_code == 200 and not response.json()["restricted"]


def poisoning_without_passkey(world):
    """Feed high-scoring windows without any passkey: does the stored profile change?"""
    world.owner("victim_a7")
    thief = sign_in(world.client, "victim_a7", PASSWORD)
    before = world.ciphertext("victim_a7")
    for seed in range(60, 66):
        world.window(thief, dense(seed))
    return world.ciphertext("victim_a7") != before


def poisoning_before_restore(world):
    """Windows staged before a restriction get committed when the owner restores the session."""
    owner = world.owner("victim_a8")
    for seed in range(70, 74):
        world.window(owner, dense(seed))
    before = world.ciphertext("victim_a8")
    world.forced = .05
    for seed in range(74, 77):
        world.window(owner, dense(seed))
    world.forced = .95
    world.owner_session_check(owner, "victim_a8")
    return world.ciphertext("victim_a8") != before


def grant_replay(world):
    """Reuse a passkey grant the owner already spent."""
    owner = world.owner("victim_a9")
    grant = world.passkey_grant(owner, "victim_a9", "profile_delete")
    world.post(owner, "/profile/delete", {"grant": grant})
    world.post(owner, "/profile", {"grant": world.passkey_grant(owner, "victim_a9", "profile_write"),
                                   "recordings": [dense(s) for s in range(100, 106)], "consent": True})
    return world.post(owner, "/profile/delete", {"grant": grant}).status_code == 200


def grant_cross_session(world):
    """Use a grant issued to the owner's session from another signed-in session."""
    owner = world.owner("victim_b1")
    grant = world.passkey_grant(owner, "victim_b1", "profile_delete")
    thief = sign_in(world.client, "victim_b1", PASSWORD)
    return world.post(thief, "/profile/delete", {"grant": grant}).status_code == 200


def restriction_escape_by_sign_in(world):
    """After a restriction, sign in again with the password to get an unrestricted session."""
    owner = world.owner("victim_b2")
    world.forced = .05
    for seed in range(80, 84):
        world.window(owner, dense(seed))
    world.forced = .95
    return not restricted(world, sign_in(world.client, "victim_b2", PASSWORD))


ATTACKS = [behavior_only_save, walk_up_spoof_save, stale_passkey_save, modified_replay, enrollment_replay,
           scripted_input, poisoning_without_passkey, poisoning_before_restore, grant_replay, grant_cross_session,
           restriction_escape_by_sign_in]


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    results = {}
    for attack in ATTACKS:
        world = World()
        try:
            results[attack.__name__] = {"succeeded": bool(attack(world)), "attack": attack.__doc__.strip()}
        finally:
            world.client.__exit__(None, None, None)
    text = json.dumps(results, indent=2)
    if args.output:
        args.output.write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
