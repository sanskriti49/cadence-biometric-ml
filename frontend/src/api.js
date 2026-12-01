import { expireSession } from "./auth.js";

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
  // Detect and strip Git Bash / MSYS Windows path conversion on Windows:
  // e.g. "C:/Program Files/Git/api/v1" or "C:\Program Files\Git\api\v1" -> "/api/v1"
  const msysMatch = cleaned.match(/^[a-zA-Z]:[\\/].*?[\\/](api(?:[\\/].*)?)$/i);
  if (msysMatch) {
    cleaned = "/" + msysMatch[1].replace(/\\/g, "/");
  } else if (/^[a-zA-Z]:/i.test(cleaned)) {
    cleaned = "/api/v1";
  }
  return cleaned.replace(/\/+$/, "");
}

export const API_BASE_URL = normalizeApiBaseUrl(import.meta.env?.VITE_API_BASE_URL);

async function request(path, { method = "GET", token = null, body, timeoutMs = DEFAULT_TIMEOUT_MS, signal } = {}) {
  const controller = new AbortController();
  const cancel = () => controller.abort();
  if (signal?.aborted) cancel();
  signal?.addEventListener("abort", cancel, { once: true });
  const timerId = setTimeout(cancel, timeoutMs);
  try {
    const headers = {};
    if (body !== undefined) headers["Content-Type"] = "application/json";
    if (token) headers.Authorization = "Bearer " + token;
    const response = await fetch(API_BASE_URL + path, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    });
    const data = await response.json().catch((error) => {
      if (controller.signal.aborted) throw error;
      return null;
    });
    if (response.ok) return { ok: true, status: response.status, data };
    const code = typeof data?.error?.code === "string" ? data.error.code : null;
    const message = typeof data?.error?.message === "string" ? data.error.message : null;
    const passwordConfirmation = response.status === 401 && code === "invalid_credentials" && path.startsWith("/cadence/");
    if (token && response.status === 401 && !passwordConfirmation) expireSession(token);
    return { ok: false, status: response.status, code, message };
  } catch (error) {
    return { ok: false, status: 0, code: signal?.aborted ? "cancelled" :
      controller.signal.aborted || error?.name === "AbortError" ? "timeout" : null,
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
  const result = await request("/auth/login", {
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
  const body = result.data || {};
  const token = typeof body.access_token === "string" ? body.access_token : null;
  const tokenType = typeof body.token_type === "string" ? body.token_type : "bearer";
  if (!token) {
    return { ok: false, status: 502, code: null, message: null };
  }
  return { ok: true, token, tokenType };
}

export function logoutAccount({ token }) {
  return request("/auth/logout", { method: "POST", token, timeoutMs: 5000 });
}

/* Cadence API call that resolves to data or throws an Error carrying the server's code and status. */
export async function cadence(token, path, { body, method = body === undefined ? "GET" : "POST", signal, timeoutMs } = {}) {
  const response = await request("/cadence" + path, { method, token, body, signal, timeoutMs });
  if (response.ok) return response.data;
  const error = new Error(response.message || "");
  error.code = response.code;
  error.status = response.status;
  throw error;
}
