import { cadence, loginAccount } from "../api.js";
import { logIn, logOut } from "../auth.js";
import { boundKeyId, deleteSessionKey } from "./dpop.js";
import { passkeyCeremony } from "./passkey.js";

export const CHANGED_NOTICE = "Your password is changed. Sign in with the new one.";

/** Six digits as people type them, with or without a space. Anything else is a backup code. */
export const tidyCode = (code) => code.replace(/[\s-]/g, "").toUpperCase();

export const groupKey = (key) => key.match(/.{1,4}/g)?.join(" ") ?? "";

/** What's wrong with a new password, before anything is sent. */
export function newPasswordProblem({ current, next, repeat }) {
  const length = [...next].length;
  if (length < 8 || length > 128 || !next.trim()) return "Use 8 to 128 characters for your new password.";
  if (current && next === current) return "That is already your password. Choose a new one.";
  if (next !== repeat) return "The new passwords don’t match.";
  return "";
}

/** Password, code and passkey first. Then the server hands over the key for the new app. */
export const startAuthenticator = (token, { password, code }) =>
  passkeyCeremony(token, "/authenticator", { body: { password, code } });

export const confirmAuthenticator = async (token, code) =>
  (await cadence(token, "/authenticator/confirm", { body: { code: tidyCode(code) } })).backup_codes;

/** Password and passkey only start the wait. Resolves to when the app comes off. */
export const requestRemoval = async (token, { password }) =>
  (await passkeyCeremony(token, "/authenticator/removal", { body: { password } })).removal_at;

export const cancelRemoval = (token) => cadence(token, "/authenticator/removal/cancel", { method: "POST" });

const day = new Intl.DateTimeFormat(undefined, { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
export const removalDay = (at) => day.format(new Date(at));

const SEEN = "cadence.removal.v1";

/** Answered on this browser only, so every other device still asks. The state is part of it: "coming off" and "came off" are two messages. */
export function removalSeen(key) {
  try {
    return localStorage.getItem(SEEN) === key;
  } catch {
    return false;
  }
}

export function markRemovalSeen(key) {
  try {
    localStorage.setItem(SEEN, key);
  } catch {
    // Without storage the reminder simply comes back.
  }
}

/**
 * Change the password and carry on in this browser. The change ends every session, this one
 * included, so it signs in again with the new password. Returns false if that needs doing by hand.
 */
export async function changePassword(token, username, { password, code, newPassword }) {
  let unanswered = null;
  try {
    await passkeyCeremony(token, "/password", {
      body: { password, code: tidyCode(code) }, proof: { new_password: newPassword } });
  } catch (error) {
    // No answer doesn't mean no change. Whether the new password works settles it.
    if (error.status !== 0) throw error;
    unanswered = error;
  }
  const session = await loginAccount({ username, password: newPassword });
  if (!session.ok && unanswered) throw unanswered;
  if (!session.ok) {
    logOut({ reason: CHANGED_NOTICE });
    return false;
  }
  logIn({ token: session.token, username });
  deleteSessionKey(boundKeyId(token));
  return true;
}
