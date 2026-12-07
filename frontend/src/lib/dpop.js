/*
 * DPoP proof of possession for Cadence sessions (after RFC 9449).
 *
 * At sign-in the browser generates an ECDSA P-256 key pair with Web Crypto. The
 * private key is created non-extractable: page scripts can ask the browser to
 * sign with it, but cannot read its bytes. The server binds the access token to
 * the public key's RFC 7638 thumbprint (cnf.jkt). Every authenticated request
 * then carries a fresh proof signed by that key, so a copied token is useless
 * on another device.
 *
 * Keys are kept as CryptoKey objects in IndexedDB, one record per session,
 * keyed by thumbprint. The access token in sessionStorage carries its own
 * cnf.jkt, so a reloaded or duplicated tab finds its key, while two tabs signed
 * in separately never overwrite each other's keys. A record is deleted at
 * sign-out and pruned once its token has expired.
 *
 * Nothing here ever falls back to sending a bearer token. If the key is
 * missing or Web Crypto/IndexedDB is unavailable, the request is not sent.
 */

const DB_NAME = "cadence-dpop";
const STORE = "keys";
const JKT = /^[A-Za-z0-9_-]{43}$/;
const NONCE = /^[A-Za-z0-9_-]{1,64}$/;
const encoder = new TextEncoder();

export class DPoPUnavailableError extends Error {
  constructor(message = "This browser cannot protect a Cadence session.") {
    super(message);
    this.name = "DPoPUnavailableError";
  }
}

function subtle() {
  const value = globalThis.crypto?.subtle;
  if (!value) throw new DPoPUnavailableError("Secure key storage needs HTTPS (or localhost) and Web Crypto.");
  return value;
}

