/*
 * Frontend DPoP client: key handling, proofs on every request, nonce retry,
 * and that a token is never sent without a proof.
 *
 * Node's Web Crypto implements the same API as the browser's; IndexedDB is
 * replaced by an in-memory store here and exercised for real in
 * scripts/e2e_dpop.py.
 */
"use strict";

const { test, beforeEach } = require("node:test");
const assert = require("node:assert/strict");

const { cadence, loginAccount, logoutAccount } = require("../frontend/src/api.js");
const { getSessionNotice, isAuthenticated, logIn, logOut } = require("../frontend/src/auth.js");
const {
  boundKeyId, createSessionKey, currentNonce, loadSessionKey, saveSessionKey, setKeyStore,
} = require("../frontend/src/lib/dpop.js");
const {
  decodePart, fakeToken, jsonResponse, memoryKeyStore, thumbprint, verifyProof, withFetch,
} = require("./dpopTestUtils.js");
const { createHash } = require("node:crypto");

const API = "http://localhost:8000/api/v1";
let store;

beforeEach(() => {
  store = memoryKeyStore();
  setKeyStore(store);
  logOut({ broadcast: false });
});

async function session() {
  const key = await createSessionKey();
  await saveSessionKey(key, Date.now() + 3600_000);
  const token = fakeToken({ sub: "u1", exp: Math.floor(Date.now() / 1000) + 3600, cnf: { jkt: key.jkt } });
  logIn({ token, username: "alice" });
  return { key, token };
}

test("password confirmation preserves the session and a revoked session clears without a broadcast", async () => {
  const { token, key } = await session();
  const call = () => cadence(token, "/passkey/options", { body: { password: "example password" } });

  await withFetch(async () => jsonResponse(401, { error: { code: "invalid_confirmation_password" } }),
    () => assert.rejects(call, { code: "invalid_confirmation_password" }));
  assert.equal(isAuthenticated(), true);

  await withFetch(async () => jsonResponse(401, { error: { code: "invalid_token" } }),
    () => assert.rejects(call, { code: "invalid_token" }));
  assert.equal(isAuthenticated(), false);
  assert.equal(await loadSessionKey(key.jkt), null);
});

/* A sign-in endpoint that binds the token to whatever key signed the proof. */
function signInServer(calls, { tokenType = "DPoP", bindTo } = {}) {
  return async (url, init) => {
    calls.push({ url, init });
    if (url.endsWith("/auth/logout")) return new Response(null, { status: 204 });
    const { header } = await verifyProof(init.headers.DPoP);
    const jkt = bindTo || thumbprint(header.jwk);
    return jsonResponse(200, { access_token: fakeToken({ sub: "u1", exp: 4102444800, cnf: { jkt } }),
      token_type: tokenType });
  };
}

test("key pair is P-256 ECDSA and the private key cannot be exported", async () => {
  const key = await createSessionKey();
  assert.equal(key.privateKey.extractable, false);
  assert.equal(key.privateKey.algorithm.name, "ECDSA");
  assert.equal(key.privateKey.algorithm.namedCurve, "P-256");
  assert.deepEqual(key.privateKey.usages, ["sign"]);
  await assert.rejects(crypto.subtle.exportKey("jwk", key.privateKey));
  await assert.rejects(crypto.subtle.exportKey("pkcs8", key.privateKey));
  assert.deepEqual(Object.keys(key.jwk).sort(), ["crv", "kty", "x", "y"]);
  assert.equal(key.jkt, thumbprint(key.jwk));
});

test("sign-in sends a valid proof and no token, and stores the key only after success", async () => {
  const calls = [];
  const result = await withFetch(signInServer(calls), () => loginAccount({ username: "alice", password: "pw-123456" }));
  assert.equal(result.ok, true);
  assert.equal(calls.length, 1);
  const { init } = calls[0];
  assert.equal(init.headers.Authorization, undefined);
  const proof = await verifyProof(init.headers.DPoP);
  assert.equal(proof.valid, true);
  assert.deepEqual(proof.header.typ, "dpop+jwt");
  assert.equal(proof.header.alg, "ES256");
  assert.equal(proof.claims.htm, "POST");
  assert.equal(proof.claims.htu, API + "/auth/login");
  assert.equal(proof.claims.ath, undefined);
  assert.match(proof.claims.jti, /^[A-Za-z0-9_-]{22}$/);
  assert.ok(Math.abs(proof.claims.iat - Date.now() / 1000) < 5);
  const jkt = boundKeyId(result.token);
  assert.equal(jkt, thumbprint(proof.header.jwk));
  assert.ok(store.map.has(jkt));
  assert.equal(store.map.get(jkt).privateKey.extractable, false);
});

test("sign-in refuses an unbound bearer token or a token bound to another key", async () => {
  for (const options of [{ tokenType: "bearer" }, { bindTo: "A".repeat(43) }]) {
    const calls = [];
    const result = await withFetch(signInServer(calls, options),
      () => loginAccount({ username: "alice", password: "pw-123456" }));
    assert.equal(result.ok, false);
    assert.equal(store.map.size, 0);
  }
});

test("if the browser cannot keep the key, sign-in fails and the new session is revoked", async () => {
  setKeyStore({ ...memoryKeyStore(), async put() { throw new Error("QuotaExceededError"); } });
  const calls = [];
  const result = await withFetch(signInServer(calls), () => loginAccount({ username: "alice", password: "pw-1234567" }));
  assert.equal(result.ok, false);
  assert.equal(result.code, "dpop_unavailable");
  const logout = calls.find((call) => call.url.endsWith("/auth/logout"));
  assert.ok(logout, "the unusable session is signed out");
  assert.match(logout.init.headers.Authorization, /^DPoP /);
  assert.equal((await verifyProof(logout.init.headers.DPoP)).valid, true);
});

