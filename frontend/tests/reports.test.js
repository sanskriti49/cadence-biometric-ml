import assert from "node:assert/strict";
import { test } from "node:test";
import { canDispute, describeChecks, explain } from "../src/lib/reports.js";

const odd = (keyboard, pointer) => ({ observation: "suspicious", keyboard, pointer });

test("only locks Cadence chose by itself can be disputed", () => {
  for (const reason of ["behavior", "liveness", "idle", "account"]) assert.ok(canDispute(reason));
  for (const reason of ["manual", "sign_in", null, undefined]) assert.ok(!canDispute(reason));
});

test("checks are summed up in words, and missing facts are fine", () => {
  assert.equal(describeChecks({ checks: [{ observation: "genuine_like" }, odd(), odd(), { observation: "insufficient" }], lock: {} }),
    "Last 4 checks: 1 matched, 2 didn’t match, 1 unclear. Then it locked.");
  assert.equal(describeChecks({}), "No checks came with this report.");
});

test("the likely reason follows the facts", () => {
  const why = (report) => explain({ kind: "wrong_lock", ...report })?.why;
  assert.match(why({ cause: "keyboard", facts: { lock: { reason: "idle" } } }), /quiet/);
  assert.match(why({ cause: "mouse" }), /new mouse/);
  assert.match(why({ facts: { checks: [odd(.2, .7), odd(.1, .6)] } }), /typing was the odd part/);
  assert.match(why({ facts: { checks: [odd(.7, .2), odd(.6, .1)] } }), /mouse was the odd part/);
  assert.match(why({ facts: { checks: [odd(.2, null)], rhythm: { days_old: 90 } } }), /90 days ago/);
  assert.equal(explain({ kind: "wrong_lock", facts: {} }), null);
  assert.equal(explain({ kind: "missed", cause: "keyboard" }), null);
});
