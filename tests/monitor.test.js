"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const { createMonitor, isPrivateTarget, viewportPoint } = require("../frontend/src/lib/monitor.js");

class FakeDocument {
  hidden = false;
  handlers = {};
  addEventListener(type, handler) { (this.handlers[type] ??= []).push(handler); }
  removeEventListener(type, handler) { this.handlers[type] = (this.handlers[type] ?? []).filter((h) => h !== handler); }
  dispatchEvent(event) { for (const handler of this.handlers[event.type] ?? []) handler(event); }
}

function key(type, target, code = "KeyA") {
  return { type, isTrusted: true, repeat: false, isComposing: false, code, ctrlKey: false, metaKey: false,
    altKey: false, target };
}

test("password fields and marked elements are never captured", () => {
  const password = { closest: (selector) => (selector.includes("password") ? {} : null) };
  const text = { closest: () => null };
  assert.equal(isPrivateTarget(password), true);
  assert.equal(isPrivateTarget(text), false);
});

test("pointer positions are normalized by the larger viewport side", () => {
  assert.deepEqual(viewportPoint({ clientX: 500, clientY: 250 }, { innerWidth: 1000, innerHeight: 800 }), { x: .5, y: .25 });
});

test("a window opens on first input, keeps only timing, and submits once", async () => {
  const document = new FakeDocument();
  const submitted = [];
  const monitor = createMonitor({
    durationMs: 50, target: document, view: { innerWidth: 100, innerHeight: 100 },
    requestTicket: async () => "ticket",
    submit: async (ticket, recording) => { submitted.push({ ticket, recording }); return { ok: true }; },
  });
  monitor.start();
  const field = { closest: () => null };
  const secret = { closest: (selector) => (selector.includes("password") ? {} : null) };
  document.dispatchEvent(key("keydown", secret));
  assert.equal(monitor.phase(), "ready", "typing in a password field must not start a window");
  document.dispatchEvent(key("keydown", field));
  document.dispatchEvent(key("keyup", field));
  assert.equal(monitor.phase(), "collecting");
  await new Promise((resolve) => setTimeout(resolve, 90));
  assert.equal(submitted.length, 1);
  assert.equal(submitted[0].ticket, "ticket");
  assert.deepEqual(Object.keys(submitted[0].recording.keyboard[0]).sort(), ["end_ms", "start_ms"]);
  assert.equal(JSON.stringify(submitted[0].recording).includes("KeyA"), false);
  monitor.destroy();
});

test("script-dispatched input is counted, never recorded, and does not open a window", async () => {
  const document = new FakeDocument();
  const submitted = [];
  const monitor = createMonitor({
    durationMs: 50, target: document, view: { innerWidth: 100, innerHeight: 100 },
    requestTicket: async () => "ticket",
    submit: async (ticket, recording) => { submitted.push(recording); return { ok: true }; },
  });
  monitor.start();
  const field = { closest: () => null };
  document.dispatchEvent({ ...key("keydown", field), isTrusted: false });
  assert.equal(monitor.phase(), "ready", "an untrusted event alone must not start a window");
  document.dispatchEvent(key("keydown", field));
  document.dispatchEvent({ ...key("keydown", field, "KeyB"), isTrusted: false });
  document.dispatchEvent({ ...key("keyup", field, "KeyB"), isTrusted: false });
  document.dispatchEvent(key("keyup", field));
  await new Promise((resolve) => setTimeout(resolve, 90));
  assert.equal(submitted.length, 1);
  assert.equal(submitted[0].keyboard.length, 1);
  assert.equal(submitted[0].untrusted_events, 2);
  monitor.destroy();
});

test("switching tabs submits a live check instead of discarding it", async (t) => {
  let now = 1000;
  t.mock.method(performance, "now", () => now);
  const field = { closest: () => null };
  const run = async ({ submitOnHide, elapsed }) => {
    const document = new FakeDocument();
    const submitted = [];
    const monitor = createMonitor({
      durationMs: 15_000, submitOnHide, target: document, view: { innerWidth: 100, innerHeight: 100 },
      requestTicket: async () => "ticket",
      submit: async (ticket, recording) => { submitted.push(recording); return { ok: true }; },
    });
    monitor.start();
    document.dispatchEvent(key("keydown", field));
    now += 80;
    document.dispatchEvent(key("keyup", field));
    now += elapsed;
    document.hidden = true;
    document.dispatchEvent({ type: "visibilitychange" });
    assert.equal(monitor.phase(), "hidden");
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(monitor.phase(), "hidden");
    monitor.destroy();
    return submitted;
  };
  const [recording] = await run({ submitOnHide: true, elapsed: 5000 });
  assert.equal(recording.keyboard.length, 1);
  assert.equal((await run({ submitOnHide: true, elapsed: 500 })).length, 0, "too short for the server to accept");
  assert.equal((await run({ submitOnHide: false, elapsed: 5000 })).length, 0, "practice windows are still discarded");
});

test("an operation digest is base64url SHA-256 of the exact text", async () => {
  const { operationDigest } = require("../frontend/src/lib/passkey.js");
  assert.equal(await operationDigest("exact text"), "I8j-fteYUYrAMN2NRk9XMc4lYnmT8HdelXfjpOFrNxY");
});
