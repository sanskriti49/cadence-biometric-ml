/* Shared helpers for the frontend DPoP tests (Node's Web Crypto stands in for the browser's). */
"use strict";

const { createHash } = require("node:crypto");

function memoryKeyStore() {
  const map = new Map();
  return {
    map,
    async get(jkt) { return map.get(jkt); },
    async put(record) { map.set(record.jkt, record); },
    async delete(jkt) { map.delete(jkt); },
    async prune(now) { for (const [jkt, record] of map) if (!(record.expiresAt > now)) map.delete(jkt); },
  };
}

const b64url = (value) => Buffer.from(value).toString("base64url");
const decodePart = (part) => JSON.parse(Buffer.from(part, "base64url").toString("utf8"));

/* An unsigned stand-in for the server's JWT: the client only reads cnf.jkt and exp. */
function fakeToken(claims) {
  return [b64url(JSON.stringify({ alg: "HS256", nonce: "n" + Math.random() })),
    b64url(JSON.stringify(claims)), "signature"].join(".");
}

function thumbprint(jwk) {
  return createHash("sha256").update(JSON.stringify({ crv: jwk.crv, kty: jwk.kty, x: jwk.x, y: jwk.y }))
    .digest("base64url");
}

/* Decode a proof and check its ES256 signature against the JWK in its own header. */
async function verifyProof(proof) {
  const [header, payload, signature] = proof.split(".");
  const decoded = { header: decodePart(header), claims: decodePart(payload) };
  const key = await crypto.subtle.importKey("jwk", decoded.header.jwk, { name: "ECDSA", namedCurve: "P-256" },
    true, ["verify"]);
  decoded.valid = await crypto.subtle.verify({ name: "ECDSA", hash: "SHA-256" }, key,
    Buffer.from(signature, "base64url"), Buffer.from(header + "." + payload));
  return decoded;
}

function jsonResponse(status, body, headers = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

async function withFetch(fetchImpl, fn) {
  const original = globalThis.fetch;
  globalThis.fetch = fetchImpl;
  try {
    return await fn();
  } finally {
    if (original) globalThis.fetch = original;
    else delete globalThis.fetch;
  }
}

module.exports = { b64url, decodePart, fakeToken, jsonResponse, memoryKeyStore, thumbprint, verifyProof, withFetch };
