

const ERRORS = {
  fresh_proof_required: "That request expired. Please try again.",
  invalid_passkey: "That passkey could not be verified. Use the passkey you created for Cadence.",
  passkey_changed: "Your passkey changed. Please try again.",
  passkey_exists: "You already have a passkey for this account.",
  passkey_required: "Create a passkey first.",
  invalid_confirmation_password: "That password is not correct.",
  password_required: "It’s been a while since you signed in. Enter your password to continue.",
  fresh_sign_in_required: "It’s been a while since you signed in. Sign out, continue with Google again, then retry.",
  invalid_recovery_code: "That recovery code is not valid or was already used.",
  insufficient_evidence: "Cadence needs a little more typing to learn your rhythm. Keep writing.",
  profile_changed: "Your saved rhythm changed in another tab. The page has been refreshed.",
  profile_unavailable: "Your saved rhythm could not be opened. Please set it up again.",
  note_unavailable: "Your saved note could not be opened. Nothing was changed. Try again later.",
  rate_limited: "Too many attempts. Wait a moment and try again.",
  too_many_attempts: "Too many sign-in attempts. Wait a few minutes and try again.",
  scoring_busy: "Cadence is busy. It will check again as you keep working.",
  scoring_timeout: "A check took too long. Cadence will try again as you keep working.",
  model_unavailable: "Behavioral checks are unavailable right now. Your passkey still protects your account.",
  database_unavailable: "Cadence can't reach its server right now. Try again in a moment.",
  session_step_up_required: "Confirm it's you with your passkey to continue.",
  fresh_evidence_required: "Confirm with your passkey to save.",
  fresh_passkey_required: "Confirm with your passkey to save.",
  grant_mismatch: "That confirmation was for a different change. Please try again.",
  enrollment_rejected: "Some of that activity did not look like live typing. Keep writing and try again.",
  username_mismatch: "That isn’t this account’s username. Check the capitals.",
  admin_account: "This account reads problem reports. Take it off the admin list first.",
  account_busy: "Your account is busy, so nothing was deleted. Try again in a moment.",
  invalid_authenticator_code: "That code isn’t right. Check that your phone sets its time automatically, then try the newest code.",
  authenticator_code_used: "That code was already used. Wait for the next one in your app.",
  authenticator_required: "Enter a code from your authenticator app too.",
  authenticator_removed: "The old app already came off. Add a new one in Settings.",
  authenticator_missing: "Add an authenticator app first.",
  authenticator_setup_expired: "Setup took too long, so it stopped. Start again.",
  password_unchanged: "That is already your password. Choose a new one.",
  password_changed: "Your password was just changed somewhere else. Sign in again.",
  password_busy: "Your account is busy, so your password is unchanged. Try again in a moment.",
  reports_off: "Reports are turned off here.",
  report_not_found: "That report is gone. Its account may have been deleted.",
  timeout: "The server took too long to answer. Check your connection and try again.",
};

export function errorMessage(error) {
  if (error?.code && ERRORS[error.code]) return ERRORS[error.code];
  if (error?.name === "NotAllowedError" || error?.name === "AbortError") {
    return "The passkey prompt was closed before it finished. Try again when you're ready.";
  }
  if (error?.name === "InvalidStateError") return "This device already has a passkey for Cadence. Use a different one.";
  if (error?.name === "NotSupportedError" || error?.name === "SecurityError") {
    return "This browser can't use passkeys here. Use an up-to-date browser on Cadence's usual address.";
  }
  if (error?.status === 0) return "You appear to be offline. Cadence will keep trying.";
  return error?.message || "Something went wrong. Please try again.";
}

export const RESTRICTIONS = {
  behavior: {
    title: "Let’s confirm it’s you",
    body: "The last few checks didn’t look like you. Maybe someone else sat down, or it’s a new keyboard or a tired hand.",
  },
  liveness: {
    title: "Let’s confirm it’s you",
    body: "Some of the typing or mouse movement looked automated, not like a person at the keyboard.",
  },
  idle: {
    title: "Welcome back",
    body: "This session was quiet for a while, so Cadence paused it in case someone else sat down.",
  },
  sign_in: {
    title: "One more step",
    body: "Your Google sign-in worked. Your passkey makes sure it’s you, not someone using a browser you left open.",
  },
  manual: {
    title: "Locked. See you soon.",
    body: "You locked this before stepping away. Your passkey opens it again.",
  },
  account: {
    title: "Confirm it’s you to continue",
    body: "Your last session ended with an unconfirmed check. Signing in again with a password isn’t enough on its own.",
  },
};

export const PHASES = {
  off: "Protection starts after setup",
  ready: "Waiting for activity",
  collecting: "Capturing your rhythm",
  checking: "Comparing the window",
  hidden: "Paused in background",
  retrying: "Reconnecting",
};
