import assert from "node:assert/strict";
import test from "node:test";
import { CRITTERS, HEIGHT, PALETTE, paint } from "../src/critters/sprites.js";

const moods = ["calm", "happy", "worried", "asleep", "blink"];

test("every character draws in every mood, using only known colours", () => {
  for (const who of Object.keys(CRITTERS)) {
    for (const mood of moods) {
      for (const typing of [false, true]) {
        const paths = Object.entries(paint({ who, mood, up: typing ? 1 : null, typing }));
        assert.ok(paths.length > 3, `${who} ${mood}`);
        for (const [color, d] of paths) {
          assert.ok(color === "edge" || PALETTE[color], `${who} uses unknown colour ${color}`);
          assert.match(d, /^M/);
        }
      }
    }
  }
});

test("body art has even rows and fits the frame", () => {
  for (const [who, { body }] of Object.entries(CRITTERS)) {
    assert.equal(new Set(body.map((row) => row.length)).size, 1, `${who} has ragged rows`);
    assert.ok(body.length <= HEIGHT, `${who} is too tall`);
  }
});
