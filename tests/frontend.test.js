/*
 * Behavioral Biometric Authentication — Phase 12
 * Frontend integration tests (auth store, API client, payloads, privacy,
 * enrollment session limit).
 *
 * Run with: npm test
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");

const { createSessionStore, STORAGE_KEY } = require("../frontend/src/auth.js");
const {
  normalizeApiBaseUrl,
  registerAccount,
  loginAccount,
  cadence,
} = require("../frontend/src/api.js");
const { createSessionKey, saveSessionKey, setKeyStore } = require("../frontend/src/lib/dpop.js");
const { decodePart, fakeToken, memoryKeyStore, thumbprint } = require("./dpopTestUtils.js");

setKeyStore(memoryKeyStore());

/* A signed-in session whose key is stored, as after a real sign-in. */
async function boundSession() {
  const key = await createSessionKey();
  await saveSessionKey(key, Date.now() + 3600_000);
  return fakeToken({ sub: "u1", exp: Math.floor(Date.now() / 1000) + 3600, cnf: { jkt: key.jkt } });
}

function memoryStorage() {
  const map = new Map();
  return {
    getItem(key) {
      return map.has(key) ? map.get(key) : null;
    },
    setItem(key, value) {
      map.set(key, value);
    },
    removeItem(key) {
      map.delete(key);
    },
  };
}

