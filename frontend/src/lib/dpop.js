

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


export async function createSessionKey() {
  const pair = await subtle().generateKey({ name: "ECDSA", namedCurve: "P-256" }, false, ["sign"]);
  const { crv, kty, x, y } = await subtle().exportKey("jwk", pair.publicKey);
  const jwk = { crv, kty, x, y };
  return { jkt: await sha256Base64url(JSON.stringify(jwk)), jwk, privateKey: pair.privateKey };
}


export async function saveSessionKey(key, expiresAt) {
  const target = keyStore();
  await target.put({ jkt: key.jkt, jwk: key.jwk, privateKey: key.privateKey, expiresAt });
  if (!validRecord(await target.get(key.jkt), key.jkt)) {
    throw new DPoPUnavailableError("This browser could not keep the session key.");
  }
  cache.set(key.jkt, Promise.resolve(key));
}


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
    
  }
}

export async function pruneExpiredKeys(now = Date.now()) {
  try {
    await keyStore().prune(now);
  } catch {
    
  }
}



let serverNonce = null;


export function rememberNonce(value) {
  if (typeof value === "string" && NONCE.test(value)) serverNonce = value;
}

export function currentNonce() {
  return serverNonce;
}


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
  const signature = await subtle().sign({ name: "ECDSA", hash: "SHA-256" }, key.privateKey, encoder.encode(input));
  return input + "." + base64url(new Uint8Array(signature));
}


export function boundKeyId(token) {
  try {
    const part = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    const jkt = JSON.parse(atob(part))?.cnf?.jkt;
    return typeof jkt === "string" && JKT.test(jkt) ? jkt : null;
  } catch {
    return null;
  }
}
