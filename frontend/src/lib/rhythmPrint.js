/** Turns key timings into letter widths. Used by the home page demo only; nothing is sent anywhere. */
export const PHRASE = "nobody types like you";
export const LINES = ["nobody", "types", "like you"];

const median = (values) => [...values].sort((a, b) => a - b)[Math.floor(values.length / 2)] ?? 0;
const mean = (values) => values.reduce((sum, value) => sum + value, 0) / (values.length || 1);

/** Touch keyboards release keys instantly, so fall back to the pause before each letter. */
export function usesHolds(keys) {
  return median(keys.map(({ start, end }) => end - start)) >= 25;
}

export function letterTimes(keys) {
  if (usesHolds(keys)) return keys.map(({ start, end }) => end - start);
  const gaps = keys.slice(1).map((key, index) => key.start - keys[index].start);
  return [gaps[0] ?? 0, ...gaps];
}

/** What to draw: each key press, or on touch keyboards the pause before each letter. */
export function bars(keys) {
  if (usesHolds(keys)) return keys;
  let at = 0;
  return letterTimes(keys).map((time) => {
    const start = at;
    at += time;
    return { start, end: start + time * .7 };
  });
}

/** Font width axis runs from 50 to 150. An average key press lands on 100. */
export function letterWidths(times) {
  const average = mean(times) || 1;
  return times.map((time) => Math.round(Math.min(150, Math.max(50, 100 + (time / average - 1) * 120))));
}

/** Anybody at weight 900: each letter's width in em when narrowest (50%) and widest (150%). Linear in between. */
const letterSizes = {
  n: [.369, 1.06], o: [.37, 1.082], b: [.369, 1.079], d: [.37, 1.095], y: [.407, .985], t: [.28, .855], p: [.369, 1.079],
  e: [.375, 1.074], s: [.378, 1.06], l: [.185, .481], i: [.19, .474], k: [.391, 1.002], u: [.372, 1.055], " ": [.1, .425],
};

/** Width in em of the longest headline line for these letter widths. */
export function longestLine(widths) {
  let start = 0;
  return Math.max(...LINES.map((line) => {
    const total = [...line].reduce((sum, letter, index) => {
      const [narrow, wide] = letterSizes[letter];
      return sum + narrow + (wide - narrow) * (widths[start + index] - 50) / 100;
    }, 0);
    start += line.length + 1;
    return total;
  }));
}

export function averageDifference(first, second) {
  const a = letterTimes(first), b = letterTimes(second);
  return Math.round(mean(a.slice(0, b.length).map((time, index) => Math.abs(time - b[index]))));
}

export function summary(keys) {
  const pauses = keys.slice(1).map((key, index) => Math.max(0, key.start - keys[index].end));
  return {
    hold: usesHolds(keys) ? Math.round(mean(keys.map(({ start, end }) => end - start))) : null,
    pause: Math.round(mean(pauses)),
    seconds: ((keys.at(-1)?.end - keys[0]?.start) / 1000).toFixed(1),
  };
}

export function exampleKeys(holds, pauses) {
  let at = 0;
  return holds.map((hold, index) => {
    const start = at;
    at += hold + pauses[index % pauses.length];
    return { start, end: start + hold };
  });
}
