import { expireSession } from "./auth.js";
import { boundKeyId, createProof, createSessionKey, deleteSessionKey, loadSessionKey, rememberNonce, saveSessionKey } from "./lib/dpop.js";

const MISSING_KEY_NOTICE = "This session's security key is no longer available in this browser. Sign in again to continue.";

const DEFAULT_API_BASE = "http://localhost:8000/api/v1";
const DEFAULT_TIMEOUT_MS = 30000;

export function normalizeApiBaseUrl(raw) {
  if (!raw || typeof raw !== "string") {
    if (typeof window !== "undefined" && window.location) {
      if (window.location.port === "5173") {
        return DEFAULT_API_BASE;
      }
      return "/api/v1";
    }
    return DEFAULT_API_BASE;
  }
  let cleaned = raw.trim();
  const msysMatch = cleaned.match(/^[a-zA-Z]:[\\/].*?[\\/](api(?:[\\/].*)?)$/i);
  if (msysMatch) {
    cleaned = "/" + msysMatch[1].replace(/\\/g, "/");
  } else if (/^[a-zA-Z]:/i.test(cleaned)) {
    cleaned = "/api/v1";
  }
  return cleaned.replace(/\/+$/, "");
}

export const API_BASE_URL = normalizeApiBaseUrl(import.meta.env?.VITE_API_BASE_URL);


async function request(path, { method = "GET", token = null, dpopKey = null, body, timeoutMs = DEFAULT_TIMEOUT_MS, signal, endedNotice } = {}) {
  const controller = new AbortController();
  const cancel = () => controller.abort();
  if (signal?.aborted) cancel();
  signal?.addEventListener("abort", cancel, { once: true });
  const timerId = setTimeout(cancel, timeoutMs);
  const url = API_BASE_URL + path;
  try {
    let key = dpopKey;
    if (token && !key) {
      key = await loadSessionKey(boundKeyId(token));
      if (!key) {
        expireSession(token, MISSING_KEY_NOTICE);
        return { ok: false, status: 401, code: "dpop_key_missing", message: null };
      }
    }
    for (let attempt = 0; ; attempt += 1) {
      const headers = {};
      if (body !== undefined) headers["Content-Type"] = "application/json";
      if (key) headers.DPoP = await createProof(key, { method, url, accessToken: token });
      if (token) headers.Authorization = "DPoP " + token;
      const response = await fetch(url, {
        method,
        headers,
        body: body !== undefined ? JSON.stringify(body) : undefined,
        signal: controller.signal,
      });
      const nonce = response.headers?.get?.("DPoP-Nonce");
      rememberNonce(nonce);
      const data = await response.json().catch((error) => {
        if (controller.signal.aborted) throw error;
        return null;
      });
      if (response.ok) return { ok: true, status: response.status, data };
      const code = typeof data?.error?.code === "string" ? data.error.code : null;
      const message = typeof data?.error?.message === "string" ? data.error.message : null;
      if (code === "use_dpop_nonce" && key && nonce && attempt === 0) continue;
      if (token && response.status === 401 && code !== "invalid_confirmation_password" && code !== "use_dpop_nonce") {
        expireSession(token, endedNotice);
      }
      return { ok: false, status: response.status, code, message };
    }
  } catch (error) {
    return { ok: false, status: 0, code: signal?.aborted ? "cancelled" :
      controller.signal.aborted || error?.name === "AbortError" ? "timeout" :
      error?.name === "DPoPUnavailableError" ? "dpop_unavailable" : null,
      message: null };
  } finally {
    clearTimeout(timerId);
    signal?.removeEventListener("abort", cancel);
  }
}

export async function registerAccount({ username, password }, { signal } = {}) {
  const result = await request("/auth/register", {
    method: "POST",
    body: { username, password },
    signal,
  });
  if (!result.ok) {
    return {
      ok: false,
      status: result.status,
      code: result.code,
      message: result.message,
    };
  }
  if (!result.data || typeof result.data !== "object") {
    return { ok: false, status: 502, code: null, message: null };
  }
  return { ok: true, user: result.data };
}


export async function loginAccount({ username, password }, { signal } = {}) {
  let key;
  try {
    key = await createSessionKey();
  } catch {
    return { ok: false, status: 0, code: "dpop_unavailable", message: null };
  }
  const result = await request("/auth/login", {
    method: "POST",
    body: { username, password },
    dpopKey: key,
    signal,
  });
  if (!result.ok) {
    return {
      ok: false,
      status: result.status,
      code: result.code,
      message: result.message,
    };
  }
  return keepSession(result.data, key);
}

/** Store the key a new token is bound to. Without it the token is useless, so give the session up. */
async function keepSession(data, key) {
  const body = data || {};
  const token = typeof body.access_token === "string" ? body.access_token : null;
  if (!token || body.token_type !== "DPoP" || boundKeyId(token) !== key.jkt) {
    return { ok: false, status: 502, code: null, message: null };
  }
  try {
    const expires = JSON.parse(atob(token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/"))).exp;
    await saveSessionKey(key, Number.isFinite(expires) ? expires * 1000 : Date.now() + 8 * 3600 * 1000);
  } catch {
    await request("/auth/logout", { method: "POST", token, dpopKey: key, timeoutMs: 5000 }).catch(() => {});
    return { ok: false, status: 0, code: "dpop_unavailable", message: null };
  }
  return { ok: true, token, tokenType: "DPoP" };
}

export function startPasswordReset(username, { signal } = {}) {
  return request("/auth/password/reset/options", { method: "POST", body: { username }, signal });
}

export function finishPasswordReset(body, { signal } = {}) {
  return request("/auth/password/reset/verify", { method: "POST", body, signal });
}

export function signInMethods({ signal } = {}) {
  return request("/auth/methods", { signal });
}

const GOOGLE_KEY = "cadence.google.v1";

/** Ask for Google's address, tied to a key only this browser holds. */
export async function startGoogleSignIn() {
  try {
    const key = await createSessionKey();
    const result = await request("/auth/google/start", { method: "POST", dpopKey: key });
    if (!result.ok) return result;
    await saveSessionKey(key, Date.now() + 10 * 60 * 1000);
    sessionStorage.setItem(GOOGLE_KEY, key.jkt);
    return { ok: true, url: result.data.url };
  } catch {
    return { ok: false, status: 0, code: "dpop_unavailable", message: null };
  }
}

export async function finishGoogleSignIn({ code, state }) {
  const jkt = sessionStorage.getItem(GOOGLE_KEY);
  sessionStorage.removeItem(GOOGLE_KEY);
  const key = await loadSessionKey(jkt);
  if (!key) return { ok: false, status: 0, code: "google_sign_in_failed", message: null };
  const result = await request("/auth/google/finish", { method: "POST", body: { code, state }, dpopKey: key });
  if (!result.ok) {
    await deleteSessionKey(jkt);
    return result;
  }
  const session = await keepSession(result.data, key);
  return session.ok ? { ...session, username: result.data.username } : session;
}

/** Sign out every browser, this one included. */
export function endSessions({ token }) {
  return request("/auth/sessions/end", { method: "POST", token });
}

export function logoutAccount({ token }) {
  return request("/auth/logout", { method: "POST", token, timeoutMs: 5000 });
}


export async function cadence(token, path, { body, method = body === undefined ? "GET" : "POST", signal, timeoutMs, endedNotice } = {}) {
  const response = await request("/cadence" + path, { method, token, body, signal, timeoutMs, endedNotice });
  if (response.ok) return response.data;
  const error = new Error(response.message || "");
  error.code = response.code;
  error.status = response.status;
  throw error;
}
