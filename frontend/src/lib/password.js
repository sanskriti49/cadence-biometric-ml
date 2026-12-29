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
