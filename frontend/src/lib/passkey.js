import { cadence } from "../api.js";

export function passkeysSupported() {
  const type = globalThis.PublicKeyCredential;
  return Boolean(type?.parseCreationOptionsFromJSON && type?.parseRequestOptionsFromJSON &&
    globalThis.isSecureContext && globalThis.navigator?.credentials);
}


/** Open the browser's passkey prompt. */
export async function askPasskey(options, { create = false, signal } = {}) {
  const type = globalThis.PublicKeyCredential;
  const parse = create ? type.parseCreationOptionsFromJSON : type.parseRequestOptionsFromJSON;
  const credential = await navigator.credentials[create ? "create" : "get"]({ publicKey: parse.call(type, options), signal });
  if (!credential?.toJSON) throw Object.assign(new Error("The passkey prompt was closed."), { name: "NotAllowedError" });
  return credential;
}

export async function passkeyCeremony(token, path, { body, proof, create = false, signal, onCancel } = {}) {
  if (!passkeysSupported()) {
    throw Object.assign(new Error("Passkeys are not available in this browser."), { name: "NotSupportedError" });
  }
  const { options, ticket } = await cadence(token, path + "/options", { method: "POST", body, signal });
  let credential;
  try {
    credential = await askPasskey(options, { create, signal });
  } catch (error) {
    if (onCancel) await onCancel(ticket).catch(() => {});
    throw error;
  }
  return cadence(token, path + "/verify", { body: { ticket, credential: credential.toJSON(), ...proof }, signal });
}


export async function grantFor(token, purpose, signal, operation) {
  return (await passkeyCeremony(token, "/step-up/" + purpose, { signal, body: operation ? { operation } : undefined }))
    .grant;
}


export async function operationDigest(text) {
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text)));
  return btoa(String.fromCharCode(...hash)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export const DELETED_NOTICE = "Your account is deleted, along with everything in it.";

/** Ask the device to forget a passkey its site no longer knows. Not every browser can. */
async function forgetPasskey(options) {
  const credentialId = options?.allowCredentials?.[0]?.id;
  if (!credentialId) return;
  await globalThis.PublicKeyCredential?.signalUnknownCredential?.({ rpId: options.rpId, credentialId });
}

/** Delete the signed-in account. Resolves only once the server has really deleted it. */
export async function deleteAccount(token, { username, password, hasPasskey }) {
  if (hasPasskey && !passkeysSupported()) {
    throw Object.assign(new Error("Passkeys are not available in this browser."), { name: "NotSupportedError" });
  }
  const { options, ticket } = await cadence(token, "/account/delete/options", { body: { username, password } });
  const credential = options ? (await askPasskey(options)).toJSON() : undefined;
  try {
    await cadence(token, "/account/delete/verify", { body: { ticket, credential } });
  } catch (error) {
    // The answer can get lost after the work is done. The account's own session settles it.
    if (error.status !== 0 && !(error.status >= 500)) throw error;
    const gone = await cadence(token, "/status", { timeoutMs: 10_000, endedNotice: DELETED_NOTICE })
      .then(() => false, (reason) => reason.status === 401);
    if (!gone) throw error;
  }
  await forgetPasskey(options).catch(() => {});
}

export function sessionCheck(token, signal) {
  return passkeyCeremony(token, "/session-check", {
    signal,
    onCancel: (ticket) => cadence(token, "/session-check/abandon", { body: { ticket } }),
  });
}
