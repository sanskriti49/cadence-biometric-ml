import assert from "node:assert/strict";
import { test } from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";
import { activityPath } from "../src/lib/activity.js";
import { OUTCOMES } from "../src/lib/outcomes.js";
import { comparedSignals } from "../src/lib/signalEvidence.js";

test("comparison labels come only from stored modality scores", () => {
  assert.deepEqual(comparedSignals({ quality: { keyboard: true, pointer: true },
    modalities: { keyboard: { score: 0 }, pointer: { score: null } } }),
  [{ key: "keyboard", label: "Typing", score: 0 }]);
  assert.deepEqual(comparedSignals({ quality: { keyboard: true, pointer: true } }), []);
});

test("each backend observation has a distinct tone, shape and outcome label", () => {
  assert.deepEqual(Object.fromEntries(Object.entries(OUTCOMES).map(([key, { label, tone, shape }]) =>
    [key, [label, tone, shape]])), {
    genuine_like: ["Matches your rhythm", "ok", "check"],
    uncertain: ["Unclear", "neutral", "half"],
    suspicious: ["Doesn't match", "warn", "triangle"],
    insufficient: ["Not enough activity", "idle", "dashed"],
  });
  assert.equal(OUTCOMES.genuine_like.action, null);
  assert.match(OUTCOMES.suspicious.action, /review the session/i);
});

test("history requests preserve the range, session and outcome when loading more", () => {
  const all = new URL(activityPath({ range: "7d", session: "all", outcome: "" }), "https://test.invalid");
  assert.equal(all.searchParams.has("outcome"), false);
  const filtered = new URL(activityPath({ range: "30d", session: "current", outcome: "uncertain" },
    "9007199254740993"), "https://test.invalid");
  assert.deepEqual(Object.fromEntries(filtered.searchParams), {
    range: "30d", session: "current", outcome: "uncertain", before: "9007199254740993",
  });
});

test("the Activity panel renders distinct loading, empty, filtered and retry states", async () => {
  const server = await createServer({ server: { middlewareMode: true, watch: null }, appType: "custom" });
  try {
    const { ActivityStatus } = await server.ssrLoadModule("/src/pages/cadence/ActivityPage.jsx");
    const render = (phase, total) => renderToStaticMarkup(createElement(ActivityStatus, { phase, total }));
    assert.match(render("loading"), /role="status".*Loading your check history/);
    assert.match(render("ready", 0), /No rhythm checks yet/);
    assert.match(render("ready", 4), /No checks fit these filters/);
    assert.match(render("error"), /role="alert".*Activity couldn’t load.*<button[^>]*>Try again/);
  } finally {
    await server.close();
  }
});
