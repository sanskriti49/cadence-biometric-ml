"""Browser demonstration: a stolen access token cannot be used from another browser.

Start Cadence first (python scripts/start_cadence.py), then:

    python scripts/e2e_dpop.py --origin http://localhost:5193 --api http://localhost:5193/api/v1

Two isolated Chromium contexts stand in for two computers:

* the owner signs up in context A; the session's ECDSA key is created
  non-extractable in A's IndexedDB and every API call carries a DPoP proof;
* the access token is copied out of A (as an XSS payload, a log or a
  malicious extension could) and planted in context B, and also replayed by a
  plain HTTP client. Every attempt is refused, and B never even sends the token;
* A keeps working: reloads, concurrent calls, a second tab, sign-out, and
  recovery after its key storage is wiped (by signing in again).

It also measures the browser-side cost of a proof. Exits non-zero on any failure.
"""
import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path
from uuid import uuid4

import httpx
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.dpop_testing import DPoPAuth, DPoPKey

SESSION_KEY = "bba.session.v1"
KEY_RECORDS = """async () => {
  const db = await new Promise((resolve, reject) => {
    const open = indexedDB.open("cadence-dpop");
    open.onsuccess = () => resolve(open.result);
    open.onerror = () => reject(open.error);
  });
  if (!db.objectStoreNames.contains("keys")) { db.close(); return []; }
  const records = await new Promise((resolve, reject) => {
    const get = db.transaction("keys").objectStore("keys").getAll();
    get.onsuccess = () => resolve(get.result);
    get.onerror = () => reject(get.error);
  });
  db.close();
  const out = [];
  for (const record of records) {
    let exported = "refused";
    try { await crypto.subtle.exportKey("jwk", record.privateKey); exported = "EXPORTED"; } catch {}
    out.push({ jkt: record.jkt, extractable: record.privateKey.extractable, type: record.privateKey.type,
               curve: record.privateKey.algorithm.namedCurve, exported });
  }
  return out;
}"""


def token_of(page):
    raw = page.evaluate(f"() => sessionStorage.getItem('{SESSION_KEY}')")
    return json.loads(raw)["accessToken"] if raw else None


def claims_of(token):
    import base64

    return json.loads(base64.urlsafe_b64decode(token.split(".")[1] + "=="))


def watch(context, api):
    seen = []
    context.on("request", lambda request: seen.append((request.method, request.url, request.headers))
               if request.url.startswith(api) else None)
    return seen


def sign_in(page, origin, username, password):
    page.goto(origin + "/login")
    page.locator("#lgn-username").fill(username)
    page.locator("#lgn-password").fill(password)
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("heading", name="Create your passkey")).to_be_visible(timeout=20_000)


