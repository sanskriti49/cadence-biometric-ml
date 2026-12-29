import assert from "node:assert/strict";
import test from "node:test";
import { errorMessage } from "../src/lib/messages.js";
import { groupKey, newPasswordProblem, tidyCode } from "../src/lib/password.js";

test("codes are accepted however people type them", () => {
  assert.equal(tidyCode("123 456"), "123456");
  assert.equal(tidyCode(" abcde-fghjk "), "ABCDEFGHJK");
  assert.equal(groupKey("ABCDEFGHJ"), "ABCD EFGH J");
});

test("a new password is checked before the passkey prompt", () => {
  const good = { current: "old password", next: "new password", repeat: "new password" };
  assert.equal(newPasswordProblem(good), "");
  assert.match(newPasswordProblem({ ...good, next: "short", repeat: "short" }), /8 to 128/);
  assert.match(newPasswordProblem({ ...good, next: " ".repeat(9), repeat: " ".repeat(9) }), /8 to 128/);
  assert.match(newPasswordProblem({ ...good, next: "old password" }), /already your password/);
  assert.match(newPasswordProblem({ ...good, repeat: "new passwort" }), /don’t match/);
  assert.equal(newPasswordProblem({ ...good, current: "" }), "");
});

test("every way a code can fail has its own plain message", () => {
  const messages = ["invalid_authenticator_code", "authenticator_code_used", "authenticator_required",
    "authenticator_setup_expired", "password_unchanged"].map((code) => errorMessage({ code }));
  assert.equal(new Set(messages).size, 5);
  for (const message of messages) assert.doesNotMatch(message, /Something went wrong/);
});

test("saved codes say whose they are and what they do", async () => {
  const { createServer } = await import("vite");
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false, watch: null }, appType: "custom" });
  try {
    const { codesText } = await server.ssrLoadModule("/src/components/SaveCodes.jsx");
    const text = codesText({ title: "Backup codes", use: "Each works once.", codes: ["ABCDEFGHJK"], username: "ana", site: "https://x.test" });
    assert.match(text, /^Backup codes\n\nAccount: ana\nSite: https:\/\/x\.test\n\nEach works once\.\n\nABCDE-FGHJK\n/);
  } finally {
    await server.close();
  }
});