test("authenticated requests use the DPoP scheme with a proof bound to the token", async () => {
  const { key, token } = await session();
  let seen;
  await withFetch(async (url, init) => { seen = { url, init }; return jsonResponse(200, { ok: 1 }); },
    () => cadence(token, "/status?x=1"));
  assert.equal(seen.init.headers.Authorization, "DPoP " + token);
  assert.ok(!JSON.stringify(seen.init.headers).includes("Bearer"));
  const proof = await verifyProof(seen.init.headers.DPoP);
  assert.equal(proof.valid, true);
  assert.equal(thumbprint(proof.header.jwk), key.jkt);
  assert.equal(proof.claims.htm, "GET");
  assert.equal(proof.claims.htu, API + "/cadence/status");
  assert.equal(proof.claims.ath, createHash("sha256").update(token).digest("base64url"));
});

test("concurrent requests each get their own proof", async () => {
  const { token } = await session();
  const proofs = [];
  await withFetch(async (url, init) => { proofs.push(init.headers.DPoP); return jsonResponse(200, {}); },
    () => Promise.all(Array.from({ length: 12 }, (_, i) => cadence(token, i % 2 ? "/note" : "/status",
      i % 3 ? {} : { body: { note: "n" } }))));
  const decoded = await Promise.all(proofs.map(verifyProof));
  assert.equal(decoded.length, 12);
  assert.ok(decoded.every((proof) => proof.valid));
  assert.equal(new Set(decoded.map((proof) => proof.claims.jti)).size, 12);
});

test("a use_dpop_nonce answer is retried once with the new nonce and a new jti", async () => {
  const { token } = await session();
  const proofs = [];
  const result = await withFetch(async (url, init) => {
    proofs.push((await verifyProof(init.headers.DPoP)).claims);
    if (proofs.length === 1) {
      return jsonResponse(401, { error: { code: "use_dpop_nonce", message: "m" } },
        { "DPoP-Nonce": "server-nonce-1", "WWW-Authenticate": 'DPoP error="use_dpop_nonce"' });
    }
    return jsonResponse(200, { done: true }, { "DPoP-Nonce": "server-nonce-2" });
  }, () => cadence(token, "/note", { body: { note: "x" } }));
  assert.deepEqual(result, { done: true });
  assert.equal(proofs.length, 2);
  assert.equal(proofs[1].nonce, "server-nonce-1");
  assert.notEqual(proofs[0].jti, proofs[1].jti);
  assert.equal(currentNonce(), "server-nonce-2");
  assert.equal(isAuthenticated(), true);
});

test("a persistent nonce challenge is not retried forever and does not end the session", async () => {
  const { token } = await session();
  let calls = 0;
  await withFetch(async () => {
    calls += 1;
    return jsonResponse(401, { error: { code: "use_dpop_nonce", message: "m" } }, { "DPoP-Nonce": "n" + calls });
  }, () => assert.rejects(cadence(token, "/status"), (error) => error.code === "use_dpop_nonce"));
  assert.equal(calls, 2);
  assert.equal(isAuthenticated(), true);
});

test("a missing key ends the session and never sends the token", async () => {
  const { key, token } = await session();
  store.map.delete(key.jkt);
  setKeyStore(store); // a reload: the in-memory cache is gone
  let fetched = false;
  await withFetch(async () => { fetched = true; return jsonResponse(200, {}); },
    () => assert.rejects(cadence(token, "/note"), (error) => error.code === "dpop_key_missing"));
  assert.equal(fetched, false);
  assert.equal(isAuthenticated(), false);
  assert.match(getSessionNotice(), /security key/);
});

test("a token without a key binding is never sent", async () => {
  const token = fakeToken({ sub: "u1", exp: 4102444800 });
  logIn({ token, username: "alice" });
  let fetched = false;
  await withFetch(async () => { fetched = true; return jsonResponse(200, {}); },
    () => assert.rejects(cadence(token, "/status")));
  assert.equal(fetched, false);
});

test("a reloaded page finds its key again", async () => {
  const { key, token } = await session();
  setKeyStore(store); // new page: empty cache, same persistent store
  assert.equal((await loadSessionKey(key.jkt)).jkt, key.jkt);
  let seen;
  await withFetch(async (url, init) => { seen = init; return jsonResponse(200, {}); }, () => cadence(token, "/status"));
  assert.equal(thumbprint((await verifyProof(seen.headers.DPoP)).header.jwk), key.jkt);
});

test("a rejected proof ends the session", async () => {
  const { token } = await session();
  await withFetch(async () => jsonResponse(401, { error: { code: "invalid_dpop_proof", message: "m" } }),
    () => assert.rejects(cadence(token, "/status")));
  assert.equal(isAuthenticated(), false);
});

test("sign-out is signed and deletes the key", async () => {
  const { key, token } = await session();
  let seen;
  const result = await withFetch(async (url, init) => { seen = { url, init }; return new Response(null, { status: 204 }); },
    () => logoutAccount({ token }));
  assert.equal(result.ok, true);
  assert.equal((await verifyProof(seen.init.headers.DPoP)).claims.htm, "POST");
  logOut();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(store.map.has(key.jkt), false);
});

test("separate sign-ins keep separate keys", async () => {
  const first = await session();
  const second = await session();
  assert.notEqual(first.key.jkt, second.key.jkt);
  assert.ok(store.map.has(first.key.jkt) && store.map.has(second.key.jkt));
  assert.equal(decodePart(first.token.split(".")[1]).cnf.jkt, first.key.jkt);
});
