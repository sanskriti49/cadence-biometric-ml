import { cadence } from "../api.js";

export const KINDS = {
  wrong_lock: "It locked me out by mistake",
  missed: "It didn’t notice someone else",
  other: "Something else",
};

export const CAUSES = {
  keyboard: "New keyboard",
  mouse: "New mouse",
  tired: "Tired or sore hands",
  nothing: "Nothing changed",
};

/** What the admin reads. The person who sent it sees the KINDS wording. */
export const KIND_TITLES = { wrong_lock: "Locked by mistake", missed: "Missed someone else", other: "Something else" };

export const LOCK_REASONS = {
  behavior: "The typing or mouse looked different",
  liveness: "The input looked automated",
  idle: "It was quiet for too long",
  account: "The last session ended unconfirmed",
};

/** Locks Cadence decided on its own, so the person can disagree with them. */
export const canDispute = (reason) => reason in LOCK_REASONS;

export const sendReport = (token, report) => cadence(token, "/reports", { body: report });

const count = (checks, observation) => checks.filter((check) => check.observation === observation).length;

export function describeChecks({ checks = [], lock } = {}) {
  if (!checks.length) return "No checks came with this report.";
  const parts = [[count(checks, "genuine_like"), "matched"], [count(checks, "suspicious"), "didn’t match"],
    [checks.length - count(checks, "genuine_like") - count(checks, "suspicious"), "unclear"]]
    .filter(([total]) => total).map(([total, label]) => `${total} ${label}`);
  return `Last ${checks.length === 1 ? "check" : checks.length + " checks"}: ${parts.join(", ")}${lock ? ". Then it locked." : "."}`;
}

const TEACH = "Teach Cadence again from Settings. It takes a couple of minutes.";

/** One likely explanation from the facts, and a reply to start from. */
export function explain({ kind, cause, facts = {} }) {
  if (kind !== "wrong_lock") return null;
  if (facts.lock?.reason === "idle") {
    return { why: "This lock came from a quiet spell, not from how they typed.",
      reply: "Cadence locks after a quiet spell, even when it’s you. A little typing or your passkey keeps it open." };
  }
  if (cause === "keyboard" || cause === "mouse") {
    return { why: `A new ${cause} changes the timing, so a lock is expected.`, reply: `That’s your new ${cause}. ${TEACH}` };
  }
  const odd = (facts.checks ?? []).filter((check) => check.observation === "suspicious"
    && check.keyboard != null && check.pointer != null);
  const lower = (one, other) => odd.length > 1 && odd.every((check) => check[one] < check[other] - .15);
  if (lower("keyboard", "pointer")) return { why: "The typing was the odd part. The mouse was closer.", reply: `Your typing looked different from what you taught. ${TEACH}` };
  if (lower("pointer", "keyboard")) return { why: "The mouse was the odd part. The typing was closer.", reply: `Your mouse movement looked different from what you taught. ${TEACH}` };
  if (facts.rhythm?.days_old >= 60) {
    return { why: `Their rhythm was saved ${facts.rhythm.days_old} days ago and may be out of date.`, reply: `Your saved rhythm is getting old. ${TEACH}` };
  }
  return null;
}
