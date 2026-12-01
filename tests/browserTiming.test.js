import test from "node:test";
import assert from "node:assert/strict";
import { capturePointer, createTimingCapture } from "../frontend/src/lib/browserTiming.js";

test("overlapping keys use distinct dwell times and export timing only", () => {
  const c = createTimingCapture(100);
  c.keyDown("KeyA", 110);
  c.keyDown("KeyB", 115);
  c.keyUp("KeyA", 140);
  c.keyUp("KeyB", 155);
  c.keyDown("KeyC", 160);
  c.clearHeld();
  c.keyUp("KeyC", 180);
  c.pointer("move", 0.2, 0.3, 200);
  c.pointer("move", 0.3, 0.3, 202);
  c.pointer("press", 1.2, 0.3, 205);
  c.pointer("press", 0.4, 0.5, 205);
  c.pointer("press", 0.4, 0.5, 204);
  assert.deepEqual(c.finish(), {
    schema_version: "browser-timing-v1",
    keyboard: [{ start_ms: 10, end_ms: 40 }, { start_ms: 15, end_ms: 55 }],
    pointer: [
      { at_ms: 100, x: .2, y: .3, kind: "move" },
      { at_ms: 105, x: 1, y: .3, kind: "press" },
    ],
  });
});

test("pointer capture preserves angles in a rectangular capture region", () => {
  let coordinates;
  const area = { getBoundingClientRect: () => ({ left: 10, top: 20, width: 800, height: 200 }) };
  const event = { isTrusted: true, pointerType: "mouse", currentTarget: area, clientX: 110, clientY: 120 };
  capturePointer({ pointer: (_, x, y) => { coordinates = [x, y]; } }, event, "move");
  assert.deepEqual(coordinates, [.125, .125]);
});

test("practice progress counts each accepted move once across repeated reads", () => {
  const capture = createTimingCapture(0);
  for (let i = 0; i < 8; i += 1) {
    capture.keyDown("KeyA", i * 60);
    capture.keyUp("KeyA", i * 60 + 32);
  }
  capture.pointer("move", .1, .2, 500);
  capture.pointer("move", .2, .2, 530);
  assert.deepEqual(capture.practiceProgress(), { typing: 100, movement: 8 });
  assert.equal(capture.pointer("move", .3, .2, 535), undefined);
  assert.deepEqual(capture.practiceProgress(), { typing: 100, movement: 8 });

  capture.pointer("move", .3, .2, 840);
  capture.pointer("move", .4, .2, 870);
  assert.deepEqual(capture.practiceProgress(), { typing: 100, movement: 16 });
  assert.deepEqual(capture.signalProgress(), { typing: 100, movement: 16, keyPairs: 8, pointerMoves: 2 });
  assert.deepEqual(createTimingCapture(0).signalProgress(), { typing: 0, movement: 0, keyPairs: 0, pointerMoves: 0 });
});