def step(text):
    print(text, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--origin", default="http://localhost:5193")
    parser.add_argument("--api", default="http://localhost:5193/api/v1")
    parser.add_argument("--headed", action="store_true")
    args = parser.parse_args()
    username, password = "dpop-" + uuid4().hex[:10], "Dpop-" + uuid4().hex
    executable = os.getenv("CADENCE_CHROMIUM")
    results = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=not args.headed, executable_path=executable or None)
        owner_context = browser.new_context()
        thief_context = browser.new_context()
        owner_requests = watch(owner_context, args.api)
        thief_requests = watch(thief_context, args.api)
        owner = owner_context.new_page()
        errors = []
        owner.on("pageerror", lambda error: errors.append(str(error)))

        step("1. owner signs up in browser A")
        owner.goto(args.origin + "/register")
        owner.locator("#reg-username").fill(username)
        owner.locator("#reg-password").fill(password)
        owner.get_by_role("button", name="Create account").click()
        expect(owner.get_by_role("heading", name="Create your passkey")).to_be_visible(timeout=20_000)
        token = token_of(owner)
        records = owner.evaluate(KEY_RECORDS)
        jkt = claims_of(token)["cnf"]["jkt"]
        step(f"   token bound to key {jkt[:12]}…; key in IndexedDB: {records}")
        assert [record["jkt"] for record in records] == [jkt]
        assert records[0] == {"jkt": jkt, "extractable": False, "type": "private", "curve": "P-256",
                              "exported": "refused"}
        authenticated = [r for r in owner_requests if "authorization" in r[2]]
        assert authenticated, "the app made authenticated calls"
        assert all(r[2]["authorization"].startswith("DPoP ") and r[2].get("dpop") for r in authenticated)
        assert not any("bearer" in json.dumps(r[2]).lower() for r in owner_requests)
        step(f"   {len(authenticated)} authenticated calls from A, every one 'Authorization: DPoP' + a proof")

        step("2. the token is stolen and planted in browser B")
        thief_context.add_init_script(
            f"sessionStorage.setItem('{SESSION_KEY}', JSON.stringify({{accessToken: {json.dumps(token)}, "
            f"username: {json.dumps(username)}}}));")
        thief = thief_context.new_page()
        thief.goto(args.origin + "/app")
        expect(thief.get_by_text("security key is no longer available")).to_be_visible(timeout=20_000)
        expect(thief.locator("#lgn-username")).to_be_visible()
        leaked = [r for r in thief_requests if token in json.dumps(r[2])]
        assert leaked == [], f"browser B sent the stolen token: {leaked}"
        step("   B has no key for it: the app signed out without sending the token")

        step("3. the thief replays the token by hand from browser B")
        attempts = thief.evaluate("""async ({ api, token }) => {
          const call = async (headers) => {
            const response = await fetch(api + "/cadence/status", { headers });
            return [response.status, (await response.json()).error?.code];
          };
          const out = {};
          out.bearer = await call({ Authorization: "Bearer " + token });
          out.dpopWithoutProof = await call({ Authorization: "DPoP " + token });
          // A real proof from a fresh key in this browser, with a current nonce and the right ath.
          const pair = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, false, ["sign"]);
          const { crv, kty, x, y } = await crypto.subtle.exportKey("jwk", pair.publicKey);
          const b64 = (bytes) => btoa(String.fromCharCode(...bytes)).replace(/\\+/g, "-").replace(/\\//g, "_")
            .replace(/=+$/, "");
          const part = (value) => b64(new TextEncoder().encode(JSON.stringify(value)));
          const nonce = (await fetch(api + "/health")).headers.get("DPoP-Nonce");
          const ath = b64(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(token))));
          const input = part({ typ: "dpop+jwt", alg: "ES256", jwk: { crv, kty, x, y } }) + "." + part({
            jti: b64(crypto.getRandomValues(new Uint8Array(16))), htm: "GET", htu: api + "/cadence/status",
            iat: Math.floor(Date.now() / 1000), ath, nonce });
          const signature = await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, pair.privateKey,
            new TextEncoder().encode(input));
          out.dpopWithThiefKey = await call({ Authorization: "DPoP " + token,
            DPoP: input + "." + b64(new Uint8Array(signature)) });
          return out;
        }""", {"api": args.api, "token": token})
        step(f"   {attempts}")
        assert attempts == {"bearer": [401, "invalid_token"], "dpopWithoutProof": [401, "invalid_dpop_proof"],
                            "dpopWithThiefKey": [401, "invalid_dpop_proof"]}

        step("4. the thief replays the token from a script on another machine")
        with httpx.Client(base_url=args.api, timeout=10) as api:
            outside = {
                "bearer": api.get("/cadence/status", headers={"Authorization": "Bearer " + token}),
                "attacker_key": api.get("/cadence/status", auth=DPoPAuth(DPoPKey(), token)),
                "rebind_via_login": api.post("/auth/login", json={"username": username, "password": "guess"},
                                             headers={"Authorization": "DPoP " + token}, auth=DPoPAuth()),
            }
        summary = {name: (r.status_code, r.json()["error"]["code"]) for name, r in outside.items()}
        step(f"   {summary}")
        assert summary == {"bearer": (401, "invalid_token"), "attacker_key": (401, "invalid_dpop_proof"),
                           "rebind_via_login": (401, "invalid_credentials")}

        step("5. browser A is unaffected: reload, concurrent calls, a second tab")
        owner_requests.clear()
        # Long after signing in, the first passkey asks for the password again.
        owner.route("**/cadence/status", lambda route: route.fulfill(
            json={**route.fetch().json(), "needs_password": True}))
        owner.reload()
        expect(owner.get_by_role("heading", name="Create your passkey")).to_be_visible(timeout=20_000)
        assert token_of(owner) == token
        concurrent = owner.evaluate("""async (token) => {
          const { cadence } = await import("/src/api.js");
          const paths = ["/status", "/activity", "/status", "/activity", "/status", "/activity", "/status", "/activity"];
          return Promise.all(paths.map((path) => cadence(token, path).then(() => "ok", (e) => e.code)));
        }""", token)
        assert concurrent == ["ok"] * 8, concurrent
        statuses = [r for r in owner_requests if "authorization" in r[2]]
        jtis = {json.loads(__import__("base64").urlsafe_b64decode(r[2]["dpop"].split(".")[1] + "=="))["jti"]
                for r in statuses}
        assert len(jtis) == len(statuses)
        step(f"   after reload: {len(statuses)} signed calls incl. 8 concurrent, {len(jtis)} distinct proofs")

        second = owner_context.new_page()
        sign_in(second, args.origin, username, password)
        keys = owner.evaluate(KEY_RECORDS)
        assert len(keys) == 2 and all(not record["extractable"] for record in keys)
        second.get_by_role("button", name="Sign out").click()
        expect(second).to_have_url(args.origin + "/login", timeout=20_000)
        assert [record["jkt"] for record in owner.evaluate(KEY_RECORDS)] == [jkt]
        # Long after signing in, the first passkey asks for the password again.
        owner.route("**/cadence/status", lambda route: route.fulfill(
            json={**route.fetch().json(), "needs_password": True}))
        owner.reload()
        expect(owner.get_by_role("heading", name="Create your passkey")).to_be_visible(timeout=20_000)
        step("   second tab: its own key; signing it out removed only its key; tab 1 still works")

        step("6. browser-side cost of one proof (Web Crypto ES256 + SHA-256 ath)")
        timing = owner.evaluate("""async (token) => {
          const { createProof, loadSessionKey, boundKeyId } = await import("/src/lib/dpop.js");
          const key = await loadSessionKey(boundKeyId(token));
          const times = [];
          for (let i = 0; i < 300; i += 1) {
            const start = performance.now();
            await createProof(key, { method: "POST", url: "/api/v1/cadence/window", accessToken: token });
            times.push(performance.now() - start);
          }
          return times;
        }""", token)
        results["proof_ms_median"] = round(statistics.median(timing), 3)
        results["proof_ms_p95"] = round(sorted(timing)[int(len(timing) * .95)], 3)
        step(f"   median {results['proof_ms_median']} ms, p95 {results['proof_ms_p95']} ms over 300 proofs")

        step("7. key loss: wipe A's key storage, then recover by signing in again")
        owner.evaluate("""() => new Promise((resolve, reject) => {
          const request = indexedDB.deleteDatabase("cadence-dpop");
          request.onsuccess = resolve; request.onerror = reject; request.onblocked = resolve;
        })""")
        owner_requests.clear()
        owner.reload()
        expect(owner.get_by_text("security key is no longer available")).to_be_visible(timeout=20_000)
        assert not [r for r in owner_requests if token in json.dumps(r[2])], "the orphaned token was sent"
        sign_in(owner, args.origin, username, password)
        new_token = token_of(owner)
        assert claims_of(new_token)["cnf"]["jkt"] != jkt
        step("   signed out without sending the orphaned token; new sign-in with a new key works")

        step("8. a cloned tab revokes the session without BroadcastChannel")
        owner_context.add_init_script("Object.defineProperty(window, 'BroadcastChannel', { value: undefined })")
        # Long after signing in, the first passkey asks for the password again.
        owner.route("**/cadence/status", lambda route: route.fulfill(
            json={**route.fetch().json(), "needs_password": True}))
        owner.reload()
        expect(owner.get_by_role("heading", name="Create your passkey")).to_be_visible(timeout=20_000)
        owner.get_by_label("Your account password").fill("incorrect confirmation password")
        owner.get_by_role("button", name="Create passkey").click()
        expect(owner.get_by_text("That password is not correct.")).to_be_visible(timeout=20_000)
        owner.unroute("**/cadence/status")
        assert token_of(owner) == new_token

        with owner.expect_popup() as popup:
            owner.evaluate("window.open('/app', '_blank')")
        clone = popup.value
        expect(clone.get_by_role("heading", name="Create your passkey")).to_be_visible(timeout=20_000)
        assert token_of(clone) == new_token
        clone.get_by_role("button", name="Sign out").click()
        expect(clone).to_have_url(args.origin + "/login", timeout=20_000)
        owner.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(owner).to_have_url(args.origin + "/login", timeout=20_000)
        assert token_of(owner) is None
        owner.wait_for_timeout(300)
        assert owner.evaluate(KEY_RECORDS) == []
        assert not errors, errors
        browser.close()
    print("E2E DPOP OK", json.dumps(results))


if __name__ == "__main__":
    main()
