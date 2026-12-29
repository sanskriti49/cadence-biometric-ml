// Pixel art, one character per pixel. Yellow is you, pink is someone else, blue is the passkey.
export const PALETTE = {
  k: "var(--ink)", w: "#ffffff", g: "#cfc8d8", s: "#8d8198",
  y: "#ffd029", Y: "#fff0a3", o: "#e39a00",
  p: "#ff7eb0", P: "#ffc2da", q: "#cf3d7c",
  b: "#5f6cff", B: "#b9c0ff", d: "#2b39e0",
  r: "#ff8a5c",
};

const tap = [
  "........kkkkkkkk........",
  "......kkwwwwwwwwkk......",
  ".....kwwkkkkkkkkwwk.....",
  "....kwkkYYYYYYYYkkwk....",
  "....kwkYyyyyyyyyykwk....",
  "...kkkYyyyyyyyyyyykkk...",
  "..kwwkYyyyyyyyyyyykwwk..",
  "..kwgkyyyyyyyyyyyykgwk..",
  "..kwgkyyyyyyyyyyyykgwk..",
  "..kwgkyyyyyyyyyyyykgwk..",
  "..kwwkyyyyyyyyyyyykwwk..",
  "...kkkyyyyyyyyyyyykkk...",
  "....kyyyyyyyyyyyyyyk....",
  "....kyoooooooooooook....",
  "....koooooooooooooook...",
  "...kkkkkkkkkkkkkkkkkk...",
];

const copycat = [
  "........kkkkkkkk........",
  ".......kYYYYYYYYk.......",
  "...kk..kyyyyyyyyk..kk...",
  "..kPpkkyyyyyyyyyykkpPk..",
  "..kPppkooooooooookppPk..",
  "..kppkkkkkkkkkkkkkkppk..",
  "..kpppppppppppppppppPk..",
  "..kppppppppppppppppppk..",
  "..kppppppppppppppppppk..",
  "..kppppppppppppppppppk..",
  "..kppppppppppppppppppk..",
  "...kppppppppppppppppk...",
  "....kppppppppppppppk....",
  "....kpppPPPPPPPPpppk....",
  "....kqqPPPPPPPPPPqqk....",
  "....kkkkkkkkkkkkkkkk....",
];

const latch = [
  ".......kkkkkkkkkk.......",
  "......kwwwwwwwwggk......",
  ".....kwwkkkkkkkkggk.....",
  ".....kwkk......kkgk.....",
  ".....kwk........kgk.....",
  "...kkkkkkkkkkkkkkkkkk...",
  "..kBBBBBBBBBBBBBBBBBbk..",
  "..kBbbbbbbbbbbbbbbbbdk..",
  "..kBbbbbbbbbbbbbbbbbdk..",
  "..kBbbbbbbbbbbbbbbbbdk..",
  "..kBbbbbbbbbbbbbbbbbdk..",
  "..kBbbbbbbbbbbbbbbbbdk..",
  "..kBbbbbbbbbbbbbbbbbdk..",
  "..kBbbbbbbbbbbbbbbbbdk..",
  "..kbdddddddddddddddddk..",
  "...kkkkkkkkkkkkkkkkkk...",
];
/** Overlays: [x, y, rows]. */
const open = [[8, 7, ["kk....kk", "kk....kk"]]];
const TAP = {
  calm: [...open, [7, 9, ["r........r"]], [10, 9, ["k..k", ".kk."]]],
  blink: [[8, 8, ["kk....kk"]], [7, 9, ["r........r"]], [10, 9, ["k..k", ".kk."]]],
  asleep: [[7, 8, ["kkk....kkk"]], [7, 9, ["r........r"]], [11, 10, ["kk"]]],
  happy: [[7, 7, [".k......k.", "k.k....k.k"]], [7, 9, ["r........r"]], [10, 9, ["kkkk", ".kk."]]],
  worried: [[7, 6, ["www....www", "wkk....wkk", "wkk....wkk"]], [11, 10, ["kk"]], [20, 0, ["B.", "BB", "BB"]]],
};
const CAT = {
  calm: [[6, 7, ["kkkk....kkkk", ".wkk....kkw."]], [11, 9, ["qq"]], [10, 10, ["k..k", ".kk."]], [3, 9, ["kk..............kk"]]],
  blink: [[6, 8, ["kkkk....kkkk"]], [11, 9, ["qq"]], [10, 10, ["k..k", ".kk."]], [3, 9, ["kk..............kk"]]],
  worried: [[6, 6, ["www......www", "kkw......kkw", "kkw......kkw"]], [11, 9, ["qq"]], [11, 11, ["kk"]], [20, 0, ["B.", "BB", "BB"]]],
};
const hole = [10, 9, [".kk.", "kkkk", ".kk.", ".kk."]];
const GUARD = {
  calm: [[6, 8, ["wk........wk", "kk........kk", "kk........kk"]], hole],
  blink: [[6, 9, ["kk........kk"]], hole],
};