export function base64url(bytes) {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

const jsonPart = (value) => base64url(encoder.encode(JSON.stringify(value)));

export async function sha256Base64url(text) {
  return base64url(new Uint8Array(await subtle().digest("SHA-256", encoder.encode(text))));
}

/* -------------------------- key storage --------------------------- */

function request(operation) {
  return new Promise((resolve, reject) => {
    operation.onsuccess = () => resolve(operation.result);
    operation.onerror = () => reject(operation.error);
  });
}

function indexedDbStore() {
  let opening = null;
  const open = () => opening ??= new Promise((resolve, reject) => {
    const operation = globalThis.indexedDB.open(DB_NAME, 1);
    operation.onupgradeneeded = () => operation.result.createObjectStore(STORE, { keyPath: "jkt" });
    operation.onsuccess = () => {
      const db = operation.result;
      // Let another tab (or a "clear site data") delete or upgrade the database.
      db.onversionchange = () => { db.close(); opening = null; };
      db.onclose = () => { opening = null; };
      resolve(db);
    };
    operation.onerror = () => { opening = null; reject(operation.error); };
    operation.onblocked = () => { opening = null; reject(new DPoPUnavailableError("Key storage is busy.")); };
  });
  const run = async (mode, action) => {
    const db = await open();
    return new Promise((resolve, reject) => {
      const transaction = db.transaction(STORE, mode);
      const result = action(transaction.objectStore(STORE));
      transaction.oncomplete = () => resolve(result?.result);
      transaction.onerror = transaction.onabort = () => reject(transaction.error);
    });
  };
  return {
    get: (jkt) => run("readonly", (store) => store.get(jkt)),
    put: (record) => run("readwrite", (store) => store.put(record)),
    delete: (jkt) => run("readwrite", (store) => store.delete(jkt)),
    async prune(now) {
      const records = await run("readonly", (store) => store.getAll());
      await Promise.all((records || []).filter((record) => !(record.expiresAt > now))
        .map((record) => run("readwrite", (store) => store.delete(record.jkt))));
    },
  };
}

let store = null;
const cache = new Map();

/* Tests inject an in-memory store; the app always uses IndexedDB. */
export function setKeyStore(next) {
  store = next;
  cache.clear();
}

function keyStore() {
  if (store) return store;
  if (typeof globalThis.indexedDB === "undefined") {
    throw new DPoPUnavailableError("This browser cannot store a session key.");
  }
  return (store = indexedDbStore());
}

function validRecord(record, jkt) {
  return Boolean(record && record.jkt === jkt && record.privateKey && record.privateKey.extractable === false
    && record.privateKey.algorithm?.name === "ECDSA" && record.jwk?.kty === "EC" && record.jwk?.crv === "P-256"
    && typeof record.jwk.x === "string" && typeof record.jwk.y === "string");
}

/* A fresh, non-extractable P-256 key for a new sign-in. Not stored until the sign-in succeeds. */
export async function createSessionKey() {
  const pair = await subtle().generateKey({ name: "ECDSA", namedCurve: "P-256" }, false, ["sign"]);
  const { crv, kty, x, y } = await subtle().exportKey("jwk", pair.publicKey);
  const jwk = { crv, kty, x, y }; // RFC 7638 member order, used for the thumbprint
  return { jkt: await sha256Base64url(JSON.stringify(jwk)), jwk, privateKey: pair.privateKey };
}

/* Persist the key for this session, then read it back so a silently failing store is caught now. */
export async function saveSessionKey(key, expiresAt) {
  const target = keyStore();
  await target.put({ jkt: key.jkt, jwk: key.jwk, privateKey: key.privateKey, expiresAt });
  if (!validRecord(await target.get(key.jkt), key.jkt)) {
    throw new DPoPUnavailableError("This browser could not keep the session key.");
  }
  cache.set(key.jkt, Promise.resolve(key));
}

/* The key for a session, or null when it is missing (cleared storage, another browser). */
export function loadSessionKey(jkt) {
  if (typeof jkt !== "string" || !JKT.test(jkt)) return Promise.resolve(null);
  if (!cache.has(jkt)) {
    const loading = Promise.resolve().then(() => keyStore().get(jkt))
      .then((record) => (validRecord(record, jkt) ? { jkt, jwk: record.jwk, privateKey: record.privateKey } : null))
      .catch(() => null);
    cache.set(jkt, loading);
    loading.then((key) => { if (!key) cache.delete(jkt); });
  }
  return cache.get(jkt);
}

export async function deleteSessionKey(jkt) {
  cache.delete(jkt);
  if (typeof jkt !== "string" || !JKT.test(jkt)) return;
  try {
    await keyStore().delete(jkt);
  } catch {
    /* the key expires with its token anyway */
  }
}

export async function pruneExpiredKeys(now = Date.now()) {
  try {
    await keyStore().prune(now);
  } catch {
    /* best effort */
  }
}

/* ----------------------------- proofs ------------------------------ */

let serverNonce = null;

/* Remember the latest DPoP-Nonce the server sent; proofs must carry a current one. */
export function rememberNonce(value) {
  if (typeof value === "string" && NONCE.test(value)) serverNonce = value;
}

export function currentNonce() {
  return serverNonce;
}

/*
 * One proof for one request: typ dpop+jwt, ES256, the public JWK, a random jti,
 * the method and URL (without query or fragment), iat, the server nonce, and
 * ath = base64url(SHA-256(access token)) when a token is sent.
 */
export async function createProof(key, { method, url, accessToken } = {}) {
  const target = new URL(url, globalThis.location?.href);
  target.search = "";
  target.hash = "";
  const claims = {
    jti: base64url(globalThis.crypto.getRandomValues(new Uint8Array(16))),
    htm: method.toUpperCase(),
    htu: target.href,
    iat: Math.floor(Date.now() / 1000),
  };
  if (accessToken) claims.ath = await sha256Base64url(accessToken);
  if (serverNonce) claims.nonce = serverNonce;
  const input = jsonPart({ typ: "dpop+jwt", alg: "ES256", jwk: key.jwk }) + "." + jsonPart(claims);
  // Web Crypto ECDSA signatures are raw r||s, exactly the JWS ES256 encoding.
  const signature = await subtle().sign({ name: "ECDSA", hash: "SHA-256" }, key.privateKey, encoder.encode(input));
  return input + "." + base64url(new Uint8Array(signature));
}

/* The key thumbprint a token is bound to (its cnf.jkt claim), or null. */
export function boundKeyId(token) {
  try {
    const part = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    const jkt = JSON.parse(atob(part))?.cnf?.jkt;
    return typeof jkt === "string" && JKT.test(jkt) ? jkt : null;
  } catch {
    return null;
  }
}