function jsonResponse(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

async function withFetch(fetchImpl, fn) {
  const original = globalThis.fetch;
  globalThis.fetch = fetchImpl;
  try {
    return await fn();
  } finally {
    if (original) {
      globalThis.fetch = original;
    } else {
      delete globalThis.fetch;
    }
  }
}

/* --------------------------- auth store ----------------------------- */

test("20. auth store login exposes token, username and flags", () => {
  const store = createSessionStore(null);
  store.logIn({ token: "tok123", username: "alice" });
  assert.equal(store.isAuthenticated(), true);
  assert.equal(store.getAccessToken(), "tok123");
  assert.equal(store.getUsername(), "alice");
  assert.deepEqual(store.getState(), { accessToken: "tok123", username: "alice" });
});

test("21. auth store ignores empty token on login", () => {
  const store = createSessionStore(null);
  store.logIn({ token: "", username: "alice" });
  assert.equal(store.isAuthenticated(), false);
  store.logIn({ token: null, username: "alice" });
  assert.equal(store.isAuthenticated(), false);
});

test("22. auth store logout clears the session", () => {
  const store = createSessionStore(null);
  store.logIn({ token: "tok123", username: "alice" });
  store.logOut();
  assert.equal(store.isAuthenticated(), false);
  assert.equal(store.getAccessToken(), null);
});

test("23. auth store restores a session from storage (page refresh)", () => {
  const storage = memoryStorage();
  const first = createSessionStore(storage);
  first.logIn({ token: "tok456", username: "bob" });
  const second = createSessionStore(storage);
  assert.equal(second.isAuthenticated(), true);
  assert.deepEqual(second.getState(), { accessToken: "tok456", username: "bob" });
});

test("24. auth store never persists a password", () => {
  const storage = memoryStorage();
  const store = createSessionStore(storage);
  store.logIn({ token: "tok789", username: "carol" });
  const raw = storage.getItem(STORAGE_KEY);
  assert.ok(raw);
  const parsed = JSON.parse(raw);
  assert.equal("password" in parsed, false);
});

test("25. auth store emits to subscribers on change", () => {
  const store = createSessionStore(null);
  let seen = null;
  store.subscribe(() => {
    seen = store.getSnapshot();
  });
  store.logIn({ token: "tok", username: "eve" });
  assert.deepEqual(seen, { accessToken: "tok", username: "eve" });
});

/* --------------------------- API client ----------------------------- */

test("25b. normalizeApiBaseUrl strips Git Bash / MSYS Windows drive mangling", () => {
  assert.equal(
    normalizeApiBaseUrl("C:/Program Files/Git/api/v1"),
    "/api/v1"
  );
  assert.equal(
    normalizeApiBaseUrl("C:\\Program Files\\Git\\api\\v1"),
    "/api/v1"
  );
  assert.equal(normalizeApiBaseUrl("/api/v1/"), "/api/v1");
  assert.equal(normalizeApiBaseUrl("/api/v1"), "/api/v1");
  assert.equal(
    normalizeApiBaseUrl("http://localhost:8000/api/v1"),
    "http://localhost:8000/api/v1"
  );
  assert.equal(normalizeApiBaseUrl(null), "http://localhost:8000/api/v1");
  assert.equal(normalizeApiBaseUrl(""), "http://localhost:8000/api/v1");
});

test("26. registerAccount posts credentials and returns the user", async () => {
  await withFetch(async (url, init) => {
    assert.equal(url.endsWith("/auth/register"), true);
    assert.equal(init.method, "POST");
    assert.equal(init.headers["Content-Type"], "application/json");
    assert.deepEqual(JSON.parse(init.body), { username: "alice", password: "secret123" });
    return jsonResponse(201, { id: "u1", username: "alice", created_at: "2025-01-01" });
  }, async () => {
    const result = await registerAccount({ username: "alice", password: "secret123" });
    assert.equal(result.ok, true);
    assert.equal(result.user.username, "alice");
  });
});

test("27. API client maps structured error envelopes", async () => {
  await withFetch(async () => {
    return jsonResponse(409, {
      error: { code: "username_exists", message: "username already taken" },
    });
  }, async () => {
    const result = await registerAccount({ username: "alice", password: "secret123" });
    assert.equal(result.ok, false);
    assert.equal(result.status, 409);
    assert.equal(result.code, "username_exists");
    assert.equal(result.message, "username already taken");
  });
});

test("28. loginAccount returns an access token bound to its new key", async () => {
  let issued;
  await withFetch(async (url, init) => {
    const jkt = thumbprint(decodePart(init.headers.DPoP.split(".")[0]).jwk);
    issued = fakeToken({ sub: "u1", exp: Math.floor(Date.now() / 1000) + 60, cnf: { jkt } });
    return jsonResponse(200, { access_token: issued, token_type: "DPoP" });
  }, async () => {
    const result = await loginAccount({ username: "alice", password: "secret123" });
    assert.equal(result.ok, true);
    assert.equal(result.token, issued);
    assert.equal(result.tokenType, "DPoP");
  });
});

test("29. loginAccount fails when the token is absent", async () => {
  await withFetch(async () => {
    return jsonResponse(200, { token_type: "DPoP" });
  }, async () => {
    const result = await loginAccount({ username: "alice", password: "secret123" });
    assert.equal(result.ok, false);
    assert.equal(result.status, 502);
  });
});

test("30. network failure surfaces status 0", async () => {
  await withFetch(async () => {
    throw new TypeError("fetch failed");
  }, async () => {
    const result = await registerAccount({ username: "alice", password: "secret123" });
    assert.equal(result.ok, false);
    assert.equal(result.status, 0);
  });
});

test("31. aborted request surfaces code timeout", async () => {
  await withFetch(async () => {
    const error = new Error("aborted");
    error.name = "AbortError";
    throw error;
  }, async () => {
    const result = await cadence(await boundSession(), "/status").catch((error) => error);
    assert.equal(result.status, 0);
    assert.equal(result.code, "timeout");
  });
});

test("32. cadence() returns data and throws structured errors", async () => {
  const token = await boundSession();
  await withFetch(async (url, init) => {
    assert.match(url, /\/cadence\/status$/);
    assert.equal(init.headers.Authorization, "DPoP " + token);
    assert.ok(init.headers.DPoP);
    return jsonResponse(200, { revision: 3 });
  }, async () => assert.deepEqual(await cadence(token, "/status"), { revision: 3 }));
  await withFetch(async () => jsonResponse(403, { error: { code: "fresh_evidence_required", message: "m" } }), async () => {
    await assert.rejects(cadence(token, "/note", { body: { note: "x" } }),
      (error) => error.code === "fresh_evidence_required" && error.status === 403);
  });
});
