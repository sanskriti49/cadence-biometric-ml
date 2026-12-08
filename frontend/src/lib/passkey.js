import { cadence } from "../api.js";

export function passkeysSupported() {
  const type = globalThis.PublicKeyCredential;
  return Boolean(type?.parseCreationOptionsFromJSON && type?.parseRequestOptionsFromJSON &&
    globalThis.isSecureContext && globalThis.navigator?.credentials);
}

/*
 * One passkey ceremony: ask the server for options and a single-use ticket,
 * let the browser create or use the passkey, then send the result back.
 *   path "/passkey"                 create the first passkey (body: password)
 *   path "/passkey/rotate"          replace the passkey (body: grant)
 *   path "/step-up/<purpose>"       a grant for one sensitive action
 *   path "/session-check"           unlock a restricted session, or confirm a save
 */
export async function passkeyCeremony(token, path, { body, create = false, signal, onCancel } = {}) {
  const type = globalThis.PublicKeyCredential;
  if (!passkeysSupported()) {
    throw Object.assign(new Error("Passkeys are not available in this browser."), { name: "NotSupportedError" });
  }
  const { options, ticket } = await cadence(token, path + "/options", { method: "POST", body, signal });
  const parse = create ? type.parseCreationOptionsFromJSON : type.parseRequestOptionsFromJSON;
  let credential;
  try {
    credential = await navigator.credentials[create ? "create" : "get"]({ publicKey: parse.call(type, options), signal });
    if (!credential?.toJSON) throw Object.assign(new Error("The passkey prompt was closed."), { name: "NotAllowedError" });
  } catch (error) {
    if (onCancel) await onCancel(ticket).catch(() => {});
    throw error;
  }
  return cadence(token, path + "/verify", { body: { ticket, credential: credential.toJSON() }, signal });
}

/* A single-use grant for one purpose. `operation` binds it to one exact payload (see operationDigest). */
export async function grantFor(token, purpose, signal, operation) {
  return (await passkeyCeremony(token, "/step-up/" + purpose, { signal, body: operation ? { operation } : undefined }))
    .grant;
}

/* base64url(SHA-256(text)): what an operation-bound grant commits to. */
export async function operationDigest(text) {
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text)));
  return btoa(String.fromCharCode(...hash)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function sessionCheck(token, signal) {
  return passkeyCeremony(token, "/session-check", {
    signal,
    onCancel: (ticket) => cadence(token, "/session-check/abandon", { body: { ticket } }),
  });
}
