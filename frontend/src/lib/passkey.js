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

export async function passkeyCeremony(token, path, { body, create = false, signal, onCancel } = {}) {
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
  return cadence(token, path + "/verify", { body: { ticket, credential: credential.toJSON() }, signal });
}


export async function grantFor(token, purpose, signal, operation) {
  return (await passkeyCeremony(token, "/step-up/" + purpose, { signal, body: operation ? { operation } : undefined }))
    .grant;
}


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