const stand = [[7, 16, ["kk......kk", "kk......kk", "kkk....kkk"]]];
const keyboard = [
  "..kkkkkkkkkkkkkkkkkkkk..",
  ".kwkwwkwwkwwkwwkwwkwwwk.",
  ".kkkkkkkkkkkkkkkkkkkkkk.",
  "kgwwkwwkwwwwwwwkwwkwwwgk",
  "kkkkkkkkkkkkkkkkkkkkkkkk",
];
/** Two paws on the keyboard. `up` lifts the left paw, the right paw, or neither. */
const paws = (skin, up) => [
  [0, 17, keyboard],
  [5, up === 0 ? 13 : 15, [".kk.", `k${skin}${skin}k`, `k${skin}${skin}k`, ".kk."]],
  [15, up === 1 ? 13 : 15, [".kk.", `k${skin}${skin}k`, `k${skin}${skin}k`, ".kk."]],
];
const snooze = [[26, 0, ["kkkk", "..k.", ".k..", "kkkk"]], [23, 5, ["kkk", ".k.", "kkk"]]];
const alarm = [[25, 1, ["yy", "yy", "yy", "..", "yy"]]];
const key = [[24, 8, [".kkkk.", "kyyyyk", "kykkyk", "kyyyyk", ".kyyk.", ".kyk..", ".kyyk.", ".kyk..", "..k..."]]];

export const CRITTERS = {
  tap: { name: "Tap", body: tap, faces: TAP, skin: "y" },
  copycat: { name: "Copycat", body: copycat, faces: CAT, skin: "p" },
  latch: { name: "Latch", body: latch, faces: GUARD, skin: "b" },
};

const WIDTH = 32;
export const HEIGHT = 22;

/** Paints one pose into a grid, then merges each colour into a single SVG path. */
export function paint({ who, mood = "calm", up = null, typing = false, extra = null }) {
  const { body, faces, skin } = CRITTERS[who];
  const grid = Array.from({ length: HEIGHT }, () => Array(WIDTH).fill("."));
  const props = { snooze, alarm, key }[extra] ?? [];
  const layers = [[0, 0, body], ...faces[mood] ?? faces.calm, ...typing ? paws(skin, up) : stand, ...props];
  for (const [left, top, rows] of layers) {
    rows.forEach((row, y) => [...row].forEach((pixel, x) => {
      if (pixel !== "." && grid[top + y]?.[left + x] !== undefined) grid[top + y][left + x] = pixel;
    }));
  }
  const paths = {};
  // A one-pixel outer edge. Dark backgrounds colour it in, so the ink outline doesn't disappear.
  const filled = (x, y) => (grid[y]?.[x] ?? ".") !== ".";
  for (let y = -1; y <= HEIGHT; y += 1) {
    for (let x = -1; x <= WIDTH; x += 1) {
      if (!filled(x, y) && (filled(x - 1, y) || filled(x + 1, y) || filled(x, y - 1) || filled(x, y + 1))) {
        paths.edge = `${paths.edge ?? ""}M${x} ${y}h1v1h-1z`;
      }
    }
  }
  grid.forEach((row, y) => {
    for (let x = 0; x < WIDTH;) {
      const pixel = row[x];
      let end = x + 1;
      while (end < WIDTH && row[end] === pixel) end += 1;
      if (pixel !== ".") paths[pixel] = `${paths[pixel] ?? ""}M${x} ${y}h${end - x}v1h${x - end}z`;
      x = end;
    }
  });
  return paths;
}
