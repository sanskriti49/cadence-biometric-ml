export const OUTCOMES = {
  genuine_like: {
    label: "Matches your rhythm",
    tone: "ok",
    shape: "check",
    meaning: "This check looked like how you normally type and move.",
    action: null,
  },
  uncertain: {
    label: "Unclear",
    tone: "neutral",
    shape: "half",
    meaning: "Not enough to say either way. This is usually harmless.",
    action: "Keep using Cadence normally.",
  },
  suspicious: {
    label: "Doesn't match",
    tone: "warn",
    shape: "triangle",
    meaning: "This check differed from your usual rhythm.",
    action: "Was this you? Review the session. If it wasn't, sign out on your other devices.",
  },
  insufficient: {
    label: "Not enough activity",
    tone: "idle",
    shape: "dashed",
    meaning: "Too little typing or movement to compare.",
    action: null,
  },
};
