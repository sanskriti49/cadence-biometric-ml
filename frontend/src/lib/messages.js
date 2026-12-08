/* Plain-language wording for everything the user can see. */

const ERRORS = {
  fresh_proof_required: "That request expired. Please try again.",
  invalid_passkey: "That passkey could not be verified. Use the passkey you created for Cadence.",
  passkey_changed: "Your passkey changed. Please try again.",
  passkey_exists: "You already have a passkey for this account.",
  passkey_required: "Create a passkey first.",
  invalid_confirmation_password: "That password is not correct.",
  invalid_recovery_code: "That recovery code is not valid or was already used.",
  insufficient_evidence: "Cadence needs a little more typing to learn your rhythm. Keep writing.",
  profile_changed: "Your saved rhythm changed in another tab. The page has been refreshed.",
  profile_unavailable: "Your saved rhythm could not be opened. Please set it up again.",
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
    body: "Your typing and mouse movement have looked different from your saved rhythm for a while. " +
      "This can happen when someone else uses your device, or with a new keyboard or a tired hand.",
  },
  liveness: {
    title: "Let’s confirm it’s you",
    body: "Cadence saw input that did not look like live typing or pointing, such as repeated or " +
      "machine-generated activity. Confirm with your passkey to continue.",
  },
  idle: {
    title: "Welcome back",
    body: "This session was quiet for a while, so Cadence paused it in case someone else sat down.",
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
