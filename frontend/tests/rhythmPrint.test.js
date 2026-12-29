import assert from "node:assert/strict";
import test from "node:test";
import { averageDifference, bars, exampleKeys, letterTimes, letterWidths, longestLine, summary, usesHolds } from "../src/lib/rhythmPrint.js";

test("longer holds make wider letters, within the font's range", () => {
  const widths = letterWidths([40, 100, 160, 2000]);
  assert.deepEqual([...widths].sort((a, b) => a - b), widths);
  assert.ok(widths.every((width) => width >= 50 && width <= 150));
  assert.deepEqual(letterWidths([90, 90, 90]), [100, 100, 100]);
});

test("touch keyboards fall back to the pauses between letters", () => {
  const touch = [{ start: 0, end: 1 }, { start: 120, end: 121 }, { start: 420, end: 421 }];
  assert.equal(usesHolds(touch), false);
  assert.deepEqual(letterTimes(touch), [120, 120, 300]);
  assert.equal(summary(touch).hold, null);
  assert.deepEqual(bars(touch).map(({ start }) => start), [0, 120, 240]);
});

test("the same typing has no difference and slower typing does", () => {
  const first = exampleKeys([80, 100, 90], [60]);
  assert.equal(averageDifference(first, first), 0);
  assert.equal(averageDifference(first, exampleKeys([110, 130, 120], [60])), 30);
});

test("wider letters make a longer headline line", () => {
  const even = Array(21).fill(100);
  assert.ok(longestLine(even) > 3 && longestLine(even) < 7);
  assert.ok(longestLine(even.map(() => 150)) > longestLine(even));
});
