import { useSyncExternalStore } from "react";
import { boundKeyId, deleteSessionKey, pruneExpiredKeys } from "./lib/dpop.js";

export const STORAGE_KEY = "bba.session.v1";

function createSessionStore(storage) {
  let state = null;
  const listeners = new Set();

  function readStored() {
    if (!storage) return null;
    try {
      const raw = storage.getItem(STORAGE_KEY);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (
        parsed &&
        typeof parsed.accessToken === "string" &&
        parsed.accessToken.length > 0 &&
        typeof parsed.username === "string"
      ) {
        return { accessToken: parsed.accessToken, username: parsed.username };
      }
      storage.removeItem(STORAGE_KEY);
    } catch {
      /* corrupt storage is treated as no session */
    }
    return null;
  }

  state = readStored();

  function persist(next) {
    if (!storage) return;
    try {
      if (next) {
        storage.setItem(STORAGE_KEY, JSON.stringify(next));
      } else {
        storage.removeItem(STORAGE_KEY);
      }
    } catch {
      /* storage unavailable: keep in-memory state only */
    }
  }

  function emit() {
    listeners.forEach((listener) => listener());
  }

  return {
    getState: () => state,
    subscribe: (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    getSnapshot: () => state,
    getAccessToken: () => (state ? state.accessToken : null),
    getUsername: () => (state ? state.username : null),
    isAuthenticated: () => Boolean(state && state.accessToken),
    logIn({ token, username }) {
      if (typeof token !== "string" || token.length === 0) return;
      const next = {
        accessToken: token,
        username: typeof username === "string" ? username : "",
      };
      state = next;
      persist(next);
      emit();
    },
    logOut() {
      if (state === null) return;
      state = null;
      persist(null);
      emit();
    },
  };
}

const browserStorage =
  typeof globalThis !== "undefined" && typeof globalThis.sessionStorage !== "undefined"
    ? globalThis.sessionStorage
    : null;

export const sessionStore = createSessionStore(browserStorage);
let sessionNotice = "";

function tokenField(token, part, name) {
  try {
    const value = token.split(".")[part].replace(/-/g, "+").replace(/_/g, "/");
    return JSON.parse(atob(value))[name];
  } catch {
    return undefined;
  }
}

const syncChannel = typeof window !== "undefined" && typeof BroadcastChannel === "function"
  ? new BroadcastChannel("cadence-session-v1") : null;

if (syncChannel) {
  syncChannel.onmessage = ({ data }) => {
    const current = getAccessToken();
    if (data?.kind === "logout" && typeof data.nonce === "string" && current
      && tokenField(current, 0, "nonce") === data.nonce) {
      logOut({ reason: "This session was signed out in another tab.", broadcast: false });
    }
  };
}

if (typeof window !== "undefined") {
  let expiryTimer;
  const checkExpiry = () => {
    clearTimeout(expiryTimer);
    const token = getAccessToken();
    if (!token) return;
    const expires = tokenField(token, 1, "exp");
    if (!Number.isFinite(expires)) return;
    const remaining = expires * 1000 - Date.now();
    if (remaining <= 0) expireSession(token);
    else expiryTimer = setTimeout(checkExpiry, Math.min(remaining, 2_147_000_000));
  };
  const unsubscribe = sessionStore.subscribe(checkExpiry);
  window.addEventListener("focus", checkExpiry);
  checkExpiry();
  // Drop signing keys of sessions that have expired (closed tabs never signed out).
  pruneExpiredKeys();
  import.meta.hot?.dispose(() => {
    unsubscribe();
    window.removeEventListener("focus", checkExpiry);
    clearTimeout(expiryTimer);
    syncChannel?.close();
  });
}

export function logIn(session) {
  sessionNotice = "";
  sessionStore.logIn(session);
}

export function logOut({ reason = "", broadcast = true } = {}) {
  const token = getAccessToken();
  const nonce = token && tokenField(token, 0, "nonce");
  sessionNotice = reason;
  sessionStore.logOut();
  // The session's signing key is useless after sign-out; remove it from this browser.
  if (token) deleteSessionKey(boundKeyId(token));
  if (broadcast && typeof nonce === "string") syncChannel?.postMessage({ kind: "logout", nonce });
}

export function expireSession(token, reason = "Your session has ended. Sign in to continue.") {
  if (token && token === getAccessToken()) {
    logOut({ reason });
  }
}

export function getSessionNotice() {
  return sessionNotice;
}

export function getAccessToken() {
  return sessionStore.getAccessToken();
}

export function getUsername() {
  return sessionStore.getUsername();
}

export function isAuthenticated() {
  return sessionStore.isAuthenticated();
}

export function useAuth() {
  const session = useSyncExternalStore(sessionStore.subscribe, sessionStore.getSnapshot);
  if (!session) return null;
  return { user: session.username, token: session.accessToken };
}

export { createSessionStore };
